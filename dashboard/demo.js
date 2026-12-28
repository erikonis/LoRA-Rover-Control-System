// The demo: the firmware of six simulated nodes runs in this page, in Python for the browser (Pyodide). For the
// dashboard it looks like a Bluetooth device, so everything works as with real boards.

const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v0.29.5/full/';
const DEMO_FILES = {
    'simulation/network.py': '../simulation/network.py', 'simulation/radio.py': '../simulation/radio.py',
    'simulation/gateway.py': '../simulation/gateway.py', 'simulation/greenlet.py': 'greenlet.py',
    'simulation/demo.py': 'demo.py', 'toDevice/mesh_core.py': '../toDevice/mesh_core.py',
    'toDevice/sx1262.py': '../toDevice/sx1262.py', 'toDevice/code.py': '../toDevice/code.py',
};
const DEMO_STEP_MS = 100;

/** Loads Python and the firmware, and returns an object with the methods of a Bluetooth device. */
async function createDemoDevice() {
    if (!('Suspending' in WebAssembly)) throw new Error('The demo needs a recent version of Chrome, Edge or Firefox.');
    if (location.protocol === 'file:') throw new Error('The demo needs a web server, for example: python -m http.server 8000');
    if (!window.loadPyodide) {
        await new Promise((done, failed) => {
            const script = document.createElement('script');
            script.src = PYODIDE + 'pyodide.js';
            script.onload = done;
            script.onerror = () => failed(new Error('Python for the browser could not be loaded.'));
            document.head.append(script);
        });
    }
    const python = await loadPyodide({ indexURL: PYODIDE });
    await Promise.all(Object.entries(DEMO_FILES).map(async ([target, source]) => {
        const response = await fetch(source);
        if (!response.ok) throw new Error(`${source} could not be loaded (${response.status}).`);
        python.FS.mkdirTree('/app/' + target.split('/')[0]);
        python.FS.writeFile('/app/' + target, await response.text());
    }));

    const encoder = new TextEncoder(), decoder = new TextDecoder();
    const received = [];
    const device = new EventTarget(), characteristic = new EventTarget();
    let timer = null;
    const run = code => python.runPythonAsync(`import json\n${code}`);
    const deliver = events => {
        for (const [port, text] of JSON.parse(events)) {
            if (port !== 'ble') continue;
            characteristic.value = new DataView(encoder.encode(text).buffer);
            characteristic.dispatchEvent(new Event('characteristicvaluechanged'));
        }
    };
    const step = async () => {
        // The simulated time follows the real time, also if the browser slows down a page in the background.
        const now = performance.now(), seconds = Math.min((now - device.last) / 1000, 5);
        device.last = now;
        const commands = received.splice(0);
        deliver(await run(`
for command in json.loads(${JSON.stringify(JSON.stringify(commands))}):
    demo.switch_off(command[1]) if command[0] == "off" else demo.receive(*command)
json.dumps(demo.step(${seconds}))`));
        if (device.gatt.connected) timer = setTimeout(step, DEMO_STEP_MS);
    };

    Object.assign(characteristic, {
        properties: { writeWithoutResponse: true },
        writeValueWithoutResponse: async value => { received.push(['ble', decoder.decode(value)]); },
        startNotifications: async () => {},
    });
    device.switchOff = node => received.push(['off', node]);
    device.gatt = {
        connected: false,
        connect: async () => {
            const first = await run(`
import sys
if "/app/simulation" not in sys.path:
    sys.path.insert(0, "/app/simulation")
from demo import Demo
demo = Demo()
json.dumps(demo.start())`);
            device.gatt.connected = true;
            device.last = performance.now();
            setTimeout(() => { deliver(first); step(); }, 0);
            return { getPrimaryService: async () => ({ getCharacteristic: async () => characteristic }) };
        },
        disconnect: () => {
            device.gatt.connected = false;
            clearTimeout(timer);
            device.dispatchEvent(new Event('gattserverdisconnected'));
        },
    };
    return device;
}
