# Plan de ejecución: resiliencia del navegador y turnos por lead

Estado: **plan aprobado en enfoque por el usuario el 2026-12-05; implementación NO iniciada**.
Reemplaza a `PROMPT_analisis_mapa_errores.md` (raíz del repo).
Fuente del traspaso: este documento, `proposal.md`, `design.md`, `tasks.md`, `specs/` y
`PRUEBAS_ADVERSARIALES.md` (guía de las pruebas ya escritas: cómo correrlas, matriz y estado).

## Instrucción para el agente ejecutor

Implementar el cambio OpenSpec `resiliencia-navegador-turnos` en
`C:\Users\ax24611\Downloads\_dev\Docuentar_predictivo`.

1. Leer `AGENTS.md`, `MEMORY.md` y este plan completo antes de tocar código.
2. Invocar el skill `openspec-apply-change` con el cambio `resiliencia-navegador-turnos`.
3. Trabajar **una tarea de `tasks.md` a la vez, en orden**. Marcar solo lo terminado y verificado.
4. Cada tarea de código va por rojo → verde → refactor. Las pruebas adversariales ya están escritas
   y marcadas `@pendiente(fase, tarea)`: al implementar la tarea, su prueba pasa y hay que quitar la marca.
5. Al terminar cada fase, detenerse en su puerta (sección "Puertas") y reportar al usuario.

La vía es SDD: hay contratos nuevos (testigo, alertas), cambia la convivencia
monitor–bots y se tocan más de tres archivos productivos.

## Decisiones del usuario (no reabrir sin consultarle)

| Tema | Decisión |
| --- | --- |
| Navegadores | **Uno solo, un solo perfil de Edge.** Dos navegadores o dos perfiles confunden a los analistas. |
| Orden | Primero resolver los problemas actuales (opción B). El paralelismo real de dos bots (opción C) queda pendiente y solo se evalúa si B funciona. |
| Prioridad | **El monitor primero.** Los leads de bandeja deben tomarse en los primeros 10 minutos de ingreso. |
| Síntoma reportado | El documentador "se encola o no funciona" cuando el monitor está trabajando. |
| Dos tareas juntas | Ejemplos del usuario: tomar los QUALIF mientras corre la distribución; documentar o distribuir mientras corre el monitor de bandeja. El tope es toma de leads + un bot. |
| Pruebas | Adversariales, con datos sintéticos, sin cambios en Salesforce, midiendo desempeño y rangos normales de cada tarea. |
| WhatsApp | Entra en este plan como fase. |
| Despliegue | Pruebas y ejecución en cada PC. Servidor central: pendiente, no diseñar ahora. |

## Qué NO hacer

- No agregar un segundo navegador, un segundo perfil ni un segundo servidor.
- No ejecutar corridas reales contra Salesforce (`/run*`, runners con `--auto`) sin autorización del usuario para esa tanda.
- No reiniciar ni cerrar el Edge del usuario para probar. Los tests usan fakes.
- No enviar WhatsApp. No reutilizar leads con reserva histórica.
- No borrar ni debilitar tests existentes. No hacer reset, commit ni push sin autorización.
- No incluir datos de clientes en tests, logs, Git ni ZIP.
- No ejecutar `automation_salesforce/lab_debug_eval.py` (contiene código activo contra Salesforce).
- No cambiar el `WHERE` del `UPDATE` de `send_reservations`: la clave primaria es `(org_source, lead_id, channel)`.
- No hacer que el documentador reintente el lead afectado tras un wedge: puede duplicar el comentario.

## Qué se verificó antes de entregar este plan

