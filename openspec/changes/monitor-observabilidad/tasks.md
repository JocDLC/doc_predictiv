## 1. Store

- [x] 1.1 `monitor_history.py`: append evento a JSONL diario con schema_version,
      origen {usuario, equipo, app_version}; lectura tolerante a líneas rotas;
      retención sin límite; sin PII (solo lead_id, bandeja, estados).
- [x] 1.2 Hooks: `power` en toggle/arranque-caída del server; `cycle` al fin de
      `_monitor_cycle` (duración, en_franja, conteos por bandeja, ok/error);
      `lead` en `record_result`; `error` en ciclo fallido y bandeja_error.
- [x] 1.3 Tests unitarios del store y de los hooks (el I/O falla → el ciclo sigue).

## 2. API

- [x] 2.1 `GET /api/monitor/historial?desde&hasta`: agregados calculados en el
      backend (uptime total/en franja, % ciclos OK, leads por estado, mediana y
      p90 de latencia, matriz día-semana×hora de entrantes/tomados, errores por
      tipo, últimos 20 errores).
- [x] 2.2 `GET /api/monitor/historial/export`: JSONL del rango para
      sincronización futura; requiere token.
- [x] 2.3 Tests de API (403 sin token, agregados con fixture, export respeta rango).

## 3. UI (pestaña Monitor en el dashboard)

- [x] 3.1 KPIs: horas encendido total y en franja, disponibilidad %, leads
      tomados, leads/hora, reacción creación→toma (mediana), fuera de horario.
- [x] 3.2 Heatmap día-semana×hora de entrantes con escala de color y leyenda.
- [x] 3.3 Timeline de disponibilidad por día (encendido/error/apagado) +
      errores por tipo y tabla de últimos errores.
- [x] 3.4 Tests de estructura en test_ui_monitor.py + suite + ruff + validate.

## 4. Cierre

- [x] 4.1 dist sync (2 HTML + 2 ui_server.py), CHANGELOG, graphify, Gantt.
- [ ] 4.2 Revisión visual con el usuario.
