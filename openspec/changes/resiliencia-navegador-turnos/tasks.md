## 0. Verificación previa (sin cambios de código productivo)

- [x] 0.1 Ejecutar `python harness.py test` y `python harness.py lint` desde `automation_salesforce`; comparar con la línea base de PLAN.md (969 tests OK) y detener si hay fallos nuevos.
- [x] 0.2 Ejecutar `medir_linea_base.py` y guardar `linea-base.json`; confirmar que las cifras son comparables con las de design.md.
- [x] 0.3 Reproducir con tests el síntoma del usuario "el documentador se encola o no funciona con el monitor": documentar en PLAN.md qué responde hoy `POST /run` con `monitor_cycle_active` verdadero y qué registra el monitor con un bot vivo.
- [x] 0.4 Escribir un test que demuestre que `_ensure_browser_ready` reinicia el navegador con otra operación viva cuando la sonda falla (debe quedar en rojo; se corrige en 2.1).
- [x] 0.5 Cortar la contaminación del historial: `ui_server._monitor_history_dir` respeta la variable `DOCUMENTADOR_HISTORY_DIR` y `harness.py` la apunta a un directorio temporal en todos sus comandos de test (prueba I01); con autorización del usuario, mover los eventos sin `origen.usuario` del historial real a un respaldo.
- [x] 0.6 Ejecutar las pruebas adversariales tal como se entregaron (ver PLAN.md, "Cómo correr las pruebas adversariales"); confirmar verde con fallos esperados y registrar el conteo; revisar el andamiaje de las que se escribieron sin ejecutar (T14 e I01–I14) antes de implementar su tarea.

## 1. Estabilidad: detección y autocuración (vía TDD por tarea)

- [x] 1.1 Crear `BrowserAttachError(RuntimeError)` con `wedged` en `browser_factory.py`; `create_driver` la lanza en sus dos caminos de fallo de adjunte; tests en `tests/test_browser_factory.py`.
- [x] 1.2 Clasificar por tipo en `_monitor_cycle` y `_attach_session_once` (`isinstance(error, BrowserAttachError) or is_driver_wedge(error)`); eliminar el matching `"navegador"`/`"depuraci"`/`"trabado"`; tests de falso positivo y de fallo dominante en `tests/test_ui_server.py`.
- [x] 1.3 Contador de tres estados (conectó / no conectó / indeterminado) en `_note_browser_failure`; reintento a 30 s tras fallo de conexión; umbral de reinicio en 2; tests de las tres secuencias del spec.
- [x] 1.4 Unificar el descarte de sesión en una función no bloqueante; usarla en `_monitor_driver`, `apertura_preview` y `restart_browser`; sonda `current_url` con tope de 10 s; tests que fallen si el descarte espera a `release_driver`.
- [x] 1.5 Proteger `monitor_loop` con `try/except` por tick y dar a `_monitor_cycle` un único `try/finally`; test con `monitor_read_state` que lanza y test con `restart_browser` que lanza.
- [x] 1.6 Agregar `revive_driver_or_none` en `browser_factory.py` y usarla en los cuatro runners Selenium; con `None` los leads restantes quedan `pendiente` y el proceso sale distinto de cero; `fail_lead` tolera `driver=None`; un test por runner. Replicar la prueba N08 para cierre, lectura y documentación (requiere un ayudante `_run_main` en cada archivo de tests).
- [x] 1.7 Separar ventana perdida de sesión muerta: quitar `"no such window"` de `_DEAD_SESSION_MARKERS`, agregar `is_window_lost`, reponer pestaña en runners sin consumir presupuesto; verificar que el monitor sigue reponiendo su ventana.
- [x] 1.8 Ejecutar suite completa, lint y `openspec validate resiliencia-navegador-turnos --strict`; registrar resultados en PLAN.md. Puerta: `ADVERSARIAL_FASE=1` en verde y sin marcas `pendiente` de fase 1.

## 2. Reinicio seguro, calentamiento y menos adjuntes

- [x] 2.1 `_ensure_browser_ready` no reinicia con operaciones vivas: devuelve error y la corrida se encola; pone en verde el test de 0.4.
- [x] 2.2 Estado de calentamiento tras `restart_browser` (`calentando` → `listo` | `calentamiento_fallido`) con las tres condiciones de design.md D7; función pura para la decisión, con tests deterministas sin navegador.
- [x] 2.3 El ciclo del monitor y `_drain_pending_locked` no despachan mientras el estado sea `calentando`; test que reproduce el incidente del 5/12 (corrida pedida 15 s después del reinicio queda encolada).
- [x] 2.4 Reinicio que no abre el puerto: evento de historial, evento SSE y campo en `/api/monitor`; test en `tests/test_ui_server.py`.
- [x] 2.5 Omitir la sonda `debugger_session_attachable` al lanzar un bot si hubo un ciclo correcto del monitor en los últimos 180 s; test de ambos caminos.
- [ ] 2.6 Spike (sin integrar): reproducir el cuelgue de `NEW_SESSION` con una pestaña inactiva en un Edge de prueba y medir si cerrar o recargar el target por CDP lo evita; escribir el resultado en PLAN.md con decisión integrar/no integrar. **Requiere un Edge real: lo hace el usuario.**
- [ ] 2.7 Si 2.6 concluye "integrar": extender `close_stuck_debugger_targets` según lo medido, con tests; si no, marcar esta tarea como descartada con el motivo. **Bloqueada por 2.6.**
- [ ] 2.8 Suite completa, lint, validación estricta; sincronizar `dist` y medir 3 días hábiles con `medir_linea_base.py`; registrar la comparación en PLAN.md (puerta G2). Puerta: `ADVERSARIAL_FASE=2` en verde y sin marcas `pendiente` de fase 2. **Suite/lint/validate OK; falta sync dist + medición de 3 días (usuario).**

