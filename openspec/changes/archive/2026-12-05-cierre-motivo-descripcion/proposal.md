# cierre-motivo-descripcion — propuesta

## Why

En el modo `colombia_mexico`, el cierre de un Lead escribe el motivo solo en
`Otra información`. El negocio requiere que el mismo motivo quede también en
`Descripción`: los dos campos deben llevar la misma información al cerrar.

## What Changes

- En `colombia_mexico`, el motivo de cierre se escribe en `Otra información`
  **y** en `Descripción`, dentro de la misma sesión de edición inline y con un
  solo Guardar (append conservando el texto previo en ambos).
- La verificación post-guardado exige el literal del motivo en **ambos**
  campos; si falta en alguno, el cierre va a revisión o se reintenta según el
  punto del flujo.
- Idempotencia/resume: un Lead cerrado y convertido por la versión anterior
  (motivo solo en `Otra información`) se reporta como `revision` para
  corrección manual, no como `verified`.
- Un Lead aún no convertido con motivo en `Otra información` pero sin
  `Descripción` retoma escribiendo el campo faltante y continúa el flujo.
- `argentina` no cambia: el motivo sigue reemplazando `Comentario`.

## Capabilities

### New Capabilities

- `cierre-leads-motivo-campos`: contrato de escritura del motivo de cierre por
  país — campos destino, semántica append/replace, guardado atómico de ambos
  campos en `colombia_mexico`, verificación persistida y clasificación de
  estados previos (duplicado, ya cerrado, legado sin `Descripción`, revisión).

### Modified Capabilities

<!-- cierres-masivos delega en "el contrato de cierre vigente" sin fijar
     campos; no cambia su requirement a nivel de spec. -->

## Impact

- `automation_salesforce/lead_closure.py`: lectura de estado (nuevo campo
  `descripcion`), verificación `verify_persisted_fields`, guards de retoma.
- `automation_salesforce/run_close_queue.py`: `append_closure_motive` pasa a
  escribir ambos campos en la misma edición; `motive_check` exige ambos.
- `automation_salesforce/comment_reader.py`: `DESCRIPTION_LABELS` nuevo.
- Tests: `tests/test_run_close_queue.py`, `tests/test_lead_closure.py` y
  cobertura del contrato país en `tests/test_country_fields.py`.
- CHANGELOG `[Sin publicar]`, MEMORY.md si surge decisión durable.
- Sin cambios de cola, resultados ni UI; sin dependencias nuevas.