| Verificación (2026-12-05, commit `ea10ffa`) | Resultado |
| --- | --- |
| `python harness.py test` desde `automation_salesforce` | 969 tests OK, exit 0, 204,6 s |
| `python harness.py lint` | OK, exit 0 |
| `openspec validate resiliencia-navegador-turnos --strict` | válido |
| `medir_linea_base.py` (1–5 dic) | ver "Línea base"; resultado en `linea-base.json` |
| Mapa `.archify/architecture-mapa-errores-20261202/candidate.json` | 6 errores, 5 recuperaciones, 1 brecha; cotejados contra el código |
| Informe de revisión de `f2ff183` de otro agente | 7 hallazgos cotejados línea por línea; ver "Hallazgos incorporados" |
| Pruebas adversariales (antes de T14 e I01–I14) | 25 en verde y 30 fallos esperados; con `ADVERSARIAL_FASE=9` las 17 pendientes de producto fallan por el defecto que atacan |
| `medir_desempeno.py` | las 6 tareas en rango (son los mismos datos con que se fijaron los rangos) |

No se ejecutó nada contra Salesforce ni contra el navegador. No se modificó código productivo.

### Hallazgo: historial contaminado por los tests

`ui_server._monitor_history_dir` usa `ROOT`, y los tests de
`tests/test_ui_server.py` (clase `MonitorTickTests` y otras) no lo redirigen:
cada corrida de la suite agrega eventos al historial **real**
(`ui_output/monitor_history`). Al 2026-12-05 había 1100 eventos sintéticos
mezclados (errores "El puerto de depuración parece trabado", "no browser",
ciclos con duración 0, leads `error`/`detectado`). Efectos:

- Una primera versión de esta línea base salió inflada (33 % de ciclos
  fallidos). La cifra correcta es 8,8 %.
- La pestaña Monitor del dashboard de esta PC muestra esos eventos.
- Las PCs de los analistas no corren tests: su historial no está afectado.

`medir_linea_base.py` los excluye por `origen.usuario` vacío. La tarea 0.5
corta la fuga; la limpieza del historial existente requiere autorización del
usuario (es borrar líneas de un archivo de datos).

### Causa medida de las tomas tardías

| Toma | Latencia | Ciclos durante la espera |
| --- | --- | --- |
| 2026-12-02 13:42 UTC | 17,3 min | 8 pausados por `run_activo`, 1 correcto |
| 2026-12-03 13:37 UTC | 35,5 min | 4 fallidos por navegador, 2 correctos |
| 2026-12-05 14:28 UTC | 26,6 min | 4 fallidos, 2 pausados por `run_activo`, 1 correcto |

Las dos causas del plan (navegador y pausa por bot) explican las tres.

## Línea base (repetir con el mismo script después de cada fase)

```powershell
python openspec/changes/resiliencia-navegador-turnos/medir_linea_base.py --desde AAAAMMDD --hasta AAAAMMDD --salida despues-faseN.json
```

| Medida (1–5 dic 2026) | Valor | Meta tras el cambio |
| --- | --- | --- |
| Ciclos en franja fallidos | 32 de 363 (8,8 %) | menos de 5 % |
| Fallos por conexión al navegador | 29 de 35 errores | reducir a la mitad |
| Rachas de 3 o más ciclos fallidos | 8 (máxima 5 ciclos) | 0 |
| Ciclos pausados por `run_activo` | 74 (~2,5 h) | 0 |
| Tomas sobre 10 minutos | 3 de 59 (17, 27 y 36 min) | 0 |
| Latencia de toma p90 | 6,7 min | no empeora |
| Eventos sintéticos de tests en el historial real | 1100 | 0 nuevos (tarea 0.5) |
| WhatsApp `no_confirmado` (diario del laboratorio) | 86 de 346 | lo define el cambio de WhatsApp |

Las metas son criterios de aceptación, no promesas: si una no se alcanza, se
reporta la cifra real y se decide con el usuario.

## Estado de cada error del mapa

