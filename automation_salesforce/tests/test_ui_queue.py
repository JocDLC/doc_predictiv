"""Tests de la fila de la cola de documentación en documentador_predictivo.html.

Ejecutan ``renderQueueList`` real dentro de Node ``vm`` con stubs de DOM y
verifican la estructura en grilla: columnas fijas (nombre truncable, ID,
intentos, tiempo), el badge de estado antes de las acciones y el badge de
cierre en su propia celda bajo la columna Estado — la fila ya no depende
del largo del nombre del lead.
"""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
UI_PAGE = REPOSITORY_ROOT / "documentador_predictivo.html"
FALLBACK_NODE = Path(r"C:\Users\ax24611\Downloads\_dev\tools\node-v24.21.0-win-x64\node.exe")


def node_executable() -> str | None:
    node = shutil.which("node")
    if node:
        return node
    return str(FALLBACK_NODE) if FALLBACK_NODE.is_file() else None


HARNESS_JS = r"""
const fs = require('fs');
const vm = require('vm');

const htmlPath = process.argv[2];
const script = fs.readFileSync(htmlPath, 'utf-8').match(/<script>([\s\S]*)<\/script>/)[1];

const elements = {};
function makeEl() {
  return {
    addEventListener() {},
    classList: { add() {}, remove() {}, toggle() {}, contains: () => true },
    innerHTML: '', textContent: '', value: '', checked: false, style: {},
    dataset: {}, appendChild() {}, append() {},
    querySelector() { return makeEl(); },
    querySelectorAll() { return []; },
    click() {}, focus() {},
  };
}

const storage = {};
const context = {
  document: {
    getElementById: id => (elements[id] ||= makeEl()),
    createElement: () => makeEl(),
    addEventListener() {},
    querySelectorAll: () => [],
  },
  localStorage: {
    getItem: key => (key in storage ? storage[key] : null),
    setItem: (key, value) => { storage[key] = String(value); },
    removeItem: key => { delete storage[key]; },
  },
  window: {},
  navigator: {},
  indexedDB: { open: () => ({}) },
  location: { hostname: '', port: '' },
  fetch: () => Promise.reject(new Error('sin red en tests')),
  setInterval: () => 0,
  clearInterval() {},
  setTimeout() {},
  alert() {},
  confirm: () => true,
  prompt: () => '',
  console,
  Blob: function () {},
  FileReader: function () {},
};
context.check = (name, condition) => {
  if (condition) console.log('PASS ' + name);
  else console.log('FAIL ' + name);
};
vm.createContext(context);

const scenario = fs.readFileSync(process.argv[3], 'utf-8');
vm.runInContext(script + '\n' + scenario, context);
"""

SCENARIO_JS = r"""
const leadLargo = {
  id: '00Q000000000001AAA', nombre: 'María Fernanda Rodríguez de la Cruz', agente: 't', tel: '',
  llamadas: '', resultadoReg: '', desc1: '',
  attempts: [{ ts: '1', date: '01/10/2026', time: '10:00', result: 'NO-ANSWER', tel: '', callId: '1' }],
};
const leadCorto = {
  id: '00Q000000000002AAA', nombre: 'Ana', agente: 't', tel: '',
  llamadas: '', resultadoReg: '', desc1: '',
  attempts: [],
};
leads = [leadLargo, leadCorto];
progress = {};
fileKey = 'test_queue_layout';
fileName = 'test.csv';
selectedIds.clear();
selectedIds.add(leadLargo.id);
selectedIds.add(leadCorto.id);
closureSelection = {};
lastClosureStatus[leadLargo.id] = 'cerrado_verificado';
lastClosureMotivo[leadLargo.id] = 'ilocalizable';
progress[leadCorto.id] = { botElapsedSeconds: 20 };

// Capturo los elementos creados para inspeccionar la fila renderizada.
const made = [];
const origCreate = document.createElement;
document.createElement = function () { const el = origCreate(); made.push(el); return el; };
renderQueueList();

const rows = made.filter(e => String(e.className || '').includes('queue-row'));
check('se renderizan dos filas', rows.length === 2);
const row = rows[0];
check('la fila usa grilla', String(row.className).includes('q-grid'));
const html = row.innerHTML;
check('columnas dentro de la grilla', html.includes('class="qmain"'));
check('nombre truncable con tooltip', html.includes('class="qname"') && html.includes('title="'));
check('id en columna propia', html.includes('class="qid"'));
check('intentos en columna propia', html.includes('class="qpend"'));
check('tiempo en columna propia', html.includes('class="qtime"'));
check('estado antes que las acciones', html.indexOf('class="qstatus"') < html.indexOf('class="qacts"'));
check('acciones ghost agrupadas', html.includes('ghost queue-open'));
check('sin spacer ni meta sueltos', !html.includes('class="spacer"') && !html.includes('class="meta"'));

const closes = made.filter(e => String(e.className || '').includes('qclose'));
check('línea de cierre en grilla', closes.length === 2);
const closeHtml = closes.length ? closes[0].innerHTML : '';
check('checks de cierre agrupados', closeHtml.includes('qc-opts'));
check('badge de cierre en su celda bajo Estado',
  closeHtml.indexOf('qc-opts') < closeHtml.indexOf('close-badge'));
"""


@unittest.skipUnless(node_executable(), "node no disponible para tests de UI")
class UiQueueRowTests(unittest.TestCase):
    def test_queue_row_scenario(self):
        with TemporaryDirectory() as temporary_directory:
            harness_path = Path(temporary_directory) / "harness.js"
            scenario_path = Path(temporary_directory) / "scenario.js"
            harness_path.write_text(HARNESS_JS, encoding="utf-8")
            scenario_path.write_text(SCENARIO_JS, encoding="utf-8")
            result = subprocess.run(
                [node_executable(), str(harness_path), str(UI_PAGE), str(scenario_path)],
                capture_output=True,
                text=True,
                timeout=60,
            )

        output = result.stdout
        failures = [line for line in output.splitlines() if line.startswith("FAIL")]
        self.assertFalse(failures, "Fallos en la fila de la cola:\n" + output + result.stderr)
        self.assertIn("PASS", output)


if __name__ == "__main__":
    unittest.main()
