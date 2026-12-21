"""Tests funcionales de la vista Monitor de Bandeja en documentador_predictivo.html.

Ejecutan el script real del HTML dentro de Node ``vm`` con stubs de DOM,
EventSource y fetch: verifican las columnas de la tabla, la validación de
franjas, el toggle, el canal SSE (banner + beep) y que no haya polling en reposo.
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
function makeEl(tag) {
  const el = {
    tagName: (tag || 'div').toUpperCase(),
    children: [],
    listeners: {},
    _classes: new Set(),
    dataset: {},
    style: {},
    _text: '',
    value: '',
    checked: false,
    colSpan: 0,
    type: '',
    className: '',
  };
  // Como el DOM real: pisar innerHTML descarta los hijos anteriores.
  Object.defineProperty(el, 'innerHTML', {
    get: () => '',
    set: () => { el.children = []; },
  });
  el.classList = {
    add: c => el._classes.add(c),
    remove: c => el._classes.delete(c),
    toggle: (c, force) => {
      const on = force === undefined ? !el._classes.has(c) : !!force;
      on ? el._classes.add(c) : el._classes.delete(c);
    },
    contains: c => el._classes.has(c),
  };
  Object.defineProperty(el, 'textContent', {
    get: () => el._text,
    set: v => { el._text = String(v); el.children = []; },
  });
  el._attrs = {};
  el.setAttribute = (k, v) => { el._attrs[k] = String(v); };
  el.getAttribute = k => (k in el._attrs ? el._attrs[k] : null);
  el.appendChild = child => { el.children.push(child); return child; };
  el.append = (...kids) => kids.forEach(k => el.children.push(k));
  el.addEventListener = (name, fn) => { el.listeners[name] = fn; };
  el.querySelector = () => makeEl();
  el.querySelectorAll = () => [];
  el.click = () => {};
  el.focus = () => {};
  return el;
}

const storage = {};
const fetchCalls = [];
const esInstances = [];

const context = {
  document: {
    getElementById: id => (elements[id] ||= makeEl()),
    createElement: tag => makeEl(tag),
    createTextNode: text => ({ textContent: String(text) }),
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
  location: { hostname: '127.0.0.1', port: '8765' },
  fetch: async (url, options) => {
    fetchCalls.push({ url: String(url), options });
    return {
      ok: true, status: 200,
      json: async () => context.__fetchPayload,
      text: async () => JSON.stringify(context.__fetchPayload),
    };
  },
  EventSource: class {
    constructor(url) { this.url = url; esInstances.push(this); }
    close() {}
  },
  setInterval: fn => { context.__intervals.push(fn); return context.__intervals.length; },
  clearInterval() {},
  setTimeout() {},
  alert: message => { context.__alertMessages.push(String(message)); },
  confirm: message => { context.__confirmMessages.push(String(message)); return true; },
  prompt: () => '',
  console,
  Blob: function () {},
  FileReader: function () {},
  URLSearchParams,
};
context.__intervals = [];
context.__confirmMessages = [];
context.__alertMessages = [];
context.__fetchPayload = { enabled: false, bandejas: [], schedule: [], results: [], running: false };
context.window.AudioContext = class {
  constructor() { context.__beeps = (context.__beeps || 0) + 1; this.currentTime = 0; }
  createOscillator() { return { frequency: {}, connect: x => x, start() {}, stop() {} }; }
  createGain() { return { gain: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect: x => x }; }
  get destination() { return {}; }
};
context.__elements = elements;
context.__fetchCalls = fetchCalls;
context.__esInstances = esInstances;
context.check = (name, condition) => {
  if (condition) console.log('PASS ' + name);
  else console.log('FAIL ' + name);
};
vm.createContext(context);

const scenario = fs.readFileSync(process.argv[3], 'utf-8');
vm.runInContext(script + '\n(async () => {\n' + scenario + '\n})().catch(e => console.log("FAIL exception " + e.message + "\\n" + e.stack));', context);
"""

