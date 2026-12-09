## Why

Los leads de bandeja deben tomarse en los primeros 10 minutos de ingreso.
Entre el 1 y el 5 de diciembre de 2026, 3 de 59 tomas superaron ese plazo
(17, 27 y 36 minutos) y las tres tienen causa medida: el monitor estaba
pausado por `run_activo` mientras corría un bot (74 ciclos, ~2,5 h en el
período) o encadenó ciclos fallidos por conexión al navegador (32 de 363
ciclos en franja, 8 rachas de 3 o más). Además un lote del laboratorio perdió
5 de 6 envíos por despacharse contra un navegador recién reiniciado.

## What Changes

- **Estabilidad del navegador**: el fallo de adjunte pasa a ser una excepción
  tipada; el contador de auto-reinicio solo cuenta fallos de conexión; todos
  los descartes de sesión dejan de bloquear; el hilo del monitor no puede
  morir en silencio; un revive fallido no deja al runner con una sesión
  liberada; una ventana perdida se repone sin recrear la sesión.
- **Reinicio seguro**: ningún camino reinicia el navegador con un bot a mitad
  de un lead; tras reiniciar hay una barrera de calentamiento que impide
  despachar ciclos y bots hasta que Salesforce esté cargado y autenticado; un
  reinicio que no levanta el puerto se avisa en la UI.
- **Turnos por lead** en el único navegador y perfil: un testigo (lease)
  persistente decide quién manda comandos. El monitor tiene prioridad; el bot
  suelta el testigo al terminar cada lead y lo retoma después.
  **BREAKING**: se elimina la pausa `run_activo` (el monitor ya no se detiene
  mientras corre un bot) y los bots de tipo distinto dejan de arrancar en
  paralelo sin coordinación: corre un bot a la vez y los demás se encolan con
  posición visible. Total simultáneo: monitor + un bot.
- **Alertas proactivas**: aviso de Windows y franja en la UI cuando el monitor
  lleva más de 5 minutos en franja sin un ciclo correcto, cuando la sesión de
  Salesforce venció, o cuando el reinicio falló.
- **WhatsApp**: se retoman las tareas pendientes del cambio
  `endurecer-confirmacion-whatsapp-laboratorio` (no se duplican acá) y se
  corrige la atomicidad de `document_wa_sent.mark_confirmed`.
- **Fuera de alcance, queda pendiente**: paralelismo real de dos bots al mismo
  tiempo (opción C) y servidor central. No se agrega un segundo navegador ni
  un segundo perfil de Edge.

## Capabilities

### New Capabilities

- `navegador-resiliencia`: detección tipada de fallos del navegador, descarte
  sin bloqueo, auto-reinicio acotado en tiempo, reinicio seguro y barrera de
  calentamiento.
- `turnos-navegador`: testigo persistente que serializa el uso del único
  navegador entre el monitor y los bots, con prioridad del monitor, cesión
  entre leads y cola visible.
- `monitor-alertas`: avisos proactivos al analista cuando la vigilancia de la
  bandeja está comprometida.

### Modified Capabilities

<!-- Ninguna en openspec/specs/. REQ-809 ("Convivencia con los runners
existentes") vive solo en el cambio sin archivar `tomar-leads-automatico`;
`turnos-navegador` lo reemplaza y design.md documenta la sustitución. -->

## Impact

- Código: `automation_salesforce/browser_factory.py`, `ui_server.py`,
  `lead_monitor.py`, `monitor_store.py`, `monitor_history.py`,
  `run_document_queue.py`, `run_close_queue.py`, `run_distribucion_queue.py`,
  `run_read_intentos_queue.py`, `run_laboratory_queue.py`,
  `document_wa_sent.py`, módulo nuevo `browser_lease.py`, y
  `documentador_predictivo.html` (cola, franja de alerta, textos de pausa).
- Datos: archivo nuevo `ui_output/browser_lease.sqlite3`. Sin cambios en los
  formatos de cola, resultado ni snapshot.
- API: `GET /status` y `GET /api/monitor` agregan campos (turno actual,
  calentamiento, alerta). Ningún campo existente cambia de significado salvo
  `paused_reason`, que deja de valer `run_activo`.
- Operación: el analista sigue con un solo navegador, un solo perfil y un solo
  login. Un bot en franja de monitor avanza algo más lento porque cede turnos.
- Documentación: `MEMORY.md`, `CHANGELOG.md`, `PROMPT_analisis_mapa_errores.md`
  (queda reemplazado por `PLAN.md` de este cambio).