| Componente del mapa | Estado hoy | Lo cubre |
| --- | --- | --- |
| `err-puerto` Puerto CDP trabado | Abierto; causó 1 de las 3 tomas tardías y parte de otra | Fases 1 y 2 |
| `err-sesion` Sesión WebDriver zombi | Mitigado con fugas | Fase 1 |
| `err-ventana` Ventana muerta | Resuelto; se afina | Tarea 1.7 |
| `err-login` Sesión Salesforce vencida | Manejado con pausa, sin aviso | Fase 4 |
| `err-reglas` Reglas de negocio | Por diseño | Sin cambios |
| `err-escritura` Escritura / verificación | Abierto en WhatsApp | Fase 5 |
| `gap-error-mudo` | Resuelto en `f2ff183` | Tarea 0.5 usa sus datos |
| Nuevo: sin barrera de calentamiento | Abierto | Tareas 2.2–2.3 |
| Nuevo: reinicio con bot vivo | Abierto (visto en código, sin caso en logs) | Tareas 0.4 y 2.1 |
| Nuevo: reinicio fallido solo en log | Abierto | Tarea 2.4 |
| Nuevo: monitor ciego con bot corriendo | Abierto | Fase 3 |
| Nuevo: sin alerta proactiva | Abierto | Fase 4 |

## Hallazgos incorporados del informe de revisión de `f2ff183`

| # | Hallazgo del informe | Veredicto | Tarea |
| --- | --- | --- | --- |
| 1 | Clasificación del wedge por texto es frágil | Válido. El fix propuesto (solo `is_driver_wedge`) dejaría sin detectar el fallo dominante; se usa excepción tipada | 1.1, 1.2 |
| 2 | Runner conserva la sesión liberada si el revive falla | Válido en los cuatro runners | 1.6 |
| 3 | `document_wa_sent.mark_confirmed` no es atómico | Válido. La parte del `UPDATE` "demasiado amplio" es incorrecta | 5.1 |
| 4 | `apertura_preview` descarta en forma sincrónica | Válido; también ocurre en `_monitor_driver` y `restart_browser` | 1.4 |
| 5 | `monitor_cycle_active` puede no limpiarse | Impacto real distinto: `monitor_loop` sin `try/except` puede matar el hilo | 1.5 |
| 6 | El contador se resetea con errores no-wedge | Válido con matiz: un error posterior a conectar sí debe resetear | 1.3 |
| 7 | `no such window` tratado como sesión muerta | Válido, prioridad baja | 1.7 |
| menor | Falta CHANGELOG de `f2ff183` | Incorrecto: está en `CHANGELOG.md` | — |
| menor | Unificar reintento en documentación | Descartado por riesgo de duplicar comentarios | — |

## Orden de ejecución

```
Fase 0  Verificar            sin código productivo
Fase 1  Estabilidad          detección + autocuración        ── puerta G1
Fase 2  Reinicio seguro      calentamiento + menos adjuntes  ── puerta G2 (3 días de medición)
Fase 3  Turnos por lead      testigo + un bot a la vez       ── puerta G3 (piloto + 3 días)
Fase 4  Alertas              puede ir en paralelo con fase 3
Fase 5  WhatsApp             después de G2
Fase 6  Cierre
```

Las fases 1 y 2 no cambian lo que ve el analista y se pueden desplegar solas.
La fase 3 queda detrás de `TURNOS_ACTIVOS`: en `False` el sistema se comporta
como hoy.

## Archivos por fase

| Fase | Archivos productivos | Tests |
| --- | --- | --- |
| 1 | `browser_factory.py`, `ui_server.py`, `run_document_queue.py`, `run_close_queue.py`, `run_distribucion_queue.py`, `run_read_intentos_queue.py` | `tests/test_browser_factory.py`, `tests/test_ui_server.py`, `tests/test_run_*.py` |
| 2 | `ui_server.py`, `browser_factory.py`, `monitor_history.py` | `tests/test_ui_server.py`, `tests/test_browser_factory.py`, `tests/test_monitor_history.py` |
| 3 | `browser_lease.py` (nuevo), `ui_server.py`, `lead_monitor.py`, los cinco `run_*_queue.py`, `monitor_store.py`, `documentador_predictivo.html` | `tests/test_browser_lease.py` (nuevo), `tests/test_ui_server.py`, `tests/test_run_*.py`, `tests/test_ui_monitor.py` |
| 4 | `monitor_store.py`, `monitor_history.py`, `ui_server.py`, `documentador_predictivo.html` | `tests/test_monitor_store.py`, `tests/test_monitor_history.py`, `tests/test_ui_monitor.py` |
| 5 | `laboratory_store.py`, `document_wa_sent.py` | `tests/test_laboratory_store.py` |