SCENARIO_JS = r"""
// 1) La tabla del monitor tiene las 14 columnas pedidas, sin '#'; el
//    estado del candidato SÍ se muestra (se agregó para distinguir los
//    Nuevo de los En curso en modo prueba).
check('15 columnas de lead', MONITOR_COLUMNS.length === 15);
const columnKeys = MONITOR_COLUMNS.map(([k]) => k);
check('sin columna de orden #', !columnKeys.includes('#'));
check('estado de candidato presente', columnKeys.includes('estado_candidato'));
check('columna lead_id presente', columnKeys.includes('lead_id'));
check('otra informacion presente', columnKeys.includes('otra_informacion'));

// 2) Validación de franjas hh:mm en la UI. Las franjas solo aceptan
//    bandejas disponibles (habilitadas con link): AR y CO sí, MX no.
monitorState = { bandejas: [
  { code: 'AR', enabled: true, url: 'https://sf.example/r' },
  { code: 'CO', enabled: true, url: 'https://sf.example/r' },
  { code: 'MX', enabled: false, url: '' },
] };
check('sin franjas es válido', scheduleError([]) === '');
check('franja válida aceptada', scheduleError([{ start: '08:00', end: '20:00', bandejas: ['AR'] }]) === '');
check('franja sin bandeja rechazada', scheduleError([{ start: '08:00', end: '20:00' }]) !== '');
check('franja sin bandeja rechazada (lista vacía)', scheduleError([{ start: '08:00', end: '20:00', bandejas: [] }]) !== '');
check('formato inválido rechazado', scheduleError([{ start: '8am', end: '20:00', bandejas: ['AR'] }]) !== '');
check('hora fuera de rango rechazada', scheduleError([{ start: '25:00', end: '20:00', bandejas: ['AR'] }]) !== '');
check('inicio después del fin rechazado', scheduleError([{ start: '18:00', end: '09:00', bandejas: ['AR'] }]) !== '');
check('franjas solapadas rechazadas',
  scheduleError([{ start: '08:00', end: '12:00', bandejas: ['AR'] }, { start: '11:00', end: '14:00', bandejas: ['AR'] }]) !== '');
// Fin inclusivo: contiguas de verdad es 11:59/12:00; compartir el minuto
// límite (…–12:00 + 12:00–…) es solape — solo una persona por bandeja.
check('franjas contiguas aceptadas',
  scheduleError([{ start: '08:00', end: '11:59', bandejas: ['AR'] }, { start: '12:00', end: '14:00', bandejas: ['AR'] }]) === '');
check('minuto limite compartido rechazado',
  scheduleError([{ start: '08:00', end: '12:00', bandejas: ['AR'] }, { start: '12:00', end: '14:00', bandejas: ['AR'] }]) !== '');
// Solape por bandeja: distintas bandejas sí pueden cruzarse, la misma no;
// una franja sin bandejas (todas) pisa cualquier solape.
check('solape en misma bandeja rechazado',
  scheduleError([
    { start: '10:00', end: '12:00', bandejas: ['AR'] },
    { start: '11:00', end: '13:00', bandejas: ['AR'] },
  ]) !== '');
check('solape en bandejas distintas aceptado',
  scheduleError([
    { start: '10:00', end: '12:00', bandejas: ['AR'] },
    { start: '11:00', end: '13:00', bandejas: ['CO'] },
  ]) === '');
check('solape parcial por bandeja compartida rechazado',
  scheduleError([
    { start: '08:00', end: '13:00', bandejas: ['AR', 'CO'] },
    { start: '12:00', end: '18:00', bandejas: ['CO'] },
  ]) !== '');
check('franja en bandeja no disponible rechazada',
  scheduleError([{ start: '08:00', end: '12:00', bandejas: ['MX'] }]) !== '');

// 3) La tabla renderiza los leads del estado con sus columnas.
monitorState = {
  enabled: true, paused_reason: null, last_cycle_at: '2026-10-09T14:32:00+00:00',
  bandejas: [{ code: 'AR', enabled: true, url: 'https://sf.example/r', unassigned_owner: 'AR_LEAD_QUALIF', expected_status: 'Nuevo' }],
  schedule: [], results: [
    { lead_id: '00Q0000000000AAAAA', status: 'tomado', bandeja: 'AR',
      details: { nombre: 'Ana', apellido: 'Prueba', lead_id: '00Q0000000000AAAAA', estado_candidato: 'Nuevo' } },
    { lead_id: '00Q0000000000BBBBB', status: 'tomado_por_otro', bandeja: 'AR', details: {} },
  ],
};
monitorDraftSchedule = [];
renderMonitor();
const table = __elements['monitorTable'];
check('tabla tiene encabezado + 2 filas', table.children.length === 3);
// Orden visible por defecto: # + 15 columnas + ⏱ (hace) + resultado = 18.
// Cada celda lleva el contenido dentro de un div .cell.
const newestRow = table.children[1];
check('18 celdas por fila', newestRow.children.length === 18);
// La columna bandeja va primera tras el #: chip AR para el lead de AR.
check('chip bandeja AR', newestRow.children[1].children[0].children[0].textContent === 'AR'
  && newestRow.children[1].children[0].children[0].className.includes('bandeja-AR'));
// results se muestran del más nuevo al más viejo: BBBBB primero.
check('lead_id en su columna', newestRow.children[14].children[0].textContent === '00Q0000000000BBBBB');
check('columna ausente dice No disponible', newestRow.children[6].children[0].textContent === 'No disponible en bandeja');
check('resultado tomado_por_otro etiquetado', newestRow.children[17].children[0].children[0].textContent === 'tomado por otro');
const secondRow = table.children[2];
check('nombre del lead en la fila', secondRow.children[8].children[0].children[0].textContent === 'Ana');
check('estado del candidato visible', secondRow.children[3].children[0].textContent === 'Nuevo');

// 3b) Cada columna tiene su tope de ancho: el texto largo respira y las
//     columnas cortas no estiran la tabla de más. Con el tope único de
//     170px todo se cortaba igual aunque sobrara espacio al lado.
check('num con tope angosto', newestRow.children[0].children[0].style.maxWidth === '30px');
check('bandeja con tope angosto', newestRow.children[1].children[0].style.maxWidth === '46px');
check('fecha con tope justo', newestRow.children[2].children[0].style.maxWidth === '150px');
check('telefono con tope contenido', newestRow.children[10].children[0].style.maxWidth === '120px');
check('email con tope amplio', newestRow.children[13].children[0].style.maxWidth === '230px');
check('lead id con tope justo', newestRow.children[14].children[0].style.maxWidth === '140px');
check('otra info con tope amplio', newestRow.children[15].children[0].style.maxWidth === '260px');
check('hace con tope angosto', newestRow.children[16].children[0].style.maxWidth === '46px');
check('resultado con tope amplio', newestRow.children[17].children[0].style.maxWidth === '280px');
// Un ancho guardado por el usuario (agarradera) sigue ganando al tope.
monitorColCfg.widths = { email: 300 };
renderMonitorTable();
const resizedRow = __elements['monitorTable'].children[1];
check('ancho manual gana al tope de columna',
  resizedRow.children[13].children[0].style.maxWidth === '286px');
monitorColCfg.widths = {};

// 4) El switch refleja enabled y el semáforo clasifica el estado real.
check('switch aria-checked activo', __elements['monitorToggle'].getAttribute('aria-checked') === 'true');
check('switch etiqueta Encendido', __elements['monitorToggleLabel'].textContent === 'Encendido');
check('tarjeta en verde', __elements['monitorStateCard']._classes.has('state-ok'));
check('estado ok', monitorVisualState({ enabled: true, paused_reason: null }).level === 'ok');
check('espera fuera de horario', monitorVisualState({ enabled: true, paused_reason: 'fuera_de_horario' }).level === 'wait');
check('espera turno del navegador', monitorVisualState({ enabled: true, paused_reason: 'espera_turno' }).level === 'wait');
check('espera calentamiento', monitorVisualState({ enabled: true, paused_reason: 'calentando' }).level === 'wait');
// Motivo legado: llega de un estado persistido previo a turnos o del modo
// sin turnos — la tarjeta nunca debe mostrar ACTIVO estando pausada.
check('espera run_activo legado', monitorVisualState({ enabled: true, paused_reason: 'run_activo' }).level === 'wait');
check('run_activo legado no dice ACTIVO',
  !monitorVisualState({ enabled: true, paused_reason: 'run_activo' }).title.includes('ACTIVO'));
// Con turnos un bot corriendo ya no pausa al monitor: sigue activo y el
// detalle avisa que el navegador corre una tarea por vez.
const botState = monitorVisualState({ enabled: true, bot_running: true });
check('bot corriendo no pausa al monitor', botState.level === 'ok');
check('detalle un bot a la vez', botState.details.some(d => d.includes('un bot a la vez')));
check('alerta sesión caída', monitorVisualState({ enabled: true, paused_reason: 'session_lost' }).level === 'alert');
check('alerta navegador trabado', monitorVisualState({ enabled: true, paused_reason: 'navegador_trabado' }).level === 'alert');
check('alerta sin bandejas', monitorVisualState({ enabled: true, paused_reason: 'sin_bandejas' }).level === 'alert');
check('alerta error de ciclo', monitorVisualState({ enabled: true, paused_reason: 'error:x' }).level === 'alert');
const offState = monitorVisualState({ enabled: false, paused_reason: 'fuera_de_horario' });
check('apagado en gris', offState.level === 'off');
check('motivo de apagado pasa al detalle', offState.details.some(d => d.includes('último ciclo')));
check('en espera no dice ACTIVO',
  !monitorVisualState({ enabled: true, paused_reason: 'fuera_de_horario' }).title.includes('ACTIVO'));

// 5) El estado desactivado apaga el switch y la tarjeta queda gris.
monitorState.enabled = false;
renderMonitor();
check('switch aria-checked apagado', __elements['monitorToggle'].getAttribute('aria-checked') === 'false');
check('switch etiqueta Apagado', __elements['monitorToggleLabel'].textContent === 'Apagado');
check('tarjeta apagada', __elements['monitorStateCard']._classes.has('state-off'));
monitorState.enabled = true;
monitorState.paused_reason = 'session_lost';
renderMonitor();
check('pausa por sesión visible', __elements['monitorStatus'].textContent.includes('sesión de Salesforce'));
check('tarjeta en rojo', __elements['monitorStateCard']._classes.has('state-alert'));
monitorState.paused_reason = 'fuera_de_horario';
renderMonitor();
check('tarjeta en ámbar', __elements['monitorStateCard']._classes.has('state-wait'));
monitorState.paused_reason = null;
monitorState.solo_listar = true;
monitorState.enviar_whatsapp = true;
renderMonitor();
const detailText = __elements['monitorStatusDetail'].textContent;
check('detalle modo prueba', detailText.includes('modo prueba'));
check('detalle whatsapp auto', detailText.includes('WhatsApp auto'));
check('detalle última revisión', detailText.includes('última revisión'));
monitorState.solo_listar = false;
monitorState.enviar_whatsapp = false;
renderMonitor();

// 5b) Lista vacía: la fila de aviso usa la clase monitor-empty (alto legible).
monitorState.results = [];
renderMonitorTable();
const emptyCell = __elements['monitorTable'].children[1].children[0];
check('aviso de lista vacía', emptyCell.textContent === 'Todavía no se detectaron leads.');
check('fila vacía con alto legible', emptyCell.className === 'monitor-empty');
monitorState.results = [
  { lead_id: '00Q0000000000AAAAA', status: 'tomado', bandeja: 'AR', details: {} },
];
renderMonitorTable();

// 5c) La casilla Notificar refleja el flag del servidor (el toast lo emite
// ui_server; la notificación gris del navegador se eliminó).
monitorState.notificar = false;
renderMonitor();
check('notificar apagado destilda la casilla', __elements['monitorNotify'].checked === false);
monitorState.notificar = true;
renderMonitor();
check('notificar encendido tilda la casilla', __elements['monitorNotify'].checked === true);

// 5d) Modo prueba resalta la tarjeta, un chip, un banner y la casilla.
monitorState.solo_listar = true;
renderMonitor();
check('tarjeta con color propio en modo prueba',
  __elements['monitorStateCard']._classes.has('dry-run'));
check('banner de modo prueba visible',
  !__elements['monitorDryRunBanner']._classes.has('hidden'));
check('banner de modo prueba visible',
  !__elements['monitorDryRunBanner']._classes.has('hidden'));
check('casilla de modo prueba resaltada',
  __elements['monitorDryRunLabel']._classes.has('option-on'));
check('fieldset resaltado en modo prueba',
  __elements['monitorOptsComportamiento']._classes.has('dry-run-on'));

monitorState.solo_listar = false;
renderMonitor();
check('modo prueba apagado quita los resaltados',
  !__elements['monitorStateCard']._classes.has('dry-run')
  && __elements['monitorDryRunBanner']._classes.has('hidden')
  && !__elements['monitorDryRunLabel']._classes.has('option-on')
  && !__elements['monitorOptsComportamiento']._classes.has('dry-run-on'));

// 6) Bandejas renderizadas con defaults por país.
const bandejasEl = __elements['monitorBandejas'];
check('tres bandejas AR/CO/MX', bandejasEl.children.length === 3);
check('bandera argentina presente', bandejasEl.children[0].children[1].className.includes('flag-argentina'));
check('owner default colombia', bandejasEl.children[1].children[4].value === 'CO_LEAD_QUALIF');
check('url guardada se precarga', bandejasEl.children[0].children[3].value === 'https://sf.example/r');

// 7) SSE: conectar una vez, token por query, evento tomado → banner + beep.
await connectBotEvents();
check('EventSource creado', __esInstances.length === 1);
check('token va por query', __esInstances[0].url.includes('/api/events?token='));
const es = __esInstances[0];
// El broadcast monitor_state actualiza la casilla Notificar (antes se
// quedaba con el valor viejo: la casilla "saltaba" al destildar).
es.onmessage({ data: JSON.stringify({ type: 'monitor_state', notificar: false }) });
check('SSE apaga la casilla notificar', __elements['monitorNotify'].checked === false);
es.onmessage({ data: JSON.stringify({ type: 'monitor_state', notificar: true }) });
check('SSE enciende la casilla notificar', __elements['monitorNotify'].checked === true);
// El broadcast también transporta paused_reason: sin eso la tarjeta quedaba
// "En espera" con la franja ya activa (el motivo quedaba congelado).
es.onmessage({ data: JSON.stringify({ type: 'monitor_state', paused_reason: 'fuera_de_horario' }) });
check('SSE muestra espera por horario',
  __elements['monitorStateCard']._classes.has('state-wait')
  && __elements['monitorStatus'].textContent.includes('horario'));
es.onmessage({ data: JSON.stringify({ type: 'monitor_state', paused_reason: null, last_cycle_at: '2026-11-02T12:00:00+00:00' }) });
check('SSE reactiva la tarjeta al reanudar',
  __elements['monitorStateCard']._classes.has('state-ok'));
const beepCount = () => (typeof __beeps === 'undefined' ? 0 : __beeps);
const beforeBeeps = beepCount();
es.onmessage({ data: JSON.stringify({ type: 'monitor', status: 'tomado', bandeja: 'AR' }) });
check('beep al asignar', beepCount() === beforeBeeps + 1);
check('banner visible al asignar',
  !__elements['monitorBanner']._classes.has('hidden') && __elements['monitorBanner'].textContent.includes('lead'));
es.onmessage({ data: JSON.stringify({ type: 'monitor', status: 'no_verificado', bandeja: 'AR' }) });
check('sin beep en no_verificado', beepCount() === beforeBeeps + 1);

// 7b) El broadcast real del servidor para una toma viaja con type
//     'lead_result' (el spread {"type":"monitor",**event} lo pisa): el
//     banner/beep no puede quedar tras el filtro type==='monitor' — caso
//     15-dic, el aviso nunca llegó.
__elements['monitorBanner'].classList.add('hidden');
es.onmessage({ data: JSON.stringify({ type: 'lead_result', status: 'tomado', bandeja: 'AR', entry: { lead_id: '00Q1' } }) });
check('beep al asignar (lead_result)', beepCount() === beforeBeeps + 2);
check('banner visible al asignar (lead_result)',
  !__elements['monitorBanner']._classes.has('hidden') && __elements['monitorBanner'].textContent.includes('lead'));

// 8) Pérdida del canal: indicador visible y se recupera solo.
es.onerror();
check('conexión perdida visible', !__elements['connLost']._classes.has('hidden'));
es.onopen();
check('se recupera al reconectar', __elements['connLost']._classes.has('hidden'));

// 9a2) Franja de alertas: llega por /api/monitor y por SSE monitor_state,
//      lista cada alerta activa con su frase de acción y desaparece al
//      quedar vacía (resolución).
es.onmessage({ data: JSON.stringify({ type: 'monitor_state', alertas: [
  { codigo: 'monitor_sin_vigilancia', mensaje: 'El monitor lleva más de 5 minutos sin revisar — revisá el navegador.' },
  { codigo: 'sesion_salesforce_vencida', mensaje: 'La sesión de Salesforce venció — iniciá sesión.' },
] }) });
check('franja de alertas visible',
  !document.getElementById('monitorAlerts')._classes.has('hidden'));
check('dos alertas activas listadas',
  document.getElementById('monitorAlertsList').children.length === 2);
check('alerta muestra su frase de acción',
  document.getElementById('monitorAlertsList').children[0].textContent.includes('revisá el navegador'));
es.onmessage({ data: JSON.stringify({ type: 'monitor_state', alertas: [] }) });
check('franja se oculta al resolver',
  document.getElementById('monitorAlerts')._classes.has('hidden'));

// 9b) Un refresco entrante no pisa una edición de bandejas en curso.
const urlInput = bandejasEl.children[0].children[3];
urlInput.value = 'https://sf.example/mi-reporte-sin-guardar';
bandejasDirty = true;
renderMonitor();
check('edición sin guardar sobrevive al refresco',
  urlInput.value === 'https://sf.example/mi-reporte-sin-guardar');
bandejasDirty = false;
renderMonitor();
check('sin edición vuelve al estado guardado',
  __elements['monitorBandejas'].children[0].children[3].value === 'https://sf.example/r');

// 9c) El banner del bot avisa mientras un ciclo del monitor ocupa el navegador.
updateQueueMonitorAlert();
check('sin ciclo el aviso queda oculto',
  document.getElementById('queueMonitorAlert')._classes.has('hidden'));
es.onmessage({ data: JSON.stringify({ type: 'monitor', status: 'cycle_start' }) });
check('cycle_start muestra el aviso en la vista del bot',
  !__elements['queueMonitorAlert']._classes.has('hidden'));
es.onmessage({ data: JSON.stringify({ type: 'monitor', status: 'cycle_end' }) });
await Promise.resolve();
check('cycle_end oculta el aviso', __elements['queueMonitorAlert']._classes.has('hidden'));

// 9d) El bloque de configuración se abre solo si falta configurar bandejas.
localStorage.removeItem('monitorConfigOpen');
const savedBandejas = monitorState.bandejas;
monitorState.bandejas = [];
syncMonitorConfigDetails();
check('config abierta sin bandeja configurada',
  document.getElementById('monitorConfig').open === true);
monitorState.bandejas = [{ code: 'AR', enabled: true, url: 'https://sf.example/r' }];
syncMonitorConfigDetails();
check('config cerrada con bandeja configurada',
  document.getElementById('monitorConfig').open === false);
localStorage.setItem('monitorConfigOpen', '1');
syncMonitorConfigDetails();
check('config respeta lo que dejó la persona',
  document.getElementById('monitorConfig').open === true);
localStorage.removeItem('monitorConfigOpen');
monitorState.bandejas = savedBandejas;

// 10) El fin de un run llega por evento, no por polling en reposo.
__fetchCalls.length = 0;
const intervalsBefore = __intervals.length;
startQueuePolling();
check('el intervalo queda registrado', __intervals.length > intervalsBefore);
await Promise.resolve();
const callsAfterStart = __fetchCalls.length;
__intervals[__intervals.length - 1]();
await Promise.resolve();
check('en reposo el intervalo no llama al servidor', __fetchCalls.length === callsAfterStart);
botRunInProgress = true;
__intervals[__intervals.length - 1]();
await Promise.resolve();
check('con run activo sí consulta', __fetchCalls.length > callsAfterStart);
botRunInProgress = false;

// 11) Limpiar lista confirma, llama al endpoint y refresca el estado vacío.
__fetchCalls.length = 0;
__fetchPayload = { ...monitorState, results: [] };
await clearMonitorResults();
check('limpiar confirma el alcance local',
  __confirmMessages.some(message => message.includes('Salesforce') && message.includes('volver a aparecer')));
check('limpiar usa el endpoint dedicado',
  __fetchCalls[0].url.includes('/api/monitor/clear-results') && __fetchCalls[0].options.method === 'POST');
check('limpiar refresca la tabla vacía', monitorState.results.length === 0);

// 12) Agregar una franja la persiste sola: sin esperar "Guardar horario"
//     (si quedaba solo en el borrador, un F5 la borraba). La franja
//     exige bandeja: sin checkbox tildado no entra al borrador ni hace PUT.
__fetchCalls.length = 0;
monitorDraftSchedule = [];
scheduleDirty = false;
// El servidor devolvería la franja ya persistida tras el PUT.
__fetchPayload = { ...__fetchPayload, schedule: [{ start: '08:00', end: '20:00', bandejas: ['AR'] }] };
document.getElementById('schedStart').value = '08:00';
document.getElementById('schedEnd').value = '20:00';
const qsaBackup = document.querySelectorAll;
document.querySelectorAll = sel =>
  sel.includes('sched-bandeja-cb:checked') ? [{ value: 'AR' }] : qsaBackup(sel);
document.getElementById('schedAdd').listeners['click']();
document.querySelectorAll = qsaBackup;
for (let i = 0; i < 20; i++) await Promise.resolve();
check('agregar franja hace PUT al schedule',
  __fetchCalls.some(c => c.url.includes('/api/monitor/schedule') && c.options.method === 'PUT'));
check('franja persistida queda visible', monitorDraftSchedule.length === 1);

// 12b) Sin bandeja tildada la franja no entra al borrador ni se envía.
__fetchCalls.length = 0;
monitorDraftSchedule = [];
document.getElementById('schedAdd').listeners['click']();
for (let i = 0; i < 20; i++) await Promise.resolve();
check('franja sin bandeja no hace PUT',
  !__fetchCalls.some(c => c.url.includes('/api/monitor/schedule') && c.options.method === 'PUT'));
check('franja sin bandeja no entra al borrador', monitorDraftSchedule.length === 0);

// 13) El resultado muestra a quién quedó asignado el lead.
monitorState.results = [{
  lead_id: '00Q0000000000AAAAA', status: 'tomado', bandeja: 'AR',
  asignado_a: 'Maria Perez', details: {},
}];
renderMonitorTable();
const assignedCell = __elements['monitorTable'].children[1].children[17];
check('asignado a visible en la tabla',
  assignedCell.children[0].children.some(td => td.textContent.includes('Maria Perez')));

// 13b) Save pendiente del panel (reintento-save-panel-diferido): badge en
//      reintento y aviso "revisar Save manual" cuando la cota expira.
monitorState.results = [{
  lead_id: '00Q0000000000AAAAA', status: 'tomado', bandeja: 'AR',
  finalizacion: 'sin_panel/sin_comentario', panel_pendiente: true, panel_reintentos: 2, details: {},
}];
renderMonitorTable();
const pendienteCell = __elements['monitorTable'].children[1].children[17];
check('badge Save pendiente en reintento',
  pendienteCell.children[0].children.some(td => td.textContent.includes('Save pendiente')));
monitorState.results = [{
  lead_id: '00Q0000000000AAAAA', status: 'tomado', bandeja: 'AR',
  finalizacion: 'sin_panel/sin_comentario', details: {},
}];
renderMonitorTable();
const sinSaveCell = __elements['monitorTable'].children[1].children[17];
check('aviso revisar Save manual sin pendiente',
  sinSaveCell.children[0].children.some(td => td.textContent.includes('revisar Save manual')));
monitorState.results = [{
  lead_id: '00Q0000000000AAAAA', status: 'tomado', bandeja: 'AR',
  finalizacion: 'panel_guardado_diferido', details: {},
}];
renderMonitorTable();
const guardadoCell = __elements['monitorTable'].children[1].children[17];
check('guardado diferido sin aviso de Save',
  !guardadoCell.children[0].children.some(td => td.textContent.includes('Save')));

// 14) La lista muestra el cierre del bot: badge verde solo para cierres
//     confirmados y filtro 'closed' con la misma regla.
lastClosureStatus = { L1: 'cerrado_verificado', L2: 'revision' };
check('badge cerrado visible en la lista',
  closeBadgeHtml('L1').includes('cerrado') && closeBadgeHtml('L1').includes('st-bot'));
check('badge de cierre no confirmado no es verde',
  closeBadgeHtml('L2').includes('st-parcial'));
check('sin cierre no hay badge', closeBadgeHtml('L3') === '');
check('filtro cerrados solo cierres confirmados',
  isClosedByBot({ id: 'L1' }) && !isClosedByBot({ id: 'L2' }) && !isClosedByBot({ id: 'L3' }));

// 15) Distribuir tiene su propio botón limpiar lista conectado al handler.
check('distClearResults conectado',
  typeof __elements['distClearResults'].listeners['click'] === 'function');

// 16) Informe final de distribución: estados con etiqueta legible, tiempo
//     por lead y total del ciclo — como el resumen de documentar/cierre.
const distReport = distSummaryMessage({
  sample_size: 3,
  status_counts: { ya_asignado: 1, reasignado: 2 },
  cycle_elapsed_seconds: 125,
  elapsed_seconds: { mean: 40.2, median: 38, min: 30, max: 50 },
}, 'Distribución', 3);
check('informe final nombra el proceso y la muestra',
  distReport.includes('Distribución') && distReport.includes('3'));
check('informe final resume estados con etiqueta legible',
  distReport.includes('2 reasignado') && distReport.includes('1 ya estaba asignado'));
check('informe final ordena estados antes que errores',
  distReport.indexOf('reasignado') < distReport.indexOf('ya estaba asignado'));
check('informe final reporta tiempos',
  distReport.includes('Tiempo total') && distReport.includes('promedio'));
check('informe sin métricas devuelve vacío',
  distSummaryMessage(null, 'Distribución', 0) === '' &&
  distSummaryMessage({}, 'Distribución', 0) === '');

// 16d) Distribuir replica la selección masiva de Laboratorio: el reparto
//      persiste include=false en las filas destildadas y sin estos botones
//      hay que re-marcar fila por fila (38 leads el 17-dic).
distPreviewRows.length = 0;
distPreviewRows.push(
  { leadId: '00Q000000000001AAA', nombre: 'A', persona: 'P', valid: true, include: false },
  { leadId: '00Q000000000002AAA', nombre: 'B', persona: 'P', valid: true, include: false },
  { leadId: '', nombre: 'C', persona: 'P', valid: false, include: false });
check('distSelectAll conectado',
  typeof __elements['distSelectAll'].listeners['click'] === 'function');
check('distSelectNone conectado',
  typeof __elements['distSelectNone'].listeners['click'] === 'function');
__elements['distSelectAll'].listeners['click']();
check('seleccionar todos marca las válidas',
  distPreviewRows[0].include === true && distPreviewRows[1].include === true);
check('seleccionar todos respeta las excluidas',
  distPreviewRows[2].include === false);
check('contador refleja la selección',
  __elements['distSelectedCount'].textContent.includes('2'));
__elements['distSelectNone'].listeners['click']();
check('quitar selección destilda todas', distPreviewRows.every(r => !r.include));
check('contador vuelve a cero',
  __elements['distSelectedCount'].textContent.includes('0'));

// 16b) Laboratorio: informe final por motor + incidentes por motivo de bloqueo.
const labReport = labSummaryMessage({
  engines: { selenium: { sample_size: 3, statuses: { documentado_enviado: 2, bloqueado: 1 },
    elapsed_seconds: { mean: 30, median: 28, min: 20, max: 40 } } },
  unique_leads: 3, evaluations: 3, cycle_elapsed_seconds: 95,
}, [
  { status: 'documentado_enviado' }, { status: 'documentado_enviado' },
  { status: 'bloqueado', detail: 'sin_preferencia_whatsapp:vacío' },
]);
check('informe del lab nombra motor y muestra',
  labReport.includes('selenium') && labReport.includes('3 leads'));
check('informe del lab resume estados con etiqueta legible',
  labReport.includes('documentado + WhatsApp enviado') && labReport.includes('1 bloqueado'));
check('informe del lab reporta tiempos',
  labReport.includes('Tiempo total') && labReport.includes('promedio'));
check('informe del lab lista incidentes por motivo',
  labReport.includes('no pidió WhatsApp'));
check('informe del lab sin métricas devuelve vacío',
  labSummaryMessage(null, []) === '' && labSummaryMessage({}, []) === '');

// 16c) Cada pestaña del detalle explica qué muestra — clave en Apertura
//      y Lectura, que no son autoexplicativas ("¿por qué está vacío?").
check('apertura explica el origen de sus leads',
  dashSectionInfo('apertura').includes('QUALIF') && dashSectionInfo('apertura').includes('nadie cubr'));
check('apertura indica dónde se corre',
  dashSectionInfo('apertura').includes('Monitor'));
check('lectura explica la verificación de intentos',
  dashSectionInfo('lectura').includes('Verificar intentos') && dashSectionInfo('lectura').includes('solo lectura'));
check('las secciones productivas tienen su texto',
  dashSectionInfo('documentar').length > 10 && dashSectionInfo('cierre').length > 10
  && dashSectionInfo('distribucion').length > 10 && dashSectionInfo('resumen').length > 10);
check('sección desconocida no tiene texto', dashSectionInfo('xyz') === '');

// 16d) Laboratorio: corridas seleccionables y ejes doc/envío/evidencia
//      separados; el intento calculado jamás se muestra como doc escrita.
check('opción de corrida legible',
  labRunOptionLabel({ run_id: 'r1', mode: 'real', engine: 'selenium', status: 'finalizado',
    requested_at: '2026-12-20T10:30:00Z' }).includes('selenium')
  && labRunOptionLabel({ run_id: 'r1', mode: 'prueba', engine: 'agent_browser', status: 'x',
    requested_at: '2026-12-20T10:30:00Z' }).includes('prueba'));
check('ejes separados doc/envío/evidencia',
  labAxisCells({ journal: { doc_status: 'confirmada', send_status: 'no_confirmado',
    evidence: { outcome: 'indeterminado' } } }).doc === 'escrita'
  && labAxisCells({ journal: { doc_status: 'confirmada', send_status: 'no_confirmado',
    evidence: { outcome: 'indeterminado' } } }).send === 'no confirmado'
  && labAxisCells({ journal: { doc_status: 'confirmada', send_status: 'no_confirmado',
    evidence: { outcome: 'indeterminado' } } }).evid === 'ambigua');
check('sin journal los ejes quedan vacíos',
  labAxisCells({}).doc === '—' && labAxisCells({}).send === '—' && labAxisCells({}).evid === '—');
check('intento calculado se marca Previsto',
  labDetalleCell({ status: 'bloqueado', attempt_line: '1 INT x',
    journal: { doc_status: 'pendiente' } }) === 'Previsto: 1 INT x');
check('doc escrita muestra el intento sin prefijo',
  labDetalleCell({ status: 'documentado_enviado', attempt_line: '3 INT x',
    journal: { doc_status: 'confirmada' } }) === '3 INT x');
check('legado documentado_enviado muestra sin prefijo',
  labDetalleCell({ status: 'documentado_enviado', attempt_line: '3 INT x' }) === '3 INT x');
check('resultado de prueba no cuenta como escrito',
  labDetalleCell({ status: 'apto', attempt_line: '1 INT x' }) === 'Previsto: 1 INT x');
check('selector de corrida tiene listener', !!__elements['labRunSelect'].listeners.change);

// 16e) La tabla de resultados no depende de la campaña en memoria: tras
//      F5 labRows queda en [] y la tabla dibujaba 0 filas aunque el
//      servidor tuviera los leads procesados (bug in-situ 21-dic).
labRows = [];
check('sin campaña las líneas salen de los resultados',
  labResultLines([{ lead_id: '00Q1', engine: 'selenium', nombre: 'Ana' }]).length === 1
  && labResultLines([{ lead_id: '00Q1', engine: 'selenium', nombre: 'Ana' }])[0].leadId === '00Q1'
  && labResultLines([{ lead_id: '00Q1', engine: 'selenium' }])[0].engine === 'selenium');
labRows = [{ leadId: '00Q2', nombre: 'Beto', valid: true, include: true }];
check('con campaña manda el orden del Excel',
  labResultLines([]).length === 1 && labResultLines([])[0].leadId === '00Q2');
check('campaña + varios motores = una línea por motor',
  labResultLines([{ lead_id: 'x', engine: 'a' }, { lead_id: 'y', engine: 'b' }]).length === 2);
check('fila excluida de la campaña no dibuja',
  (labRows = [{ leadId: '00Q3', valid: true, include: false }],
   labResultLines([]).length === 0));
labRows = [];

// 17) Laboratorio: la columna de contacto es obligatoria y la opción de
//     incluir leads sin preferencia declarada viaja en la cola.
labSheets = [{ name: 's', headers: ['Lead ID', 'Contacto'], rows: [{ 'Lead ID': '00Q000000000001AAA', 'Contacto': '' }] }];
labSheetIndex = 0;
labMapping = { id: 'Lead ID' };
buildLabPreview();
check('sin columna de contacto no arma la vista previa',
  __alertMessages.some(m => m.includes('Preferencia de contacto')) && labRows.length === 0);
labMapping = { id: 'Lead ID', contacto: 'Contacto' };
buildLabPreview();
check('con contacto la vista previa arma filas', labRows.length === 1);
document.getElementById('labSinPreferencia').checked = true;
check('la opción sin preferencia viaja en la cola',
  labQueuePayload('prueba').permitir_sin_preferencia === true);
document.getElementById('labSinPreferencia').checked = false;
check('sin la opción el flag va apagado',
  labQueuePayload('prueba').permitir_sin_preferencia === false);
"""


