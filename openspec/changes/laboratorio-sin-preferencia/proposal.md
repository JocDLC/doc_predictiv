## Why

El Laboratorio solo envía WhatsApp a leads cuya "Preferred mean of contact"
dice WhatsApp. Los leads que **no seleccionaron nada** quedan bloqueados
(`sin_preferencia_whatsapp:vacío`) y nunca reciben el mensaje — la base trae
muchos así y hoy hay que tocarlos a mano.

## What Changes

- Checkbox nuevo en el paso 3 de la vista Laboratorio: "Incluir leads sin
  preferencia de contacto", **destildado por defecto** (comportamiento actual).
- La cola del laboratorio viaja con el flag `permitir_sin_preferencia`.
- `eligibility_block` acepta el flag: preferencia **vacía** → elegible;
  los valores no-WhatsApp explícitos (Email, etc.) siguen bloqueados.
- Aplica a Verificar y a Ejecutar — el resto de los chequeos (Argentina,
  botón, sesión, historial) no cambia.

## Capabilities

### New Capabilities
- `laboratorio-preferencia-vacia`: opción por corrida para tratar la
  preferencia de contacto vacía como elegible para WhatsApp.

### Modified Capabilities
- (ninguna — no hay spec principal del laboratorio; la regla queda en la
  nueva capacidad)

## Impact

- `automation_salesforce/laboratory_contracts.py`: `wants_whatsapp` y
  `validate_laboratory_queue` (campo nuevo del contrato).
- `automation_salesforce/run_laboratory_queue.py`: `eligibility_block` y
  sus llamadas en `verify_lead`/`send_for_lead`.
- `documentador_predictivo.html`: checkbox + payload + copys.
- Tests: `test_run_laboratory_queue.py`, `test_laboratory_contracts.py`,
  `test_ui_monitor.py`.
