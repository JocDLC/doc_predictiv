## Context

`switch_to.window`/`new_window` → `Page.bringToFront` → la ventana salta
al frente (documentado en ui_server.py:724). El flujo por lead
(`driver.get`, evals JS, clics JS) no roba foco; los sitios que sí:

1. `_save_panel_in_other_handles` (lead_monitor.py) — por lead, itera
   todos los handles incluidas las pestañas personales del usuario.
2. `new_window("tab")` al adjuntar sesión (browser_factory.py) — una vez
   por sesión; el propio attach de chromedriver ya abre+activa una
   pestaña, así que es irreducible con WebDriver.
3. `ensure_monitor_window` (ui_server.py) — una vez por vida del
   navegador + por re-adjunte; ya minimiza switches.

Solo (1) es un robo recurrente durante el trabajo — es el síntoma
reportado. Verificado en vivo: CDP plano (`background:true` +
`Runtime.evaluate` por sessionId) ejecuta JS sin mover el foco.

## Goals / Non-Goals

**Goals:**
- La búsqueda/guardado del panel en otras pestañas no activa ninguna
  ventana ni pestaña del usuario.
- Los evals solo corren en targets con URL de Salesforce — pestañas
  personales ajenas ni se tocan.
- Degradación segura: si el canal CDP plano falla, se devuelve `None`
  (camino "sin panel") en vez de caer al switch que roba foco.

**Non-Goals:**
- El robo único al crear sesión WebDriver (attach abre+activa una
  pestaña dentro de chromedriver) no se puede eliminar con Selenium;
  ocurre al arrancar corridas o recrear sesión, nunca por lead.
- No se cambia la mecánica del panel (mismos scripts, mismo outcome).
- `lm_base`/`lm_staged` (copias sin trackear) no se parchean: el
  despliegue a compañeros es por ZIP del repo.

## Decisions

1. **`background_eval.py` nuevo**: `eval_in_page_targets(debugger_address,
   script, url_re, timeout)` → abre ws al `webSocketDebuggerUrl` de
   `/json/version`, `Target.getTargets`, filtra `type=="page"` por regex
   de URL, `Target.attachToTarget(flatten)`, `Runtime.evaluate
   (returnByValue)` por sessionId, `Target.detachFromTarget`. Devuelve
   `{targetId: valor}`; cada target falla aislado.
2. **URL de Salesforce como filtro**: `/lightning|salesforce|force\.com/i`
   — el panel vive en tabs/subtabs de la consola; las pestañas personales
   quedan afuera por construcción.
3. **`driver.bot_debugger_address`**: `create_driver` lo setea al
   adjuntar — `_save_panel_in_other_handles` no necesita config extra.
4. **Un solo eval por target**: los scripts del panel ya recorren shadow
   DOM e iframes same-origin dentro de una evaluación — equivalente a
   `execute_in_any_frame` sin `switch_to.frame`.
5. **Notificación**: `notificar` ya es `True` por defecto en
   `monitor_store` — el toast existe y queda como única señal visible.

## Risks / Trade-offs

- OOPIF cross-origin: un panel dentro de un iframe de otro origen no lo
  ve `Runtime.evaluate` en el contexto principal — el flujo cae al camino
  "sin panel" (reload), mismo resultado que hoy cuando no se encuentra.
- Target cerrándose entre listado y attach: se tolera por target.
