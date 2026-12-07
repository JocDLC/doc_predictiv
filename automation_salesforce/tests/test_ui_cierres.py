"""Tests funcionales de la vista "Cierres masivos" en documentador_predictivo.html.

Ejecutan las funciones reales del HTML dentro de Node ``vm`` con stubs de
DOM/localStorage, verificando que la vista arma la cola de lectura
(``read_intentos``), la cola de cierre desde su propia selección, la detección
de país por teléfono y el filtrado de resultados del último run.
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
  const el = {
    _listeners: {},
    addEventListener(type, fn) { (el._listeners[type] ||= []).push(fn); },
    classList: { add() {}, remove() {}, toggle() {}, contains: () => true },
    innerHTML: '', textContent: '', value: '', checked: false, style: {},
    dataset: {}, appendChild() {}, append() {},
    querySelector() { return makeEl(); },
    querySelectorAll() { return []; },
    click() {}, focus() {},
  };
  return el;
}

const storage = {};
const context = {
  document: {
    getElementById: id => (elements[id] ||= makeEl()),
    createElement: tag => { const el = makeEl(); el._tag = tag; return el; },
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
const lead1 = { id: '00Q000000000001AAA', nombre: 'Ana Uno', propietario: 'JM', tel: '5491123456789' };
const lead2 = { id: '00Q000000000002AAA', nombre: 'Beto Dos', propietario: 'JM', tel: '5491123456700' };
const lead3 = { id: '00Q000000000003AAA', nombre: 'Caro Tres', propietario: 'Otro', tel: '5491123456701' };
cierresLeads = [lead1, lead2, lead3];
cierresFileKey = 'test_cierres_1';
cierresFileName = 'cierres.csv';
cierresClosure = {};
cierresLectura = {};
cierresCloseStatus = {};
cierresCloseMotivo = {};
queueCountryMode = 'argentina';

// 1) La cola de lectura lleva operation read_intentos, país y solo lead_id.
queueCountryMode = 'argentina';
let lectura = buildLecturaQueue();
check('cola lectura lleva operation read_intentos', lectura.operation === 'read_intentos');
check('cola lectura lleva el país congelado', lectura.country === 'argentina');
check('cola lectura cubre todos los leads', lectura.leads.length === 3);
check('cola lectura lleva solo lead_id', lectura.leads.every(l => Object.keys(l).length === 1 && l.lead_id));
queueCountryMode = 'colombia_mexico';
check('cola lectura congela colombia_mexico', buildLecturaQueue().country === 'colombia_mexico');
queueCountryMode = 'argentina';

// 2) Checkbox sin motivo: incluido pero no listo, y se reporta como faltante.
cierresClosure[lead1.id] = '';
check('incluido sin motivo no está listo', cierresReadyLeads().length === 0);
check('sin motivo se reporta faltante', cierresMissingReason().map(l => l.id)[0] === lead1.id);

// 3) Motivo elegido lo deja listo; lead sin checkbox no entra a la cola.
cierresClosure[lead1.id] = 'ilocalizable';
cierresClosure[lead3.id] = 'deja_de_interactuar';
let queue = buildCierresCloseQueue();
check('cola cierre lleva operation close_leads', queue.operation === 'close_leads');
check('cola cierre lleva los dos leads con motivo', queue.leads.length === 2);
check('cada lead lleva su motivo',
  queue.leads[0].reason === 'ilocalizable' && queue.leads[1].reason === 'deja_de_interactuar');

// 4) Motivo desconocido queda como faltante (defensa ante storage manipulado).
cierresClosure[lead2.id] = 'motivo_inventado';
check('motivo inválido no produce lead listo', !cierresReadyLeads().some(l => l.id === lead2.id));
check('motivo inválido queda faltante', cierresMissingReason().map(l => l.id)[0] === lead2.id);
delete cierresClosure[lead2.id];

// 5) La selección de cierres no depende de la cola de documentación.
check('leads de cierres no requieren checkbox Cola', cierresReadyLeads().length === 2 && selectedIds.size === 0);

// 6) Resultado de cierre: verificado desmarca, pendiente conserva el motivo.
applyCierresCloseResult({ lead_id: lead1.id, status: 'cerrado_verificado', run_id: 'run_c1' }, new Set(cierresLeads.map(l => l.id)));
check('cerrado verificado se desmarca', cierresClosure[lead1.id] === undefined);
check('badge de cierre registrado', cierresCloseStatus[lead1.id] === 'cerrado_verificado');
applyCierresCloseResult({ lead_id: lead3.id, status: 'conversion_pendiente', run_id: 'run_c1' }, new Set(cierresLeads.map(l => l.id)));
check('conversión pendiente conserva selección', cierresClosure[lead3.id] === 'deja_de_interactuar');
check('resultado ajeno ignorado',
  applyCierresCloseResult({ lead_id: '00Q999999999999ZZZ', status: 'cerrado_verificado', run_id: 'r' }, new Set(cierresLeads.map(l => l.id))) === 'ignorado');
check('resultado sin run_id ignorado',
  applyCierresCloseResult({ lead_id: lead2.id, status: 'cerrado_verificado' }, new Set(cierresLeads.map(l => l.id))) === 'ignorado');

// 7) Detección de país por teléfono: Wolkvox e internacional del export.
check('prefijo wolkvox argentina', cierresCountryFromTel('915491234567890') === 'argentina');
check('prefijo wolkvox colombia', cierresCountryFromTel('9571234567890') === 'colombia');
check('prefijo wolkvox mexico', cierresCountryFromTel('93521234567890') === 'mexico');
check('internacional +54 argentina', cierresCountryFromTel('+54 9 11 2345-6789') === 'argentina');
check('internacional +52 mexico', cierresCountryFromTel('5215512345678') === 'mexico');
check('internacional +57 colombia', cierresCountryFromTel('573001234567') === 'colombia');
check('prefijo desconocido inválido', cierresCountryFromTel('999912345678') === 'invalido');
check('teléfono vacío', cierresCountryFromTel('') === 'sin_tel');

// 8) Detección de lote: un solo país pasa, mezcla y sin columna se informan.
cierresBatchInfo = cierresDetectBatch([{ T: '915491234567890' }, { T: '5491134567890' }], 'T');
check('lote argentino mixto de formatos ok', cierresBatchInfo.status === 'ok' && cierresBatchInfo.country === 'argentina');
check('lote mezclado bloqueado',
  cierresDetectBatch([{ T: '915491234567890' }, { T: '573001234567' }], 'T').status === 'mixed');
check('sin columna de teléfono informa sin_telefonos',
  cierresDetectBatch([{ N: 'x' }], '').status === 'sin_telefonos');
check('lote inválido bloqueado',
  cierresDetectBatch([{ T: '999912345678' }], 'T').status === 'invalid');

// 8b) Un país claro con teléfonos sin prefijo o vacíos no bloquea: el lote
// queda ok con ese país y reporta los sin clasificar — los exports de
// Salesforce traen números locales sin +54 (1128387675, 01124869436).
cierresBatchInfo = cierresDetectBatch([
  { T: '+5491134567890' }, { T: '1128387675' }, { T: '01124869436' }, { T: '' }
], 'T');
check('lote con locales sin prefijo queda ok',
  cierresBatchInfo.status === 'ok' && cierresBatchInfo.country === 'argentina');
check('lote ok reporta teléfonos sin clasificar', cierresBatchInfo.unclassified === 3);
queueCountryMode = 'argentina';
check('gate no bloquea por teléfonos sin clasificar', cierresGate().ok === true);
renderCierresCountry();
check('bandera muestra el país detectado',
  document.getElementById('cierresFlag').className === 'country-flag flag-argentina');
check('lote todo sin clasificar sigue invalid',
  cierresDetectBatch([{ T: '1128387675' }, { T: '' }], 'T').status === 'invalid');

// 9) Gate: discrepancia propone cambio; sin teléfonos decide el auxiliar.
cierresBatchInfo = cierresDetectBatch([{ T: '573001234567' }], 'T');
queueCountryMode = 'argentina';
const gateMismatch = cierresGate();
check('selector distinto bloquea y propone cambio',
  !gateMismatch.ok && gateMismatch.fixMode === 'colombia_mexico');
queueCountryMode = 'colombia_mexico';
check('mismo modo pasa el gate', cierresGate().ok);
cierresBatchInfo = { status: 'sin_telefonos', country: '', counts: {} };
check('sin columna de teléfono no bloquea', cierresGate().ok);
queueCountryMode = 'argentina';

// 10) La cola de cierre congela el país elegido.
queueCountryMode = 'colombia_mexico';
check('cola cierre congela country', buildCierresCloseQueue().country === 'colombia_mexico');
queueCountryMode = 'argentina';
"""