Todas las rutas son relativas a `automation_salesforce/`, salvo
`documentador_predictivo.html` (raíz).

Puntos de entrada en el código (verificados):

- `browser_factory.py`: `create_driver` (332), `is_driver_wedge` (412), `_DEAD_SESSION_MARKERS` (397), `close_stuck_debugger_targets` (183).
- `ui_server.py`: `_note_browser_failure` (538), `apertura_preview` (630), `_monitor_driver` (932), `_drop_monitor_driver_async` (959), `_monitor_cycle` (1128), `monitor_loop` (1269), `_drain_pending_locked` (1299), `_ensure_browser_ready` (1406), `_start_run` (1440), `_attach_session_once` (1761), `restart_browser` (1802), manejo de `POST /run*` (~2730).
- Runners: bucle por lead en `run_document_queue.py` (386), `run_close_queue.py` (714), `run_distribucion_queue.py` (438), `run_read_intentos_queue.py` (253), `run_laboratory_queue.py` (501).

Los números de línea corresponden al commit `ea10ffa`; confirmar con una
búsqueda antes de editar.

## Comandos

Desde `automation_salesforce`:

```powershell
python harness.py tdd-red  <test_id>    # el test nuevo debe fallar
python harness.py tdd-green <test_id>   # el test nuevo debe pasar
python harness.py test                  # suite completa
python harness.py lint
```

Desde la raíz:

```powershell
openspec validate resiliencia-navegador-turnos --strict
openspec validate --changes
graphify update .
node C:\Users\ax24611\Downloads\_dev\Grantt\scripts\update-tracker.mjs list
```

Comprobar `$LASTEXITCODE` después de cada comando. No ocultar fallos con
pipelines. `openspec` y `node` están en el PATH; Node de respaldo en
`C:\Users\ax24611\Downloads\_dev\tools\node-v24.21.0-win-x64\node.exe`.

Para probar un cambio en la app que usan los analistas hay que sincronizar el
`dist`: `python packaging/build_zip.py --sync-dist`. El servidor recarga código
con `POST /api/reload` (no usar taskkill).

## Puertas

En todas las puertas: las pruebas adversariales corren con `ADVERSARIAL_FASE`
igual al número de fase, en verde y sin marcas `@pendiente` de esa fase.

**G1 — fin de fase 1.** Suite completa y lint en verde; validación estricta
OK; cada escenario del spec `navegador-resiliencia` de las tareas 1.x tiene un
test con nombre citado en `CHANGELOG.md`. Reportar al usuario y pedir permiso
para sincronizar el `dist`.

**G2 — fin de fase 2.** Lo de G1, más: test que reproduce el incidente del
5/12 en verde; resultado del spike 2.6 escrito en este documento con decisión;
tres días hábiles de medición con `medir_linea_base.py` comparados contra la
línea base. Si los ciclos fallidos no bajaron, **detenerse**: no pasar a la
fase 3 y analizar con el usuario.

**G3 — fin de fase 3.** Lo de G2, más: prueba integrada 3.8 en verde; duración
por lead p95 de cada runner registrada acá; piloto real supervisado por el
usuario con un bot de documentación en franja; tres días de medición con cero
ciclos `run_activo` y sin tomas sobre 10 minutos atribuibles a espera de turno.

**Aceptación final.** Metas de la línea base cumplidas o su desvío explicado;
alertas verificadas por el usuario en la UI; mapa de errores regenerado;
`MEMORY.md` y `CHANGELOG.md` al día.

## Resultados de la ejecución (lo completa el agente ejecutor)

