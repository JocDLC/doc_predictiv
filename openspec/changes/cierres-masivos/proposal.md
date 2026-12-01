# Propuesta: cierres-masivos

## Why

Cerrar Leads hoy exige cargarlos en la cola de **documentación** (checkbox
"Cola") y elegir el motivo a ciegas: el archivo exportado envejece y la UI no
muestra cuántos intentos reales tiene cada Lead en Salesforce. El auxiliar
necesita ver los intentos en vivo —cuántos `N INT` hay en `Otra información`
(AR) o `Comentario` (CO/MX)— para decidir `ilocalizable` vs
`deja_de_interactuar` con criterio, en una vista dedicada al cierre y
desacoplada de la documentación.

## What Changes

- Nueva vista **"Cierres masivos"** en `documentador_predictivo.html`:
  carga de BD (CSV/Excel, mismo parser que Documentar), lista de Leads con
  Nº de intentos leído en vivo, selección de motivo por Lead (con acciones
  masivas Todos/Ninguno) y botón **Ejecutar cierre**.
- Nuevo **runner de lectura en lote**: por cada Lead ID abre Salesforce,
  copia el campo de intentos del país, cuenta los `N INT` y publica el
  resultado para la UI. Solo lectura: no escribe nada en Salesforce.
- Nueva cola `queues/cola_lectura_activa.json` + resultado, con el mismo
  patrón queue → freeze → runner → resultados que ya usan documentación y
  cierre.
- Reutiliza **sin cambios** el contrato de cierre (`lead_closure`),
  `run_close_queue.py`, `cola_cierre_activa.json` y `/api/close-queue`.

## Capabilities

### New Capabilities

- `cierres-masivos`: vista dedicada para cerrar Leads por lote: carga de
  base, verificación en vivo del conteo de intentos por Lead, selección
  manual de motivo y ejecución del cierre con el contrato existente.

### Modified Capabilities

<!-- Sin cambios de requisitos sobre el cierre: mismo contrato, mismos
     motivos, misma verificación. La spec de cerrar-leads-por-motivo no
     se altera. -->

## Impact

- `documentador_predictivo.html`: nueva vista, navegación, lista de Leads
  con Nº de intentos, selección de motivo y badges de resultado.
- `automation_salesforce/ui_server.py`: archivos API y arranque del runner
  de lectura.
- `automation_salesforce/`: nuevo `run_read_intentos_queue.py` (o nombre
  equivalente) reutilizando `comment_reader` por país.
- `queues/`: `cola_lectura_activa.json` + `.resultado.json` (+ congelados
  `lectura_<run_id>.json`).
- Tests: parser del conteo de intentos, validación de la cola de lectura,
  renderizado de la vista y flujo completo con mocks.
- Salesforce: la lectura no modifica registros; el cierre sigue siendo la
  única operación que escribe (contrato ya vigente).
