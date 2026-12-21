# Historial de versiones

La versión vigente es la constante `APP_VERSION` de `documentador_predictivo.html`
(única fuente). `ui_server.py` la expone en `GET /status` como `version`.

Esquema: [SemVer](https://semver.org/lang/es/) — `MAYOR.MENOR.PARCHE`.

- **MAYOR**: cambios que rompen compatibilidad (formato de cola, resultados, snapshots).
- **MENOR**: funcionalidad nueva compatible.
- **PARCHE**: correcciones de defectos.

Cada versión liberada lleva un tag de Git `v<versión>`.

Los cambios hechos por la vía **TDD** (Fase 0.5 de `AGENTS.md`) se registran
acá en `[Sin publicar]` — sin artefactos OpenSpec — nombrando el test que
queda como regla permanente (no se borra ni se debilita sin autorización).

## [Sin publicar]

### Corregido — Laboratorio: la tabla de resultados quedaba vacía tras F5 y la vista decía "finalizada" con la corrida viva

- **Bug hallado en la verificación in-situ** (21-dic): la tabla iteraba
  `labRows` — la campaña Excel que vive solo en memoria/localStorage del
  cliente. Tras F5 (o en otro perfil) quedaba en `[]` y la tabla dibujaba
  0 filas aunque el servidor tuviera 100+ leads procesados.
- `labResultLines(entries)` nuevo: con campaña conserva el orden del
  Excel y una línea por motor; sin campaña cada resultado es una línea —
  el selector de corridas históricas también queda usable sin la BD.
- `labRunning` solo se encendía por el evento SSE `iniciado` — sin replay
  tras F5 quedaba `false`: la vista decía "Ejecución finalizada" con la
  corrida en curso y el botón Detener muerto. `loadLabResults` ahora
  sincroniza con `bot_running` del servidor: re-arma flag, polling y
  botones; solo apaga si tampoco hay `latest_run` en curso (una corrida
  zombie con registro `en_curso` se muestra como trabada, no como
  finalizada).
- Reglas permanentes: `test_ui_monitor` sección 16e (`labResultLines`:
  líneas desde resultados sin campaña, orden Excel con campaña, una
  línea por motor, excluidas no dibujan).
- Dist sincronizado en caliente: el fix sirve en prod con F5.

### Corregido — Monitor/apertura: "no se pudo conectar al navegador" por pestañas congeladas (resiliencia-navegador-bandeja)

- El preview de "Recoger QUALIF fuera de horario" y las lecturas del monitor
  fallaban intermitentes con 502 "no se pudo conectar al navegador
  persistente (60 s)". Causa raíz reproducida en vivo: el navegador
  dedicado congela o descarta el renderer de pestañas en segundo plano
  (presión de RAM, Edge 159) y una pestaña así cuelga cualquier comando
  CDP — el `Runtime.enable` de NEW_SESSION incluido. La cadena completa:
  attach OK → reporte carga → lectura muere en `execute_script` (120 s) →
  el reintento de attach espera a la sesión moribunda → 502, y el error
  real del primer intento se tragaba sin loguear.
- `browser_factory.probe_debugger_targets` + `close_unresponsive_debugger_targets`:
  antes de cada attach se sondea cada pestaña con `Runtime.evaluate` vía
  sesión CDP plana (sin robar foco) y se cierran las que no responden en
  8 s. Con cero pestañas `page` se abre `about:blank` (NEW_SESSION también
  esperaba indefinido ahí).
- `report_reader.ensure_report_tab_responsive`: antes del barrido del
  reporte activa la pestaña (`Page.bringToFront` sobre el target de la
  sesión — solo la ventana del monitor) y la sondea con el timeout del
  transporte bajado a 10 s; si no responde recarga una vez y si tampoco,
  aborta con `ReportTabFrozenError` (clasifica `navegador_trabado` en el
  ciclo). Corre dentro de `read_bandeja_leads`: cubre monitor y apertura.
- `browser_factory.kill_driver_process`: el descarte de sesión wedgeada
  mata el PID de `msedgedriver` de forma sincrónica — `quit()` sobre la
  sesión muerta tardaba el timeout entero y el driver huérfano bloqueaba
  attaches posteriores. `_drop_monitor_driver_async` lo usa; el restart
  ya mataba todos con `taskkill /IM`.
- `apertura_preview`: el error del intento 1 ahora se loguea (`[apertura]
  preview intento 1 falló`) y viaja en el mensaje del 502
  (`... (intento 1: ReadTimeoutError ...)`), en vez del engañoso
  "navegador trabado" a secas.
- Flags anti-freeze: `msSleepingTabs`/`msEfficiencyMode` ya estaban
  deshabilitados; no existe flag estable en Edge 159 para el descarte por
  presión de RAM — la mitigación es sonda + activación + cierre.
- `requirements.txt`: `websocket-client==1.9.2` declarado (era dependencia
  implícita de `background_eval`).
- Tests: `tests/test_resiliencia_navegador.py` (13 casos: sonda, cierre
  selectivo, página mínima, kill por PID, activación/recarga/aborto,
  descarte sincrónico). Suite completa: 1177 tests en verde.

### Corregido — Layout: la página se estiraba y cortaba en pantallas angostas

- `.container` declaraba solo `max-width`/`margin: 0 auto`: como flex item
  del `body` (`display:flex`), el margen `auto` desactiva
  `align-items: stretch` y el contenedor se medía a `max-content`. La tabla
  de leads del monitor (~1600px con sus 18 columnas) estiraba toda la
  página y aparecía scroll horizontal de documento en pantallas <~1600px
  (la notebook se veía cortada). Se agregó `width: 100%` al `.container`:
  el ancho vuelve a ser el del viewport y la tabla sigue scrolleando dentro
  de `.monitor-table-wrap`, como fue diseñado. Verificado con Selenium
  headless a 900/1366/1920px. Regla permanente:
  `tests.test_ui_layout`.

### Agregado — Laboratorio: corridas históricas y ejes doc/envío/evidencia separados

- **Selector de corrida** en Resultados del Laboratorio: la lista sale de
  `/api/laboratorio/status` (`recent_runs`) y cada corrida se consulta con
  `/api/laboratorio/results?run_id=…` (los resultados históricos nunca se
  pisan entre corridas).
- **Ejes separados**: la tabla muestra `Doc.`/`Envío`/`Evidencia` por lead
  desde el journal (una operación documentada no afirma envío ni entrega).
- **Intento calculado ≠ documentación escrita**: la línea de intento solo
  aparece sin marca cuando `doc_status=confirmada` (o `documentado_enviado`
  legado); en cualquier otro caso se muestra como `Previsto: <línea>`.
- La API de resultados por corrida viaja con evidencia resumida
  (`outcome`/`reason`); los eventos crudos del toast no salen del servidor.

### Corregido — Matriz fixture del laboratorio: estímulos que faltaban y flakiness del harness

- **Nuevos casos vivos** (A02/A10/A11): toast efímero que desaparece
  (`fade`), botón `disabled`/`aria-disabled`, botón cubierto por overlay
  del documento (`cubierto`, cero clics con `__fixtureClicks`), botón
  oculto (`sin_boton`) y pestaña del laboratorio cerrada por el usuario
  (bloquea, sin fallback).
- **Flakiness del harness corregida**: el daemon agent-browser recordaba
  labels de corridas previas (sesión única `lab-fixture-<puerto>`);
  `driver.get` a mismo path con hash distinto no recargaba (query
  `?r=<ts>`); el primer `armed` salía en falso sobre Edge frío
  (calentamiento en `setUpClass`); `sleep(1)` → espera de `readyState`.

### Corregido — El cierre de tabs clickeaba la primera del DOM, no la activa

- **Bug hallado en la prueba in-situ** (Edge real, consola Service Cloud):
  `CONSOLE_TAB_CLOSE_SCRIPT` buscaba closers sueltos y chequeaba
  `ancestors(closer).some(isActiveConsoleTab)` — pero contenedores
  compartidos como `SECTION.tabContent.active` también son "activos",
  así que el primer closer en orden DOM ganaba: cerró la bandeja
  "LEADS ARG" y dejó la ficha del lead abierta.
- **Fix**: la tab se elige antes de buscar el closer — se filtran los
  `li.oneConsoleTabItem` activos (clase `slds-is-active`/`active` +
  `aria-selected` propio o descendiente), se prefiere nivel workspace
  (`context-bar__item`) sobre subtab y el `aria-selected` real; el
  closer se busca **dentro** de esa tab vía `collect`. Sin closer dentro
  devuelve `sin_cierre`.
- Regla permanente: `test_ct01` reescrito al nuevo contrato +
  `test_ct11_la_primera_tab_del_dom_no_es_la_activa` (réplica del bug).
- Re-verificación in-situ pendiente: la sesión de Salesforce del bot
  venció durante la prueba (el target quedó en Login).

### Cambiado — El presupuesto del toast de envío baja de 45s a 15s

- La latencia real medida del toast de Salesforce es 1.8s–11.3s; esperar
  45s solo se agotaba en fallos reales (~30s quemados por lead). Antes,
  15s cortaba envíos válidos — hoy la escalera de confirmación
  (Relacionado → recarga → reintento) revalida lo que el toast no alcance,
  así que el presupuesto corto es seguro.
- Regla permanente:
  `tests.test_run_laboratory_queue.SendRetryLadderTests.test_presupuesto_toast_no_supera_15s`.

### Corregido — Wedge en cascada: un attach colgado mataba los drivers de las sesiones sanas

- **Causa raíz**: `_kill_orphaned_driver_processes` ejecutaba
  `taskkill /IM msedgedriver.exe /F` — mataba TODOS los drivers Chromium
  de la máquina cuando UNA creación de sesión colgaba. La matanza incluía
  el driver de la sesión viva del monitor y los de attaches ajenos en
  vuelo (fallaban con WinError 10054) — cada wedge tumbaba monitor,
  apertura y distribución juntos (18-dic, cascada repetida).
- **Fix**: snapshot de PIDs de drivers hijos del proceso antes del attach
  (`_driver_child_pids` vía `Get-CimInstance`); al timeout solo se mata
  `taskkill /PID <pid> /T /F` de los drivers nuevos de ese attach. El
  constructor que devuelve DESPUÉS del timeout hace `quit()` de su propia
  sesión tardía (flag `abandoned`) — sin ella nacía un driver huérfano
  invisible para el kill (caso adversarial).
- **Regla permanente**: `tests/test_browser_factory.py` —
  `test_kill_orphaned_solo_mata_el_driver_huerfano`,
  `test_kill_orphaned_mata_todos_los_huerfanos_y_respeta_ajenos`,
  `test_driver_tardio_cierra_su_propia_sesion_al_abandonarla` y
  `test_sin_drivers_nuevos_no_se_invoca_taskkill`.

### Corregido — El cierre de franja garantiza un scan de drenaje aunque la gracia venza

- **Causa raíz del lead huérfano del 17-dic** (`00QbD00000zJsKxUAK`,
  ingresó 11:55 con franja AR hasta 11:59): la ventana de gracia
  post-cierre era por tiempo (~`MONITOR_INTERVAL_SECONDS`) y el único
  ciclo que la cubría se trabó 10 min en una sesión WebDriver muerta
  (`MaxRetryError`). Al fallar, la gracia ya había vencido →
  `fuera_de_horario` sin ningún scan posterior → el lead nunca apareció
  ni como `detectado`.
- La gracia pasa de ventana por tiempo a **obligación por evento**:
  `drenajes_pendientes` persistido en `monitor_state.json`
  (`{code: {franja_end, fecha, hecho}}`). Al cerrar una franja de una
  bandeja habilitada sin scan posterior, queda marcada y el próximo tick
  corre un ciclo de drenaje — sobrevive ciclos fallidos y reinicios del
  servidor. El `bandeja_scan` completado la consume (`hecho`); una franja
  nueva de la misma bandeja la limpia. Un scan post-cierre en ciclo
  normal también registra el hecho — no hay drenaje redundante.
- El drenaje es un `run_cycle` normal (cobertura por ingreso REQ-817,
  `retry_pending_panel_saves`, `solo_listar` respetado); el evento
  `cycle` del historial lleva `drenaje: true`.
- Reglas permanentes: `tests.test_ui_server.DrenajePostCierreTests`
  (6 casos: corre fuera de gracia, el ciclo trabado no lo consume, corre
  una sola vez, sobrevive reinicio, franja nueva limpia, lectura en
  `solo_listar`). `test_tick_pauses_outside_schedule` se reancló a
  "franja de otra bandeja" — antes forzaba pausa con una franja cerrada
  hoy, que ahora implica drenaje.
- Cambio OpenSpec: `drenaje-post-cierre-franja`.

### Agregado — Botón global "⏹ Detener" para cortar cualquier operación

- Nuevo endpoint `POST /api/operations/stop {operation}`: kill directo del
  árbol del runner (`taskkill /T /F`), limpieza de sus encoladas en
  `pending_operations`, release del titular `op-<pid>` en el testigo sin
  esperar el TTL y broadcast SSE `operation/detenido`. `apertura` corre
  en hilo (sin proceso): se detiene con un `threading.Event` cooperativo
  chequeado entre leads.
- Botón único en el header de `documentador_predictivo.html`, visible en
  todas las secciones mientras `/status` reporte algo corriendo o
  encolado; `confirm()` nativo antes de matar. Los resultados por lead ya
  persistidos se conservan; solo se pierde el lead en vuelo.
- Cambio OpenSpec: `boton-detener-operaciones`.

### Corregido — Envíos WhatsApp del laboratorio muertos en silencio con la ventana oculta

- **Causa raíz**: Windows/Edge marca una ventana totalmente cubierta como
  ocluida y le congela el repintado — con la pestaña sin renderizar, el
  clic en "Send To Whatsapp" no disparaba NADA (corrida 17-dic: 15/25
  leads en `documentado_wa_no_confirmado`, ~80s cada uno, que solo
  fallaban cuando nadie miraba la ventana del bot). El navegador dedicado
  ya traía flags anti-suspensión; faltaba `CalculateNativeWinOcclusion`,
  que se agrega a `launch_persistent_browser`.
- **Escalera de confirmación** en `send_for_lead` (antes se cortaba en
  toast → Relacionado): si ambos fallan, la página se recarga y se relee
  Relacionado — la lista podía estar congelada desde antes del envío, y
  solo esa doble ausencia prueba que el mensaje no salió. Recién ahí se
  reintenta el envío UNA vez (rearmado + reserva + reclic + confirmación
  completa); `indeterminado`, `sin_tab` o error de recarga jamás habilitan
  el reenvío, y el reintento revalida la identidad del registro antes de
  clicar — nunca un envío en la ficha equivocada ni un tercer clic.
- Reglas permanentes: `tests.test_run_laboratory_queue.SendRetryLadderTests`,
  `tests.test_browser_factory.BrowserFactoryTests.test_launch_persistent_browser_disables_window_occlusion`
  y `tests.test_adversarial_navegador.LaboratorioEnvioAdversarialTests`.

### Corregido — La distribución ya no deja una tab de consola abierta por lead

- **Cada `open_record` abría una workspace tab nueva y nadie la cerraba**:
  la corrida del 17-dic terminó con ~15 tabs viejas y el panel CTI "Contact
  Client" montó su contenido en pestañas en segundo plano sin Save
  (`panel_otra_tab_sin_save`, `sin_panel` en 11/38 leads — el barrido
  diferido no recuperó ninguno porque el contexto del pickup ya no existía).
  Ahora `distribute_one_lead`, `simulate_one_lead` y el barrido diferido
  cierran la tab de la ficha al terminar (`close_console_tab`): clic en la
  "x" de la workspace tab activa —nunca en tabsets internos como
  Detalles/Relacionado, que no tienen cierre— y acepta el diálogo de
  "cambios sin guardar" si Salesforce lo muestra. Si `open_record` falló,
  no se cierra nada (la tab activa podría ser otra cosa).
- **El cierre nunca propaga**: corre desde `finally` y una acción cosmética
  no puede matar la corrida ni pisar el resultado del lead.
- Reglas permanentes: `tests.test_lead_monitor.ConsoleTabCloseTests`, los
  casos de cierre en `tests.test_run_distribucion_queue.RunMainGuardTests`
  y `tests.test_adversarial_navegador.CierreDeTabsAdversarialTests`
  (ct01–ct10: "x" ajena, tab inactiva, "Cancelar" del diálogo, excepciones
  hostiles y cierre por lead aunque el procesamiento explote).

### Agregado — Selección masiva en la tabla de Distribuir

- Botones "Seleccionar todos" / "Quitar selección" + contador
  "N seleccionados" sobre la vista previa, mismo patrón que Laboratorio.
  Cierra el pozo que dejaba `calcularReparto()`: las filas destildadas al
  calcular quedan `include=false` persistidas en localStorage y sin estos
  botones había que re-marcar fila por fila (38 leads el 17-dic).
- Respeta filas excluidas (sin Lead ID válido) — no se pueden tildar.
- Test-regla permanente: checks `distSelectAll conectado`,
  `seleccionar todos marca las válidas`, `quitar selección destilda todas`
  y contador en `tests.test_ui_monitor.UiMonitorViewTests.test_monitor_view_scenario`.

### Corregido — Conexión del testigo filtrada si el init fallaba tras conectar

- `BrowserLease.__init__`: si un `PRAGMA` o el `executescript` del schema
  lanzaba **después** de `sqlite3.connect` (p. ej. `database is locked`
  bajo concurrencia), el `except` pisaba `_conn` a `None` sin cerrarla —
  la conexión quedaba abierta para siempre y el archivo del testigo seguía
  tomado. Ahora el `except` cierra la conexión antes de degradar a modo
  solitario. Era además la raíz del flake de `test_i10` (PermissionError
  al borrar el temporal en Windows).
- Test-regla permanente:
  `test_t15_un_init_que_falla_tras_conectar_cierra_la_conexion` en
  `tests.test_adversarial_turnos.TestigoProduccionContratoTests`.

### Corregido — Una apertura fallida bloqueaba el monitor y los turnos para siempre

- **`apertura_confirm`**: si el navegador no se dejaba adjuntar (o el lote no
  se podía crear), el `finally` leía `testigo` sin asignar → `UnboundLocalError`
  y `monitor_cycle_active` quedaba clavado en `True`: todos los runners
  pausados como `run_activo` hasta reiniciar la app. Ahora `testigo` se
  inicializa antes del `try` y el `finally` lo libera solo si existe.
- **`apertura_preview`**: `acquire_wait`/`open_lease` corrían antes del `try`
  que libera `cycle_lock`; una excepción ahí (lease SQLite ocupado) dejaba el
  lock tomado para siempre → preview, confirm y ciclo del monitor
  congelados. Ahora la adquisición ocurre dentro del `try/finally`.
- Tests-regla permanentes (adversariales, "nada bloquea"):
  `test_i15_el_adjunte_roto_del_confirm_no_clava_la_pausa_global`,
  `test_i16_un_lote_que_no_se_puede_crear_tampoco_clava_la_pausa` y
  `test_i17_un_acquire_que_falla_en_preview_libera_el_lock_de_ciclo` en
  `tests.test_adversarial_integracion.AislamientoAdversarialTests`.

### Agregado — Descripción de cada sección en el dashboard

- Las pestañas del dashboard (Documentación, Distribución, Apertura, Lectura,
  Monitor) ahora muestran un bloque explicativo con qué datos lista la
  sección y de dónde salen — incluido el aviso de que Lectura es solo
  lectura y no suma a Beneficio por tarea. Se ve tanto con resultados como
  en el estado vacío, que ya no queda mudo.
- Test-regla permanente: checks `apertura explica el origen de sus leads`,
  `apertura indica dónde se corre`, `lectura explica la verificación de
  intentos` y `las secciones productivas tienen su texto` en
  `tests.test_ui_monitor.UiMonitorViewTests.test_monitor_view_scenario`.

### Corregido — El aviso "Se asignó un lead" nunca llegaba

- **El banner y el beep de la toma eran código muerto desde octubre**: el
  servidor broadcast los resultados con `{"type": "monitor", **event}`,
  pero el `type: "lead_result"` propio del evento pisa al literal — y el
  cliente descartaba todo lo que no fuera `type === "monitor"` antes de
  mirar `status`. El `tomado` nunca llegaba al `monitorBeep()` ni al
  `showMonitorBanner` (observado el 15-dic). Los tests de cada lado
  pasaban por separado: el de servidor verifica el `lead_result` del
  broadcast, el de UI simulaba la llegada con `type: "monitor"`. Ahora el
  handler SSE acepta `lead_result` con `status: "tomado"` → beep + banner
  (el toast de Windows no se veía afectado: es un camino aparte).
- Test-regla permanente: checks `beep al asignar (lead_result)` y
  `banner visible al asignar (lead_result)` en
  `tests.test_ui_monitor.UiMonitorViewTests.test_monitor_view_scenario`.

### Corregido — El auto-reinicio del monitor ya no se bloquea a sí mismo

- **Deadlock del turno `monitor`**: `_note_browser_failure` corría dentro
  del `except` del ciclo, antes de que el `finally` liberara el turno
  `monitor` del testigo. Al llegar al umbral de fallos disparaba
  `restart_browser`, que hace `acquire_forever("reinicio")` y espera a que
  el titular `monitor` libere — pero el titular era el mismo hilo del
  ciclo: se bloqueaba para siempre (observado el 16-dic: `holder='monitor'`
  con latido congelado y `waiters=['reinicio']` eternos, monitor muerto en
  `monitor_cycle: true`). Ahora el conteo/reinicio se difiere a un flag
  `reinicio_pendiente` que se dispara después de liberar el turno.
- Test-regla permanente:
  `MonitorTickTests.test_auto_restart_fires_after_monitor_turn_released`.

## [1.7.1] — 2026-12-15

### Corregido — La lista de distribuidos ya no se borra si la corrida ni arranca

- **El resultado activo se borraba al encolar, no al correr**: `/run-distribucion`
  y `/run-laboratorio` eliminaban el `*.resultado.json*` activo antes de
  lanzar el runner. Caso real del 14-dic: la re-corrida murió en
  `create_driver` (puerto de depuración wedged, 60 s sin respuesta) y la UI
  quedó vacía pese a tener 155 leads archivados. Ahora el truncado vive
  dentro de `run_distribucion_queue.main()` y `run_laboratory_queue.run_queue()`
  — tras validar la cola, antes del loop — así una corrida que ni arranca
  deja la lista anterior intacta.
- **Fallback al último resultado congelado**: `_read_api_file` sirve el
  `distribucion_*.resultado.json` / `laboratorio_*.resultado.jsonl` más nuevo
  cuando el activo falta y `live_operations()` no muestra corrida viva —
  la tabla vuelve sola al refrescar aunque algo más borre el activo.
- Reglas permanentes: `tests.test_run_distribucion_queue.RunMainGuardTests`
  (unlink dentro de `main` + barrido diferido) y los casos de fallback en
  `tests.test_ui_distribucion`.

### Corregido — El testigo del navegador ya no cae a "modo solitario" por SQLite

- **La conexión del lease se creaba en un hilo y se usaba en otro**: SQLite
  rechazaba el uso cruzado (`SQLite objects created in a thread can only be
  used in that same thread`) y el testigo corría sin exclusión real — justo
  el escenario para el que existe. La conexión ahora se abre con
  `check_same_thread=False` y se serializa con un `threading.Lock`.
- Regla permanente: `tests.test_browser_lease` (cobertura del lease).

### Cambiado — El Save del panel no frena más la distribución en lote

- **Ventana corta por lead + barrido diferido**: `distribute_one_lead` llamaba
  `save_contact_panel_if_present` con la ventana completa del pickup (~15 s +
  recarga + 4 s); los leads con `panel:sin_panel` pagaban 40-60 s cada uno
  (7-21 min por corrida, la mitad del tiempo total). Ahora la vía de lote usa
  una ventana corta y marca `panel_pendiente` en el resultado; al terminar la
  corrida un barrido en el `finally` de `main()` reabre esos leads y reintenta
  el Save con la ventana completa — éxito limpia el `detalle`, fracaso deja
  "revisar Save manual".
- Reglas permanentes: `tests.test_run_distribucion_queue.RunMainGuardTests` y
  los casos de parámetros del panel en `tests.test_lead_monitor`.

### Corregido — Un `driver.get` wedgeado ya no cuelga la corrida para siempre

- **Toda sesión nueva sale con tope de carga de página**: `create_driver`
  aplica `set_page_load_timeout` (`PAGE_LOAD_TIMEOUT_SECONDS = 120`, o el
  `page_load_seconds` que pida el llamador). Antes Selenium lo dejaba
  infinito: al cerrarse la pestaña o wedged el target, la navegación
  inicial del runner quedaba bloqueada en el socket (0 CPU, sin excepción)
  y el lote entero se veía "trabado" — casos reales del 12/14 con
  distribución. Con el tope, el cuelgue llega como `TimeoutException` y el
  flujo de wedge/revive existente lo maneja.
- Reglas permanentes:
  `tests.test_browser_factory.BrowserFactoryTests
  .test_create_driver_setea_tope_de_carga_de_pagina` y
  `.test_create_driver_acepta_tope_de_carga_personalizado`.

### Cambiado — Tabla "Leads detectados" con tope de ancho por columna

- **El tope único de 170px cortaba igual todas las columnas**: correos,
  "Otra información" y el resultado (badge + destinatario) se truncaban
  aunque sobrara espacio en las columnas cortas de al lado. Ahora cada
  columna tiene su tope (`MONITOR_COL_MAXW`): amplio en `email` (230px),
  `otra_informacion` (260px) y `resultado` (280px); contenido en `num`,
  `bandeja`, `hace`, `telefono` y `lead_id`. El ancho manual con la
  agarradera sigue teniendo prioridad sobre el tope.
- **Los encabezados envuelven en dos líneas**: `white-space: normal` en
  `th` — "Correo electrónico", "Teléfono móvil" y "Fecha creación" ya no
  obligan a la columna a medir el ancho del título entero.
- Reglas permanentes: checks de tope por columna y prioridad del ancho
  manual en `tests.test_ui_monitor.UiMonitorViewTests.test_monitor_view_scenario`,
  y `test_monitor_table_headers_wrap_to_free_column_space` (markup/CSS).

### Corregido — Tests de `reassign_owner` quedaron rojos tras el fix del modal

- **El commit "Modal Cambiar propietario" (`0be4b63`) dejó 10 tests en
  rojo**: los mocks no contemplaban la lectura temprana del propietario
  (salida rápida `ya_asignado`) ni el nuevo `OWNER_DIALOG_ERROR_SCRIPT`.
  Se actualizan los mocks de `ReassignOwnerTests`: `read_record_owner`
  devuelve primero un propietario viejo y luego el destino; los
  `responses` incluyen `OWNER_DIALOG_ERROR_SCRIPT: None`; y el iterador
  de confirmaciones cubre el `dismiss` que ahora corre tras el éxito.
- Sin cambios productivos — solo mocks de tests (`tests.test_lead_monitor`).

## [1.7.0] — 2026-12-12

### Cambiado — Fila de la cola de documentación en grilla de columnas fijas

- **La línea principal deja de depender del largo del nombre**: pasa de
  flex a grilla con columnas fijas — nombre (trunca con `…` y tooltip),
  ID, intentos pendientes, tiempo, estado y acciones quedan siempre en la
  misma posición entre filas. El badge de estado va antes de los botones
  y `cerrado` cae en su columna, debajo de `guardado`.
- **Botones ghost**: "Abrir en Salesforce" → `Abrir ↗` y "Quitar" en
  variante `ghost`/`danger` con hover, agrupados en contenedor de ancho
  fijo — no se corren cuando falta "Quitar".
- **Responsive**: bajo ~680px los intentos bajan a una segunda línea sin
  romper la alineación (notebook 13" sin monitor).
- Bonus: el nombre del lead ahora se escapa con `escapeHTML` (antes se
  insertaba crudo). Regla permanente:
  `tests.test_ui_queue.UiQueueRowTests.test_queue_row_scenario`.

### Agregado — Reintento diferido del Save del panel (cambio `reintento-save-panel-diferido`)

- **Leads `tomado` con el panel "Contact Client" sin guardar se reintentan
  solos en ciclos siguientes**: cuando el adaptador CTI monta el cuerpo del
  panel después de la ventana de ~50 s del pickup (5 casos el 9-dic, ~23 %
  de las tomas), el lead quedaba `tomado` con `finalizacion` `sin_panel` y
  nadie volvía a mirarlo. Ahora el resultado persiste `panel_pendiente`
  (+ contador y marca de primera vista) y `run_cycle` llama al nuevo
  `retry_pending_panel_saves` al inicio de cada ciclo: reabre la ficha con
  `open_record` y reintenta `save_contact_panel_if_present` (sin recarga,
  sin clic a ciegas, nunca en modo prueba `solo_listar`), acotado a
  5 intentos / 15 min
  (`PANEL_RETRY_MAX`, `PANEL_RETRY_WINDOW_SECONDS`). Éxito →
  `finalizacion: panel_guardado_diferido` con la marca de toma
  re-verificada; cota agotada → se limpia el pendiente y la fila muestra
  "⚠ revisar Save manual" con el `finalize_diag` en el tooltip.
- **Badge "Save pendiente" en la vista Monitor**: las filas `tomado` con
  `panel_pendiente` muestran el badge con `panel_reintentos` en el tooltip
  (`documentador_predictivo.html`).
- Reglas permanentes: `tests.test_lead_monitor.RetryPendingPanelSavesTests`
  (9 tests) y el bloque "Save pendiente" de
  `tests.test_ui_monitor.UiMonitorViewTests.test_monitor_view_scenario`.

### Corregido — Fixes del review post-cierre dual (in situ CO/MX verificado)

- **`find_field_text` duplicada divergía**: `lead_closure` tenía su propia
  copia que no quitaba el label del lápiz ("Modificar <campo>"), así que
  `read_closure_state` podía leer el valor con ese sufijo pegado. Ahora
  delega en `comment_reader.find_field_text` — una sola implementación.
  Regla permanente:
  `tests.test_lead_closure.FieldTextDelegationTests.test_delegates_to_comment_reader_pipeline`.
- **`run_activo` desmapeado en la tarjeta del monitor**: el motivo legado
  (estado persistido pre-turnos o el modo sin turnos) no estaba en
  `MONITOR_PAUSE_LABELS`/`MONITOR_WAIT_REASONS` y la tarjeta mostraba
  "Monitor ACTIVO" estando pausada. Vuelve a ambos mapas como red de
  seguridad. Reglas permanentes: checks `espera run_activo legado` y
  `run_activo legado no dice ACTIVO` en
  `tests.test_ui_monitor.UiMonitorViewTests.test_monitor_view_scenario`.

### Corregido — Modal "Cambiar propietario" quedaba abierto en Distribuir Leads

- **El rechazo inline de Salesforce dejaba el diálogo tapando la ficha**:
  tras el clic de confirmar, si Salesforce rechaza el cambio (banner
  "Jose Manuel de la Colina ya posee este registro") el diálogo queda
  abierto — el lead siguiente no encontraba el panel Save
  (`panel:sin_panel — revisar Save manual`). Ahora la verificación
  post-confirmar revisa el error inline del modal
  (`OWNER_DIALOG_ERROR_SCRIPT` / `_owner_dialog_error`), cierra el diálogo
  y relee el propietario: si quedó a nombre del destino → `reasignado`;
  si no → `reasignacion_error:rechazado`. El dismiss también corre al
  confirmar con éxito y al agotar la ventana de verificación — el modal
  nunca queda abierto al salir.
- **Salida rápida `ya_asignado`**: si el propietario ya es el destino
  antes de tocar nada (Pick Up que ya asignó a la misma persona), no se
  abre el diálogo — evita el rechazo "ya posee este registro" de raíz.
- Reglas permanentes:
  `tests.test_lead_monitor.ReassignOwnerDialogTests` (4 tests).

### Corregido — Toast real de Windows disparado por un test

- **`test_n07` corría el `monitor_loop` real y `_evaluar_alertas` disparaba
  `windows_toast` sin mock**: con `browser_started_monotonic` viejo la sonda
  da `calentamiento_fallido` siempre → toast "el navegador no terminó de
  cargar" en la PC durante la corrida. `_monitor_aislado` ahora mockea
  `windows_toast` para todos los tests del loop.

### Corregido — Tarjeta del monitor con pausa vieja durante el ciclo

- **"Fuera de horario" persistía mientras el ciclo ya corría**: la pausa se
  limpiaba solo al terminar el ciclo, así que tras el inicio de una franja
  la tarjeta seguía mostrando el motivo viejo durante todo el arranque en
  frío (~10 min con un `MaxRetryError` el 9-dic). Ahora `_monitor_cycle`
  limpia `paused_reason` — estado + broadcast — apenas las verificaciones
  de pausa pasan y el ciclo arranca. Regla permanente:
  `tests.test_ui_server.MonitorTickTests.test_cycle_start_clears_stale_pause`.

### Corregido — Verificación de WhatsApp y panel Contact Client

- **Fallback de verificación por "Relacionado"**: si el toast de confirmación
  no aparece tras enviar el WhatsApp, el bot abre la solapa Relacionado y
  confirma la fila de "Lead Whatsapp Details" por `Contact Status`
  (`whatsapp_related.py`). Aplica a los tres puntos de envío:
  `lead_monitor.send_whatsapp` (outcome nuevo `wa_ok_relacionado`),
  `SeleniumLabBrowser.whatsapp_related_present` y
  `AgentLabBrowser.whatsapp_related_present`, llamado desde
  `run_laboratory_queue` cuando la evidencia queda `no_confirmado`/`sin_senal`
  — elimina el falso negativo `verificar_manual` con WhatsApp sí enviado.
- **Panel Contact Client con cuerpo vacío ya no se rinde**: el bot ahora
  detecta el "shell" del panel (título presente, contenido lazy sin render)
  y sigue esperando en vez de abortar; `execute_in_any_frame_deep`
  (`comment_reader.py`) escanea iframes anidados donde vive el botón Save
  (tests `test_lead_monitor`).

### Corregido — Resiliencia del navegador dedicado (fase 1 del cambio `resiliencia-navegador-turnos`)

- **Los fallos del navegador se clasifican por tipo, no por texto**: la nueva
  excepción `BrowserAttachError` (`browser_factory.py`) distingue adjunte
  wedgeado de navegador no escuchando; `_monitor_cycle` y `_attach_session_once`
  ya no dependen de subcadenas como "navegador"/"depuraci" — un `ValueError`
  con esas palabras ya no dispara un reinicio ni un mensaje en inglés queda
  sin detectar (tests `N01`–`N03`).
- **El contador de fallos distingue tres resultados**: conectó → se reinicia;
  no conectó (wedge/`BrowserAttachError`) → suma; fallo antes de intentar
  conectar → no cambia. Antes un error de negocio entre dos wedges borraba
  la cuenta y el navegador trabado se re-sondeaba indefinidamente (`N04`/`N05`).
- **Auto-recuperación más rápida**: umbral de reinicio 3→2 ciclos sin conectar
  y reintento adelantado a 30 s (`RETRY_AFTER_BROWSER_FAILURE_SECONDS`), para
  que fallo → reintento → reinicio → calentamiento quede bajo 5 minutos.
- **Descartar una sesión muerta ya no bloquea**: `_monitor_driver`,
  `apertura_preview` y `restart_browser` usan el descarte asíncrono
  (`_drop_monitor_driver_async`); un `quit()` colgado ya no retiene el lock
  de ciclo ni el reinicio. La sonda `current_url` tiene tope de 10 s — una
  sesión wedgeada podía colgarla 120 s (`N06`, `I02`).
- **Un tick que lanza ya no mata el monitor**: `monitor_loop` envuelve cada
  tick en try/except y `_monitor_cycle` cierra `monitor_cycle_active` en
  `finally` (`N07`).
- **Un reattach fallido corta la corrida en vez de wedgear el lote**: los
  cuatro runners usan `revive_driver_or_none`; si el reattach falla el
  `driver` no queda apuntando a la sesión liberada, el lead queda en
  `error` y los restantes pendientes (exit ≠ 0) en vez de fallar en cascada
  (`N08` + pruebas por runner).
- **"Ventana perdida" ya no es "sesión muerta"**: `is_window_lost` separa
  `no such window` de los marcadores de wedge; los runners reponen la
  pestaña sin consumir el presupuesto de reattach (`N09`).

### Agregado — Reinicio seguro y turnos del navegador (fases 2–3 de `resiliencia-navegador-turnos`)

- **Ninguna tarea arranca con un bot corriendo**: `TURNOS_ACTIVOS` (en
  `ui_server.py`, hoy activado por defecto solo en tests) coordina el
  navegador con el testigo `BrowserLease` (`browser_lease.py`) — SQLite con
  `BEGIN IMMEDIATE`, prioridad al monitor, FIFO entre bots, latido con
  caducidad de 180 s y modo solitario si el archivo no es accesible. Un
  `epoch` invalida sesiones tras un reinicio exclusivo (`T01`–`T14`).
- **Cada runner toma el testigo por lead, no por corrida**: así el monitor
  revisa bandejas entre lead y lead sin esperar a que termine el lote, y
  ningún lead queda a medias si el testigo caduca (`I05`–`I07` en
  distribución; mismo patrón en cierre, lectura, documentación y
  laboratorio). La pausa `run_activo` desaparece: el ciclo adquiere el
  testigo y muestra `espera_turno` solo si no lo logra en 120 s (`N15`).
- **`MAX_BOTS_ACTIVOS = 1`**: pedir una operación distinta con otra viva
  devuelve `encolado` en vez de dos bots en paralelo wedgeando el puerto
  (`N16`). `apertura_preview`/`apertura_confirm` toman el testigo por lead
  (`I08`); `restart_browser` lo adquiere en exclusivo y sube el `epoch`
  (`I09`).
- **Reinicio solo cuando el navegador está libre**: `_ensure_browser_ready`
  no reinicia con un bot vivo; tras reiniciar, `evaluar_calentamiento`
  sondea `/json` hasta `listo` y el ciclo marca `calentando` (N10–N13). Un
  reinicio fallido queda en el historial y en `/api/monitor` como
  `reinicio_fallido` (N14). Si el último ciclo correcto fue hace <180 s la
  sonda de adjunte se omite (I03–I04).
- **UI actualizada**: la tarjeta del monitor muestra `espera_turno` y
  `calentando`; la cola avisa "corre un bot a la vez" y un bot corriendo ya
  no pone al monitor "En espera" (tests en `test_ui_monitor.py`).

### Agregado — Alertas proactivas del monitor (fase 4 de `resiliencia-navegador-turnos`)

- **Franja de alertas persistente** en la vista del monitor: cada alerta
  muestra su frase de acción y queda visible hasta resolverse; se alimenta
  de `/api/monitor` y del broadcast `monitor_state` (4.5).
- **Cuatro alertas de causa conocida**: `monitor_sin_vigilancia` (>5 min sin
  ciclo correcto, en franja y encendido — N17), `sesion_salesforce_vencida`,
  `reinicio_fallido` y `calentamiento_fallido`. Se activan una sola vez (el
  toast de Windows no se repite en cada ciclo — I11), se resuelven con
  duración registrada (I12) y sobreviven a guardar/leer el estado (I13).
- **Historial sin PII**: activaciones y resoluciones se registran como
  evento `alerta` vía `monitor_history.registrar_alerta` — solo código,
  instante y duración (I14).

### Corregido — Confirmación de WhatsApp del laboratorio en una transacción (fase 5)

- **`mark_confirmed` ya no puede quedar a medias**: el nuevo método atómico
  `LaboratoryStore.confirm_send` hace el `UPDATE` de `operations` a terminal
  y la reserva `confirmado` en la misma transacción, con el mismo WHERE de
  reservas de `advance`. Si la reserva falla, el diario no queda confirmado
  sin reserva (N18). Además el `UPDATE` respeta el filtro por
  `org_source`/`lead_id`/`channel`, sin tocar reservas de otros leads.

### Corregido — Cierres masivos: polling no pisa los detalles abiertos

- **El `<details>` "Texto actual en Salesforce" ya no se cierra solo durante
  la lectura/cierre**: la vista re-renderizaba la lista entera en cada poll
  (3 s) aunque no hubiera datos nuevos, colapsando los paneles abiertos. Ahora
  el estado `open` se persiste por lead (`cierresHistState`, mismo patrón que
  `queueHistState` de la Cola del bot) y `pollCierresResults` solo re-renderiza
  cuando llegó algo nuevo (firma `run_id:cantidad` para lectura y aplicación
  idempotente de resultados de cierre).
- **La vista ya no queda en "Lectura en curso" para siempre**: `cierresRunning`
  solo se apagaba si el archivo de resultados existía al llegar el evento
  `run_finished`; si la corrida murió antes de escribirlo, el flag quedaba
  prendido y el polling no paraba nunca. El apagado del flag y el mensaje de
  cierre ahora ocurren aunque la lectura del archivo falle.
- **Los errores de lectura se ven en rojo**: un lead con `status: "error"`
  (inaccesible, sesión caída) salía con el badge ámbar `parcial`; ahora usa
  `st-error` como el resto de la app.
- **Un lead ya cerrado no puede quedarse en la selección**: si el usuario
  re-incluía a mano un lead con `cerrado_verificado`/`ya_cerrado`, la
  idempotencia del poll ignoraba el resultado repetido y el lead volvía a la
  próxima cola de cierre. El desmarque ahora corre siempre, aunque el badge
  ya esté registrado.
- **Lecturas sin `run_id` no se aplican**: simetría con el contrato de cierre —
  un item del archivo de resultados sin `run_id` válido se descarta en vez de
  mostrarse como lectura vigente.
- **Lecturas de runs anteriores no se muestran como vigentes**: al llegar un
  `run_id` nuevo se descartan las entradas que ese run no trajo (antes el badge
  quedaba con el dato viejo si el lead no se re-leyó).

  Reglas permanentes: `tests.test_ui_cierres.UiCierresViewTests
  .test_cierres_polling_scenario` y
  `tests.test_ui_cierres.UiCierresViewTests
  .test_cierres_adversarial_scenario`.

### Cambiado — Cierre Colombia/México escribe el motivo también en Descripción

- **El motivo de cierre en `colombia_mexico` ahora va a `Otra información`
  Y a `Descripción` con el mismo literal**: el negocio requiere la misma
  información en ambos campos. Restricción del layout real: guardar la
  edición inline cierra la sesión y el otro editor ya no abre, así que ambos
  campos se tipean dentro de la MISMA edición y persisten con un solo
  Guardar (append conservando el texto previo de cada uno, sin duplicar el
  motivo si ya figura como línea propia). `prepare_other_information` acepta
  `extra=(labels, texto, nombre)` para tipear campos adicionales del mismo
  formulario; `argentina` no cambia (el motivo sigue reemplazando Comentario
  y `Descripción` no se toca). `read_closure_state` lee `descripcion` en el
  modo Colombia/México y la verificación post-guardado exige el literal en
  los dos campos: si falta en cualquiera, el cierre falla antes de convertir.
- **Estados legados**: un Lead cerrado+convertido por la versión anterior
  (motivo solo en `Otra información`, `Descripción` sin el literal) ya no se
  reporta `verified` — va a `revision` para corrección manual. Un Lead
  cerrado pero aún no convertido con ese mismo estado retoma escribiendo
  solo `Descripción` y continúa a `Convert Lead`.
  Regla permanente: `tests.test_run_close_queue.CloseOneLeadTests
  .test_colombia_mexico_converted_legacy_missing_descripcion_goes_to_review`,
  `test_colombia_mexico_unconverted_legacy_completes_descripcion_and_converts`,
  `test_colombia_mexico_missing_descripcion_fails_the_write`,
  `test_argentina_never_touches_descripcion` y las aserciones `extra=` en
  `test_colombia_mexico_appends_motive_to_otra_informacion` /
  `test_colombia_mexico_preserves_previous_text_in_otra_informacion`.

### Corregido — Leads distribuidos con el Save del panel sin apretar

- **El panel "Contact Client" post-Pick-Up quedaba abierto y nadie se
  enteraba**: `save_contact_panel_if_present` es best-effort y su outcome
  se descartaba — un render tardío del panel (sesión recién reiniciada,
  consola fría) dejaba leads "tomados a medias" reportados `reasignado`.
  Ahora el outcome se escribe en `detalle` cuando no quedó guardado:
  `panel:sin_panel|panel_sin_save|panel_tardio_sin_save|panel_error —
  revisar Save manual`, visible en la columna Detalle de resultados para
  verificación manual. Regla permanente:
  `tests.test_run_distribucion_queue.DistributeOneLeadTests
  .test_panel_sin_save_queda_senalado_para_revision_manual`.

### Corregido — Error de toma del monitor ya no es mudo

- **`take_lead` tragaba la excepción sin dejar rastro**: el `except` del
  ciclo guardaba solo `status: error` — la UI mostraba el badge sin motivo
  (caso "error en la toma" del equipo CO). Ahora `finalizacion` lleva el
  tipo (`error:TimeoutException`, `marca_error:...`) y `finalize_diag` el
  mensaje; la celda Resultado del monitor los muestra con tooltip.
  Además el ciclo descarta la sesión wedgeada en daemon (sin bloquear)
  y `is_driver_wedge` alimenta el auto-reinicio del navegador.
  Regla permanente: `tests.test_lead_monitor.RunBandejaCycleTests
  .test_take_lead_failure_records_the_exception_type` y
  `tests.test_ui_server.MonitorTickTests
  .test_driver_wedge_error_counts_toward_auto_restart` /
  `test_wedged_cycle_discards_dead_session_without_blocking`
  (un `MaxRetryError`/`Read timed out` de la sesión persistente se
  clasifica `navegador_trabado` — antes quedaba `error:MaxRetryError`
  sin disparar el auto-reinicio ni descartar el cadáver).


### Corregido — Wedge de sesión WebDriver cascada en las colas

- **Sesión zombi mataba el resto del lote**: cada runner (distribución,
  cierre, documentar, lectura) creaba UNA sesión WebDriver para toda la
  corrida. Si el transporte moría a mitad (`Read timed out` a los 120s),
  cada lead restante fallaba — y el `ReadTimeoutError` crudo de urllib3 ni
  siquiera era capturado por el `except`. Ahora `is_driver_wedge`
  (`browser_factory.py`) detecta sesión/transporte muerto (HTTPError de
  urllib3 + marcas "invalid session id"/"read timed out"/etc.) y cada
  runner descarta la sesión, adjunta una nueva y reintenta:
  distribución/cierre/lectura reintentan el lead UNA vez (presupuesto de
  3 reattach por corrida); documentar sana la sesión para el resto del
  lote en sus 3 puntos de falla (su flujo por lead es multi-fase).
  Laboratorio ya se auto-curaba por engine/watchdog — sin cambios.
  Regla permanente: `tests.test_browser_factory.BrowserFactoryTests
  .test_is_driver_wedge_*` y `tests.test_run_distribucion_queue
  .MainCycleMetricsTests.test_wedged_session_recreates_driver_and_
  retries_the_lead_once` / `test_persistent_wedge_errors_the_lead_
  without_crashing_the_run`.


### Corregido — El Distribuidor perdía todo al actualizar la página

- **La vista Distribución persistía solo la cola en corrida**: al recargar
  (F5) desaparecían el archivo cargado, el mapeo de columnas, la vista
  previa, los tildes y los destinos editados — quedaban solo las filas de
  la cola activa. Ahora la sesión se guarda en `localStorage`
  (`dp_distSession` + `dp_distPreview`, mismo patrón que `dp_activeSession`
  de Documentar) y `restoreDistSession` la recompone: hojas, mapeo, modo,
  modo prueba, filas con tildes/personas/acciones, lista WhatsApp y
  visibilidad de tarjetas. Los resultados de corridas ya persistían en el
  servidor y no cambian.
- Las ediciones de la tabla bajan al modelo al instante (checkbox, desplegable
  de persona y texto libre), así el estado guardado refleja lo que se ve.
- "Otro archivo" limpia la sesión guardada; cargar una base nueva la
  reemplaza. Test: `tests.test_ui_distribucion.UiDistribucionSessionTests`.

### Corregido — Recogida de apertura moría con la sesión WebDriver trabada

- **`/api/apertura/preview` reintenta una vez tras un fallo del driver**: la
  lectura de la bandeja moría de una con `Read timed out` (la sesión
  WebDriver responde el probe pero un comando cuelga — el patrón recurrente
  del puerto trabado). Ahora descarta la sesión (`_drop_monitor_driver`) y
  reintenta una vez, como hace el ciclo del monitor; dos fallos seguidos
  siguen devolviendo 502, nunca "0 pendientes". Regla permanente:
  `tests.test_ui_server.AperturaApiTests` (reintento + doble fallo).

### Corregido — Bandera de país invisible en "Cierres masivos"

- **`cierresDetectBatch` marcaba `invalid` bases reales de Salesforce**: los
  exports traen teléfonos locales sin prefijo país (`1128387675`,
  `01124869436`) y bastaba una fila así para degradar todo el lote — la
  bandera quedaba `flag-desconocido` (caja gris casi invisible) y el gate
  bloqueaba la verificación. Ahora, con un único país claro entre los
  clasificables, el lote queda `ok` con ese país, la bandera lo muestra y la
  barra reporta `N sin clasificar`. Sigue bloqueando la mezcla de países y
  el lote sin ningún teléfono clasificable. Regla permanente:
  `tests.test_ui_cierres` (escenario 8b).

### Corregido — Historial de Informes incompleto + KPIs por sección

- **`/api/historial` perdía corridas**: distribución y laboratorio limpian su
  archivo resultado activo en cada corrida, así que el informe solo mostraba
  la última. Ahora el historial también lee los resultados congelados por
  corrida (`laboratorio_<run>.resultado.jsonl` — 34 corridas recuperadas al
  instante — y `distribucion_<run>.resultado.json`), con dedup por `run_id`
  contra el activo. La cola de lectura de intentos también entra al
  historial (cola `lectura`).
- **Congelado de resultados**: antes de limpiar el resultado activo,
  `/run-distribucion` y `/run-laboratorio` copian las entradas a un archivo
  por corrida (`freeze_resultados_por_run`, idempotente). Las corridas de
  distribución anteriores al fix ya no se recuperan (fueron pisadas).
- **Informes: KPIs por sección**: cada pestaña (Documentar, Cierre,
  Distribución, Apertura, Laboratorio, Lectura) muestra ahora tarjetas con
  leads evaluados, % éxito real, tiempo del bot, corridas y mediana por
  lead, más volumen por día y desglose por estado — antes solo el Monitor
  tenía detalle.
- **Monitor**: "Encendido en franja" renombrado a **"Verificando en
  franja"** con tooltip (ciclos OK dentro del turno); "Encendido total"
  aclara que incluye espera y errores.

### Agregado — Marca de entorno en el pie

- El footer muestra un badge rojo oscuro **DEV** cuando el servidor sirve la
  página desde el repositorio de desarrollo (detecta `.git` junto al HTML);
  en el paquete instalado queda oculto. Así se distingue a simple vista qué
  instalación responde en :8765 cuando ambas compiten por el puerto.
- El panel de la pestaña Resumen muestra las tarjetas de impacto agregadas
  (horas delegadas, vigilancia, gestionados, éxito real, corridas) con
  volumen por día y desglose por tarea/estado.

### Agregado — Vista "Cierres masivos" con verificación de intentos

- **Nueva vista "Cierres masivos"** (tarjeta #3 del inicio): carga una base
  de leads (.csv/.txt/.xlsx, export QUALIF de Salesforce o CSV del
  predictivo — columnas detectadas por alias), lista Lead ID, nombre y
  propietario, y ejecuta el cierre por motivo sin pasar por la cola de
  documentación. El checkbox "Cola" ya no es requisito para cerrar.
- **Verificación de intentos en vivo (solo lectura)**: botón "Verificar
  intentos" que lanza `run_read_intentos_queue.py` — por cada lead abre el
  registro, lee el campo del país (`Otra información` en Argentina,
  `Comentario` en Colombia/México), cuenta las líneas `N INT` y muestra
  cantidad, último intento y texto del campo. Nueva cola
  `queues/cola_lectura_activa.json` (`operation: read_intentos`) congelada
  por corrida como `lectura_<run_id>.json`; resultados en
  `cola_lectura_activa.resultado.json` con `status`
  (`leido`/`sin_campo`/`error`), `n_intentos`, `ultimo_intento`,
  `field_value` y `stage_seconds`. Sin sesión de Salesforce el runner
  aborta sin escribir nada.
- **`ui_server`**: familia `/api/lectura-queue|results|metrics` (PUT
  validado por `lectura_store.validate_lectura_queue`) + `POST
  /run-lectura` con la operación `lectura` integrada a la cola de
  ejecución (misma operación en curso se encola; distintas corren en
  paralelo como el resto).
- **Selección de motivo por lead**: checkbox "Incluir en cierre" + radios
  Ilocalizable/Deja de interactuar, acciones masivas Todos/Ninguno +
  motivo bulk, persistencia `dp_closure_<fileKey>` compartida con
  Documentar (misma base → misma selección). "Ejecutar cierre" valida
  motivos completos, pide confirmación y reutiliza `run_close_queue.py`;
  los badges verde/ámbar son los mismos del cierre vigente. Tests:
  `test_lectura_store`, `test_run_read_intentos`, `test_ui_server`
  (endpoints lectura), `test_ui_cierres`. Cambio OpenSpec:
  `cierres-masivos`.

### Agregado — Informe de impacto + observabilidad del Monitor

- **Historial del monitor** (`monitor_history.py`): un archivo JSONL por día,
  sin límite de retención y sin PII. Registra encendidos/apagados (`power`),
  cada ciclo (duración, en_franja, conteos por bandeja, ok/error), cada
  resultado de lead (`lead`, con latencia creación→toma) y cada error por
  tipo (`error`). Cada evento lleva `origen` {usuario, equipo, app_version}
  para la base compartida futura. Si el I/O falla, el ciclo sigue igual.
- **`GET /api/monitor/historial`**: agregados del período calculados en el
  backend — uptime total y en franja, disponibilidad, leads por estado,
  mediana/p90 de reacción, matriz día×hora de entrantes/tomados, errores
  por tipo y últimos 20. **`GET /api/monitor/historial/export`**: NDJSON del
  rango, listo para sincronizar.
- **Informe de impacto (Menú)**: hero con horas delegadas al bot, horas de
  vigilancia delegada del monitor, leads gestionados, éxito real (sin casos
  sin trabajo: ya asignado/ya cerrado/omitidos) y equivalente en jornadas
  de auxiliar — cada tarjeta compara con el período anterior igual de largo.
- **Ranking de tareas por tiempo delegado**: una fila por tarea
  (Documentar, Cierre, Distribución, Apertura, Monitor, Laboratorio aparte),
  ordenadas por beneficio; clic abre el informe de la tarea.
- **Pestaña Apertura**: alimentada de los lotes persistidos
  (`/api/apertura/disponibles`), estados por lead.
- **Pestaña Monitor**: KPIs de encendido (total y en franja), disponibilidad,
  leads tomados, leads/hora y reacción mediana; heatmap día-semana×hora de
  leads entrantes; timeline de disponibilidad por día (encendido/con
  errores/apagado) y errores por tipo con tabla de los últimos.
- **Resumen para Dirección**: una página con período, 4 tarjetas de impacto
  y tabla por tarea — sin IDs de leads ni créditos. Notas metodológicas
  actualizadas: «horas delegadas» es tiempo que el bot trabajó por el
  equipo (no lo que tardaría una persona) y la tasa excluye casos sin trabajo.
- **Pie global** con versión y «procesamiento 100% local» + créditos del
  creador (se oculta al imprimir).

### Limitación conocida

- Con datos de los primeros días puede darse `uptime_franja_seconds` mayor
  que `uptime_seconds`: los eventos `power` empezaron a registrarse después
  que los ciclos ya corrían. Conforme se acumule historial nuevo se
  estabiliza; el panel usa en franja como medida de vigilancia delegada.



### Agregado

- **Laboratorio: leads sin preferencia de contacto**: checkbox "Enviar
  también a quienes no indicaron preferencia (campo vacío)" en el paso 3
  (destildado por defecto). Activa, la cola viaja con
  `permitir_sin_preferencia` y los leads con "Preferred mean of contact"
  vacío pasan la elegibilidad; los valores explícitos no-WhatsApp siguen
  bloqueados. Aplica a Verificar y Ejecutar. Tests:
  `test_laboratory_contracts` (flag en el contrato),
  `test_run_laboratory_queue` (eligibility con/sin flag) y
  `test_ui_monitor` (checkbox + payload). Cambio OpenSpec:
  `laboratorio-sin-preferencia`.
- **Informe y alerta al terminar Distribución**: al finalizar la corrida la
  vista anuncia una sola vez el informe — conteos por estado del último
  `run_id`, tiempo por lead y `Tiempo total` del ciclo — igual que
  documentar y cierre (`distSummaryMessage` + `distCompletionShown`). Si
  la corrida muere (`exit_code` distinto de 0) alerta el código en vez de
  terminar en silencio. Tests: harness JS de `distSummaryMessage` y
  `test_ui_monitor.py::test_distribuir_alerta_si_la_corrida_muere`.
  Cambio OpenSpec: `aviso-fin-distribucion`.
- **Dashboard "Productividad e impacto"**: el botón Informes del header
  abre una vista completa (ya no un panel flotante) con tarjetas de
  indicadores del período, comparación por sección en barras navegables,
  tendencia diaria de volumen y un informe por sección (Resumen,
  Documentar, Cierre, Distribución, Laboratorio) con detalle por lead
  bajo demanda. Laboratorio y las simulaciones (`prueba_*`, modo prueba)
  se muestran pero no suman a producción ni a confirmados. Filtros:
  7/30 días (30 inicial), Todo, rango personalizado y estado (solo
  detalle/CSV). Exportar CSV respeta la vista filtrada. Tarjetas KPI con
  acento de color e ícono, barras por sección más gruesas con valor al
  final, anillo de "Tasa de confirmación" y tendencia diaria como
  gráfico de línea SVG con puntos y área sombreada.
- **Resumen para Dirección**: vista imprimible (PDF vía navegador) con
  cifras agregadas del período y notas metodológicas — el tiempo medido
  del bot separado del ahorro humano ("Ahorro aún no estimado" sin
  referencia validada). Sin identificadores de leads ni créditos.
- **Laboratorio vacío en el dashboard**: las entradas de laboratorio se
  guardaban con `timestamp` (las demás colas usan `at`), así que el
  filtro de período las descartaba todas. `/api/historial` ahora
  normaliza `timestamp` → `at`. Test:
  `test_ui_server.py::HistorialApiTests.test_laboratorio_timestamp_se_normaliza_a_at`.
- **Créditos del creador** en el pie global de la app (franja con el
  mismo gradiente del header y letras blancas, visible en todas las
  vistas): José Manuel de la Colina · jose.de-la-colina@renault.com.
  El pie se oculta al imprimir el Resumen para Dirección. El mismo pie
  destaca además "Automatización Gestión de Leads vX.Y.Z — procesamiento
  100% local…" (antes era una nota gris al final de la página).
- **Barras por sección desarmadas**: cada fila de barra perdió su cierre
  `</div>` y las filas se anidaban, descuadrando la grilla de gráficos.
  Test: `test_ui_monitor.py::UiMonitorViewTests.test_dashboard_bar_rows_are_closed`.
- **Contraste del header**: los botones Inicio/Laboratorio/Informes ya
  no pierden el texto al pasar el mouse (fondo claro + texto oscuro,
  igual que los botones de la app); la vista activa se marca distinto.
  Cambio OpenSpec: `dashboard-productividad-impacto`. Tests:
  `test_ui_monitor.py::UiMonitorViewTests.test_dashboard_*`.
- **Informe de corridas en el menú del header**: nuevo menú desplegable
  "Menú" a la derecha de "Laboratorio" con los informes de corridas —
  cada corrida (`run_id`) de las cuatro colas muestra cola, fecha,
  cantidad de leads, conteo por estado y cuánto tardó el bot (duración
  de la corrida y tiempo de trabajo). Filtra por cola, rango de fechas
  y estado; "Exportar CSV" baja el subconjunto filtrado (UTF-8 BOM,
  compatible con Excel). Lo alimenta el nuevo endpoint
  `GET /api/historial`, que normaliza los archivos resultado activos de
  las 4 colas (`cola_activa`, `cola_cierre_activa`,
  `cola_distribucion_activa` en JSON; `cola_laboratorio_activa` en
  JSONL) en `{cola, run_id, at, lead_id, status, elapsed_seconds,
  extra}` — tolerante a archivos faltantes y líneas rotas; entradas
  legadas sin `run_id` se agrupan como `sin_run`. La configuración del
  monitor (bandejas/horario/equipo y apertura) permanece en la vista
  Monitor. Tests de la regla:
  `test_ui_server.py::HistorialApiTests` y
  `test_ui_monitor.py::UiMonitorViewTests` (casos `header_menu` /
  `historial`). Cambio OpenSpec: `historial-corridas`.
- **Historial de recogidas de apertura en la UI**: al abrir el panel
  "Recoger QUALIF fuera de horario" se listan los lotes persistidos con
  el resultado por lead (estado, propietario, si ya se distribuyó) —
  los resultados sobreviven a un F5. `GET /api/apertura/disponibles`
  ahora devuelve `leads` por lote. Las tablas de apertura envuelven las
  celdas en `.cell` para que no colapsen por `line-height: 0`.
  Test de la regla:
  `test_ui_server.py::AperturaApiTests.test_disponibles_incluye_detalle_de_lotes`.
- **Tiempo total en los informes de fin de bot**: el resumen de cada
  proceso (Documentar, Cierre, Distribuir, Laboratorio) muestra cuánto
  demoró la corrida completa — en consola (`Tiempo total:`) y en el
  informe de la UI. Distribución además escribe
  `cola_distribucion_activa.metricas.json` con métricas de ciclo.
  Tests de la regla: `test_productivity_metrics.py::SummarizeCycleTests`
  y los casos de "Tiempo total" en `test_run_*_queue.py`.
  Cambio OpenSpec: `tiempo-total-informes`.
- **Panel destacado para el informe de corrida**: el estado de ejecución
  e informe final de Distribuir y Laboratorio ya no es texto plano —
  queda dentro de una tarjeta violeta con borde de acento
  (`run-report`). El informe del Laboratorio además queda completo:
  estados por motor con etiqueta legible, tiempo por lead
  (promedio/mediana/rango), motivos de bloqueo como "Incidentes" y
  tiempo total. Sin métricas muestra la línea simple como antes.
  Tests de la regla:
  `test_ui_monitor.py::UiMonitorViewTests.test_distribuir_shows_final_report_in_run_state`
  y `test_laboratorio_shows_final_report_in_run_state`.
- **Laboratorio con watchdog por lead**: ningún lead puede consumir más
  de `laboratory.lead_timeout_seconds` (default 600 s) — al vencer, el
  engine se aborta (sesión agent-browser cerrada o driver marcado), el
  lead queda `error` con motivo `timeout:<etapa>` y la corrida sigue.
  Heartbeat `cola_laboratorio_activa.progreso.json` por lead; la UI
  avisa "sin progreso reciente" si el heartbeat envejece más que el
  presupuesto. Tests de la regla: `test_run_laboratory_queue.py::LeadWatchdogTests`
  y `test_laboratory_contracts.py::WatchdogContractTests`.
  Cambio OpenSpec: `laboratorio-agent-browser-hang`.
- **Lectura de bandeja materializada tolerante a stale**: el scan del
  reporte extrae los datos de cada fila dentro de la misma evaluación JS
  que la localiza (sin handles de `WebElement` que mueren en Edge 158),
  con reintento acotado (3 intentos) ante elementos/frames muertos.
  `bandeja_error` ahora reporta la excepción real y los intentos.
  Tests de la regla: `test_report_reader.py::MaterializedCaptureTests` y
  `test_lead_monitor.py` (`test_bandeja_error_carries_scan_context`).
  Cambio OpenSpec: `report-reader-tolerante-stale`.
- **Cola de tareas visible y sin duplicados**: panel fijo `#taskQueue`
  (abajo a la derecha, en todas las vistas) que lista lo que espera su
  turno con nombre legible ("Revisión manual del monitor", "Reiniciar
  navegador del bot", "Limpiar lista del monitor"…); se sincroniza por
  SSE y `GET /status.pending_operations`, nunca por deducción local.
  `enqueue_operation` deduplica por tarea: apretar dos veces la misma
  acción ocupada devuelve la posición existente sin llenar la cola. Dos
  acciones más pasan a encolarse en vez de rechazar con 409: "Revisar
  ahora" del monitor (con ciclo o corrida viva, donde el ciclo se
  autopausaría) y "Reiniciar navegador del bot" (espera a que no quede
  nada usando el navegador). Tests de la regla:
  `test_enqueue_operation_dedupes_the_same_task`,
  `test_monitor_check_*`,
  `test_restart_browser_enqueues_*`/`_enqueued_runs_when_idle` y
  `test_manual_check_endpoint_accepts_and_enqueues_duplicates`.
- **Cola de ejecución de tareas y corridas en paralelo**: el servidor ya no
  tiene un único slot `current_process` — `running_operations` permite que
  documentación, cierre, distribución y laboratorio corran **a la vez**
  (cada runner abre su propia pestaña del navegador dedicado y el monitor
  usa su ventana fija). Pedir la misma operación dos veces ya no devuelve
  409: la tarea entra en `pending_operations`, el POST responde
  `202 {status: "encolado", position}` con mensaje para el usuario y el
  `run_status_watcher` la despacha sola apenas se libera el slot (si el
  navegador no responde queda encolada, con un solo aviso, hasta que se
  recupere). Lo mismo con las limpiezas bloqueadas: "Eliminar lista" del
  monitor durante un ciclo y limpiar resultados de distribución durante
  su corrida se encolan y se ejecutan al terminar. `GET /status` expone
  `operations` (lista de vivas) y `pending_operations`; los eventos SSE
  nuevos `operation: encolado|iniciado|error` actualizan todas las
  pestañas. Reiniciar el navegador sigue bloqueado mientras haya cualquier
  corrida viva o ciclo del monitor. Tests de la regla:
  `test_ui_server.py::test_run_allowed_while_monitor_cycle_active`,
  `test_clear_monitor_results_rejects_cycle_in_progress` (ahora 202
  encolado + despacho posterior) y
  `test_ui_distribucion.py::test_clear_results_enqueues_when_run_in_progress`.
- **Excel (.xlsx/.xls) en la creación de la BD predictivo y en el archivo
  principal**: los dropzones de "Preparar" y de la pantalla inicial aceptan
  Excel además de CSV — se reutiliza `POST /api/distribucion/parse`
  (openpyxl ya viaja en el paquete) vía los helpers compartidos
  `fileToBase64`/`parseTabularFile`; la primera hoja alimenta la lista.
- **Motivo del error por lead en la UI**: los runners de documentación y
  cierre escriben `motivo` (tipo de excepción + mensaje) en cada entrada
  `error` del resultado; la cola lo muestra bajo el badge de error
  (`.queue-error-detail`) y en el `title` del badge de cierre.

### Corregido

- **Monitor ya no roba el foco de Windows por lead**: cada
  `switch_to.window`/`switch_to.new_window` dispara `Page.bringToFront`
  y sacaba al usuario de su pantalla (peor caso:
  `_save_panel_in_other_handles` recorría todos los handles por lead).
  Nuevo transporte `background_eval.eval_in_page_targets` (CDP plano:
  `Target.attachToTarget` + `Runtime.evaluate`, sin activar pestañas):
  la búsqueda y el guardado del panel corren en segundo plano filtrados
  a targets de Salesforce, y la pestaña de la sesión se crea con
  `Target.createTarget(background:true)` vía `bot_debugger_address`.
  Si el debugger no responde, el panel se degrada a `None` sin fallar
  el lead. Tests: `tests/test_background_eval.py` y
  `test_lead_monitor.py::test_panel_in_other_tab_is_saved`. Verificado
  in situ: eval en 3 targets de fondo sin cambio de `GetForegroundWindow`.
  Cambio OpenSpec: `monitor-sin-robo-foco`.
- **Ciclo del monitor marcado `error` por una pestaña cerrada**: cuando el
  ciclo anterior terminó sobre la pestaña del lead y esa pestaña se cerró
  (el usuario o Salesforce tras el guardado), el ciclo siguiente moría con
  `NoSuchWindowException` al leer el handle activo en
  `ensure_monitor_window` — aunque la ventana del monitor seguía viva.
  Ahora una lectura muerta se trata como "no estoy en la ventana del
  monitor" y se vuelve a ella; la lectura de `current_url` al final del
  ciclo es best-effort y ya no puede fallar un ciclo que trabajó bien.
  Tests de la regla:
  `test_ui_server.py::MonitorTickTests.test_ensure_monitor_window_survives_a_dead_current_handle`
  y `test_dead_window_at_cycle_end_does_not_fail_the_cycle`.
- **`capture_failure` abortaba la tanda si la pestaña murió**: cuando la
  ventana del lead se cerraba sola, sacar la captura levantaba
  `NoSuchWindowException` y mataba la corrida entera. Ahora el screenshot
  es tolerante (best-effort) y la corrida continúa con el siguiente lead.
- **La tarjeta de Resultados de Distribución no se veía tras recargar**:
  estaba anidada dentro de `#distSetup`, que solo se muestra después de
  cargar un archivo — con la página recargada la restauración traía los
  datos pero el contenedor padre la ocultaba. Ahora la tarjeta es
  independiente del setup.
- **El avance de una corrida no se restauraba tras F5/reinicio**: la vista
  Distribuir ahora relee la cola congelada del servidor (leads pendientes
  incluidos) y reanuda el poll en vivo detectando la corrida activa en
  `GET /status`; lo mismo para la cola de documentación/cierre
  (`status.operations` + `pending_operations`).
- **El resumen "Cierre finalizado" sumaba todas las corridas históricas**:
  el archivo resultado es acumulado y el conteo incluía cualquier entrada
  con `run_id`, así una corrida de 32 leads mostraba "166 cerrados". Ahora
  el detalle filtra por el último `run_id` del arreglo (la corrida que
  acaba de terminar). Test-regla:
  `tests.test_ui_monitor.UiMonitorViewTests.test_close_summary_counts_only_the_last_run`.
- **Hang del laboratorio con `agent_browser` (causa raíz)**: en Windows
  la CLI corre bajo `cmd /c`; `subprocess.run(timeout=)` mataba solo al
  padre y el nieto (node) retenía los pipes, así `communicate()` nunca
  volvía — una corrida quedó congelada ~70 min. Ahora el transporte usa
  `Popen` + `communicate(timeout)` y mata el árbol completo
  (`taskkill /T /F`) al vencer. Test de la regla:
  `test_agent_browser.py::TransportTimeoutTests`.

### Cambiado

- **Botón "Inicio" en el header**: se movió la navegación al inicio a un
  botón fijo del encabezado (a la izquierda de "Laboratorio") y se
  quitaron los botones "Inicio" duplicados de las vistas Preparar,
  Documentar, Monitor, Distribuir y Laboratorio. La cola conserva su
  "Volver a la lista" porque vuelve a Documentar, no al inicio.
  Test de la regla:
  `test_ui_monitor.py::UiMonitorViewTests.test_header_has_home_button_and_views_do_not`.
- **Barra de Documentar despejada**: las acciones ocasionales (Importar
  resultado del bot, Importar snapshots, Exportar correcciones) quedan en
  un plegable "Más acciones" y el botón "Atajos (?)" se movió enfrente de
  "Configuración", alineado a la derecha.
  Test de la regla:
  `test_ui_monitor.py::UiMonitorViewTests.test_documentar_toolbar_groups_occasional_actions`.
- **Barra de Documentar en dos filas y cierre del bot visible**: la barra
  quedó en filtros arriba (buscador, "Mostrar:", agente) y acciones abajo;
  "Exportar selección" se sumó al menú "Más acciones", que ahora es un
  menú contenido alineado a la derecha y se cierra al elegir o tocar
  fuera; "Último N° en SF" pasó a una fila propia de documentación
  manual. Cada tarjeta de lead muestra badge del cierre del bot (verde:
  cerrado/ya cerrado; ámbar: pendiente de revisión) y el filtro suma
  "Cerrados por el bot".
  Tests de la regla:
  `test_ui_monitor.py::UiMonitorViewTests.test_documentar_toolbar_two_rows_and_manual_offset_apart`
  y los checks de `closeBadgeHtml`/`isClosedByBot` en el escenario.
- **Títulos centrados en todas las vistas**: las cabeceras de Preparar,
  Distribuir y Laboratorio (`.prepare-header`) y los títulos de Cola y
  Monitor (`.queue-panel h2`) quedaron centrados. La vista Documentar
  predictivo suma un título propio centrado ("Documentar predictivo").
  Tests de la regla:
  `test_ui_monitor.py::UiMonitorViewTests.test_all_view_titles_are_centered`
  y `test_documentar_view_has_centered_title`.
- **LEEME indica dónde extraer el ZIP**: la guía de primera vez ahora
  prohíbe Escritorio/Documentos — en la empresa esas carpetas se
  sincronizan con OneDrive y corrompen/pierden los archivos de estado
  del bot (`ui_output/`, `queues/`, SQLite del laboratorio). Carpeta
  recomendada: `C:\DocumentadorPredictivo\`.
- **Informe final en "Distribuir leads"**: al terminar la corrida la
  tarjeta de resultados muestra el informe completo — procesados, conteo
  por estado con etiqueta legible (reasignado, ya estaba asignado, cola
  excluida, error al tomar, lead inaccesible…), tiempo por lead
  (promedio/mediana/rango) y tiempo total del ciclo. Además se anuncia
  una sola vez con un aviso al terminar la corrida lanzada desde la
  sesión — igual que documentar y cierre. Tests de la regla:
  `test_ui_monitor.py::UiMonitorViewTests.test_distribuir_shows_final_report_in_run_state`
  y los checks de `distSummaryMessage` en el escenario.
- **Contacto obligatorio en el Laboratorio + envío a sin-preferencia**:
  la columna "Preferencia de contacto" pasa a ser obligatoria en el
  Laboratorio (sin ella ningún lead sería elegible para WhatsApp). La
  etiqueta va en español y en rojo oscuro — igual que el "Lead ID" —
  para que los campos obligatorios se distingan a simple vista. Nueva
  opción "Enviar también a quienes no indicaron preferencia (campo
  vacío)": tildada, los leads con la celda vacía pasan la elegibilidad;
  los que indicaron otro medio (Llamada, Email…) siguen bloqueados. El
  flag viaja en la cola como `permitir_sin_preferencia`. Tests de la
  regla:
  `test_laboratory_contracts.py::ContractTests.test_permitir_sin_preferencia_*`,
  `test_run_laboratory_queue.py::VerifyLeadTests.test_preferencia_vacia_elegible_solo_con_opcion`,
  `test_preferencia_no_whatsapp_sigue_bloqueada_con_opcion`,
  `SendForLeadTests.test_send_preferencia_vacia_envia_con_opcion` y
  `test_ui_monitor.py::UiMonitorViewTests.test_laboratorio_contacto_obligatorio_y_opcion_vacios`
  + checks del escenario.

## [1.6.1] — 2026-11-23

> Primer paquete con la corrección de Edge/EdgeDriver 158. El zip `v1.6.0` que
> circuló el 21/11 se armó antes del fix y queda sustituido por éste.

### Agregado

- **Recogida de QUALIF fuera de horario (apertura)**: sección nueva en la
  vista Monitor. La persona elige bandeja y rango manual `Desde`/`Hasta`,
  ve la vista previa de candidatos (Lead ID, nombre, fecha de creación,
  clasificación y motivo de exclusión) y confirma la toma a nombre del
  usuario logueado — sin reasignación de equipo ni WhatsApp. Solo entran
  leads `no_habil_elegible` (creados cuando ninguna franja cubría la
  bandeja); los de turno personal y los de fecha ilegible quedan fuera o
  en revisión. La vista previa es de solo lectura. Lotes persistidos en
  `ui_output/apertura/` con estados por lead y reconciliación al arranque.
  Endpoints: `POST /api/apertura/preview`, `POST /api/apertura/confirm`,
  `GET /api/apertura/disponibles`, `POST /api/apertura/mezclar`.
  Tests-regla: `tests.test_apertura.*`, `tests.test_apertura_store.*`,
  `tests.test_ui_server.AperturaApiTests.*`.
- **QUALIF de apertura en "Distribuir leads"**: botón "Agregar QUALIF de
  apertura" lista los tomados confirmados no consumidos, se tildan y se
  suman a la vista previa por Lead ID (chip "apertura" + bandeja).
  Duplicado con el archivo → una sola fila con el destino del archivo.
  La corrida real marca `consumido` por `run_id` solo en `reasignado` /
  `ya_asignado`; la simulación y los errores no consumen.
  Tests-regla: `tests.test_distribucion_loader.MezclarAperturaTests.*`,
  `tests.test_run_distribucion_queue.ConsumirAperturaTests.*`.
- **Toasts de Windows con bandera y bandeja**: cada línea del aviso del
  monitor lleva prefijo `🇦🇷 AR` / `🇨🇴 CO` / `🇲🇽 MX` (el toast no
  admite color de texto, la bandera es el indicador) — tomado, error, no
  verificado, tomado por otra persona y detectado. Test-regla:
  `tests.test_ui_server.MonitorTickTests.test_toast_lines_identifican_bandeja_en_cada_estado`.
- **Ventana de gracia post-cierre de franja**: si una franja que cubre una
  bandeja habilitada terminó hace menos de un intervalo de monitor, el
  ciclo sigue corriendo para recuperar leads que entraron justo antes del
  corte (ej. lead 09:59 con franja hasta 10:00, recuperado en el ciclo de
  10:02). Vence la gracia → pausa normal. Tests-regla:
  `tests.test_ui_server.UiServerMonitorTests.test_gracia_*`,
  `tests.test_lead_monitor.*test_lead_ingresado_antes_del_cierre_*`.
- **Laboratorio WhatsApp** (botón "Laboratorio" en la home): área de pruebas
  para comparar Selenium con `agent-browser` sobre el mismo flujo de envío.
  - Importa una BD (.xlsx/.csv) con el mismo parser de "Distribuir Leads" o
    reutiliza la base ya cargada allí; mapeo por columnas con detección de
    aliases, vista previa y selección por lead (atajo "3 primeros").
  - Modo **Verificación (prueba)**: recorre los leads seleccionados, lee país,
    preferencia y `Otra información`, y reporta apto/no elegible/bloqueado
    **sin escribir ni pulsar nada** en Salesforce.
  - Modo **Ejecución real** (confirmación explícita): agrega
    `N INT Se envía WhatsApp DD/MM/AAAA HH:mm` al final de `Otra información`
    (numeración consecutiva sobre el historial, igual que el Monitor),
    verifica la persistencia tras recargar y solo entonces pulsa
    Send To Whatsapp. Sin toast de confirmación el lead queda
    `documentado_wa_no_confirmado` y **jamás se reenvía automáticamente**
    (journal SQLite en `ui_output/laboratorio.sqlite3`: un clic reservado sin
    cierre terminal queda `indeterminado` y bloquea el lead).
  - Motores: `selenium` (referencia), `agent_browser` (CLI 0.43.0 por CDP
    contra el mismo Edge del bot) y `comparacion` (ambos motores sobre los
    mismos leads, solo en modo prueba). La comparación real debe hacerse con
    grupos de leads distintos para no enviar dos WhatsApp.
  - Cola congelada por run (`queues/laboratorio_<run>.json`), resultados
    JSONL por motor, métricas agregadas en
    `cola_laboratorio_activa.metricas.json` y reanudación que omite los leads
    ya terminal/ambigüos. Endpoints: `/api/laboratorio-queue`,
    `/run-laboratorio`, `/api/laboratorio/results|status|engines|control`.
  - Setup: `agent-browser` requiere Node ≥22
    (`npm i -g --allow-scripts=agent-browser agent-browser@0.43.0`);
    sin la CLI el laboratorio corre solo con Selenium.
  - Tests: `test_laboratory_contracts`, `test_laboratory_store`,
    `test_run_laboratory_queue`, `test_agent_browser`,
    `test_laboratory_metrics` (reglas permanentes del laboratorio).

### Corregido

- **La documentación de envíos moría por `StaleElementReferenceException`
  tras el auto-update a Edge 158**: la edición en línea de Salesforce
  ubicaba el lápiz/editor/Guardar como WebElement y los usaba en la
  llamada siguiente; con Edge/EdgeDriver 158 esos handles mueren entre
  evaluaciones (persistente, incluso 150 s post-refresh — verificado in
  situ). Ahora lápiz, escritura del editor, lectura de verificación y
  Guardar se resuelven y actúan dentro de la misma evaluación JS
  (`*_ATOMIC_SCRIPT`), igual que el botón Send To Whatsapp. La edición de
  Comentario del cierre usa el mismo camino atómico. Además los helpers
  `execute_in_any_frame` / `field_result_in_any_frame` toleran un frame o
  documento que muera al serializar, en vez de abortar la toma o el scan
  de bandeja. Tests-regla:
  `tests.test_comment_writer.AtomicEditorTests.*`,
  `tests.test_comment_reader.FrameToleranceTests.*`.
- **El cierre de Leads moría por `StaleElementReferenceException` en Edge
  158 y encadenaba revisiones falsas**: tres causas, tres correcciones.
  (a) El picklist de Cualificación/Sub-Cualificación devolvía el
  disparador como WebElement y lo usaba en la evaluación siguiente —
  ahora se ubica, revisa `aria-expanded` y clickea dentro de la misma
  evaluación (`CLICK_PICKLIST_TRIGGER_ATOMIC_SCRIPT`), y todos los
  scripts del picklist corren por `execute_in_any_frame` (ningún handle
  cruza evaluaciones ni frames). (b) `read_closure_state` leía una sola
  vez apenas listo el shell de Lightning: la ficha llega después como
  pestaña "Cargando…" y los Leads siguientes a un fallo salían
  `revision` con Estado/Propietario vacíos — ahora
  `wait_closure_state` sondea hasta que ambos campos rendericen
  (acotado por el timeout). (c) Una edición que quedó abierta tras un
  fallo activaba el guard de cambios sin guardar —
  `discard_open_edit_form` la cancela (best-effort) antes de registrar
  el error. Tests-regla:
  `tests.test_lead_closure.PicklistFrameTests/PicklistRetryTests/
  DiscardEditFormTests`, `tests.test_run_close_queue.WaitClosureStateTests`,
  `test_state_arriving_after_first_read_still_closes`,
  `test_edit_failure_discards_the_open_form`.
- **El cierre leía DOM transitorio del registro**: el panel
  Estado/Propietario renderiza antes que la sección Cualificación, así
  que una lectura "poblada" podía no tener todavía el campo Comentario
  (fallaba `open_qualification_edit`) o validar sobre marcado que se
  descartaba al terminar de cargar (valores que "no quedaban"). Ahora
  `wait_closure_state` además exige el campo Comentario presente
  (`field_result_if_found`) y el doble clic de `open_qualification_edit`
  sondea hasta el timeout en vez de fallar al primer intento. Verificado
  in situ: el registro lento tarda ~5 s en ofrecer el campo.
  Tests-regla: `tests.test_lead_closure.OpenQualificationEditTests.*`,
  `tests.test_run_close_queue.WaitClosureStateTests.
  test_populated_state_without_comentario_field_keeps_polling`,
  `test_comentario_field_appearing_unlocks_the_wait`.
- **El valor escrito en campos dentro de componentes LWC se perdía en
  silencio**: `SET_EDITOR_VALUE_ATOMIC_SCRIPT` solo asignaba `.value`
  del textarea/input interno, pero Lightning re-sincroniza el nodo desde
  la propiedad `value` del host (`lightning-textarea`) — el set parecía
  funcionar y al releer venía vacío ("los valores del motivo no
  quedaron"). Ahora el script además asigna `host.value` cuando el
  editor vive dentro de un componente Lightning. Verificado in situ en
  el lead que fallaba: el valor persiste tras el commit del componente.
  Tests-regla: `tests.test_lead_closure.EditorDomTests`.
- **El write al editor no llegaba al modelo del formulario**: los eventos
  `input`/`change` se despachaban sin `composed`, así que no cruzaban el
  shadow boundary hacia el formulario LWC; el siguiente commit de otro
  campo (picklist, blur) re-sincronizaba el editor a vacío aunque el
  `host.value` ya estuviera escrito. Ahora los eventos van con
  `composed: true` y además se despacha `change` sobre el host
  Lightning. Verificado in situ: `edit_form_matches` confirma el valor
  tras seleccionar los picklists (antes volvía `''`).
- **El cierre podía pisar valores previos de un lead ya trabajado**: la
  cola se arma desde un CSV que puede quedar viejo; si entre la
  generación y el run el lead quedó calificado por otra vía (p. ej.
  Cualificación 'Contacto interesado'), el cierre sobrescribía esos
  valores. Nuevo `closure_targets_safe`: los campos que el cierre va a
  escribir deben estar vacíos (`--Ninguno--` incluido) o ya tener el
  valor del contrato (reintento idempotente); cualquier otro valor manda
  el lead a `revision` sin tocar el formulario. En Argentina aplica
  también al Comentario (el motivo lo reemplaza); en Colombia/México el
  motivo se anexa conservando texto previo, así que el guard del motivo
  no aplica ahí. Tests-regla:
  `tests.test_run_close_queue.test_lead_with_existing_qualification_is_never_overwritten`,
  `test_empty_or_contract_qualification_allows_the_write`,
  `test_argentina_motive_field_with_other_text_goes_to_review`,
  `test_mexico_motive_append_keeps_prior_text`.
- **Lo escrito en los campos no viajaba al guardar (causa raíz de "no se
  escribió el comentario" en cierre, Monitor y documentación)**: con el
  interceptor de red sobre el `updateRecord` de Lightning se comprobó que,
  escribiendo `.value` + eventos sintéticos (`input`/`change`/`blur`), la
  petición de guardado viaja solo con `{Id}`: el DOM muestra el texto pero
  el borrador del formulario nunca lo recibió. Matriz verificada en vivo
  sobre el mismo lead: JS+blur sintético ✗, JS+Tab real ✗, tipeo real sin
  Tab ✗, **tipeo real (CDP `Input.insertText`) + Tab real ✓**. Nueva
  primitiva `comment_writer.type_editor_value` (foco+selección atómicos,
  insertText, Tab) usada por `prepare_other_information` (Monitor,
  distribución, documentación, laboratorio, cierre CO/MX) y por
  `lead_closure.set_comentario` (cierre AR), que además espera
  `EDIT_FORM_SETTLE_SECONDS` a que el formulario reinicialice su borrador
  tras abrir la edición. Verificado con el runner real: `updateRecord`
  lleva `Commentaire__c` y el lead queda cerrado, verificado y convertido.
  Tests-regla: `tests.test_comment_writer.AtomicEditorTests.
  test_prepare_types_with_trusted_keyboard_and_confirms_with_tab`,
  `test_type_editor_value_reports_missing_editor_without_typing`,
  `tests.test_lead_closure.SetComentarioTests`.
- **Verificación post-guardado leía antes de que la ficha renderizara**:
  las recargas de `persist_and_verify`/`append_closure_motive` leían tras
  el shell y daban "no persistido" en falso → el cierre abortaba sin
  convertir un lead que sí había guardado. Nuevo `reload_record` espera el
  registro (`wait_closure_state`) tras cada recarga. Tests-regla:
  `tests.test_run_close_queue.ReloadRecordTests`.
- **Cierre a medias se retoma**: Estado `Cerrado` con picklists guardados
  pero Comentario vacío (el caso dejado por el bug anterior) ya no va a
  `revision`: se escribe el motivo, se verifica y se convierte. Cerrado
  con OTRO motivo escrito sigue yendo a revisión. Tests-regla:
  `test_closed_without_motive_resumes_the_write_and_converts`,
  `test_closed_with_a_different_motive_still_goes_to_review`.
- **La etiqueta del lápiz ("Modificar <label>") podía persistirse dentro
  del campo al documentar o cerrar**: el strip que el Monitor aplicaba a
  la marca de toma vivía solo en `lead_monitor`. Se mudó a
  `comment_reader.strip_edit_button_label` y ahora lo aplican
  `find_field_value` y `find_field_text` — toda lectura de campo sale
  limpia, así el texto compuesto para Documentar/Cerrar no re-escribe la
  etiqueta. Test-regla:
  `tests.test_comment_reader.EditButtonLabelStripTests.*`.
- **La clasificación corría la fecha de creación con el `tz_offset` de
  documentación**: ese campo nació (v1.4.0) solo para escribir la línea
  de intentos WhatsApp en la hora del país del lead; el reporte ya muestra
  la hora del visor (= la PC). Con AR=+2, leads creados 07:08–07:55 dentro
  de la franja 06:00–08:59 quedaban en 05:08–05:55 → `sin_cobertura` sin
  tomarse. Ahora la clasificación usa la fecha del reporte tal cual;
  `tz_offset` sigue aplicando solo a la línea de intentos. Test-regla:
  `tests.test_apertura.ClassifyLeadTests.test_tz_offset_de_documentacion_no_corre_el_reporte`.
- **La vista previa de apertura solo leía el viewport del reporte**: la
  grilla de Lightning renderiza ~35 filas — una bandeja con 139 pendientes
  listaba solo la primera página. Dos causas: la preview usaba la lectura
  horizontal acotada (ahora `read_bandeja_leads(full=True)` →
  `read_full_report`, el ciclo del monitor conserva la lectura rápida) y
  el script de scroll vertical se rendía en el primer wrapper con
  `scrollHeight > clientHeight` aunque su rango estuviera agotado
  (`data-grid-table-ctr`, 17px) sin llegar al viewport real (`widgets`) —
  ahora sigue subiendo si el contenedor no se movió. Test-regla:
  `tests.test_ui_server.AperturaApiTests.test_preview_pide_barrido_completo_del_reporte`.
- **Un lead sin franja que lo cubra se tomaba igual por el fallback a la
  hora del ciclo**: si la Fecha de creación caía fuera de toda franja
  configurada (u era de otro día o ilegible), el monitor la evaluaba a la
  hora actual — y si el ciclo corría dentro de una franja, tomaba el
  lead. Ahora la clasificación es por lead: `turno_personal` se toma,
  `no_habil`/`fuera_de_rango` queda `detectado` con motivo
  `sin_cobertura` (lo recoge la apertura manual), y fecha ilegible queda
  `detectado` con motivo `revision` — nunca se toma. Las franjas son
  día-agnósticas (`HH:MM` vale cualquier fecha) y `tz_offset` convierte
  la hora del reporte a la de la PC. Tests-regla:
  `tests.test_lead_monitor.*test_lead_sin_cobertura*`,
  `...test_fecha_ilegible*` y los reescritos de fecha vieja en
  `tests.test_lead_monitor`.
- **La cobertura de la toma se evaluaba a la hora del ciclo, no a la de
  ingreso del lead**: un lead creado 10:58 en franja de 9:00–10:59 y
  revisado 11:01 quedaba "sin cobertura"; y uno creado antes de la franja
  se tomaba igual si el ciclo corría en franja (leads QUALIF de antes de
  las 12:00 tomados al abrir el turno de las 12:00). Ahora `covered` se
  evalúa lead por lead con su Fecha de creación (misma semántica de
  franja propia/equipo/por-bandeja; si la fecha no es usable, cae a la
  hora del ciclo como antes). Tests-regla:
  `tests.test_lead_monitor.*test_lead_ingresado_*`.
- **`column_offset` anclaba la grilla con el owner de AR en todas las
  bandejas**: en reportes CO/MX la columna de propietario se desalineaba
  porque el valor centinela (`CO_LEAD_QUALIF`, `MX_LEAD_QUALIF`) no
  coincidía con `AR_LEAD_QUALIF`. Ahora recibe el `unassigned_owner` de
  la bandeja en curso. Test-regla:
  `tests.test_report_reader.*.test_column_offset_aligns_values_using_bandeja_owner`.
- **"Distribuir leads" declaraba `propietario_ilegible` a leads cuyo
  propietario sí era visible**: el campo "Propietario del candidato" a veces
  renderiza después de la primera lectura (lote del 17/11: ~133 de ~380
  resultados marcados inaccesibles, varios con el propietario a la vista).
  Tanto la corrida real como la simulación ahora reintentan una vez con
  refresh + relectura —el mismo rescate que el post-pickup— antes de
  rendirse. Si el campo sigue sin aparecer, el `detalle` del resultado ya
  no dice solo `propietario_ilegible`: lleva evidencia de la página
  (`titulo`, cola de la `url` y si existe alguna etiqueta de propietario
  —"propietario", "lead owner", "responsable"—) más screenshot en
  `capturas/`, que distingue un registro sin permiso de un campo con otra
  etiqueta o de un render lento. Tests-regla:
  `tests.test_run_distribucion_queue.*.test_unreadable_owner_retries_with_refresh_reread`,
  `...test_unreadable_owner_reports_page_diagnostic`.
- **"Nombre no encontrado" volcaba opciones de otro contenedor de la
  página**: cuando el modal "Cambiar propietario" se cerraba antes del
  volcado de diagnóstico, el dump leía contenedores ajenos (casos con
  `input: ''` y opciones como "notas y archivos adjuntos" o "actividades
  abiertas" del lote del 17/11). Ahora el volcado solo corre si el modal
  sigue abierto; si se cerró, el detalle dice
  "el diálogo se cerró antes de leer el desplegable". Tests-regla:
  `tests.test_lead_monitor.PickOwnerOptionTests.test_dump_skipped_when_dialog_closed`,
  `tests.test_run_distribucion_queue.SimulateOneLeadTests.test_lookup_diag_reports_closed_dialog`.

## [1.5.1] — 2026-11-10

### Corregido

- **La bandeja AR volvía "0 sin asignar" con QUALIF a la vista**: la grilla
  de reportes de Lightning solo renderiza las columnas del viewport — con
  `Propietario` a la izquierda y el enlace/`Lead ID` a la derecha de la
  columna ancha `Campaña`, la fila QUALIF se descartaba sin rastro (el caso
  de la PC de Roger, y reproducible en notebooks de 13"). El Monitor ahora
  barre el reporte horizontalmente (hasta 20 pasadas, sin scroll vertical)
  y une los fragmentos de cada fila por su identidad estructural — clave
  `data-row-*`/`aria-rowindex` estable, jamás por nombre ni datos
  personales — fallando cerrado ante claves ausentes, duplicadas u orden
  cambiante. El escaneo reporta `horizontal_passes`, `viewport_width`,
  `owner_without_id` y `unstable_or_ambiguous_rows`, y el log distingue
  bandeja vacía de `N QUALIF sin ID`. La ventana dedicada además usa hasta
  1600 px cuando el escritorio lo permite (fallback 1150×760). Tests-regla:
  `tests.test_report_reader.ReportReaderTests.test_horizontal_reader_merges_fragments_and_restores_scroll`,
  `...test_horizontal_reader_counts_qualif_without_id`,
  `tests.test_lead_monitor.ReadBandejaLeadsTests`.
- **Lead tomado que quedaba en "Nuevo" cuando el panel no renderizaba**:
  ~17% de las tomas terminaban `sin_panel` — el panel "Contact Client" no
  montaba por error transitorio de Salesforce (o un formulario de edición
  colgado tapándolo) y su Save, que pasa el estado a "En curso", nunca se
  ejecutaba. Tras las ventanas de espera el Monitor ahora aguarda ≤3 s,
  **recarga la ficha** y reintenta la búsqueda/Guardado del panel
  (`finalizacion: panel_tras_reload`), re-verificando la marca de `Otra
  información` porque el reload descarta ediciones inline abiertas.
  Tests-regla:
  `tests.test_lead_monitor.FinalizePickUpTests.test_missing_panel_reloads_page_and_retries`,
  `...test_reload_retry_reverifies_the_attempt_mark`.
- **"Asignado" inyectado por Salesforce ya no queda en el lead**: el Save
  del panel "Contact Client" (o un flow) puede escribir `Asignado` en
  `Otra información` de forma asíncrona — ante Compliance cuenta como
  lead ya gestionado, cuando solo lo tomó el bot. Tras el guardado del
  panel, toda toma sin comentario propio (llamada, sin método o
  reasignación) corre una limpieza que quita la línea `Asignado` dejando
  el resto del contenido intacto; el resultado muestra `asignado_quitado`
  cuando hubo que limpiar. Tests-regla:
  `tests.test_lead_monitor.FinalizePickUpTests.test_injected_asignado_is_cleaned_for_own_take`,
  `...test_injected_asignado_removed_preserving_notes`.
- **Una persona por bandeja y horario**: la franja del usuario logueado
  ya no puede pisar la de un auxiliar en la misma bandeja — los PUT de
  `schedule` y `equipo` responden 400 y la UI avisa en vivo y con pop-up
  al agregar la franja. Además el minuto límite compartido ahora cuenta
  como solape (…–12:00 + 12:00–… pisa el minuto 12:00, igual que la
  evaluación inclusiva del turno): contiguas de verdad es 11:59/12:00.
  Tests-regla:
  `tests.test_monitor_store.SolapePropioEquipoTests`,
  `tests.test_ui_server.UiServerMonitorTests.test_franja_no_puede_solapar_al_otro_editor`.
- **Toma de leads sin comentario de asignación**: el Monitor ya no escribe
  `Asignado` cuando el lead queda con el usuario del bot. Tanto la toma
  propia como la reasignación y la distribución por archivo guardan Contact
  Client sin modificar `Otra información`. Se elimina el generador sin uso
  de `Asignado - <método>`. La documentación del envío real de WhatsApp
  continúa separada de la toma. Tests-regla:
  `tests.test_lead_monitor.FinalizePickUpTests.test_toma_simple_o_reasignada_no_escribe_comentarios`
  y `tests.test_run_distribucion_queue.DistributeOneLeadTests.test_pickup_y_reasignacion_no_escriben_comentarios`.

## [1.5.0] — 2026-11-04

### Corregido

- **Reinicio del navegador espera a que el Edge viejo muera**: tras el
  taskkill, el relanzamiento ahora aguarda a que desaparezcan los procesos
  del perfil dedicado (antes solo esperaba a que el puerto soltara). Sin la
  espera, el nuevo arranque se delegaba al Edge que aún se estaba cerrando
  y el puerto de depuración nunca abría — el loop de navegador_trabado que
  se veía tras los reinicios programados (RAM).
  Test-regla: `tests.test_ui_server.MonitorTickTests.test_restart_browser_waits_for_profile_processes_to_die`.

### Agregado

- **Distribuir leads — modo prueba**: casilla "Modo prueba" en la vista
  previa (banner violeta, mismo estilo que el Monitor de Bandeja). Con la
  casilla activa el botón pasa a "Probar (sin guardar)": el runner abre cada
  lead, lee el propietario real y, para los que se reasignarían, verifica en
  el modal "Cambiar propietario" que el nombre del auxiliar existe como
  usuario — siempre cancela, nunca pulsa Pick Up ni confirma. Resultados
  `prueba_*` en la tabla con banner "Simulación — nada se guardó".
  Cambio OpenSpec `distribuir-leads-modo-prueba`.

### Cambiado

- **Lookup "Cambiar propietario" — diagnóstico y foco**: `_pick_owner_option`
  hace click en el input antes de tipear (los combobox de Lightning pueden
  ignorar `send_keys` sin foco) y, cuando la opción no aparece, la
  simulación guarda en `detalle` lo que el desplegable mostraba (texto
  tipeado + opciones vistas) — el dato que explica un "nombre no
  encontrado". Herramienta nueva `debug_owner_lookup.py` para inspeccionar
  el lookup en vivo. Tests-regla:
  `tests.test_lead_monitor.PickOwnerOptionTests`,
  `tests.test_run_distribucion_queue.SimulateOneLeadTests.test_nombre_no_encontrado_detail_shows_what_lookup_saw`.
- **Distribuir leads — columna Lead persistente**: la cola y el resultado
  guardan el `nombre` del lead (local, en `queues/`); la tabla de
  Resultados lo muestra como link a Salesforce igual que la vista previa.
  Al entrar a la vista se cargan solos los últimos resultados — tras un
  F5 queda todo como estaba. Test-regla:
  `tests.test_run_distribucion_queue.DistributeOneLeadTests.test_entry_carries_lead_nombre`.
- **Distribuir leads — Detalle y semáforo en Resultados**: el Detalle de los
  reasignados muestra `propietario anterior → persona destino` (antes decía
  solo "propietario: X" y parecía el dueño final). La celda Resultado se
  pinta: verde (reasignado / ya asignado), ámbar (cola excluida) y rojo
  (errores y "nombre no encontrado").
- **Distribuir leads — colas ya gestionadas (MX/CO)**: `SKIP_OWNERS` suma
  `MX_LEAD_COLD`, `MX_LEAD_EXPORT_GETLEAD`, `CO_LEAD_COLD` y
  `CO_LEAD_EXPORT_GETLEAD`: un lead ya derivado al canal frío/export de
  cualquier país (lista vieja) no se toca — solo se lista, con la celda
  "cola excluida" resaltada en ámbar. Tests-regla:
  `tests.test_run_distribucion_queue.DistributeOneLeadTests.test_other_country_managed_queues_are_never_touched`,
  `...SimulateOneLeadTests.test_other_country_managed_queues_are_listed_only`.

### Corregido

- **Distribuir leads — resultados mezclados entre corridas**: el archivo de
  resultados acumulaba corridas; tras una simulación, la corrida real
  mostraba estados viejos. Ahora cada corrida arranca con el resultado
  limpio. Test-regla:
  .


- **Reasignación por hora de ingreso (completa)**: el fix de 1.4.3 no
  alcanzaba porque, con la franja propia vigente al momento de la toma, el
  ciclo descartaba al equipo antes de mirar la hora de ingreso — un lead
  de las 13:59 (turno de Andres) tomado a las 14:01 quedaba con el usuario
  logueado. Ahora el destino se decide lead por lead con su Fecha de
  creación (solo si es de hoy); la toma sigue exigiendo cobertura vigente.
  Además el minuto final de la franja es inclusivo ("12:00–13:59" cubre
  13:59). Test-regla:
  `tests.test_lead_monitor.RunBandejaCycleTests.test_lead_ingresado_en_turno_del_equipo_se_reasigna`.

## [1.4.3] — 2026-10-30

### Corregido

- **INICIAR.bat en PCs nuevas**: espera al servidor hasta 60 s (antes 15 s;
  el primer arranque con antivirus escaneando el Python portable superaba
  el límite).
- **verificar_pc sin falso fallo de pip**: con Selenium ya importable
  (Python portable del paquete, sin pip) no se exige pip. Test-regla:
  `tests.test_verificar_pc.PipSeleniumTests.test_no_exige_pip_si_selenium_importa`.
- **Reasignación por hora de ingreso**: la encargada del lead se elige por
  la Fecha de creación del reporte (hora de entrada a la cola), no por la
  hora en que el bot lo toma — un lead ingresado minutos antes del cambio
  de turno ya no cae en la franja siguiente por la demora de toma.
  Test-regla: `tests.test_lead_monitor.ReassignOwnerTests.test_encargada_para_lead_usa_hora_de_ingreso`.
- **Marca del header**: "LBS REC" pasa a "GBS REC". Test-regla:
  `tests.test_ui_monitor.UiMonitorViewTests.test_header_brand_shows_gbs_rec`.
- **Modo prueba del monitor resaltado**: con la casilla tildada, la tarjeta
  de estado se tiñe de violeta, aparece el chip "⚠ MODO PRUEBA", un banner
  bajo la tarjeta aclara que no se toma ningún lead y la casilla con su
  sección "Comportamiento" quedan resaltadas. Test-regla:
  `tests.test_ui_monitor.UiMonitorViewTests.test_dry_run_indicator_is_present_in_markup`.
- **Chip "MODO PRUEBA" quitado**: redundante con la tarjeta violeta y el
  banner; además su `display:inline-flex` pisaba la clase `hidden`.
- **Tarjeta de estado congelada en "En espera"**: el servidor escribía
  `paused_reason` pero no lo empujaba por SSE (la pausa no genera
  `cycle_start/end`), así que la vista mostraba un motivo viejo mientras el
  monitor ya tomaba leads. Ahora el tick emite `monitor_state` con
  `paused_reason` y `last_cycle_at` tanto al pausar como al cerrar el ciclo,
  y la UI los aplica al estado en vivo. Test-regla:
  `tests.test_ui_server.MonitorTickTests.test_tick_pause_broadcasts_reason_to_sse`.
- **Casilla "Notificar" que "saltaba"**: `toggleNotify` no releía el estado
  y el evento SSE `monitor_state` no mapeaba `notificar`, así que tras el
  broadcast la casilla volvía al valor viejo (parecía doble clic y podía
  dejar los avisos de Windows apagados sin saberse). Ahora el toggle recarga
  el estado y el SSE actualiza el flag. Además, si el toast nativo falla
  queda registrado en el log del servidor en vez de fallar en silencio.

### Cambiado

- **Revisión visual de Inicio y Monitor**: encabezado con el degradado
  azul-violeta original; tarjetas claras que se vuelven azules con texto e
  iconos blancos en hover y foco de teclado, sin desplazamiento. El monitor
  conserva sus colores originales y opciones más legibles. Solo CSS;
  sin shadcn ni nuevas dependencias.

### Agregado

- **Armado reproducible del paquete**: `packaging/` versiona INICIAR.bat,
  LEEME.txt, RECOGER_DIAGNOSTICO.bat y VERIFICAR_PC.bat;
  `packaging/build_zip.py` arma `dist/DocumentadorPredictivo_v<versión>.zip`
  desde la fuente y lo valida.
- **Paquete con verificación de PC**: `VERIFICAR_PC.bat` corre
  `verificar_pc.py` con el Python del paquete (políticas de Edge, depuración
  remota, adjunte de Selenium, acceso a Salesforce) y deja
  `reporte_verificacion_pc.txt`. `RECOGER_DIAGNOSTICO.bat` suma
  `navegador.log`, `guardian.log` y ese reporte al `diagnostico_bot.zip`.
- **Vía TDD para cambios chicos**: nueva Fase 0.5 en `AGENTS.md` clasifica
  cada cambio (TDD vs SDD) con una checklist de 6 criterios confirmada por el
  usuario. `harness.py` gana `tdd-red <test_id>` (exige que el test falle,
  con aviso si falla por error y no por aserción) y `tdd-green <test_id>`
  (test + suite `unit` + `ruff check .`). Nuevo skill `tdd`
  (`.devin/skills/tdd/` + copias en `.windsurf/` y `.codex/`), reglas y
  workflows `/tdd` por IDE. Test-regla: `tests.test_harness_tdd`.

## [1.4.2] — 2026-10-27

### Cambiado

- **Monitor de Bandeja — estado visible**: tarjeta de estado con semáforo
  según el estado real (verde activo, ámbar en espera, rojo requiere atención,
  gris apagado); ya no muestra "activo · pausado" a la vez. El botón "Monitor
  activo — tocar para pausar" pasa a ser un interruptor Encendido/Apagado
  dentro de la tarjeta. Las opciones se agrupan en dos columnas
  (Comportamiento / Avisos). Intervalo del monitor: 120 s ("~2 minutos").
- **Aviso único de Windows**: la casilla "Notificar" ahora enciende/apaga el
  toast nativo con colores que emite el servidor (`/api/monitor/notify`) y
  "Probar aviso" dispara ese mismo toast (`/api/monitor/notify-test`). Se
  eliminó la notificación gris del navegador, que salía duplicada.

### Corregido

- **Monitor de Bandeja — detección invisible**: cuando el reporte se leía
  pero ningún lead matcheaba el "propietario sin asignar" (nombre de cola
  mal configurado, columna fuera de vista, estado distinto), el ciclo no
  dejaba rastro: parecía que "el bot no toma ni lista nada". Ahora cada
  ciclo loguea `[monitor] XX bandeja: N filas, M sin asignar`, lista los
  propietarios vistos cuando hay 0 coincidencias, y cuenta los QUALIF
  omitidos por estado ≠ al esperado. El match de propietario además es
  insensible a mayúsculas.
- **Monitor de Bandeja — lista vacía**: la fila "Todavía no se detectaron
  leads" salía aplastada (`line-height: 0` de la tabla); ahora tiene clase
  propia con alto y padding legibles.

## [1.4.1] — 2026-10-22

### Corregido

- **Bandeja MX**: ya toma leads — estaba deshabilitada y vacía en el estado
  persistido. Además el reporte con 0 registros mostraba "Sin resultados"
  dentro del iframe del visor sin renderizar la grilla → quemaba el timeout
  de 30 s por ciclo con un `bandeja_error` invisible (solo iba por SSE).
  Ahora `ReportEmptyError` devuelve bandeja vacía al instante y los errores
  de bandeja quedan en el log.
- **Edge fantasma**: cuando el debugger estaba caído, `create_driver`
  lanzaba un Edge oculto con `--remote-debugging-port=0` (puerto aleatorio)
  y sin las flags anti-suspensión; el reinicio no podía matarlo porque
  buscaba el PID por puerto. Ahora el attach falla con error claro y
  `restart_browser` localiza el Edge del perfil por `--user-data-dir`.
- **Vista de columnas no persistía entre navegadores**: `localStorage` es
  por perfil y el corporativo borra datos de sitio al cerrar. Nuevo
  endpoint `/api/ui-prefs`: la vista de columnas y los toggles de
  sonido/notificar se guardan en `ui_output/ui_prefs.json` del servidor y
  siguen al usuario a cualquier navegador (migra lo local automáticamente).
- **Notificación de Windows muda**: la casilla "Notificar" venía tildada
  pero el permiso del navegador solo se pedía al retildar → quedaba en
  `default` y el aviso salía en silencio. Ahora se pide en el primer gesto
  sobre la página, la casilla avisa si quedó bloqueada, y hay botón
  "Probar aviso" para verificar sin esperar un lead.
- **Toast del backend solo cubría `tomado`**: ahora también avisa cuando
  entra un lead nuevo a la bandeja (una vez por lead; los ya listados no
  repiten en cada ciclo).

## [1.4.0] — 2026-10-21

### Agregado

- **Equipo del monitor**: sección con personas auxiliares (nombre + franjas
  horarias). Con una franja del equipo vigente, el lead se toma con el usuario
  central y se **reasigna** a la persona de turno (lookup del propietario con
  verificación). Sin franja propia ni del equipo no hay turno: nada se toca.
- **Horario estricto**: los leads solo se toman dentro de una franja vigente.
  "Revisar ahora" fuera de turno corre en modo prueba: lista los leads como
  `detectado` sin abrirlos, y quedan reprocesables al asignar una franja.
- **WhatsApp automático** (opcional): leads de Argentina con preferencia
  WhatsApp reciben el primer mensaje tras el Pick Up verificado; "Otra
  información" registra `N INT Se envía WhatsApp dd/mm/YYYY HH:MM`.
- **Gestor de columnas** en la lista del monitor: ocultar, reordenar
  (arrastrando el encabezado) y redimensionar columnas; persiste en el
  navegador con "Restablecer vista". Filas compactas (~20 px), columna `⏱`
  con minutos desde la detección y número de orden descendente.
- **Click en nombre/apellido/ID** del lead abre el registro de Salesforce en
  otra pestaña.
- **Notificaciones de lead nuevo**: sonido opcional, resaltado de la fila y
  notificación del navegador (checkbox "Notificar"); el toast de Windows
  existente sigue avisando los leads tomados.
- **Auto-recuperación del navegador**: tras 3 ciclos seguidos sin conectar al
  navegador dedicado, el servidor lo reinicia solo (cooldown de 10 minutos,
  sin interferir con runs del bot). Tras el relanzado se cierra la pestaña
  `about:blank` inicial que quedaba huérfana.
- Franjas del equipo se **autoguardan** al agregar/quitar; la franja propia
  también al agregarla.

### Corregido

- `navegador_trabado` crónico: el attach WebDriver al perfil dedicado tarda
  ~37 s; el timeout de sesión subió de 15 s a 60 s.
- "Revisar ahora" ya no toma leads fuera de horario (modelo estricto).
- El autoguardado de franjas ya no agrega la franja mientras se teclea la
  hora: se agrega con "+ franja" y se persiste al instante.
- La ventana del monitor se adopta tras un reinicio en vez de duplicarse, y
  la pestaña temporal de trabajo no queda abierta.

## [1.3.0] — 2026-10-09

### Agregado

- **Monitor de Bandeja**: vista nueva que revisa las bandejas habilitadas cada
  ~1 minuto, detecta leads con el propietario "sin asignar" configurado y
  estado `Nuevo`, abre el registro y ejecuta `Pick Up` con verificación del
  propietario antes y después del clic. Nunca repite un Pick Up no confirmado.
- Bandejas por país (Argentina / Colombia / México) con URL del reporte y
  propietario "sin asignar" editables y persistidos; activación por bandeja.
- Franjas horarias `hh:mm` configurables; sin franjas el monitor corre siempre
  que esté activo.
- Notificaciones: banner + beep en la UI y toast nativo de Windows al asignar
  leads; el estado del monitor y los leads detectados llegan por SSE.
- Canal de eventos `GET /api/events` (SSE): la UI deja de releer el servidor
  cada 3 segundos; solo se actualiza cuando hay una novedad real.
- `server_guardian.py`: supervisa `ui_server.py`, lo reinicia con espera
  creciente si se cae o deja de responder, guarda `logs/server_crash_*.log`
  por caída y frena tras 5 caídas en 10 minutos con un marcador fatal.
  `INICIAR.bat` del paquete ahora lanza el guardián.

## [1.2.1] — 2026-10-07

### Corregido

- Identidad de intentos independiente del país: Python y UI comparan el ID
  completo de la columna posterior a fecha/hora en líneas INT, sin imponer
  cantidad de puntos, longitud numérica o alfabeto. Los IDs mexicanos ya
  documentados no se vuelven a escribir; no se borran duplicados históricos.
- Reconocimiento de `Sub cualificación`/`Sub cualificacion` en México tanto
  para seleccionar la opción como para verificar el valor persistido.
- Cierre bloqueado en revisión si estado o propietario no se pudieron leer;
  al reanudar una conversión pendiente se verifican también los picklists.
- Documentación: la UI bloquea colas sin intentos pendientes y no ejecuta si
  falla la sincronización. El servidor valida la copia congelada antes de
  lanzar el runner; un código 2 ya no sugiere reiniciar el navegador.
  El cierre sigue siendo independiente de los intentos pendientes.
- Puerto de depuración trabado: el servidor ahora hace una sonda real de
  sesión Selenium antes de lanzar el runner (que `/json` responda no basta).
  Si la sonda falla, reinicia el navegador dedicado **una sola vez** y
  reintenta, todo antes de tocar ningún Lead; solo si tampoco revive rechaza
  la tanda con 503.
- Pestañas duplicadas: al abrir o reiniciar el navegador dedicado se abre
  solo la pestaña que falta (app y Salesforce se detectan por host, así una
  pestaña de un Lead ya cuenta como Salesforce abierto). Las pestañas
  restauradas tras un reinicio tampoco se duplican.
- Propietario final del cierre por país: la conversión en México asigna
  `MX_LEAD_COLD` y en Colombia `CO_LEAD_COLD`; antes se exigía siempre
  `AR_LEAD_COLD` y un cierre exitoso quedaba como `conversion_no_verificada`.
- Verificación local: 283 tests, incluidos escenarios DOM y runner con datos
  sintéticos. Los pilotos reales por país quedan pendientes de autorización.
  La CLI OpenSpec continúa no disponible en esta máquina.

## [1.2.0] — 2026-10-06

### Agregado

- Selector de país/modo de campos en la vista de la cola del bot:
  **Argentina** (intentos en `Otra información`, motivo de cierre en
  `Comentario`) y **Colombia/México** (intentos en `Comentario`, motivo de
  cierre agregado al final de `Otra información` conservando el texto previo).
- Detección del país de la tanda por `TEL1` sobre **toda** la base Wolkvox
  (`91549` Argentina, `9352` México, `957` Colombia) con bandera e indicador
  visibles. Una base mezclada, con prefijos desconocidos o teléfonos vacíos
  bloquea la documentación y el cierre antes de tocar Salesforce; si el país
  detectado no coincide con el selector, la app ofrece cambiarlo.
- El modo de país viaja congelado en las colas de documentación, cierre y
  correcciones; los runners resuelven las etiquetas del campo desde ese
  valor y no pueden cambiarlo a mitad de ejecución.
- Los snapshots registran el campo físico y el modo de país, de modo que una
  lectura de `Otra información` (Argentina) nunca se aplique como evidencia de
  `Comentario` (Colombia/México) ni al revés.

### Seguridad

- Los teléfonos se usan solo localmente para detectar el país: nunca entran
  a colas, resultados, logs ni mensajes de error (los reportes muestran
  cantidades y categorías).

### Compatibilidad

- Las colas, snapshots y correcciones históricas sin `country` se interpretan
  como `argentina`, el comportamiento previo.

## [1.1.0] — 2026-10-03

### Agregado

- Cierre de Leads por lote desde la vista de cola del bot: checkbox
  "Incluir en cierre" por Lead, motivo exclusivo `Ilocalizable` o
  `Deja de interactuar`, selección masiva Todos/Ninguno y asignación de
  motivo a seleccionados. La decisión de cuándo cerrar es del auxiliar:
  no hay mínimo ni validación de cantidad de intentos.
- El bot de cierre (`run_close_queue.py`) edita Comentario, Cualificación
  y Sub-Cualificación con los literales exactos del motivo, guarda, verifica
  el estado `Cerrado` y ejecuta `Convert Lead → Yes`, confirmando el
  propietario final `AR_LEAD_COLD`. Los resultados quedan separados de los
  de documentación (`conversion_pendiente`, `conversion_no_verificada`,
  `cerrado_verificado`, `ya_cerrado`, `revision`, `conflicto`, `error`).
- Servidor local: `PUT /api/close-queue`, `GET /api/close-results` y
  `POST /run-close` con los mismos controles de token, prechequeo del
  navegador y exclusión mutua que la documentación.

### Seguridad

- La ejecución del cierre requiere confirmación explícita del lote en la
  UI; seleccionar o asignar motivos no escribe nada en Salesforce.

### Corregido

- Verificación posterior a `Convert Lead → Yes`: el bot ahora espera el
  resultado definitivo (`Cerrado + AR_LEAD_COLD`) durante el período de carga
  y la propagación del propietario, en lugar de cortar la comprobación con
  cualquier texto no vacío. También lee el nombre visible del lookup de
  propietario; Salesforce puede exponer el ID interno del usuario en `.value`.
  Esto evita falsos `conversion_no_verificada` y las recargas repetidas.

## [1.0.10] — 2026-10-03

### Corregido

- Falsos errores por lentitud de Salesforce: si la espera del editor tras
  Guardar vence, el bot ahora recarga el registro y verifica el valor
  persistido antes de declarar `error` — un guardado que completó de fondo
  ya no se reporta como fallido.
- Los motivos de error del log registran el tipo de excepción
  (`TimeoutException`, etc.) además del mensaje, que suele venir vacío.

## [1.0.9] — 2026-10-03

### Corregido

- Puerto de depuración trabado tras cada tanda: en modo adjunto
  `release_driver` no cerraba la sesión, así que cada ejecución dejaba un
  chromedriver y una pestaña huérfanos hasta que Chromium dejaba de aceptar
  sesiones nuevas. Ahora se cierra la pestaña de trabajo y la sesión:
  verificado en vivo que el navegador persistente queda abierto.

## [1.0.8] — 2026-10-02

### Agregado

- Al abrirse, el navegador dedicado deja la app como primera pestaña y
  Salesforce al lado (antes era al revés), tanto en
  "Reiniciar navegador del bot" como en `open_persistent_browser.py`.
- La app indica el requisito de estar logueado en Salesforce: en la
  pantalla de inicio y en la vista de cola del bot.

## [1.0.7] — 2026-10-02

### Corregido

- Sesión vencida explícita: al reiniciarse el servidor el token de la
  pestaña queda viejo y antes solo se veía "token inválido o ausente".
  Ahora cualquier 403 marca la sesión y la app indica
  "El servidor del bot se reinició: recargá la página (F5)", en "Ejecutar
  bot", "Reiniciar navegador del bot" y el indicador de sincronización.

## [1.0.6] — 2026-10-02

### Agregado

- Verificación previa en `POST /run`: si el navegador dedicado está cerrado
  el bot no arranca y la UI muestra cómo reabrirlo; si el puerto de
  depuración acepta TCP pero no responde HTTP (`/json/version`, señal de
  puerto trabado) indica usar "Reiniciar navegador del bot". Ya no se puede
  lanzar una tanda condenada a fallar.

## [1.0.5] — 2026-10-02

### Corregido

- La protección de `v1.0.4` usaba `client_config`, que el constructor público
  de `webdriver.Edge` no acepta: el bot fallaba con `TypeError` en cada
  ejecución adjunta. Se reemplazó por un watchdog con hilo que abandona la
  creación de sesión a los 15 s y libera el driver huérfano.

## [1.0.4] — 2026-10-02

### Corregido

- Si el puerto de depuración del navegador dedicado queda trabado (responde
  `/json` pero no crea sesiones WebDriver), el bot ahora falla en **15 s** con
  un mensaje claro en vez de colgar ~120 s sin abrir pestañas.
- La UI avisa cuando el bot termina con `exit_code != 0` ("reiniciá el
  navegador del bot") en lugar de quedar en silencio.

### Detalle técnico

- `create_driver` crea la sesión adjunta en un hilo con límite de 15 s
  (mecanismo corregido en v1.0.5).

## [1.0.3] — 2026-10-02

### Corregido

- Vista de cola: el panel "Texto actual en Salesforce" se contraía solo a los
  ~3 segundos porque el polling reconstruye la lista. El estado abierto se
  persiste por Lead y **los Leads recién guardados abren solos** el texto
  confirmado para verificación.
- Lista principal: el panel editable del snapshot también conserva su estado
  abierto entre re-renders.

## [1.0.2] — 2026-10-02

### Corregido

- Lista principal: un Lead pendiente con snapshot viejo ya no muestra el texto
  histórico del campo como si fuera el texto a documentar — y lo que es peor,
  "Copiar texto" ya no copia contenido viejo. Ahora la tarjeta muestra el
  texto a documentar (solo intentos pendientes) con rótulo explícito.
- El texto a documentar se numera desde el último `N INT` de la lectura local
  del campo (si existe), no desde el offset global: un Lead con 3 INT
  guardados muestra el pendiente como `4 INT`.
- Rótulos sobre el cuadro de texto: "Texto a documentar" (pendiente) vs
  "Documentado en Salesforce — última lectura local" (hecho).

## [1.0.1] — 2026-10-02

### Corregido

- Vista de cola: el snapshot histórico de `Otra información` ya no se muestra
  suelto debajo del Lead (parecía texto recién documentado). Ahora va
  colapsado en un `details` rotulado "Texto actual en Salesforce (lectura
  anterior…)", con fecha/hora de la lectura.
- La tarjeta muestra primero el bloque **"A documentar (intento nuevo)"** con
  resultado, fecha, hora y `call_id` de cada intento pendiente.
- En la lista principal, el detalle del snapshot indica la fecha de lectura en
  lugar del ambiguo "confirmada por bot".

## [1.0.0] — 2026-10-01

Primera versión etiquetada. Corrige el incidente de "falsos documentados"
detectado el 2026-10-01.

### Corregido

- Un Lead ya no se marca como documentado por un resultado o snapshot
  histórico que solo coincide por `lead_id`: el estado ahora es por
  Lead + `call_id` concretos.
- Resultados/snapshots legados (sin `run_id` ni `call_ids`) se muestran como
  `histórico` y no confirman intentos nuevos.
- La marca manual registra el conjunto de intentos visto al marcar
  (`manualDoneScope`): un intento nuevo del mismo CSV no hereda el check.
- La cola activa solo exporta intentos pendientes; `pollBotResults` no la
  reescribe mientras el bot corre.
- El bot es idempotente: antes de escribir en `Otra información` lee el campo,
  deduce los `call_id` presentes y agrega solo los faltantes. Estados nuevos:
  `ya_documentado` (sin escritura) y `revision` (intento no verificable).

### Agregado

- `attempt_identity.py`: extracción de `call_id` y partición de intentos.
- `run_id` estable por ejecución: el servidor congela la cola en
  `run_<run_id>.json` bajo lock; resultados, snapshots y métricas quedan
  enlazados a ese run.
- Snapshots con `run_id`, `call_ids`, `content_hash` y `read_at`.
- Botón "Reiniciar navegador del bot" (`POST /api/restart-browser`).
- Badge de versión en el pie + aviso si el servidor tiene versión distinta.
- 21 tests nuevos (identidad, cola, snapshots, servidor, UI en Node `vm`).

### Compatibilidad

- El formato de cola/resultados/snapshots gana campos nuevos pero acepta los
  archivos anteriores (se tratan como históricos).

## Historial previo (versiones retroactivas `0.x`)

Las fases de desarrollo previas a la primera versión estable fueron etiquetadas
retroactivamente sobre sus commits originales, para mantener la trazabilidad.
`git checkout v0.x.y` reconstruye cada estado histórico.

### [0.4.0] — commit `9a3d1e7`

Documentación automática con guardado verificado y cola viva en la UI
(bot en modo `--auto`, verificación post-guardado, polling en vivo).

### [0.3.1] — commit `35a451f`

Aviso de columnas omitidas del CSV y alto de fila ajustable en la UI.

### [0.3.0] — commit `1fdf366`

UI local para leads `AR_LEAD_QUALIF`: selección de cola, snapshot y progreso.

### [0.2.0] — commit `e0850e1`

Automatización local asistida de Salesforce (Selenium + Edge dedicado,
modo supervisado sin guardar).

### [0.1.0] — commit `7119405`

Aplicación inicial de campañas predictivas: carga del CSV, normalización,
generación de archivos Wolkvox y documentación manual de intentos.
