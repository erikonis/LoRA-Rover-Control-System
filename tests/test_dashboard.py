# SPDX-License-Identifier: MIT
"""The dashboard in a browser, connected to the firmware of four simulated nodes.

Bluetooth and USB of the browser are replaced by queues that end in the simulated controller. Needs
`pip install playwright` and Chromium (`playwright install chromium`), and is skipped without them.
"""

import ast
import functools
import http.server
import os
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "simulation"))

pytest.importorskip("greenlet")
playwright = pytest.importorskip("playwright.sync_api")
from gateway import Gateway  # noqa: E402

POSITIONS = {1: (0, 0), 2: (300, 0), 3: (600, 60), 4: (900, 0)}
ROLES = {1: "C", 2: "R", 3: "R", 4: "E"}

FAKE_PORTS = """
window.sent = [];
const encoder = new TextEncoder(), decoder = new TextDecoder();
let notify = null, serial = null;
const characteristic = Object.assign(new EventTarget(), {
    properties: { writeWithoutResponse: true },
    writeValueWithoutResponse: async v => { window.sent.push(['ble', decoder.decode(v)]); },
    startNotifications: async () => { notify = characteristic; },
});
const service = { getCharacteristic: async () => characteristic };
const device = Object.assign(new EventTarget(), {
    gatt: { connected: true, connect: async () => ({ getPrimaryService: async () => service }) },
});
Object.defineProperty(navigator, 'bluetooth', { value: { requestDevice: async () => device } });
Object.defineProperty(navigator, 'serial', { value: { requestPort: async () => ({
    open: async () => {},
    readable: new ReadableStream({ start: c => { serial = c; } }),
    writable: new WritableStream({ write: v => { window.sent.push(['usb', decoder.decode(v)]); } }),
}) } });
window.sentByPage = async () => {  // also what still waits for its turn
    for (let last; last !== _lastWrite; ) { last = _lastWrite; await last; }
    return window.sent.splice(0);
};
window.receive = ([port, text]) => {
    if (port === 'usb' && serial) serial.enqueue(encoder.encode(text + '\\r\\n'));
    if (port === 'ble' && notify) {
        notify.value = new DataView(encoder.encode(text).buffer);
        notify.dispatchEvent(new Event('characteristicvaluechanged'));
    }
};
"""


class Board(Gateway):
    """The simulated network, connected to the page."""

    def __init__(self, page):
        super().__init__(POSITIONS, ROLES, seed=3)
        self.page = page

    def run(self, seconds):
        """Let the network run, and carry the messages between the controller and the page."""
        for _ in range(int(seconds * 2)):
            for port, text in self.page.evaluate("window.sentByPage()"):
                self.receive(port, text)
            self.page.evaluate("messages => messages.forEach(window.receive)", super().run(0.5))

    def heard(self, node, text):
        return any(text in line for line in self.output[node])


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        for options in ({}, {"channel": "chrome"}):
            try:
                found = p.chromium.launch(**options)
                break
            except playwright.Error:
                continue
        else:
            pytest.skip("Chromium is not installed")
        yield found
        found.close()


@pytest.fixture(scope="module")
def address():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=ROOT))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/dashboard/index.html"
    server.shutdown()


@pytest.fixture(params=["ble", "usb"])
def dashboard(request, browser, address):
    page = browser.new_page()
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.add_init_script(FAKE_PORTS)
    page.goto(address)
    page.port = request.param
    page.board = Board(page)
    if page.port == "ble":
        page.click("#conBtn")
        page.wait_for_function("document.getElementById('connStatus').innerText.includes('onnected!')"
                               " || document.getElementById('connStatus').innerText === 'Connected'")
        page.board.announce()
    else:
        page.click(".nav-btn:text('Serial')")
        page.click("#serialTabConnBtn")
        page.wait_for_function("window.sent.length > 0")  # asks for INFO
    page.board.run(60)
    yield page
    assert page.errors == []
    page.close()


def log_of(page):
    return page.evaluate("document.getElementById('meshLog').textContent")


def test_shows_the_nodes(dashboard):
    dashboard.click(".nav-btn:text('Mesh')")
    assert dashboard.inner_text("#meshMyNodeId") == "N1"
    assert dashboard.inner_text("#meshNodeCount") == "3"


