# cierre-motivo-descripcion — tareas

## 1. Contrato de campo y estado

- [x] 1.1 `comment_reader.py`: agregar `DESCRIPTION_LABELS = ("descripción", "descripcion")` y exportarlo para el resto de módulos.
- [x] 1.2 `lead_closure.py`: `read_closure_state` (y `wait_closure_state` si aplica) leen también `Descripción` en modo `colombia_mexico`, expuestos como clave `descripcion` del estado.
- [x] 1.3 `lead_closure.py`: `verify_persisted_fields` acepta verificación de un segundo campo (labels + check esperado) sin romper el camino `argentina`.

## 2. Escritura dual en una sesión

- [x] 2.1 `run_close_queue.py`: refactorizar `append_closure_motive` para que en `colombia_mexico` compute el texto esperado de `Otra información` y de `Descripción` (append, sin duplicar si el motivo ya es línea propia), abra la edición una vez, tipee ambos editores con `type_editor_value` y guarde una sola vez.
- [x] 2.2 `run_close_queue.py`: tras el Guardar, verificar el texto esperado persistido en ambos campos con la misma política de relectura/timeout actual.
- [x] 2.3 `run_close_queue.py`: `motive_satisfied`/`fields_saved` exigen el motivo en ambos campos para `colombia_mexico`; `argentina` sin cambios.

## 3. Clasificación de estados previos

- [x] 3.1 `run_close_queue.py`: Lead `colombia_mexico` cerrado+convertido con motivo solo en `Otra información` → `STATUS_REVIEW` (legado, no editable).
- [x] 3.2 `run_close_queue.py`: Lead `colombia_mexico` cerrado sin convertir con motivo solo en `Otra información` → escribe `Descripción` (append, mismo mecanismo), verifica y continúa a `Convert Lead`.

## 4. Tests

- [x] 4.1 `tests/test_run_close_queue.py`: escenarios — ambos campos vacíos, texto previo conservado en cada uno, motivo ya presente en un campo, verificación con un campo faltante → error/revisión.
- [x] 4.2 `tests/test_run_close_queue.py`: clasificación legado — convertido sin `Descripción` → `revision`; cerrado sin convertir → retoma escribiendo `Descripción` y convierte.
- [x] 4.3 `tests/test_lead_closure.py` + `tests/test_country_fields.py`: lectura de `descripcion` en el estado y `verify_persisted_fields` con el segundo campo; camino `argentina` intacto.

## 5. Cierre

- [x] 5.1 Suite completa (`pytest automation_salesforce/tests`) + `ruff` verdes.
- [x] 5.2 CHANGELOG `[Sin publicar]` con el cambio de contrato CO/MX.
- [x] 5.3 `graphify update .` + `openspec validate --changes` + log en tracker Gantt.