@unittest.skipUnless(node_executable(), "node no disponible para tests de UI")
class UiMonitorViewTests(unittest.TestCase):
    def test_dry_run_indicator_is_present_in_markup(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn('id="monitorDryRunBanner"', html)
        self.assertIn('id="monitorDryRunLabel"', html)
        self.assertIn('id="monitorOptsComportamiento"', html)
        self.assertIn("Modo prueba", html)
        self.assertIn("⚠", html)

    def test_header_brand_shows_gbs_rec(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn("GBS REC", html)
        self.assertNotIn("LBS REC", html)

    def test_clear_button_is_present_in_markup(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn('id="monitorClearResults"', html)
        self.assertIn("Limpiar lista", html)

    def test_header_has_home_button_and_views_do_not(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        header = html[html.find("<header>") : html.find("</header>")]
        self.assertIn('id="headerHomeBtn"', header)
        self.assertLess(header.find('id="headerHomeBtn"'), header.find('id="openLaboratorio"'))
        for old in (
            "backFromPrepare",
            "backToHome",
            "backFromMonitor",
            "backFromDistribuir",
            "backFromLaboratorio",
        ):
            self.assertNotIn(f'id="{old}"', html)
            self.assertNotIn(f'$("{old}")', html)

    def test_documentar_toolbar_groups_occasional_actions(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        more = html[html.find('class="more-actions"') :]
        more = more[: more.find("</details>")]
        for grouped in (
            "exportQueue",
            "exportSelection",
            "importResults",
            "importSnapshots",
            "exportCorrections",
        ):
            self.assertIn(f'id="{grouped}"', more)
        # Las acciones ocasionales se ven contenidas en un menú propio y el
        # disparador destaca con la paleta del header.
        self.assertIn('class="more-actions-menu"', more)
        self.assertIn('summary class="btn more-actions-btn"', more)
        # Atajos queda fuera del plegable, enfrentado a Configuración.
        config_top = html[html.find('class="config-top"') : html.find('class="toolbar"')]
        self.assertIn('id="helpButton"', config_top)

    def test_documentar_toolbar_two_rows_and_manual_offset_apart(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn('class="toolbar toolbar-filters"', html)
        self.assertIn('class="toolbar toolbar-actions"', html)
        filters = html[html.find("toolbar-filters") : html.find("toolbar-actions")]
        self.assertIn("Mostrar:", filters)
        self.assertIn('value="closed"', filters)
        # "Último N° en SF" es herramienta de documentación manual: va aparte.
        manual = html[html.find('class="manual-bar"') : html.find('id="list"')]
        self.assertIn('id="globalOffset"', manual)
        self.assertNotIn('id="globalOffset"', html[: html.find("manual-bar")])

    def test_distribuir_results_has_clear_button_right_aligned(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        card = html[html.find('id="distResultsCard"') : html.find("</section>", html.find('id="distResultsCard"'))]
        self.assertIn('id="distClearResults"', card)
        self.assertIn("justify-content:space-between", card)

    def test_monitor_table_headers_wrap_to_free_column_space(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        # Encabezados de dos palabras ("Correo electrónico", "Teléfono
        # móvil") no pueden obligar a la columna a medir el ancho del
        # título entero: envuelven y la columna queda a medida del dato.
        th_rule = html[html.find(".monitor-table th {") : html.find("}", html.find(".monitor-table th {"))]
        self.assertIn("white-space: normal", th_rule)
        self.assertNotIn("white-space: nowrap", th_rule)

    def test_laboratorio_contacto_obligatorio_y_opcion_vacios(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        # La BD del Laboratorio se usa para enviar WhatsApp: la columna de
        # contacto es obligatoria (sin ella nadie sería elegible).
        label = html[html.find('for="mapLabContacto"') : html.find("</label>", html.find('for="mapLabContacto"'))]
        self.assertNotIn("opcional", label)
        self.assertIn("*", label)
        # En español para los auxiliares y rojo oscuro por obligatorio,
        # igual que el Lead ID.
        self.assertIn("Preferencia de contacto", label)
        self.assertIn("label-required", label)
        id_label = html[html.find('for="mapLabId"') : html.find("</label>", html.find('for="mapLabId"'))]
        self.assertIn("label-required", id_label)
        required_css = html[html.find(".label-required") : html.find("}", html.find(".label-required"))]
        self.assertIn("#991b1b", required_css)
        # Opción para incluir quienes no indicaron preferencia (campo vacío).
        self.assertIn('id="labSinPreferencia"', html)
        self.assertIn("permitir_sin_preferencia", html)
        self.assertIn("!labMapping.contacto", html)

    def test_distribuir_alerta_si_la_corrida_muere(self):
        """Un run de distribución con exit_code != 0 no deja métricas:
        sin el aviso en run_finished la interrupción pasaba en silencio."""
        html = UI_PAGE.read_text(encoding="utf-8")
        start = html.find('event.operation === "distribucion"', html.find("run_finished"))
        end = html.find('event.operation === "laboratorio"', start)
        block = html[start:end]
        self.assertIn("event.exit_code !== 0", block)
        self.assertIn("distCompletionShown = true", block)
        self.assertIn("terminó con un error", block)

    def test_distribuir_shows_final_report_in_run_state(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn("function distSummaryMessage", html)
        self.assertIn("distSummaryMessage(distMetrics", html)
        self.assertIn("distCompletionShown", html)
        # El informe va dentro de un panel destacado, no texto plano.
        self.assertIn('id="distRunState" class="run-report"', html)
        report_css = html[html.find(".run-report {") : html.find("}", html.find(".run-report {"))]
        self.assertIn("white-space: pre-line", report_css)
        self.assertIn("border-left", report_css)

    def test_laboratorio_shows_final_report_in_run_state(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn("function labSummaryMessage", html)
        self.assertIn("labSummaryMessage(labMetrics", html)
        # Mismo panel destacado que en Distribuir.
        self.assertIn('id="labRunState" class="run-report"', html)

    def test_all_view_titles_are_centered(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        # Las cabeceras de Prepare/Distribuir/Laboratorio centran su h2 + p.
        prepare_header = html[html.find(".prepare-header {") : html.find("}", html.find(".prepare-header {"))]
        self.assertIn("justify-content: center", prepare_header)
        self.assertIn("text-align: center", prepare_header)
        # Los títulos dentro de .queue-panel (Cola y Monitor) van centrados.
        queue_h2 = html[html.find(".queue-panel h2 {") : html.find("}", html.find(".queue-panel h2 {"))]
        self.assertIn("text-align: center", queue_h2)

    def test_close_summary_counts_only_the_last_run(self):
        """El alert "Cierre finalizado" resume solo la corrida que terminó.

        El archivo resultado acumula corridas históricas: sin filtro por la
        última run_id el resumen mostraba el acumulado de siempre.
        """
        html = UI_PAGE.read_text(encoding="utf-8")
        start = html.find('finishedOp === "cierre"')
        end = html.find("Cierre finalizado", start)
        block = html[start:end]
        self.assertIn("lastRunId", block)
        self.assertIn("item.run_id === lastRunId", block)

    def test_documentar_view_has_centered_title(self):
        html = UI_PAGE.read_text(encoding="utf-8")
        section = html[html.find('id="viewDocumentar"') :]
        section = section[: section.find("<h3")]
        self.assertIn("<h2", section)
        self.assertIn("Documentar predictivo", section[: section.find("<h3")])
        view_h2 = html[html.find(".view-title {") : html.find("}", html.find(".view-title {"))]
        self.assertIn("text-align: center", view_h2)

    def test_header_menu_right_of_laboratorio(self):
        """El botón Informes vive en el header, a la derecha de Laboratorio,
        y abre la vista completa del dashboard."""
        html = UI_PAGE.read_text(encoding="utf-8")
        header = html[html.find("<header>") : html.find("</header>")]
        self.assertIn('id="headerMenuBtn"', header)
        self.assertNotIn("header-menu-panel", header)
        self.assertLess(header.find('id="openLaboratorio"'), header.find('id="headerMenuBtn"'))

    def test_monitor_configs_stay_in_monitor_view(self):
        """monitorConfig y aperturaPanel siguen en la vista Monitor: el menú
        del header solo aloja los informes de corridas."""
        html = UI_PAGE.read_text(encoding="utf-8")
        view = html[html.find('id="viewMonitor"') : html.find('id="viewDistribuir"')]
        for kept in ("monitorConfig", "aperturaPanel"):
            self.assertIn(f'id="{kept}"', view)
        header = html[html.find("<header>") : html.find("</header>")]
        for kept in ("monitorConfig", "aperturaPanel"):
            self.assertNotIn(f'id="{kept}"', header)

    def test_dashboard_view_structure(self):
        """El Menú abre una vista completa con tarjetas, gráficos, secciones
        y resumen imprimible — no un panel flotante."""
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn('id="viewDashboard"', html)
        self.assertIn('"viewDashboard"', html)  # en VIEW_IDS
        for element in (
            "dashKpis",
            "dashBars",
            "dashDonut",
            "dashTrend",
            "dashTabs",
            "dashRuns",
            "dashStatus",
            "dashExport",
            "dashResumen",
            "dashReload",
            "dashDesde",
            "dashHasta",
            "dashResumenPrint",
        ):
            self.assertIn(f'id="{element}"', html)
        self.assertIn("/api/historial", html)
        self.assertIn("Sin resultados", html)
        self.assertIn("delegadas", html)  # beneficio = tiempo delegado al bot
        # Los gráficos son nativos: nada de librerías/CDN externos.
        dash = html[html.find('id="viewDashboard"') : html.find("</section>", html.find('id="viewDashboard"'))]
        self.assertNotIn("src=", dash)
        # El resumen para Dirección no contiene créditos del creador.
        resumen = html[html.find("dashResumenDireccion") :]
        self.assertIn("dashResumenPrint", resumen)
        self.assertNotIn("de-la-colina", resumen.split("function historialCsvCell")[0])

    def test_dashboard_filters_export_and_credits(self):
        """Filtros/CSV del dashboard, contraste del header y créditos
        visibles en Inicio + dashboard pero ausentes del resumen."""
        html = UI_PAGE.read_text(encoding="utf-8")
        # CSV con BOM UTF-8 sobre el subconjunto filtrado.
        self.assertIn("\\ufeff", html)
        self.assertIn("dashExportCsv", html)
        self.assertIn("historial_corridas_", html)
        # Contraste del header: hover/foco con texto oscuro, no blanco.
        hover = html[html.find(".lab-header-btn:is(:hover") :]
        hover = hover[: hover.find("}")]
        self.assertIn("var(--heading)", hover)
        # Créditos en el footer global: mismo color del header, letras
        # blancas — fuera de las vistas pero ausente del resumen imprimible.
        footer = html[html.find('class="app-footer"') : html.find("</footer>", html.find('class="app-footer"'))]
        self.assertIn("Jos&eacute; Manuel de la Colina", footer)
        self.assertIn("jose.de-la-colina@renault.com", footer)
        # Versión y texto de procesamiento local destacados en el mismo pie.
        self.assertIn('id="appVersion"', footer)
        self.assertIn("procesamiento 100% local", footer)
        self.assertNotIn('class="note"', html)
        self.assertEqual(html.count('id="appVersion"'), 1)
        # El script lo rellena al cargar: el pie debe existir antes del <script>.
        self.assertLess(html.find('class="app-footer"'), html.find("<script>"))
        footer_css = html[html.find(".app-footer {") : html.find("}", html.find(".app-footer {"))]
        self.assertIn("linear-gradient(90deg, #1d4ed8, #6d28d9)", footer_css)
        self.assertIn("color: #fff", footer_css)
        # Laboratorio queda fuera de producción.
        self.assertIn("prod: false", html)

    def test_dashboard_bar_rows_are_closed(self):
        """Cada fila de barra cierra su div: si no, las filas se anidan y
        la grilla de gráficos se desarma."""
        html = UI_PAGE.read_text(encoding="utf-8")
        body = html[html.find("function dashRenderRanking") : html.find("function dashRenderDonut")]
        row = body[body.find('<div class="dash-bar-row') : body.find("}).join")]
        self.assertEqual(row.count("<div"), row.count("</div>"))

    def test_dashboard_success_map_and_prueba_exclusion(self):
        """El mapa de éxito por cola y la exclusión de simulaciones quedan
        explícitos en el código del dashboard."""
        html = UI_PAGE.read_text(encoding="utf-8")
        for status in ('"guardado"', '"cerrado_verificado"', '"reasignado"', '"documentado_enviado"'):
            self.assertIn(status, html)
        self.assertIn("dashEsPrueba", html)
        self.assertIn('startsWith("prueba")', html)
        self.assertIn('e.extra.modo === "prueba"', html)

    def test_dashboard_monitor_tab_observability(self):
        """La pestaña Monitor del dashboard consulta el agregado de
        observabilidad y dibuja KPIs, heatmap día×hora, timeline y errores."""
        html = UI_PAGE.read_text(encoding="utf-8")
        self.assertIn('code: "monitor"', html)
        self.assertIn("/api/monitor/historial", html)
        self.assertIn("dashRenderMonitor", html)
        for fragment in (
            "heat-grid",
            "heat-cell",
            "tl-strip",
            "uptime_franja_seconds",
            "por_tipo",
            "MON_DIAS",
            "Disponibilidad por día",
        ):
            self.assertIn(fragment, html)
        # Apertura también entra como tarea del ranking/informes.
        self.assertIn('code: "apertura"', html)
        self.assertIn("/api/apertura/disponibles", html)

    def test_dashboard_section_panels(self):
        """Cada sección del dashboard muestra KPIs, volumen por día y
        desglose por estado antes de la lista de corridas; la lectura de
        intentos entra como sección propia."""
        html = UI_PAGE.read_text(encoding="utf-8")
        for fragment in (
            "dashSectionPanel",
            "Leads evaluados",
            "Tiempo del bot",
            "Mediana por lead",
            "Desglose por estado",
            'code: "lectura"',
            "Verificando en franja",
        ):
            self.assertIn(fragment, html)

    def test_monitor_view_scenario(self):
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
        self.assertFalse(failures, "Fallos en el escenario del monitor:\n" + output + result.stderr)
        self.assertIn("PASS", output)


if __name__ == "__main__":
    unittest.main()
