## Why

La ventana de gracia post-cierre (REQ-818) es por **tiempo**
(~`MONITOR_INTERVAL_SECONDS` tras el cierre de franja). Si el ciclo que
cubre el cierre se cuelga o tarda más que la gracia, el drenaje de
rezagados nunca corre: el 17-dic un lead ingresó 11:55 (franja AR hasta
11:59), el único ciclo de la ventana se trabó 10 min en una sesión
WebDriver muerta (`MaxRetryError`), y al terminar la gracia ya había
vencido → `fuera_de_horario` sin ningún scan posterior → el lead quedó
huérfano hasta el día siguiente (lo tomó el usuario a mano).

La promesa "lead ingresado en-franja se toma" solo se cumple si al menos
un ciclo **sano** corre dentro de la gracia — no hay segunda chance.

## What Changes

- La gracia pasa de **ventana por tiempo** a **obligación por evento**:
  al cerrar una franja que estuvo activa, el monitor marca un drenaje
  pendiente por bandeja (`drenajes_pendientes` persistido en
  `monitor_state.json`) y corre **un scan de drenaje en el próximo tick
  posible**, sin importar cuánto tiempo pasó ni cuántos ciclos fallaron.
- El drenaje reutiliza `run_cycle` y la cobertura por hora de ingreso
  (REQ-817): solo toma leads ingresados en-franja o dentro de la gracia
  por tolerancia de reloj; los ingresados post-cierre no se toman.
- La marca se limpia cuando el scan de drenaje completa (con o sin
  tomas) o cuando arranca una franja nueva de la misma bandeja — una
  franja nueva ya corre ciclos normales.
- Se conserva la ventana de gracia actual como comportamiento normal:
  el drenaje suele correr en el primer tick tras el cierre; lo nuevo es
  que **no expira** si no pudo correr.

## Capabilities

### New Capabilities

### Modified Capabilities

- `monitor-bandeja-leads`: REQ-818 cambia — la gracia post-cierre deja de
  depender del tiempo transcurrido y pasa a ser un drenaje pendiente
  persistido que se ejecuta una vez por bandeja por cierre de franja.

## Impact

- `automation_salesforce/monitor_store.py`: nuevo estado
  `drenajes_pendientes` en `default_state`/migración; helpers de marca y
  consumo.
- `automation_salesforce/ui_server.py`: `_monitor_cycle`/`_any_turno_activo`
  — al evaluar pausa, si hay drenaje pendiente se corre un ciclo igual
  que en gracia en vez de pausar.
- `automation_salesforce/lead_monitor.py`: `_encargada_termino_recien`
  o equivalente sigue resolviendo la encargada del cierre para el
  drenaje.
- Sin cambios de UI ni contratos de API; el evento de ciclo queda
  marcado (`drenaje: true`) para el historial.
- Riesgo: un drenaje post-reinicio puede correr horas después — mitigado
  por la cobertura por ingreso (solo toma leads cubiertos por la franja
  que cerró, ninguno posterior).