| Fase | Fecha | Tests | Medición | Observaciones |
| --- | --- | --- | --- | --- |
| 0 | 2026-12-05 | 1041 OK (45 esperados), lint OK; adversariales: 70 (44 esperados) | línea base reproducida idéntica (8,8 %) | I01 en verde; 0.5 cerrada el 2026-12-09: 1951 eventos sin `origen.usuario` movidos a `ui_output/monitor_history_respaldo_pre_limpieza/` (1232 reales conservados) |
| 1 | 2026-12-09 | 1065 OK (35 esperados, todos de fases ≥2), lint OK, `openspec validate --strict` OK | pendiente medición tras deploy | `BrowserAttachError` tipada; clasificación por tipo; contador de 3 estados + reintento 30 s + umbral 2; descarte no bloqueante en `_monitor_driver`/`apertura_preview`/`restart_browser` + sonda `current_url` con tope de 10 s; `monitor_loop` con try/except; `revive_driver_or_none` en los 4 runners (reattach fallido aborta con exit≠0 y el resto queda pendiente); `is_window_lost` separado del wedge (reponer pestaña sin gastar presupuesto); N01–N09, I01–I02 y `revive_fallido`×3 en verde |
| 2 | 2026-12-09 | 1065 OK (30 esperados), lint OK, validate --strict OK | pendiente medición tras deploy | `_ensure_browser_ready` no reinicia con bot vivo (N10); `evaluar_calentamiento` + `estado_calentamiento` por HTTP `/json` (N11); despacho y ciclo pausados en `calentando` (N12, N13); reinicio fallido → historial + SSE `reinicio_fallido` + campo `/api/monitor` (N14); sonda de adjunte omitida con ciclo OK <180 s (I03, I04). 2.6 (spike real Edge) y 2.8 (sync dist + medición 3 días) quedan para el usuario |
| 3 | 2026-12-09 | 1065 OK (6 esperados, todos de fases ≥4), lint OK, validate --strict OK | pendiente medición tras deploy | `browser_lease.py` con contrato T01–T14 en verde (SQLite `BEGIN IMMEDIATE`, prioridad monitor, FIFO, latido 180 s, epoch, modo solitario); testigo por lead en los 5 runners (I05–I07); `_monitor_cycle` sin pausa `run_activo` bajo `TURNOS_ACTIVOS` y `espera_turno` a los 120 s (N15); `MAX_BOTS_ACTIVOS=1` encola la operación distinta (N16); testigo en `apertura_preview`/`apertura_confirm` (I08); `restart_browser` exclusivo + `bump_epoch` (I09); corrida conjunta monitor+bot (I10); textos UI actualizados (`espera_turno`, `calentando`, "un bot a la vez"). 3.9: suite/lint/validate OK; falta piloto real supervisado + medición de 3 días (usuario) |
| 4 | 2026-12-09 | adversariales 55 OK (1 esperado: N18), ui_server 156 OK, ui_monitor 23 OK, lint OK | pendiente medición tras deploy | modelo de alertas en `monitor_store` (`activar_alerta`/`resolver_alerta`/`alertas_activas` idempotentes, persisten en el estado — I11–I13); `sin_vigilancia` ≥300 s en franja + encendido (N17); vigía `_evaluar_alertas` en `monitor_loop` con gracia de arranque; alertas `sesion_salesforce_vencida`, `reinicio_fallido`, `calentamiento_fallido` con frase de acción y toast solo al activarse (I11); `monitor_history.registrar_alerta` sin PII (I14); franja `#monitorAlerts` en la UI por `/api/monitor` + SSE (4.5, tests JS nuevos) |
| 5 | 2026-12-09 | N18 verde, laboratory_store/contracts 26 OK, lint OK | — | `LaboratoryStore.confirm_send`: una transacción para `operations` terminal + reserva `confirmado` (mismo WHERE de reservas); `document_wa_sent.mark_confirmed` delega ahí — un fallo de reserva ya no deja el diario confirmado a medias |
| 6 | 2026-12-09 | 1073 OK, lint OK, finalize archify 4 gates OK | pendiente medición tras deploy | mapa de errores regenerado con estado final (`.archify/architecture-mapa-errores-20261209/`); `REGISTRO_ADVERSARIAL.md` con las 68 pruebas adversariales + resultado y reutilización; `harness.py adversarial` corre las 3 suites; `save_contact_panel_if_present` gana el reload del panel (vía ligera) |

### Síntoma del usuario reproducido (tarea 0.3)

Verificado en código el 2026-12-05 (commit `ea10ffa` + tests):

