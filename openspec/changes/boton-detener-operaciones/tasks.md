# Tareas — botón "Detener" global

## 1. Endpoint de detención en `ui_server.py`

- [x] 1.1 Test: `POST /api/operations/stop` sin token → 403; con operación
      inexistente → 409.
- [x] 1.2 Test: con runner vivo en `running_operations` (Popen falso) se
      invoca `taskkill /T /F`, la operación sale de `live_operations` y
      responde 200 `{"status": "detenido"}`.
- [x] 1.3 Test: operación solo encolada se quita de `pending_operations`
      (incluye viva + encolada a la vez).
- [x] 1.4 Test: tras detener, `release("distribucion-<pid>")` libera el
      titular del testigo (verificable en el sqlite de `lease_path`).
- [x] 1.5 Implementar el handler: validación de payload, kill del árbol,
      limpieza de encoladas, release del testigo, broadcast SSE
      `{"type": "operation", "status": "detenido"}`. Registrar la ruta
      en las tablas de POST autenticadas.
- [x] 1.6 Flag cooperativo para `apertura`: `apertura_stop =
      threading.Event()` chequeado entre leads del loop de recogida; el
      endpoint lo setea cuando `operation == "apertura"`; se limpia al
      iniciar una recogida nueva.

## 2. Botón global en `documentador_predictivo.html`

- [x] 2.1 Botón "⏹ Detener <operación>" en el header: se renderiza solo
      cuando `/status`/SSE reporta operación corriendo o encolada;
      nombre de la operación en el rótulo.
- [x] 2.2 Click → `confirm()` nativo → POST `/api/operations/stop`;
      deshabilitado mientras vuela la petición; resultado visible
      ("detenido" / error del servidor).
- [x] 2.3 La operación detenida desaparece del estado corriente sin
      recargar (vía SSE/polling ya existente).

## 3. Verificación

- [x] 3.1 `python harness.py unit` completo en verde + `ruff check .`.
- [x] 3.2 `python harness.py adversarial` en verde; agregar caso
      adversarial si hay riesgo nuevo (p. ej. detener dos veces, detener
      mientras despacha).
- [x] 3.3 Prueba in-situ: con el server real, lanzar una distribución en
      modo prueba, detenerla desde el header y verificar proceso muerto,
      turno liberado, resultados parciales intactos y encoladas limpias.
- [x] 3.4 Sync a `dist/` (`build_zip.py --sync-dist` o copia de los
      archivos tocados) + entrada en `CHANGELOG.md` `[Sin publicar]`.
