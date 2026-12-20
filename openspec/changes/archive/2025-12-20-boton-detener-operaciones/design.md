# Diseño — botón "Detener" global

## Context

Cada operación del bot (`distribucion`, `documentacion`, `cierre`,
`lectura`, `laboratorio`) corre como proceso hijo en
`running_operations: dict[str, Popen]` dentro de `ui_server.py`; las
encoladas viven en `pending_operations` (route/operation/position). La
"apertura" (recoger QUALIF fuera de horario) es distinta: corre en un
hilo del propio servidor y toma el testigo como `"apertura"` por lead.
Los runners toman el testigo del navegador con titular
`{operation}-{pid}` y lo liberan al terminar; si el proceso muere, el
turno queda retenido hasta el TTL de 180 s.

Los resultados se persisten por lead (`record_result` appendea al
`*.resultado.json`), así que matar un runner no pierde trabajo hecho.

## Goals / Non-Goals

**Goals:**

- Un endpoint autenticado que detiene cualquier operación viva o
  encolada al instante, sin importar en qué esté bloqueada.
- Liberar el turno del testigo sin esperar el TTL.
- Un botón global "⏹ Detener" en el header, visible en todas las
  secciones mientras haya algo corriendo o encolado.

**Non-Goals:**

- Parada graciosa lead-a-lead para los runners (el flag tipo laboratorio
  no sirve cuando el proceso está wedgeado, que es el caso que motiva el
  botón).
- Detener el monitor (ya tiene toggle) ni el reinicio de navegador en
  curso (se puede descartar su encolado).
- Persistir un estado "detenido" en disco: es un evento transitorio, no
  un estado nuevo del modelo.

## Decisions

### D1 — Kill directo del árbol, no flag cooperativo

`taskkill /PID <pid> /T /F` (patrón ya usado para matar el Edge del
perfil). Funciona con el proceso sano, zombie o colgado en socket — el
flag cooperativo jamás se chequea en un proceso bloqueado en read.

- Alternativa descartada: `proc.terminate()` — en Windows es
  `TerminateProcess` sin árbol; los hijos del runner (msedgedriver)
  quedarían huérfanos tomando el navegador.
- Alternativa descartada: flag stop gracioso primero + kill a los N s —
  más código y más latencia sin beneficio real: la única pérdida del
  kill es el lead en vuelo, que ya queda pendiente para la próxima
  corrida.

### D2 — Un endpoint genérico por nombre de operación

`POST /api/operations/stop` con `{"operation": "distribucion"}`:

1. Quita de `pending_operations` los items con esa `operation`
   (incluye el caso "solo encolada").
2. Si el proceso vive en `running_operations`, `taskkill /T /F` y se
   retira del dict (el watcher ya maneja `poll() is not None`, pero lo
   sacamos directo para que `/status` responda "libre" al instante).
3. `open_lease(config).release(f"{operation}-{pid}")` — la convención de
   titular es uniforme en los 5 runners.
4. Broadcast SSE `{"type": "operation", "status": "detenido"}`.

Un solo endpoint cubre todas las secciones: no hacen falta rutas por
operación ni contratos nuevos de cola.

### D3 — Apertura: flag cooperativo en el servidor

La recogida de QUALIF corre en un hilo del servidor (no se puede matar).
Se agrega `apertura_stop = threading.Event()`: el endpoint lo setea si
`operation == "apertura"`, el loop entre leads lo chequea y corta
devolviendo lo procesado. Es la única parada graciosa del cambio porque
no hay proceso que matar.

### D4 — Botón único en el header, no por sección

De todos modos `MAX_BOTS_ACTIVOS = 1` con turnos: hay a lo sumo una
operación viva. El botón se renderiza junto al indicador de estado
global cuando `/status` (o el SSE `operation`) reporta
`running_operations`/`pending_operations` no vacíos, rotulado con el
nombre de la operación ("⏹ Detener distribución"). Confirma con
`confirm()` nativo — mismo patrón que otras acciones destructivas de la
UI — y deshabilita mientras la petición vuela.

### D5 — Sin estado nuevo en disco

"Detenido" no se persiste: el watcher marca el proceso terminado y la UI
lo refleja como corrida finalizada normal (exit code de kill, como ya
ocurre cuando se mata por consola). No hay formato nuevo.

## Risks / Trade-offs

- **Kill a mitad de lead** → el lead queda sin resultado y se reprocesa
  en la próxima corrida (comportamiento ya aceptado para kills por
  consola; el usuario lo entiende como "los sin procesar quedan en la
  lista").
- **`msedgedriver` huérfano** → `taskkill /T` cubre el árbol; el ciclo
  del monitor además descarta sesiones wedgeadas solas.
- **Release del testigo por nombre construido** → si un runner cambia su
  convención de titular, el release falla y el TTL lo libera igual;
  queda cubierto por test que consulta el sqlite.
- **Doble clic en Detener** → idempotente: la segunda llamada responde
  409 "no hay operación en curso", sin efecto.

## Migration Plan

Sin migración: endpoint aditivo, UI aditiva, runners intactos.

## Open Questions

- Ninguna — el usuario ya eligió kill directo y botón global.
