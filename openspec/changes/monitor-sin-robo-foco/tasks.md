# Tasks

## 1. Helper CDP plano
- [x] `automation_salesforce/background_eval.py` (nuevo):
      `eval_in_page_targets(debugger_address, script, url_re)` →
      `{targetId: valor}` con attach/eval/detach por target, tolerante a
      fallos aislados.

## 2. Integración monitor
- [x] `browser_factory.create_driver`: `driver.bot_debugger_address`.
- [x] `lead_monitor._save_panel_in_other_handles`: búsqueda por CDP plano
      filtrada a URLs Salesforce; sin `switch_to.window` en ningún camino.

## 3. Tests
- [x] `tests/test_background_eval.py`: attach/eval/detach mockeado — filtra
      URLs, tolera un target roto, devuelve valores por target.
- [x] `tests/test_lead_monitor.py`: `_save_panel_in_other_handles` guarda
      el panel en otro target sin llamar `switch_to.window`; CDP caído →
      `None`.

## 4. Verificación
- [x] `python -m unittest` de los módulos + ruff + compile.
- [x] In situ: eval en target de fondo sobre el Edge real — sin cambio de
      ventana activa (`GetForegroundWindow` antes/después).
