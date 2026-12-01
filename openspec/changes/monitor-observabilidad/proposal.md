# Observabilidad del Monitor de bandeja

## Why

El monitor de bandeja trabaja encendido durante horas y le quita vigilancia
al analista, pero no deja historial: solo conserva los últimos resultados
(borrables) y el último motivo de pausa. No se puede medir cuánto tiempo
estuvo encendido, cuántos leads tomó, con qué latencia, ni qué errores
tuvo — datos necesarios para justificar el impacto ante Gerencia y para
entender los picos de la bandeja.

## What Changes

- Nuevo store `monitor_history.py`: eventos append-only en JSONL por día
  (`ui_output/monitor_history/monitor_YYYYMMDD.jsonl`), sin PII, sin
  límite de retención, tolerante a líneas rotas y a fallos de I/O
  (best-effort: nunca rompe el ciclo). Cada evento lleva `schema_version`
  y `origen` {usuario, equipo, app_version} para la futura centralización.
- Eventos: `power` (encendido/apagado/solo_listar/caída), `cycle` (fin de
  ciclo con duración, franjas y conteos por bandeja), `lead` (cada
  record_result con bandeja, estado, created_at y latencia), `error`
  (tipo, bandeja, mensaje corto).
- Endpoints: `GET /api/monitor/historial` (agregados del rango: uptime,
  ciclos, leads, latencias, matriz día×hora, errores por tipo) y
  `GET /api/monitor/historial/export` (los JSONL crudos para sincronizar).
- Pestaña "Monitor" en el dashboard con KPIs, heatmap día×hora, timeline
  de disponibilidad y errores agrupados.

## Impact

- Nuevo módulo `monitor_history.py`; hooks en `_monitor_cycle`
  (ui_server), `record_result`/`touch_cycle`/toggle (monitor_store,
  ui_server) y arranque del servidor.
- Sin cambios en la mecánica de Salesforce. Escrituras best-effort.
