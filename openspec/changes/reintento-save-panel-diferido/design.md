# Diseño — Reintento diferido del Save del panel "Contact Client"

## Context

`finalize_pick_up` (lead_monitor.py) agota sus tres capas de reintento
dentro de la misma toma: ventana inicial (15 s + 10 s si hay shell),
chequeo tardío + otros handles (4 s) y recarga de la ficha + ventana
inicial otra vez. Cuando el adaptador CTI no monta el cuerpo del panel a
tiempo el outcome queda `sin_panel`/`panel_sin_*` y nadie vuelve a mirar:
el lead queda `tomado` pero "Nuevo" en Salesforce hasta que una persona
pulse Save. Hoy el monitor no marca visualmente ese estado (la UI solo
muestra `finalizacion` en filas `error`) y no hay reintento entre ciclos.

## Goals / Non-Goals

**Goals:**

- Un panel no guardado dentro de la toma se reintenta en ciclos
  siguientes del monitor, acotado por intentos y por tiempo.
- La UI de resultados distingue "Save pendiente (reintentando)" de
  "revisar Save manual" definitivo.

**Non-Goals:**

- No toca Pick Up, cobertura, reasignación ni envío de WhatsApp.
- No aplica a la cola de distribución (su corrida termina y se va; ya
  señala `revisar Save manual`).
- No reintenta tomas de días anteriores ni reconstruye el panel si la
  consola ya cerró la ficha (se reporta para revisión manual).

## Decisions

### D1 — El pendiente vive en el resultado persistido

`record_result` ya guarda `finalizacion` por lead en
`monitor_state.json`. Se agregan dos campos al `extra` del resultado:
`panel_pendiente: true` y `panel_reintentos: 0` cuando la finalización no
confirma guardado. La marca se limpia al guardar el panel o al agotar la
cota. *Alternativa descartada:* recomputar pendientes desde `finalizacion`
en cada ciclo — sin contador persistido no hay forma de saber cuántos
reintentos ya se hicieron tras reiniciar la app.

### D2 — Reintento al inicio del ciclo, una ficha por vez

En `run_cycle`, antes de escanear bandejas, se procesan los resultados
`tomado` con `panel_pendiente` dentro de la ventana (ver D3): por cada
uno, `open_record` + `save_contact_panel_if_present` (ventana inicial
acotada — el cuerpo suele estar montado ya; **sin** `_save_contact_panel_
after_reload`: el tab de la consola sigue vivo y el reload reinicia el
montaje del adaptador, que es justo lo que tardó). Se hace antes del scan
porque un lead "Nuevo" a medias puede ser retomado por otro bot/persona
cuanto más tiempo pase. *Alternativa descartada:* un hilo aparte — rompe
el modelo de un solo driver/sesión por ciclo.

### D3 — Cota doble: intentos y frescura

`PANEL_RETRY_MAX` (5 reintentos ≈ un ciclo cada ~2 min) **y**
`PANEL_RETRY_WINDOW_SECONDS` (900 s desde `at` de la toma). Lo que ocurra
primero cierra el pendiente: `panel_pendiente` se limpia y la
`finalizacion` queda como estaba, que la UI presenta como "revisar Save
manual". *Alternativa descartada:* reintentos ilimitados — un panel que
nunca monta ocuparía el inicio de cada ciclo para siempre.

### D4 — Outcomes nuevos, mínimos

- Éxito en reintento: `finalizacion = "panel_guardado_diferido"`.
- La marca de `Otra información` (si hubo WhatsApp/marca) se re-verifica
  con `_ensure_take_mark` tras el guardado diferido — el panel pudo
  pisarla al guardarse tarde.
- UI: en filas `tomado`, `panel_pendiente` muestra badge "Save pendiente"
  (naranja) con tooltip del intento; sin pendiente y `finalizacion`
  `sin_panel`/`panel_sin_*`/`panel_error` muestra "⚠ revisar Save manual".

## Risks / Trade-offs

- **[El reintento navega la ventana del monitor fuera del reporte]** → el
  scan de bandejas vuelve a posicionar la página en cada ciclo (ya lo
  hace para cada lead); el costo es el mismo que tomar un lead más.
- **[El usuario ya pulsó Save a mano entre ciclos]** → el reintento
  vuelve a detectar el panel y, si no hay Save, reporta `sin_panel` otra
  vez y cuenta el intento; el clic nunca se repite a ciegas — solo se
  pulsa si el panel se detecta con su Save.
- **[Panel pendiente de una bandeja deshabilitada]** → el reintento corre
  igual: el lead ya está tomado, guardarlo es gestión pendiente, no
  toma nueva.
- **[Ciclo pausado (fuera de franja / sin turno)]** → los pendientes
  tampoco se reintentan: la ventana de 15 min los deja expirar y quedan
  señalados para revisión manual. Documentado en el spec.

## Migration Plan

Sin migración: los campos nuevos del resultado son opcionales; resultados
viejos sin `panel_pendiente` no se reintentan (quedan como hoy:
`sin_panel` visible si la fila se expande).

## Open Questions

- ¿Conviene que el reintento también limpie la marca "Asignado" inyectada
  por un Save tardío? (Sí: corre el mismo `_drop_injected_take_mark` del
  camino normal — cubierto por la re-verificación de D4.)
