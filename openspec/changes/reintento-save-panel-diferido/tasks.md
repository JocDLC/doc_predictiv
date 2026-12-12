## 1. Persistencia del pendiente

- [x] 1.1 En `take_lead`/`record_result` (lead_monitor.py + monitor_store.py): cuando `finalizacion` no confirma guardado (`sin_panel`, `panel_sin_save`, `panel_sin_cuerpo`, `panel_tardio_sin_save`, `panel_tardio_sin_cuerpo`, `panel_error`), agregar `panel_pendiente: true` y `panel_reintentos: 0` al `extra` del resultado. Test: resultado tomado con `sin_panel` persiste ambos campos.
- [x] 1.2 Constantes `PANEL_RETRY_MAX = 5` y `PANEL_RETRY_WINDOW_SECONDS = 900` en lead_monitor.py, junto a las demás del panel.

## 2. Reintento diferido en el ciclo

- [x] 2.1 Nuevo `retry_pending_panel_saves(driver, config, state, timeout_seconds)`: itera `state["results"]` con `status == "tomado"` y `panel_pendiente`, respeta ventana/cota, por cada uno `open_record` + `save_contact_panel_if_present` (sin `_save_contact_panel_after_reload`), y actualiza el resultado: éxito → `finalizacion = "panel_guardado_diferido"` + `panel_pendiente` limpio + re-verificación de marca (`_ensure_take_mark`/limpieza); fallo → `panel_reintentos += 1`; cota agotada → limpiar `panel_pendiente`. Tests: éxito diferido, intento contado sin clic a ciegas, expira por intentos y por tiempo.
- [x] 2.2 Llamarlo al inicio de `run_cycle` (antes del scan de bandejas), solo si el ciclo corre de verdad (no modo prueba `solo_listar` ni pausa). Test: en ciclo pausado no se reintenta.

## 3. Vista

- [x] 3.1 `documentador_predictivo.html`: en filas `tomado`, `panel_pendiente` → badge "Save pendiente" + tooltip con `panel_reintentos`; sin pendiente y `finalizacion` no guardada → "⚠ revisar Save manual" con `finalize_diag` en tooltip. Check en `test_ui_monitor.py` (reglas JS).

## 4. Puerta

- [x] 4.1 `python harness.py unit` + `python harness.py adversarial` + `ruff check .` en verde; `openspec validate --changes` OK.
- [ ] 4.2 Verificación in-situ en el navegador del bot: tomar un lead con el panel lento y confirmar el guardado diferido + el badge en la UI.
- [x] 4.3 CHANGELOG `[Sin publicar]`, sync `dist/DocumentadorPredictivo/app/`, `graphify update .`, log en Gantt.