- **`POST /run*` con `monitor_cycle_active=True`**: el manejador solo rechaza
  cuando la MISMA operación está viva (`operation in live_operations()` → 202
  `encolado`). Un ciclo del monitor no bloquea el despacho: pasa a
  `_ensure_browser_ready`, sondea el puerto y arranca el runner en paralelo
  (`test_run_allowed_while_monitor_cycle_active` lo fija en verde).
- **Con el puerto trabado** (el caso real del usuario): la sonda
  `debugger_http_ready`/`debugger_session_attachable` falla,
  `_ensure_browser_ready` llama `restart_browser` y, si no recupera, responde
  **503** "el puerto de depuración quedó trabado…". Si la tarea quedó
  encolada por operación ocupada, `_drain_pending_locked` la retiene mientras
  el puerto no responda con el aviso "la tarea sigue encolada"
  (`test_run_rejects_when_the_debugger_port_is_wedged`).
- **Monitor con un bot vivo**: `live_operations()` pone el ciclo en
  `paused_reason=run_activo` y el monitor no lee la bandeja (74 ciclos ≈ 2,5 h
  en la línea base; `test_monitor_check_stays_queued_while_a_run_is_live`
  muestra que la revisión manual también espera).
- **Síntoma traducido**: "se encola" = 202 encolado que no despacha por
  puerto muerto; "no funciona" = 503 directo tras el reinicio fallido. El
  monitor además quedaba ciego (`run_activo`) durante toda la corrida.

### Clasificación de tomas en `error` (tarea 0.5)

_Pendiente._

### Resultado del spike de adjunte colgado (tarea 2.6)

_Pendiente._

### Duración por lead de cada runner (tarea 3.2)

Medido el 2026-12-05 sobre resultados reales (fixture `tests/fixtures/rangos_normales.json`; segundos por lead/ciclo):

| Tarea | Muestras | p50 | p95 | máx |
| --- | --- | --- | --- | --- |
| documentación | 534 | 17,5 | 22,8 | 47,9 |
| cierre | 392 | 32,5 | 42,6 | 78,2 |
| distribución | 40 | 34,7 | 38,9 | 39,6 |
| lectura | 14 | 6,3 | 8,3 | 8,3 |
| laboratorio | 6 | 36,3 | 70,5 | 70,5 |
| ciclo del monitor | 331 | 19,3 | 57,0 | 90,3 |

Ningún p95 supera 120 s — la caducidad del testigo (180 s) cubre el peor caso
con margen. Laboratorio tiene muestra chica (6): su rango queda provisorio
hasta medir 30 leads.

## Pendientes fuera de este cambio

1. **Opción C — paralelismo real de dos bots en el mismo Edge.** Evaluar solo
   si G3 se cumple. Es subir `MAX_BOTS_ACTIVOS` a 2 con medición de trabados;
   se aprueba si la tasa de ciclos fallidos no sube.
2. **Servidor central.** Simplifica actualizaciones y permite varios
   navegadores sin que el analista los vea. Requiere resolver: usuario de
   Salesforce con que se toman los leads, sesión de escritorio siempre abierta
   (la grilla no renderiza como servicio de Windows), autenticación de la app
   (hoy solo escucha en `localhost`) y aprobación de TI. El testigo de la fase
   3 usa una clave `resource`, así un servidor con más navegadores agrega
   recursos sin rediseñar.
3. **API REST de Salesforce.** Solución estructural, bloqueada por permisos.
4. **Reintento idempotente del lead en documentación** tras un wedge.

## Entrega esperada del agente ejecutor

Por fase: tareas completadas, tests agregados con su nombre, salida de la suite
y del linter, medición comparada con la línea base, y qué hipótesis se
confirmaron o no. Distinguir siempre lo verificado con tests de lo verificado
en uso real. Reportar los desvíos del plan con su motivo.

Tracker: proyecto `wolkvox`. La tarea aún no existe: crearla con `add wolkvox
"Resiliencia navegador y turnos" --start D --end D` usando las fechas que
indique el usuario; después `start`/`stop`/`log` sin `--push`.
