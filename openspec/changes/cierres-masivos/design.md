# Diseño: cierres-masivos

## Context

La app tiene hoy el cierre acoplado a la cola de documentación: solo se puede
cerrar un Lead que además esté marcado "Cola", y el auxiliar elige el motivo
sin ver el historial real de intentos. El contrato de cierre
(`lead_closure`), el runner (`run_close_queue.py`), la cola
(`cola_cierre_activa.json`) y el endpoint `/api/close-queue` ya están en
producción. Lo que no existe es una lectura de campos **en lote** sin
escritura: hoy el texto del campo solo se obtiene dentro de una corrida de
documentación (`cola_activa.snapshots.json`) o lead por lead interactivo.

## Goals / Non-Goals

**Goals:**

- Vista "Cierres masivos" desacoplada de la cola de documentación.
- Verificación en vivo: por Lead ID el bot copia el campo de intentos del
  país y la UI muestra Nº de `INT` y último intento antes de decidir.
- Ejecución del cierre con el contrato y runner ya existentes.

**Non-Goals:**

- Sugerir o validar motivos a partir del historial (decisión manual, como hoy).
- Nuevos motivos de cierre ni cambios en el contrato `lead_closure`.
- Escribir en Salesforce durante la verificación (la lectura es read-only).
- Reintentos/concurrencia: un solo runner a la vez, como el resto de la app.

## Decisions

### 1. Runner nuevo `run_read_intentos_queue.py` en vez de reutilizar el de documentación

El runner de documentación escribe intentos; no hay modo "solo leer" en lote.
Se crea un runner propio que replica la estructura de `run_close_queue.py`:
carga cola congelada → por Lead navega (`build_record_url`) → lee el campo del
país con `comment_reader` → cuenta `N INT` (`next_attempt_number` - 1) y
extrae la última línea INT → graba resultado. Sin sesión activa aborta en
`--auto` sin pedir input por consola (igual que el runner de cierre).

Alternativa descartada: extender `run_document_queue.py` con modo read-only —
mezclaría estados de escritura con lectura y complicaría el contrato de
resultados.

### 2. Cola propia `cola_lectura_activa.json` con el patrón vigente

Contrato: `{"operation": "read_intentos", "country": "argentina"|"colombia_mexico",
"generated_at": ..., "source_file": ..., "leads": [{"lead_id": "00Q..."}]}`.
Validador nuevo (`lectura_store.validate_lectura_queue`) espejo de
`closure_store.validate_close_queue`: operación, país normalizado, leads no
vacíos y sin duplicados. Resultados en `cola_lectura_activa.resultado.json`
con una entrada por Lead: `status` (`leido`, `error`, `sin_campo`),
`n_intentos`, `ultimo_intento`, `field`, `country`, `at`, `elapsed_seconds`,
`stage_seconds`.

El `field_value` completo se guarda también (misma postura de privacidad que
`cola_activa.snapshots.json`: texto de cliente solo en archivos locales,
nunca en logs) para que la tarjeta del Lead pueda mostrar el campo crudo.

### 3. Ejecución del cierre sin cambios de contrato

La vista escribe `cola_cierre_activa.json` por `PUT /api/close-queue` (ya
expuesto en `WRITABLE_API`) y dispara la corrida existente. No se toca
`lead_closure`, `run_close_queue.py` ni el formato de resultados: los badges
del bot reutilizan el mapeo actual verde/ámbar.

### 4. `ui_server`: nueva familia `/api/lectura-*` + `_start_lectura_run`

`API_FILES` suma `/api/lectura-queue`, `/api/lectura-results`,
`/api/lectura-metrics`; `WRITABLE_API` suma `/api/lectura-queue`.
`_start_lectura_run` replica `_start_close_run`: valida → congela como
`lectura_<run_id>.json` → `Popen(run_read_intentos_queue.py --auto --run-id
… --results …)` con `current_operation = "lectura"`. El gate de "un proceso
a la vez" (`current_process`) y el bloqueo durante ciclo del Monitor se
aplican igual que a las operaciones existentes.

### 5. Vista reutilizando el parser y el estado de selección existentes

Nueva sección `viewCierres` + entrada de navegación. Reutiliza: parser de
archivo de Leads del fileInput de Documentar, selector `queueCountryMode`,
radios de motivo (`CLOSURE_REASON_LABELS`) y la persistencia
`dp_closure_<fileKey>` en localStorage (mismo fileKey → misma selección si la
base se comparte entre vistas). La tabla agrega columnas `Intentos` y
`Último intento` alimentadas por `/api/lectura-results`.

Alternativa descartada: panel dentro de Documentar — mantiene el acoplamiento
con la cola de documentación que esta vista justamente elimina.

## Risks / Trade-offs

- [Lectura en vivo es lenta (~5–10 s/Lead)] → Métricas de progreso por etapa
  (`stage_seconds`) como en el runner de cierre; la vista muestra avance por
  Lead y permite decidir con lecturas parciales.
- [`field_value` contiene texto del cliente] → Se persiste solo en
  `queues/*.resultado.json` local, nunca en logs; igual que los snapshots.
- [Leads ya cerrados o sin acceso] → Estados `sin_campo`/`error` separados;
  el auxiliar los revisa a mano, sin bloquear el lote.
- [La selección de cierre comparte `dp_closure_<fileKey>` con Documentar] →
  El motivo elegido para un Lead es el mismo en ambas vistas; evita
  inconsistencias si se usa la misma base.
- [Dos corridas no pueden coexistir (un solo navegador del bot)] →
  `current_process` único del server ya lo garantiza; la vista deshabilita
  ejecutar mientras hay operación activa.

## Migration Plan

Cambio aditivo: vista, cola y runner nuevos; nada existente se elimina.
Rollback = revertir el commit; `cola_cierre_activa.json` y los congelados
históricos no se ven afectados.

## Open Questions

- Nombre definitivo del runner (propuesto `run_read_intentos_queue.py`) y del
  operation (`read_intentos`) — se fijan en implementación.