def test_command_reaches_the_endpoint_and_is_answered(dashboard):
    dashboard.click(".nav-btn:text('Mesh')")
    dashboard.select_option("#meshDstSelect", "4")
    dashboard.fill("#meshMsgInput", "PING")
    dashboard.press("#meshMsgInput", "Enter")
    dashboard.board.run(10)
    assert "ACK:PING:4" in log_of(dashboard)


@pytest.mark.parametrize("button, printed", [
    ("Topology: on", "TOPO: reporting OFF"), ("Hops", "ROUTING: mode=1"), ("Quiet", "→QUIET")])
def test_buttons_change_the_nodes(dashboard, button, printed):
    dashboard.click(".nav-btn:text('Mesh')")
    dashboard.click(f"button:text-is('{button}')")
    dashboard.board.run(10)
    for node in (2, 3, 4):
        assert dashboard.board.heard(node, printed), node
    if button == "Hops":
        assert dashboard.board.heard(1, printed)


def test_commands_do_not_replace_each_other(browser, address):
    """The board keeps one unread command, and reads one in each pass of its loop."""
    page = browser.new_page()
    page.add_init_script(FAKE_PORTS)
    page.goto(address)
    page.click("#conBtn")
    page.wait_for_function("writeChar !== null")
    lost = page.evaluate("""async () => {
        await window.sentByPage();
        let unread = null, lost = 0;
        const read = [];
        writeChar.writeValueWithoutResponse = async v => { if (unread) lost++; unread = new TextDecoder().decode(v); };
        const loop = setInterval(() => { if (unread) read.push(unread); unread = null; }, 200);
        await Promise.all(['PING', 'SERVO:90', '\\0', 'ROUTES'].map(send));
        await _lastWrite;
        clearInterval(loop);
        return [lost, read];
    }""")
    assert lost == [0, ["PING", "SERVO:90", "\0", "ROUTES"]]
    page.close()


def test_rover_moves_once(dashboard):
    dashboard.click(".nav-btn:text('Rover')")
    dashboard.wait_for_timeout(200)
    dashboard.select_option("#controlDstSelect", "4")
    before = dashboard.evaluate("_ctlRoverY")
    dashboard.fill("#fwdAmount", "100")
    dashboard.click("button[onclick='sendFwd()']")
    dashboard.board.run(3)
    if dashboard.port == "usb":  # RobotSim at the endpoint confirms the command
        endpoint = dashboard.board.sim.nodes[4]
        command = next(line for line in dashboard.board.output[4] if line.startswith("SIM:CMD:"))
        endpoint.call(lambda mesh: mesh.endpoint.on_local_command("SIM:ACK:" + command.split(":")[2], mesh))
    dashboard.board.run(5)
    assert abs(dashboard.evaluate("_ctlRoverY") - before) == 100


def test_flash_tool_sets_the_firmware(browser, address):
    with open(os.path.join(ROOT, "toDevice", "mesh_core.py"), encoding="utf-8") as f:
        source = f.read()
    page = browser.new_page()
    page.goto(address)
    patched = page.evaluate("source => patchFirmwareSettings('mesh_core.py', source, { groupId: 7, nodeId: 4,"
                            " boardProfile: 'nrf52840_sx1262', role: 'E', controllerId: 1 })", source)
    page.close()
    names = ("GROUP_ID", "NODE_ID", "BOARD_PROFILE", "ROLE", "ALLOW_EXTERNAL_COMMANDS", "REPORT_TOPOLOGY", "CONTROLLER_ID")
    found = {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(patched).body
             if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in names}
    assert found == dict(zip(names, (7, 4, "nrf52840_sx1262", "E", False, True, 1)))
    assert len(patched.splitlines()) == len(source.splitlines())


def test_text_from_the_radio_runs_no_script(dashboard):
    dashboard.click(".nav-btn:text('Mesh')")
    endpoint = dashboard.board.sim.nodes[4]
    endpoint.call(lambda mesh: mesh.send_data(1, "<img src=x onerror=attacked=1>"))
    dashboard.board.run(5)
    endpoint.role = endpoint.mesh.role = "<img src=x onerror=attacked=1>"
    dashboard.board.run(30)
    dashboard.wait_for_timeout(300)
    assert "<img src=x" in log_of(dashboard)
    assert dashboard.evaluate("typeof attacked") == "undefined"


