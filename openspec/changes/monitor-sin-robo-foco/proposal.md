## Why

En la PC de un compañero, cuando el Monitor toma un lead y el panel
"Contact Client" no está en la pestaña activa, `_save_panel_in_other_handles`
recorre TODAS las pestañas del navegador con `switch_to.window` — cada una
dispara `Page.bringToFront` y levanta la ventana de Edge al frente,
interrumpiendo el trabajo del usuario (hasta un robo por pestaña, por lead).

## What Changes

- Helper `eval_in_page_targets` (CDP plano por websocket):
  `Target.attachToTarget(flatten)` + `Runtime.evaluate` por sessionId —
  evalúa JS en pestañas de fondo **sin activarlas**. Verificado en vivo
  sobre Edge 158 (cero cambio de ventana activa).
- `_save_panel_in_other_handles` lo usa para buscar/guardar el panel solo
  en targets con URL de Salesforce — nunca activa pestañas del usuario.
  Si el canal CDP no responde, devuelve `None` (mismo camino que
  "panel no encontrado") en vez de robar foco.
- `create_driver` expone `driver.bot_debugger_address` para que el helper
  abra la sesión plana sin parámetros extra.

## Capabilities

### New Capabilities
- `monitor-sin-robo-foco`: la búsqueda del panel en otras pestañas corre
  por CDP plano sin `Page.bringToFront`.

### Modified Capabilities
- `monitor-bandeja-leads`: la búsqueda del panel fuera de la pestaña
  activa ya no puede activar ventanas del usuario.

## Impact

- `automation_salesforce/background_eval.py` (nuevo): sesión CDP plana.
- `automation_salesforce/lead_monitor.py`: `_save_panel_in_other_handles`.
- `automation_salesforce/browser_factory.py`: `bot_debugger_address`.
- `websocket-client` ya es dependencia (1.9.2 instalada).
- Tests: `test_lead_monitor.py` + `test_background_eval.py` (nuevo).