SCENARIO_POLL_JS = r"""
const leadA = { id: '00Q000000000001AAA', nombre: 'Ana Uno', propietario: 'JM', tel: '5491123456789' };
const leadB = { id: '00Q000000000002AAA', nombre: 'Beto Dos', propietario: 'JM', tel: '5491123456700' };
cierresLeads = [leadA, leadB];
cierresFileKey = 'test_poll';
cierresFileName = 'cierres.csv';
cierresClosure = {};
cierresLectura = {};
cierresCloseStatus = {};
cierresCloseMotivo = {};
queueCountryMode = 'argentina';

// Capturar los elementos creados para inspeccionar lo que se renderiza.
const created = [];
const origCreate = document.createElement;
document.createElement = tag => { const el = origCreate(tag); created.push(el); return el; };
const newDetails = () => created.filter(el => el._tag === 'details');
const fire = (el, type) => (el._listeners[type] || []).forEach(fn => fn());

// A) Badge de lectura: un status error se muestra con el estilo de error.
cierresLectura[leadA.id] = { lead_id: leadA.id, status: 'error', motivo: 'lead inaccesible', run_id: 'r1' };
renderCierresList();
const badgeHtml = created.map(el => el.innerHTML || '').join(' ');
check('badge de lectura error usa st-error', badgeHtml.includes('st-error'));
check('badge de lectura error no sale como parcial', !badgeHtml.includes('st-parcial'));

// B) El <details> que el usuario abrió sobrevive al re-render del polling.
cierresLectura[leadA.id] = { lead_id: leadA.id, status: 'leido', n_intentos: 2, field_value: 'texto sf', run_id: 'r1' };
created.length = 0;
renderCierresList();
const primerDetalle = newDetails()[0];
primerDetalle.open = true;
fire(primerDetalle, 'toggle');
created.length = 0;
renderCierresList();
const segundoDetalle = newDetails()[0];
check('details abierto sigue abierto tras re-render', !!segundoDetalle && segundoDetalle.open === true);

// C) El polling no reconstruye la lista cuando el archivo no trae datos nuevos.
botDirGranted = async () => true;
readBotFile = async () => [{ lead_id: leadA.id, status: 'leido', n_intentos: 2, field_value: 't', run_id: 'r9' }];
Promise.resolve()
  .then(() => pollCierresResults())
  .then(() => { created.length = 0; return pollCierresResults(); })
  .then(() => {
    check('poll sin datos nuevos no re-renderiza', created.length === 0);
  })
  // D) Al terminar la lectura el flag se apaga aunque el archivo de resultados falte.
  .then(() => {
    readBotFile = async () => { throw new Error('aún no existe'); };
    cierresRunning = true;
    return pollCierresResults('lectura', 1);
  })
  .then(() => {
    check('lectura terminada apaga el flag aunque falte el archivo', cierresRunning === false);
  });
"""

