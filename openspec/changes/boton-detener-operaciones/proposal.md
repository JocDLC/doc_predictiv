# Botón "Detener" global para operaciones en curso

## Why

Hoy solo el laboratorio puede detenerse desde la UI (`request_stop`). Las
demás operaciones (distribución, documentación, cierre, lectura, apertura
QUALIF y las encoladas) no tienen forma de pararse: cuando el runner se
cuelga — wedge de navegador, pestaña cerrada, adjunte trabado — el usuario
no puede soltarlo y toda la app queda bloqueada mostrando "corriendo" para
siempre. Pasó el 16-dic: el usuario quiso frenar "Distribuir leads" y la
única salida fue intervención manual en consola.

## What Changes

- Nuevo endpoint `POST /api/operations/stop` que detiene una operación en
  curso por kill directo del árbol de procesos del runner y vacía sus
  elementos encolados.
- Al detener, el servidor libera el turno del testigo (`op-<pid>`) sin
  esperar el TTL de 180 s, para que el monitor/otros bots retomen el
  navegador al instante.
- Botón **"⏹ Detener"** en el header global de la app: visible en todas
  las secciones mientras haya una operación corriendo o encolada; pide
  confirmación y muestra el resultado ("detenido").
- Los resultados por lead ya persistidos (`*.resultado.json`) se
  conservan: el kill solo pierde el lead en vuelo, que queda pendiente
  para la próxima corrida.

## Capabilities

### New Capabilities

- `detener-operaciones`: detención manual e inmediata de cualquier
  operación del bot (kill del proceso runner, limpieza de encoladas y
  liberación del turno del testigo), expuesta por API y por un botón
  global en la UI.

### Modified Capabilities

- (ninguna)

## Impact

- `automation_salesforce/ui_server.py`: endpoint nuevo + lógica de kill +
  release del testigo + broadcast SSE del evento `detenido`.
- `documentador_predictivo.html`: botón global en el header, estado
  "deteniendo"/"detenido", confirmación.
- `automation_salesforce/browser_lease.py` o uso directo del testigo:
  release del titular del runner muerto.
- Tests: nuevos casos en `tests/test_ui_server.py` (endpoint, kill,
  limpieza de cola, release del turno).
- Sin cambios en formato de cola/resultado ni en mecánica de Salesforce.
