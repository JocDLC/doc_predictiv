# historial-corridas — tasks

## 1. Endpoint `/api/historial`

- [x] 1.1 Tests `tests.test_ui_server.HistorialApiTests`: shape normalizado
  (`cola`, `run_id`, `at`, `lead_id`, `status`, `elapsed_seconds`, `extra`),
  JSONL de laboratorio, filtros `cola`/`status`/`desde`/`hasta`, archivo
  faltante y línea rota no rompen, `sin_run` para legados, 401/403 sin token.
- [x] 1.2 Implementar `GET /api/historial` en `ui_server.py`: lee los 4
  archivos resultado activos, normaliza entradas con `cola` + `extra` por
  cola, parsea laboratorio línea a línea y aplica filtros por query params.

## 2. Menú del header + informe de corridas

- [x] 2.1 Tests `tests.test_ui_monitor.HeaderMenuTests`: botón/menú a la
  derecha de `openLaboratorio` en el header; `monitorConfig` y
  `aperturaPanel` permanecen en la vista Monitor (no en el menú); sección de
  informes con filtros cola/desde/hasta/estado, agrupación por `run_id` con
  tiempo total, mensaje "Sin resultados", botón Exportar y BOM.
- [x] 2.2 Menú del header (`headerMenu` + `headerMenuBtn` + panel) alojando
  solo el informe de corridas; la config del monitor queda intacta en la
  vista Monitor.
- [x] 2.3 Implementar el informe: fetch a `/api/historial` con los filtros,
  render agrupado por corrida (cola, fecha, leads, conteo por estado, tiempo
  total derivado) ordenado desc y detalle por lead.
- [x] 2.4 Botón "Exportar CSV": genera el archivo del subconjunto filtrado
  (UTF-8 BOM, escape de comas/comillas), una fila por lead con columnas comunes
  + las relevantes de su cola.

## 3. Cierre

- [x] 3.1 Suite completa (`harness.py test`, lint, format-check) verde.
- [x] 3.2 Verificación manual en la app: abrir Historial, filtrar por cola y
  día, exportar y abrir el CSV en Excel.
- [x] 3.3 Entrada en `CHANGELOG.md` `[Sin publicar]` + `openspec archive`.