SCENARIO_ADV_JS = r"""
// Adversarial: intenta romper el polling de cierres con casos límite.
const leadA = { id: '00Q000000000001AAA', nombre: 'Ana Uno', propietario: 'JM', tel: '5491123456789' };
const leadB = { id: '00Q000000000002AAA', nombre: 'Beto Dos', propietario: 'JM', tel: '5491123456700' };
const ids = new Set([leadA.id, leadB.id]);
cierresLeads = [leadA, leadB];
cierresFileKey = 'test_adv';
cierresFileName = 'cierres.csv';
cierresClosure = {};
cierresLectura = {};
cierresCloseStatus = {};
cierresCloseMotivo = {};
queueCountryMode = 'argentina';

const created = [];
const origCreate = document.createElement;
document.createElement = tag => { const el = origCreate(tag); created.push(el); return el; };
const newDetails = () => created.filter(el => el._tag === 'details');
const fire = (el, type) => (el._listeners[type] || []).forEach(fn => fn());
botDirGranted = async () => true;

// A1) Lead cerrado que el usuario re-incluye a mano: el próximo poll con el
// MISMO resultado tiene que sacarlo de la selección otra vez — la idempotencia
// no puede tapar el efecto de desmarcar, o el lead cerrado vuelve a la cola.
applyCierresCloseResult({ lead_id: leadA.id, status: 'cerrado_verificado', run_id: 'r1' }, ids);
cierresClosure[leadA.id] = 'ilocalizable';
const resA1 = applyCierresCloseResult({ lead_id: leadA.id, status: 'cerrado_verificado', run_id: 'r1' }, ids);
check('lead ya cerrado re-incluido vuelve a salir de la selección', cierresClosure[leadA.id] === undefined);
check('el re-desmarque se reporta como cambio', resA1 !== 'ignorado');

// A2) Mismo status pero motivo distinto: no es ignorado y el motivo se actualiza.
applyCierresCloseResult({ lead_id: leadB.id, status: 'error', motivo: 'a', run_id: 'r1' }, ids);
const resA2 = applyCierresCloseResult({ lead_id: leadB.id, status: 'error', motivo: 'b', run_id: 'r1' }, ids);
check('mismo status con motivo nuevo no se ignora', resA2 === 'error');
check('motivo de cierre actualizado', cierresCloseMotivo[leadB.id] === 'b');

// A3) Resultado de lectura sin run_id: el contrato exige run_id (igual que
// cierre); un item suelto no puede colarse como lectura vigente.
cierresLectura = {};
readBotFile = async (dir, name) =>
  name === LECTURA_RESULT_NAME ? [{ lead_id: leadA.id, status: 'leido', n_intentos: 3 }] : [];
Promise.resolve()
  .then(() => pollCierresResults())
  .then(() => {
    check('lectura sin run_id no se aplica', cierresLectura[leadA.id] === undefined);
  })
  // A4) Nuevo run con la misma cantidad de resultados: la firma lleva el run_id,
  // y los datos del run anterior no quedan mezclados como si fueran vigentes.
  .then(() => {
    readBotFile = async (dir, name) =>
      name === LECTURA_RESULT_NAME ? [{ lead_id: leadA.id, status: 'leido', n_intentos: 2, run_id: 'r9' }] : [];
    return pollCierresResults();
  })
  .then(() => {
    readBotFile = async (dir, name) =>
      name === LECTURA_RESULT_NAME ? [{ lead_id: leadB.id, status: 'leido', n_intentos: 1, run_id: 'r10' }] : [];
    created.length = 0;
    return pollCierresResults();
  })
  .then(() => {
    check('nuevo run con misma cantidad re-renderiza', created.length > 0);
    check('dato del run anterior no queda como vigente', cierresLectura[leadA.id] === undefined);
  })
  // A5) Fin de un cierre no apaga una lectura en curso (operaciones distintas).
  .then(() => {
    cierresRunning = true;
    return pollCierresResults('cierre', 0);
  })
  .then(() => {
    check('fin de cierre no apaga lectura en curso', cierresRunning === true);
  })
  // A6) El <details> abierto sobrevive cuando llegan datos de OTRO lead.
  .then(() => {
    cierresLectura[leadA.id] = { lead_id: leadA.id, status: 'leido', n_intentos: 2, field_value: 'v', run_id: 'r10' };
    created.length = 0;
    renderCierresList();
    const abierto = newDetails()[0];
    abierto.open = true;
    fire(abierto, 'toggle');
    readBotFile = async (dir, name) =>
      name === LECTURA_RESULT_NAME
        ? [cierresLectura[leadA.id], { lead_id: leadB.id, status: 'leido', n_intentos: 1, run_id: 'r10' }]
        : [];
    created.length = 0;
    return pollCierresResults();
  })
  .then(() => {
    const recreado = newDetails()[0];
    check('details abierto no se cierra al llegar datos de otro lead', !!recreado && recreado.open === true);
  })
  // A7) Status desconocido de lectura: parcial (ámbar), nunca error ni bot.
  .then(() => {
    cierresLectura[leadB.id] = { lead_id: leadB.id, status: 'sin_campo', run_id: 'r10' };
    created.length = 0;
    renderCierresList();
    const html = created.map(el => el.innerHTML || '').join(' ');
    check('status intermedio usa parcial y no error', html.includes('st-parcial') && !html.includes('st-error'));
  });
"""


