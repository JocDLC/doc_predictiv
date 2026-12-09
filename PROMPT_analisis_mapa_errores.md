# Prompt — Plan de resiliencia a partir del mapa de errores

> **REEMPLAZADO el 2026-12-05.** El análisis ya se hizo. El plan vigente y
> ejecutable está en `openspec/changes/resiliencia-navegador-turnos/PLAN.md`.
> Este archivo queda como registro: el "fix pendiente" de `MaxRetryError` que
> menciona ya está implementado en el commit `f2ff183`.

> Generado el 2026-12-05 tras el incidente "monitor atascado + laboratorio con
> envíos de WhatsApp fallidos". Ejecutar con el modelo elegido siguiendo la
> metodología de `AGENTS.md` (Fase 0 contexto → Fase 0.5 clasificación →
> `/opsx:explore` para el análisis → `/opsx:propose` si se decide cambio).

## Objetivo

Analizar **todos** los errores catalogados en el mapa
`.archify/architecture-mapa-errores-20261202/mapa-errores.html`
(fuente estructurada: `candidate.json` en la misma carpeta) y producir un
**plan de remediación priorizado** que evalúe alternativas arquitectónicas —
incluida la propuesta del usuario de un **segundo servidor** (paralelismo +
failover de tareas) — y cualquier opción mejor que el análisis sugiera.

## Contexto del sistema (verificado el 2026-12-05)

- `ui_server.py` (puerto 8765): orquesta monitor de bandeja (ciclo c/120 s),
  apertura, y runners subprocess (`run_document_queue.py`, `run_close_queue.py`,
  `run_distribucion_queue.py`, `run_laboratory_queue.py`,
  `run_read_intentos_queue.py`). `running_operations` permite corridas en
  paralelo; `monitor_cycle_active` + `cycle_lock` serializan el navegador.
- **Un solo navegador dedicado** (Edge, perfil fijo, CDP `127.0.0.1:9222`)
  compartido por monitor, apertura y todos los runners — es el único punto
  de acoplamiento y el origen de casi todos los wedges.
- Autocuración existente: sonda de sesión → drop+recreate; 3 ciclos
  `navegador_trabado` → `restart_browser` automático (cooldown 300 s);
  reinicio programado cada 4 h; `_ensure_browser_ready` + sonda
  `debugger_session_attachable` antes de lanzar runners.

## Incidente real de referencia (5/12/2026)

1. `msedgedriver` del monitor wedge (sesión colgada, `/sessions` sin
   respuesta) → `MaxRetryError` **no clasificado como fallo de navegador** →
   auto-reinicio no disparaba; cada ciclo colgaba ~10 min re-sondeando el
   cadáver (`monitor_cycle_active=true` → corridas encoladas → falsa
   apariencia de "bot corriendo"). **Fix TDD propuesto y pendiente.**
2. Tras forzar la recuperación, el navegador se reinició (14:21:55Z) y un run
   del laboratorio se despachó **15 s después** (14:22:10Z) contra el Edge
   recién relanzado: 5/6 envíos de WhatsApp fallaron
   (`error_verificacion` — el Save nunca persistió) y 1 quedó
   `no_confirmado`/`sin_senal` (envío ambiguo, reserva permanente).
   → **GAP nuevo no mapeado**: los runners se despachan apenas el puerto
   responde, sin esperar a que el navegador "caliente" (session-restore +
   Lightning cargados). Falta una barrera de "browser warm".

## Errores del mapa (componentes `err-*` y `gap-*`)

| id | error | estado |
|---|---|---|
| err-sesion | Sesión WebDriver zombi (comando cuelga ~120 s) | ocurrió hoy; fix pendiente |
| err-puerto | Puerto CDP trabado (/json responde, NEW_SESSION no) | autocura existe pero parcial |
| err-ventana | NoSuchWindowException | RESUELTO |
| err-login | Sesión Salesforce vencida → session_lost | manejado (pausa) |
| err-reglas | no elegible / ya procesado / revisión | por diseño |
| err-escritura | valor no persistió / conv. sin verificar | verificación existe; causa raíz abierta |
| gap-runners | driver único por corrida: wedge mata el lote (runners no recrean sesión) | GAP |
| gap-error-mudo | excepción de toma → 'error' sin tipo | propuesto |

## Qué debe evaluar el plan (alternativas, no una sola)

1. **Segundo servidor/instancia** (propuesta del usuario): analizar viabilidad
   real — comparten el mismo navegador/perfil dedicado y la misma sesión de
   Salesforce; un segundo `ui_server` no elimina el SPOF del navegador ni del
   driver. Sopesar contra: segundo *navegador* dedicado (perfil+puerto propio)
   con afinidad de tareas; pool de sesiones WebDriver; cola de trabajo con
   leases/heartbeats para failover real.
2. **Runner-level self-healing**: los runners crean su sesión una vez; un wedge
   a mitad de lote mata el resto (gap-runners). Evaluar recreate-per-lead
   bajo presupuesto, watchdog de comando (como el del laboratorio) y
   abort-and-resume con diario (el laboratorio ya es resumible vía SQLite).
3. **Barrera de calentamiento post-restart**: no despachar runners/ciclos
   hasta que session-restore + Salesforce autenticado respondan
   (p. ej. sonda de "tab lista" o `browser_ready_since` con gracia).
4. **Clasificación de fallos de transporte**: el fix pendiente — mapear
   `MaxRetryError`/`ReadTimeout`/`WebDriverException` de transporte a
   `navegador_trabado` y dropear la sesión muerta sin re-sondeo.
5. **Observabilidad**: alerta proactiva cuando paused_reason=error persiste
   N ciclos (hoy el usuario lo descubre mirando la tarjeta).

## Entregables esperados

1. Tabla error → causa raíz → manejo actual → gap → remediación propuesta.
2. Decisión arquitectónica argumentada sobre "segundo servidor" vs
   alternativas (costo/riesgo/beneficio, qué SPOF elimina cada una).
3. Plan ordenado por impacto/esfuerzo, clasificado TDD/SDD por ítem según la
   checklist de `AGENTS.md` Fase 0.5.
4. Si se decide cambio estructural → `/opsx:propose` con delta specs.

## Archivos clave

- `automation_salesforce/ui_server.py` — `_monitor_cycle`, `_note_browser_failure`,
  `_monitor_driver`, `restart_browser`, `_drain_pending_locked`, `live_operations`.
- `automation_salesforce/browser_factory.py` — `create_driver`,
  `_create_driver_with_timeout`, `release_driver`, sondas CDP.
- `automation_salesforce/run_laboratory_queue.py` + `laboratory_store.py` —
  diario SQLite resumible, reservas de envío anti-duplicado.
- `automation_salesforce/ui_output/laboratorio/laboratorio.sqlite3` — diario
  real del incidente (campaign `lab_bd_enviar_whatsapp_05_12_2026`).
- `automation_salesforce/logs/ui_server.log` — timeline del wedge y el restart.
- `MEMORY.md`, `TROUBLESHOOTING.md`, `openspec/specs/` — decisiones vigentes.
