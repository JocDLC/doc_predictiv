## Context

Hoy la gracia post-cierre es por tiempo: `schedule_recently_ended`
(`monitor_store.py:384`) devuelve `True` solo si una franja de la bandeja
terminó hace menos de `grace_seconds` (= `MONITOR_INTERVAL_SECONDS`,
120 s). `_monitor_cycle` corre ciclos mientras `within_schedule` o la
gracia den `True`; después pausa con `fuera_de_horario`.

Incidente del 17-dic (reconstruido de `monitor_20261217.jsonl`):

- 16:54:48 UTC — último ciclo sano de la franja AR (08:00–11:59 local).
- ~16:55 UTC — arrancó un ciclo en el borde de cierre; el lead
  `00QbD00000zJsKxUAK` ingresó 11:55 local durante ese ciclo.
- El ciclo se trabó ~10 min (`MaxRetryError`/`ReadTimeoutError` al
  WebDriver `localhost:58821`) y falló a las 17:04:48 UTC.
- 17:05:18 — el tick siguiente ya estaba fuera de gracia →
  `fuera_de_horario`; el lead nunca fue scaneado.

Causa raíz de diseño: la obligación "re-verificar la bandeja una vez
tras el cierre" está modelada como una ventana temporal; cualquier ciclo
largo o trabado la consume sin cumplirla.

## Goals / Non-Goals

**Goals:**

- Todo cierre de franja con monitor activo genera un drenaje pendiente
  por bandeja, persistido (`monitor_state.json`), que corre **una vez**
  en el próximo tick posible — sobrevive ciclos fallidos y reinicios.
- El drenaje corre por el mismo camino del ciclo normal: la cobertura
  por hora de ingreso (REQ-817) decide cada lead; nada se toma fuera de
  cobertura.
- Marcable en el historial (`drenaje: true` en el evento `cycle`) para
  auditar.

**Non-Goals:**

- No se tocan `within_schedule`, franjas, equipo ni cobertura por
  ingreso.
- No hay reintento infinito dentro del drenaje: si el scan falla, la
  marca queda pendiente para el próximo tick (eso es parte del diseño);
  si falla por siempre, queda pendiente hasta la próxima franja.
- No se agrega UI nueva ni endpoint.
- Fuera de alcance: estabilidad del WebDriver (otro frente).

## Decisions

1. **Marca persistida por bandeja, no flag efímero.** Estado
   `drenajes_pendientes: {code: {"franja_end": "HH:MM"}}` en
   `monitor_state.json`. Sobrevive restart del guardian y cierres de
   pestaña. Se persiste el `franja_end` para que el drenaje (y un
   futuro diagnóstico) sepa qué cierre lo generó.
   Alternativa descartada: timestamp de "último scan en-franja" — más
   frágil, depende de inferir "hubo cierre" cada tick.

2. **Se marca al detectar el cierre, no al evaluar pausa.**
   En `_monitor_cycle`, cuando `within_schedule` pasa de `True` a
   `False` para una bandeja (o al primer tick post-cierre si el server
   estaba apagado), se agrega la bandeja a `drenajes_pendientes`. Una
   franja nueva de la misma bandeja limpia la marca (los ciclos
   normales ya drenan).

3. **El drenaje es un ciclo normal, no un modo nuevo.** Si no hay
   franja activa pero `drenajes_pendientes` no está vacío, el tick corre
   `run_cycle` igual que hoy corre en gracia — incluye
   `retry_pending_panel_saves`, toma con cobertura por ingreso y
   `enviar_whatsapp`. Al completar un scan por bandeja (ok o vacío), se
   consume la marca de esa bandeja; si el ciclo falla, la marca queda.
   Esto reusa REQ-817 íntegro: el lead ingresado post-cierre sigue sin
   tomarse.

4. **Ventana de gracia temporal se conserva.** `schedule_recently_ended`
   sigue valiendo para el caso feliz (drenaje corre 30–120 s después del
   cierre). La marca es la red de seguridad: la gracia responde "cuándo
   correr", la marca responde "qué debe quedar hecho".

5. **Un drenaje por bandeja por cierre.** Si la bandeja tiene dos
   franjas al día y la de la mañana cerró sin drenaje, la de la tarde
   arrancando limpia la marca vieja y corre ciclos normales — no se
   acumulan.

## Risks / Trade-offs

- **Drenaje horas después**: tras restart nocturno, el drenaje puede
  correr a las 20:00 por un cierre de las 12:00. Mitigación: la
  cobertura por ingreso limita qué se toma (solo leads de la franja que
  cerró); un lead que siguió sin asignar tantas horas era de todos modos
  candidato a toma manual — el drenaje lo resuelve antes que mañana.
- **Estado viejo sin el campo**: `load_state` ya tolera; `default_state`
  agrega `drenajes_pendientes: {}` y la lectura usa `.get` — sin
  migración.
- **Ciclo de drenaje que tarda mucho**: igual que hoy — un solo intento
  por tick; si el WebDriver está muerto, la marca queda y se reintenta
  en el tick siguiente (cada ~`MONITOR_INTERVAL_SECONDS`). Costo: un
  intento de scan por tick hasta que corra — el mismo costo que un día
  completo `fuera_de_horario` no tiene porque pausa sin tocar el navegador.
  Para no pegarle a un navegador muerto en loop toda la noche, el tick
  de drenaje respeta el mismo gating del ciclo (browser sano/lease).