class UiCierresMarkupTests(unittest.TestCase):
    """La vista existe en el HTML con sus controles y está en la navegación."""

    @classmethod
    def setUpClass(cls):
        cls.html = UI_PAGE.read_text(encoding="utf-8")

    def test_view_and_card_exist(self):
        self.assertIn('id="viewCierres"', self.html)
        self.assertIn('id="openCierres"', self.html)
        self.assertIn('"viewCierres"', self.html)  # VIEW_IDS

    def test_view_controls_exist(self):
        for element_id in (
            "cierresDropzone",
            "cierresFileInput",
            "cierresList",
            "cierresCountryMode",
            "cierresVerify",
            "cierresRunClose",
            "cierresScope",
            "cierresReasonBulk",
            "cierresMonitorAlert",
        ):
            self.assertIn(f'id="{element_id}"', self.html, element_id)

    def test_reasons_radio_and_close_labels(self):
        self.assertIn("ilocalizable", self.html)
        self.assertIn("deja_de_interactuar", self.html)
        self.assertIn("Incluir en cierre", self.html)


@unittest.skipUnless(node_executable(), "node no disponible para tests de UI")
class UiCierresViewTests(unittest.TestCase):
    def run_scenario(self, scenario_source: str) -> str:
        with TemporaryDirectory() as temporary_directory:
            harness_path = Path(temporary_directory) / "harness.js"
            scenario_path = Path(temporary_directory) / "scenario.js"
            harness_path.write_text(HARNESS_JS, encoding="utf-8")
            scenario_path.write_text(scenario_source, encoding="utf-8")
            result = subprocess.run(
                [node_executable(), str(harness_path), str(UI_PAGE), str(scenario_path)],
                capture_output=True,
                text=True,
                timeout=60,
            )
        return result.stdout + result.stderr

    def test_cierres_view_scenario(self):
        output = self.run_scenario(SCENARIO_JS)
        failures = [line for line in output.splitlines() if line.startswith("FAIL")]
        self.assertFalse(failures, "Fallos en el escenario de cierres:\n" + output)
        self.assertIn("PASS", output)

    def test_cierres_polling_scenario(self):
        output = self.run_scenario(SCENARIO_POLL_JS)
        failures = [line for line in output.splitlines() if line.startswith("FAIL")]
        self.assertFalse(failures, "Fallos en el escenario de polling de cierres:\n" + output)
        self.assertGreaterEqual(output.count("PASS"), 5, output)

    def test_cierres_adversarial_scenario(self):
        output = self.run_scenario(SCENARIO_ADV_JS)
        failures = [line for line in output.splitlines() if line.startswith("FAIL")]
        self.assertFalse(failures, "Fallos en el escenario adversarial de cierres:\n" + output)
        self.assertGreaterEqual(output.count("PASS"), 9, output)


if __name__ == "__main__":
    unittest.main()