def text_of_nodes(page):
    return page.evaluate("Object.fromEntries([...document.querySelectorAll('g.mesh-node')].map(g => [g.__data__.id,"
                         " g.querySelector('.node-sublabel').textContent]))")


def test_roles_are_known_over_several_hops(dashboard):
    if dashboard.port == "usb":
        pytest.skip("over USB the roles of far nodes are not printed")
    dashboard.click(".nav-btn:text('Mesh')")
    dashboard.board.run(30)
    texts = text_of_nodes(dashboard)
    assert texts["1"] == "controller"
    assert [texts[n].split(",")[0] for n in "234"] == ["relay", "relay", "endpoint"]


def test_silent_node_stays_on_the_map(browser, address):
    """A node in the QUIET mode sends every 30 s, and it was drawn as lost after 15 s."""
    page = browser.new_page()
    page.clock.install()
    page.goto(address)
    page.click(".nav-btn:text('Mesh')")
    page.evaluate("""() => {
        meshNodes.set(0, { id: 0, hops: 0, role: '?', x: 0, y: 0, lastSeen: Date.now() });
        window.receive = text => handleControlData({ target: { value: new TextEncoder().encode(text) } });
        receive('MESH_INFO:NODE_ID:1|SF:7|ROLE:C');
        receive('MESH_MODE:1');
        receive('MESH_NB:2|-90|8.0|R');
        receive('MESH_ROLE:3|E');
        receive('MESH_TOPO:1,2,-90,8;2,3,-95,6');
    }""")
    page.clock.run_for(90000)
    assert text_of_nodes(page) == {"1": "controller", "2": "relay, 1 hop", "3": "endpoint, 2 hops"}
    page.evaluate("receive('MESH_NB:2|-90|8.0|R')")
    page.clock.run_for(60000)
    texts = text_of_nodes(page)
    assert (texts["2"], texts["3"][:10]) == ("relay, 1 hop", "silent for")
    # A message is a sign of life, also if no report names a link of the node.
    page.evaluate("receive('MESH_RX:3|1|7|5|-95|6.0|DEBUG:PING:1')")
    page.clock.run_for(3000)
    assert text_of_nodes(page)["3"].startswith("endpoint")
    page.evaluate("receive('MESH_NODE_REMOVE:3')")
    page.clock.run_for(3000)
    assert text_of_nodes(page)["3"].startswith("endpoint")
    page.close()


def test_demo_drives_the_rover_over_several_hops(browser, address):
    """The firmware runs in the page itself, with Python from a public server."""
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(address)
    if not page.evaluate("'Suspending' in WebAssembly"):
        pytest.skip("this browser cannot suspend WebAssembly")
    try:
        page.evaluate("async () => { await fetch(PYODIDE + 'pyodide.js', { method: 'HEAD' }); }")
    except playwright.Error:
        pytest.skip("no connection to the server of Pyodide")
    # This address starts the demo without a click.
    page.goto("about:blank")
    page.goto(address + "#demo")
    page.wait_for_selector("#demoBar:not([hidden])", timeout=60000)
    page.click(".nav-btn:text('Rover')")
    page.wait_for_selector("#controlDstSelect option[value='6']", state="attached")
    page.wait_for_function("meshNodes.get(6).hops > 1")
    page.click("[data-node='4']")
    page.select_option("#controlDstSelect", "6")
    before = page.evaluate("_ctlRoverY")
    page.fill("#fwdAmount", "100")
    page.click("button[onclick='sendFwd()']")
    page.wait_for_function("y => Math.abs(_ctlRoverY - y) === 100", arg=before, timeout=30000)
    page.click(".nav-btn:text('Mesh')")
    page.locator("#meshPaths li", has_text="PING").first.wait_for()
    page.click("[data-node='4']")  # and on again
    page.wait_for_function("!document.querySelector('g.mesh-node.silent')")
    page.click("text=End the demo")
    assert page.is_hidden("#demoBar")
    assert errors == []
    page.close()
