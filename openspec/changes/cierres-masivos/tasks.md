# Tareas: cierres-masivos

## 1. Cola y store de lectura

- [x] 1.1 Crear `automation_salesforce/lectura_store.py`: contrato `read_intentos`, `validate_lectura_queue`, `lectura_result_entry`, `record_result` (espejo de `closure_store`).
- [x] 1.2 Tests `tests/test_lectura_store.py`: validación de operation/país/duplicados/vacíos y formato de entrada de resultado.

## 2. Runner de lectura en lote

- [x] 2.1 Crear `automation_salesforce/run_read_intentos_queue.py`: `--auto --run-id --results <cola_congelada>`; por Lead navega, lee el campo del país con `comment_reader`, cuenta `N INT` y extrae último intento; aborta sin sesión.
- [x] 2.2 Grabar por Lead en `cola_lectura_activa.resultado.json`: `status` (`leido`/`error`/`sin_campo`), `n_intentos`, `ultimo_intento`, `field_value`, `field`, `country`, `at`, `elapsed_seconds`, `stage_seconds`.
- [x] 2.3 Tests `tests/test_run_read_intentos.py`: conteo de INTs, extracción del último intento y estados de error con driver mockeado.

## 3. Servidor UI

- [x] 3.1 `ui_server.py`: `ACTIVE_LECTURA_QUEUE`, entradas `/api/lectura-queue|results|metrics` en `API_FILES`, `/api/lectura-queue` en `WRITABLE_API`, validación en PUT.
- [x] 3.2 `freeze_active_lectura_queue` (`lectura_<run_id>.json`) y `_start_lectura_run` (`current_operation="lectura"`).
- [x] 3.3 Extender tests `tests/test_ui_server.py`: PUT válido/inválido de la cola de lectura y arranque del runner.

## 4. Vista "Cierres masivos" en la UI

- [x] 4.1 Nueva sección `viewCierres` + entrada de navegación en `documentador_predictivo.html`.
- [x] 4.2 Dropzone de carga de BD reutilizando el parser de Leads; lista con Lead ID, nombre, propietario, `Intentos`, `Último intento`, estado de lectura.
- [x] 4.3 Selección de cierre por Lead (checkbox + radio motivo) con acciones masivas Todos/Ninguno + motivo bulk; persistencia `dp_closure_<fileKey>`.
- [x] 4.4 Botón "Verificar intentos": PUT `/api/lectura-queue` + lanzar run; badges de estado de lectura por Lead al volver resultados.
- [x] 4.5 Botón "Ejecutar cierre": valida motivos completos → PUT `/api/close-queue` + confirmación + lanzar run; badges de resultado de cierre.
- [x] 4.6 Tests `tests/test_ui_cierres.py` (o suite existente): presencia de la vista, columnas, radios de motivo y bloqueo sin motivo.

## 5. Verificación y cierre del cambio

- [ ] 5.1 Suite completa de tests + lint del proyecto en verde.
- [ ] 5.2 Verificación manual given/when/then de cada escenario del spec con la UI real (sin cerrar leads reales: modo lectura con base de prueba).
- [ ] 5.3 Entrada en `CHANGELOG.md` [Sin publicar] + `openspec validate --changes`.