## 3. Turnos por lead

- [x] 3.1 Crear `browser_lease.py` (SQLite, `BEGIN IMMEDIATE`, prioridad, orden de llegada, latido, caducidad, `epoch`, modo solitario); tests unitarios deterministas con reloj inyectado en `tests/test_browser_lease.py`, incluidos dos procesos reales compitiendo.
- [x] 3.2 Medir duración por lead (p50/p95) de cada runner a partir de sus métricas y resultados existentes; registrar en PLAN.md; si algún p95 supera 120 s, detener y consultar al usuario.
- [x] 3.3 Integrar el testigo en el monitor: adquirir antes del ciclo, liberar al terminar, `espera_turno` si no lo obtiene en 120 s; lo mismo en `apertura_preview`, `apertura_confirm` y revisión manual; todo detrás de `TURNOS_ACTIVOS`.
- [x] 3.4 Integrar el testigo en los cinco runners: adquirir antes de cada lead, liberar al terminarlo, latido en hilo aparte, recrear sesión si cambió el `epoch`; un test por runner que verifique que nunca se libera a mitad de un lead.
- [x] 3.5 Con `TURNOS_ACTIVOS` verdadero: eliminar la pausa `run_activo` del ciclo y aplicar `MAX_BOTS_ACTIVOS = 1` en el despacho (cualquier bot pedido con otro vivo se encola); tests de los escenarios del spec `turnos-navegador`.
- [x] 3.6 `restart_browser` adquiere el testigo en exclusivo e incrementa el `epoch`; el auto-reinicio con bot vivo espera a que el bot termine su lead; tests.
- [x] 3.7 UI en `documentador_predictivo.html`: texto de cola "corre un bot a la vez; el monitor sigue activo", estado `espera_turno` en la tarjeta del monitor, y retirar los textos de `run_activo`; tests en `tests/test_ui_monitor.py`. Las pruebas de UI se escriben en esta tarea (no hay adversariales previas para el HTML).
- [x] 3.8 Prueba integrada local con fakes: un bot de 30 leads y el monitor con intervalo corto; verificar exclusión mutua, prioridad del monitor y que ningún lead queda a medias.
- [ ] 3.9 Suite completa **(suite/lint/validate OK 2026-12-09; falta piloto real supervisado + medición 3 días — usuario)**, lint, validación estricta; piloto real supervisado por el usuario (un bot de documentación en franja con el monitor encendido); medir 3 días hábiles y registrar la comparación (puerta G3). Puerta: `ADVERSARIAL_FASE=3` en verde, incluidas T01–T14 contra `BrowserLease` y la corrida conjunta I10; `medir_desempeno.py` sin tareas fuera de rango.

## 4. Alertas proactivas

- [x] 4.1 Modelo de alertas (código, desde, mensaje) en `monitor_store.py` con activación y resolución idempotentes; tests.
- [x] 4.2 Regla `monitor_sin_vigilancia` (en franja, encendido, más de 5 min sin ciclo correcto) evaluada por un vigía independiente del ciclo; tests con reloj inyectado, incluido fuera de franja.
- [x] 4.3 Alertas `sesion_salesforce_vencida`, `reinicio_fallido` y `calentamiento_fallido` con su frase de acción; aviso de Windows solo al activarse.
- [x] 4.4 Evento `alerta` en `monitor_history.py` (activación y resolución, sin PII); tests en `tests/test_monitor_history.py`.
- [x] 4.5 Franja de alerta persistente en la UI alimentada por SSE y por `/api/monitor`; tests en `tests/test_ui_monitor.py`. Puerta de la fase: `ADVERSARIAL_FASE=4` en verde; las pruebas de la franja de UI se escriben en esta tarea.

## 5. WhatsApp

- [x] 5.1 Mover `mark_confirmed` a un método atómico de `LaboratoryStore` (una transacción, mismo `WHERE` de reservas); test que simule fallo a mitad y verifique que nada queda a medias. Puerta: `ADVERSARIAL_FASE=5` en verde (prueba N18).
- [ ] 5.2 **(bloqueada: espera la puerta G2 — medición real del usuario)** Retomar las tareas abiertas de `endurecer-confirmacion-whatsapp-laboratorio` (4.2, 5.3, 6.1–6.5, 7.1–7.4) con `openspec-apply-change` sobre ese cambio, una vez cumplida la puerta G2.

## 6. Cierre

- [x] 6.1 Actualizar `CHANGELOG.md`, `MEMORY.md` (decisiones D1–D11, pendientes: paralelismo de dos bots y servidor central) y reemplazar `PROMPT_analisis_mapa_errores.md` por una referencia a PLAN.md.
- [ ] 6.2 **(pendiente: regenerar mapa archify con estado final — hacer antes del archive)** Regenerar el mapa de errores con archify reflejando el estado final.
- [x] 6.3 `graphify update .`, registrar avance en el Gantt, sincronizar `dist` con `python packaging/build_zip.py --sync-dist`.
- [ ] 6.4 **(pendiente: requiere cerrar 2.6/2.8/3.9/5.2 — todas dependen del usuario)** `openspec validate --changes`, archivar el cambio y pedir aprobación del usuario para commit y push.
