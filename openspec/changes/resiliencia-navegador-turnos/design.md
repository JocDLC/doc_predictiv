## Context

Estado verificado el 2026-12-05 sobre el commit `ea10ffa`.

- Un solo proceso `ui_server.py` (puerto 8765) orquesta el monitor de bandeja
  (ciclo cada 120 s), la apertura y cinco runners lanzados como subproceso.
- Un solo Edge dedicado (perfil fijo, CDP `127.0.0.1:9222`) lo comparten todos.
  **Restricción del usuario: un único navegador y un único perfil.** Los
  analistas no manejan dos ventanas ni dos inicios de sesión.
- Regla de negocio: un lead de bandeja debe tomarse en los primeros 10 minutos
  desde su ingreso. Por eso el monitor tiene prioridad sobre cualquier bot.
- Hoy el monitor se pausa entero (`run_activo`) mientras hay un bot vivo, y los
  bots de tipo distinto arrancan en paralelo, cada uno con su sesión WebDriver,
  sin coordinación entre sí.

Mediciones (historial `ui_output/monitor_history`, 1–5 dic, solo eventos del
servidor real: la suite de tests escribe hoy en ese mismo historial y sus 1100
eventos sintéticos se excluyen por `origen.usuario` vacío):

| Medida | Valor |
| --- | --- |
| Ciclos en franja correctos / fallidos | 331 / 32 (8,8 % fallidos) |
| Fallos por conexión al navegador | 29 de 35 errores (83 %) |
| Rachas de 3 o más ciclos fallidos seguidos | 8 (máxima: 5 ciclos) |
| Ciclos pausados por `run_activo` | 74 (~2,5 h) |
| Reinicios que no levantaron el puerto | 5 |
| Latencia ingreso→toma | p50 3,1 min · p90 6,7 min · 3 de 59 sobre 10 min |
| Causa de las 3 tomas tardías | 1 por `run_activo`, 1 por ciclos fallidos, 1 mixta |
| Duración de un ciclo del monitor | p50 19 s · p95 57 s · máx 90 s |
| Duración de un lead de documentación | ~17 s |

