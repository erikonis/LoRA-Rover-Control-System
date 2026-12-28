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
from network import Simulation  # noqa: E402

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
window.receive = ([port, text]) => {
    if (port === 'usb' && serial) serial.enqueue(encoder.encode(text + '\\r\\n'));
    if (port === 'ble' && notify) {
        notify.value = new DataView(encoder.encode(text).buffer);
        notify.dispatchEvent(new Event('characteristicvaluechanged'));
    }
};
"""


class Board:
    """The simulated network. The controller also has the command functions of toDevice/code.py."""

    def __init__(self, page):
        self.page, self.queue, self.output = page, [], {n: [] for n in ROLES}
        self.sim = Simulation(POSITIONS, ROLES, seed=3, boot_spread_s=1, on_output=self.on_output)
        for node in self.sim.nodes.values():  # the chip reports whole dBm
            node.radio.getRSSI = lambda radio=node.radio: int(radio._last_rssi)
        self.controller = self.sim.nodes[1]
        firmware = self.controller.firmware
        with open(os.path.join(ROOT, "toDevice", "code.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name != "main"]
        self.code = {name: getattr(firmware, name) for name in
                     ("CONTROL_PREFIXES", "FREQ_BASE_MHZ", "FREQ_STEP_MHZ", "GROUP_ID")}
        self.code.update(ROLE="C", BOARD_PROFILE="nrf52840_sx1262", ALLOW_EXTERNAL_COMMANDS=True, NODE_ID=1,
                         print=self.controller.output)
        exec(compile(tree, "code.py", "exec"), self.code)
        self.sim.run_until(3)
        self.limit = firmware.BLE_NOTIFY_MAX_LEN
        self.controller.mesh.event_sink = self

    def notify(self, message):
        self.queue.append(["ble", str(message).encode()[:self.limit].decode("utf-8", "ignore")])

    def on_output(self, node, text):
        self.output[node].append(text)
        if node == 1:
            self.queue.append(["usb", text])

    def run(self, seconds):
        """Let the network run, and carry the messages between the controller and the page."""
        for _ in range(int(seconds * 2)):
            for port, text in self.page.evaluate("window.sent.splice(0)"):
                for line in filter(None, text.replace("\0", "").split("\n")):
                    if port == "ble":
                        self.controller.call(lambda mesh, c=line: self.code["handle_command"](c, mesh))
                    else:
                        self.controller.call(lambda mesh, c=line: self.code["handle_local_command"](c, mesh, None))
            self.sim.run_until(self.sim.now + 0.5)
            messages, self.queue = self.queue, []
            self.page.evaluate("messages => messages.forEach(window.receive)", messages)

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
                               " || document.getElementById('connStatus').innerText === 'connected'")
        page.board.controller.call(page.board.code["announce_node"])
    else:
        page.click("text=serial")
        page.click("#serialTabConnBtn")
        page.wait_for_function("window.sent.length > 0")  # asks for INFO
    page.board.run(60)
    yield page
    assert page.errors == []
    page.close()


def log_of(page):
    return page.evaluate("document.getElementById('meshLog').textContent")


def test_shows_the_nodes(dashboard):
    dashboard.click(".nav-btn:text('mesh')")
    assert dashboard.inner_text("#meshMyNodeId") == "N1"
    assert dashboard.inner_text("#meshNodeCount") == "3"


def test_command_reaches_the_endpoint_and_is_answered(dashboard):
    dashboard.click(".nav-btn:text('mesh')")
    dashboard.select_option("#meshDstSelect", "4")
    dashboard.fill("#meshMsgInput", "PING")
    dashboard.press("#meshMsgInput", "Enter")
    dashboard.board.run(10)
    assert "ACK:PING:4" in log_of(dashboard)


@pytest.mark.parametrize("button, printed", [
    ("topo: on", "TOPO: reporting OFF"), ("hop", "ROUTING: mode=1"), ("quiet", "→QUIET")])
def test_buttons_change_the_nodes(dashboard, button, printed):
    dashboard.click(".nav-btn:text('mesh')")
    dashboard.click(f"button:text-is('{button}')")
    dashboard.board.run(10)
    for node in (2, 3, 4):
        assert dashboard.board.heard(node, printed), node
    if button == "hop":
        assert dashboard.board.heard(1, printed)


def test_rover_moves_once(dashboard):
    dashboard.click(".nav-btn:text('control')")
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
    dashboard.click(".nav-btn:text('mesh')")
    endpoint = dashboard.board.sim.nodes[4]
    endpoint.call(lambda mesh: mesh.send_data(1, "<img src=x onerror=attacked=1>"))
    dashboard.board.run(5)
    endpoint.role = endpoint.mesh.role = "<img src=x onerror=attacked=1>"
    dashboard.board.run(30)
    dashboard.wait_for_timeout(300)
    assert "<img src=x" in log_of(dashboard)
    assert dashboard.evaluate("typeof attacked") == "undefined"