Causa externa documentada del adjunte colgado: ChromeDriver se bloquea al
adjuntarse a un navegador ya abierto cuando alguna pestaña está inactiva o sin
responder (Chromium issue 405934870, Selenium #14906, playwright #41093). El
riesgo está en cada `NEW_SESSION`, no en el trabajo posterior.

## Goals / Non-Goals

**Goals:**

- Recuperar la vigilancia de la bandeja en menos de 5 minutos tras el primer
  fallo de conexión, sin intervención del analista.
- Que el monitor siga tomando leads mientras corre un bot.
- Que ningún reinicio del navegador ocurra con un bot a mitad de un lead, ni
  que un bot se despache contra un navegador sin calentar.
- Que el analista se entere solo cuando la vigilancia está comprometida.
- Dejar medido si los cambios funcionaron (antes y después con la misma
  consulta sobre el historial).

**Non-Goals:**

- Segundo navegador, segundo perfil de Edge o segundo servidor local.
- Paralelismo real de dos bots al mismo tiempo (opción C, pendiente).
- Servidor central (pendiente en `MEMORY.md`).
- Reescribir los flujos de Selenium sobre otra librería.
- Cambiar formatos de cola, resultado o snapshot.

## Decisions

### D1. Excepción tipada para el fallo de adjunte

`create_driver` lanza `BrowserAttachError(RuntimeError)` con atributo
`wedged: bool` en lugar de un `RuntimeError` genérico. `_monitor_cycle`,
`_attach_session_once` y los runners clasifican por tipo
(`isinstance(error, BrowserAttachError) or is_driver_wedge(error)`).

- Alternativa descartada: depender solo de `is_driver_wedge`. Dejaría sin
  detectar el fallo dominante, cuyo mensaje no contiene ninguna de sus marcas.
- Alternativa descartada: conservar el matching de texto (`"navegador"`,
  `"depuraci"`). Clasifica como navegador trabado cualquier mensaje que
  contenga esas palabras.
- Compatibilidad: hereda de `RuntimeError`, así que los `except RuntimeError`
  existentes siguen funcionando durante la migración.

### D2. Semántica del contador de auto-reinicio

Tres resultados posibles de un ciclo, no dos:

| Resultado | Efecto en `consecutive_browser_failures` |
| --- | --- |
| Conectó (ciclo correcto, o error posterior a conectar) | vuelve a 0 |
| No conectó (`BrowserAttachError` o wedge de transporte) | suma 1 |
| Indeterminado (falló antes de intentar conectar) | no cambia |

Tras un fallo de conexión el siguiente intento ocurre a los 30 s en vez de
esperar el intervalo completo. El auto-reinicio dispara al segundo fallo
consecutivo. El cooldown de 300 s se conserva. Presupuesto: primer fallo →
reintento a los 30 s → reinicio → calentamiento → ciclo correcto en menos de
5 minutos.

### D3. Ningún descarte de sesión bloquea

Una única función de descarte, siempre en hilo daemon. La usan
`_monitor_driver` (cuando la sonda falla), `apertura_preview`, `restart_browser`
y el `except` del ciclo. La sonda `current_url` de `_monitor_driver` corre con
un tope de 10 s; si no responde, la sesión se descarta sin esperar el timeout
de lectura de 120 s.

### D4. El hilo del monitor no muere

`monitor_loop` envuelve cada tick en `try/except Exception` con log y evento
de historial. `_monitor_cycle` pasa a tener un único `try/finally` que cubre
desde la lectura del estado hasta el registro del historial.

### D5. Revive seguro en runners

Una función compartida `revive_driver_or_none(...)` en `browser_factory.py`:
libera la sesión vieja, intenta crear una nueva y devuelve `None` si falla.
Con `driver is None` el runner deja de procesar: los leads restantes quedan
como `pendiente` (reintentables), no como `error`, y el proceso sale con un
código distinto de cero y un mensaje claro. `fail_lead` y la captura de
pantalla toleran `driver=None`.

El runner de documentación **no** reintenta el lead afectado: una escritura
repetida puede duplicar el comentario. Se conserva el comportamiento actual
(el lead queda en `error` una vez) hasta que una tarea aparte demuestre la
idempotencia.

### D6. Ventana perdida no es sesión muerta

`"no such window"` sale de `_DEAD_SESSION_MARKERS`. Nueva función
`is_window_lost(error)`. Ante ventana perdida el runner abre una pestaña con
`driver.switch_to.new_window("tab")` y reintenta; solo si eso falla se trata
como sesión muerta. El monitor ya repone su ventana con
`ensure_monitor_window`.

### D7. Reinicio seguro y barrera de calentamiento

- `_ensure_browser_ready` nunca reinicia si hay una operación viva: devuelve
  error y la corrida se encola.
- `restart_browser` solo corre con el testigo en modo exclusivo (D8).
- Tras reiniciar, el navegador queda en estado `calentando` hasta que se
  cumplan las tres condiciones: pestañas restauradas, una pestaña de
  Salesforce con `document.readyState == "complete"` y sesión autenticada
  (evaluado por la sesión CDP plana que ya usa `background_eval`), y un mínimo
  de 20 s desde el relanzamiento. Tope: 120 s; si no se alcanza, el estado
  pasa a `calentamiento_fallido` y se emite alerta.
- Mientras el estado es `calentando`, ni el ciclo del monitor ni el despacho
  de bots adquieren el testigo.
- Si el puerto no abre tras el reinicio, se registra evento de historial, se
  emite evento SSE y se muestra en la UI (hoy solo queda un `print`).

### D8. Testigo del navegador (turnos por lead)

Módulo nuevo `automation_salesforce/browser_lease.py`, respaldado en
`ui_output/browser_lease.sqlite3`.

- Por qué SQLite y no memoria del servidor: los runners son subprocesos que
  sobreviven a un `/api/reload` del servidor; un testigo en memoria se
  perdería con ellos vivos. Coincide con la decisión vigente del proyecto
  (SQLite para estado transaccional, JSON para colas).
- Por qué no un lockfile: hace falta prioridad, orden de llegada y caducidad.

Modelo:

```
lease(resource PK, holder, kind, acquired_at, heartbeat_at, epoch)
waiters(holder PK, kind, priority, requested_at, heartbeat_at)
```

Reglas:

1. Un solo titular por recurso. Adquirir es una transacción `BEGIN IMMEDIATE`.
2. Clases y prioridades: `monitor` (ciclo, revisión manual, lectura previa de
   la apertura y reinicio del navegador) = 0; `apertura` (toma de QUALIF
   confirmada) y `bot` = 1. Dentro de la misma prioridad, orden de llegada:
   apertura y bot se alternan lead por lead.
3. Un solicitante obtiene el testigo si está libre o caducado **y** no hay en
   espera otro de mayor prioridad con latido vigente.
4. Latido: el titular renueva cada 10 s. Sin latido por 180 s el testigo se
   considera caducado (titular muerto) y se puede tomar.
5. El bot adquiere antes de cada lead y libera al terminarlo. Nunca libera a
   mitad de un lead: las escrituras y el clic reservado de WhatsApp quedan
   dentro de un mismo turno.
6. El monitor adquiere antes del ciclo y libera al terminar. Si no lo obtiene
   en 120 s registra `espera_turno` y reintenta en el siguiente tick. La
   apertura de QUALIF adquiere y libera por lead, igual que un bot, para que
   una distribución en curso avance mientras se toman los QUALIF.
7. `epoch` aumenta en cada reinicio del navegador. El bot compara el `epoch`
   al adquirir: si cambió, recrea su sesión antes del lead en vez de fallar
   primero.
8. Sin servidor (runner lanzado por consola) el testigo funciona igual porque
   es un archivo; si el archivo no se puede abrir, el runner sigue en modo
   solitario y lo deja en el log.

Un bot a la vez: el despacho del servidor admite un único bot vivo; los demás
se encolan en `pending_operations` (ya existe y ya se muestra en la UI).
Constante `MAX_BOTS_ACTIVOS = 1`. Subirla a 2 es la opción C y queda fuera.

Costo esperado para el analista (simulación con los tiempos medidos): un bot
en franja tarda entre 25 % y 30 % más, porque cede un ciclo del monitor
(media ~29 s) cada 120 s. Tope aceptado: 50 % (1 + p95 del ciclo / intervalo).
El monitor espera como máximo la duración de un lead (27 a 43 s en la
simulación) y la toma queda en p90 ~3,4 min, máximo ~4,3 min.

Las dos combinaciones que pidió el usuario quedan cubiertas: monitor de
bandeja + un bot (documentación, distribución, cierre, lectura o
laboratorio), y toma de QUALIF (apertura) + distribución.

Sustituye a REQ-809 del cambio `tomar-leads-automatico` (monitor saltea el
ciclo con bot activo; arranque de bot rechazado con 409 durante un ciclo).

### D9. Menos adjuntes

- La sonda `debugger_session_attachable` antes de lanzar un bot se omite si el
  monitor completó un ciclo correcto en los últimos 180 s. El adjunte del
  propio runner es la sonda real.
- Antes de cada adjunte se cierran o recargan por CDP los targets colgados
  (extiende `close_stuck_debugger_targets`, que hoy solo cubre `about:blank`
  y NTP). Esto es un **spike**: primero reproducir el cuelgue con una pestaña
  inactiva y medir si el remedio lo evita. Si no lo evita, se documenta y no
  se integra.

### D10. Alertas

Una alerta tiene `codigo`, `desde` y `mensaje`. Códigos iniciales:
`monitor_sin_vigilancia` (en franja, encendido, más de 5 min sin ciclo
correcto), `sesion_salesforce_vencida`, `reinicio_fallido`,
`calentamiento_fallido`. Cada código emite un aviso de Windows al activarse
(no en cada ciclo), una franja persistente en la UI mientras siga activo, y un
evento `alerta` en el historial al activarse y al resolverse. El umbral de
5 minutos deja margen frente al plazo de 10.

### D11. WhatsApp

No se duplican tareas. Este cambio:

- Depende de D7 para que un lote nunca salga contra un navegador frío.
- Corrige `document_wa_sent.mark_confirmed` moviéndolo a un método atómico de
  `LaboratoryStore` (una sola transacción). El `UPDATE` de reservas **no**
  cambia su `WHERE`: la clave primaria es `(org_source, lead_id, channel)`,
  hay una fila por lead.
- Retoma las tareas abiertas de `endurecer-confirmacion-whatsapp-laboratorio`
  en su propio cambio, después de la fase de estabilidad.

### D12. Pruebas adversariales y contrato de código que fijan

Las pruebas se escribieron antes que el código (carpeta
`automation_salesforce/tests/`). No abren Edge ni tocan Salesforce: usan
navegador simulado, IDs sintéticos (`00QSYN…`), reloj virtual y SQLite
temporal.

| Archivo | Qué ataca |
| --- | --- |
| `sinteticos.py` | Soporte: datos sintéticos, reloj virtual, modelo de referencia del testigo, simulador de turnos, marca `pendiente` |
| `test_adversarial_turnos.py` | Contrato del testigo (T01–T14), simulación con fallas (S01–S08), presupuestos de desempeño (P01–P05) |
| `test_adversarial_navegador.py` | Código productivo de las fases 1 a 5 (N01–N18) |
| `test_adversarial_integracion.py` | Aislamiento, apertura, testigo dentro del producto, alertas y corrida conjunta (I01–I14) |
| `fixtures/rangos_normales.json` | Tiempos normales medidos por tarea y presupuestos |

Mecanismo `@pendiente(fase, tarea)`: mientras la fase no está implementada la
prueba es un fallo esperado y la suite queda en verde. Al implementar la
tarea la prueba pasa, unittest lo informa como éxito inesperado y la suite
queda en rojo hasta quitar la marca. Con `ADVERSARIAL_FASE=<n>` las pruebas de
las fases hasta `n` corren sin marca: así se exige una puerta.

Nombres que el código nuevo MUST respetar (las pruebas los usan):

| Módulo | Nombre | Forma |
| --- | --- | --- |
| `browser_factory` | `BrowserAttachError(mensaje, wedged=bool)` | hereda de `RuntimeError` |
| `browser_factory` | `is_window_lost(error) -> bool` | ventana perdida, sesión viva |
| `browser_factory` | `evaluar_calentamiento(segundos, pestanas_restauradas, salesforce_listo)` | `"calentando"`, `"listo"` o `"calentamiento_fallido"` |
| `ui_server` | `estado_calentamiento()` | mismo vocabulario; lo consultan el ciclo y `_drain_pending_locked` |
| `ui_server` | `last_ok_cycle_monotonic` | instante del último ciclo correcto |
| `ui_server` | `TURNOS_ACTIVOS` | interruptor de la fase 3 |
| `ui_server` | `_monitor_history_dir` | respeta la variable `DOCUMENTADOR_HISTORY_DIR` |
| `browser_lease` | `BrowserLease(path, clock=time.time, ttl_seconds=180)` | `try_acquire(holder, kind)`, `release(holder)`, `heartbeat(holder)`, `cancel(holder)`, `current_holder()`, `epoch()`, `bump_epoch()` |
| `browser_lease` | `open_lease(config) -> BrowserLease` | importado por nombre en `ui_server` y en cada runner |
| `monitor_store` | `sin_vigilancia(segundos_sin_ciclo_ok, en_franja, encendido) -> bool` | regla pura |
| `monitor_store` | `activar_alerta(state, codigo, mensaje, ahora) -> bool` | `True` solo al activarse |
| `monitor_store` | `resolver_alerta(state, codigo, ahora) -> dict` | incluye `duracion_s`; `None` si no estaba activa |
| `monitor_store` | `alertas_activas(state) -> list[dict]` | cada una con `codigo`, `desde`, `mensaje` |
| `monitor_history` | `registrar_alerta(history_dir, codigo, estado, origen=...) -> dict` | evento `alerta` sin PII |

Un reinicio que no abre el puerto emite un evento cuyo contenido incluye el
texto `reinicio_fallido`. Si un nombre de esta tabla resulta inconveniente al
implementar, se cambia en el código **y** en la prueba en el mismo commit,
dejando el motivo en `PLAN.md`.

Dos tipos de evidencia, que no se deben confundir:

- **Modelo**: S01–S08 y P02–P05 corren contra `TestigoReferencia`. Demuestran
  que la política de turnos cumple el plazo de 10 minutos y los presupuestos
  antes de construirla. No prueban el código productivo.
- **Producto**: T01–T14 contra `BrowserLease`, N01–N18 e I01–I14 ejercitan el
  código real con el navegador simulado.

Los tiempos reales por lead dependen de Salesforce y no se pueden medir sin
él: se vigilan después de cada despliegue con `medir_desempeno.py`, que
compara los resultados locales con `rangos_normales.json` (tolerancia 25 %).

## Risks / Trade-offs

- [Un bot muere con el testigo tomado] → caducidad por latido a los 180 s. El
  monitor queda sin turno como máximo 3 minutos; la alerta de 5 min cubre el
  resto.
- [El testigo caduca con el bot aún vivo pero lento] → dos sesiones mandarían
  comandos a la vez, que es el comportamiento actual; cada una trabaja en su
  pestaña. El latido corre en un hilo aparte del trabajo para que un lead
  lento no lo corte.
- [Un lead del laboratorio dura más que el margen del monitor] → tarea de
  medición: registrar duración por lead por runner y verificar p95 < 120 s.
  Si no se cumple, se documenta y se decide con el usuario.
- [Los analistas notan que un segundo bot ahora se encola] → la cola ya es
  visible; se agrega el texto "corre un bot a la vez; el monitor sigue
  activo". Es un cambio de comportamiento declarado.
- [El reinicio más rápido (2 fallos) dispara reinicios de más] → el cooldown
  de 300 s se conserva y cada reinicio queda en el historial para medirlo.
- [SQLite bloqueado por antivirus o disco] → modo solitario con log; nunca
  bloquea el trabajo.
- [La barrera de calentamiento demora un arranque sano] → mínimo 20 s, medido
  y ajustable por constante.

## Migration Plan

1. Fase 1 (estabilidad) y fase 2 (reinicio seguro) no cambian el
   comportamiento visible salvo recuperaciones más rápidas. Se despliegan
   primero y se miden al menos 3 días hábiles.
2. Fase 3 (turnos) entra detrás de una constante `TURNOS_ACTIVOS`. En `False`
   el sistema se comporta como hoy (`run_activo`). Vuelta atrás: poner la
   constante en `False` y recargar el servidor.
3. El `dist` se sincroniza con `python packaging/build_zip.py --sync-dist`
   solo después de cada puerta de aceptación.
4. Archivar con `openspec archive` cuando las puertas de `PLAN.md` estén
   cumplidas.

## Open Questions

- ¿El cuelgue del adjunte se evita cerrando o recargando targets por CDP? Lo
  responde el spike de la fase 2.
- ¿Cuánto dura un lead de laboratorio y de distribución en p95? Lo responde la
  medición de la fase 3.
- ¿El documentador puede reintentar el lead afectado sin duplicar? Queda
  fuera de este cambio.
