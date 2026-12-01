# historial-corridas

## Why

Cada corrida del bot (Documentar, Cierre, Distribuir, Laboratorio) ya persiste
sus resultados por lead en `queues/*.resultado.json` y en archivos congelados
por run, pero la UI solo muestra el último resumen — el historial acumulado no
se puede ver ni sacar para análisis (por día, por corrida, por estado) sin abrir
los JSON a mano. El bug del resumen "Cierre finalizado" mostrando el acumulado
histórico en vez de la corrida (ya corregido vía TDD) dejó visible esa carencia.

## What Changes

- Nuevo **menú desplegable en el header**, a la derecha del botón
  "Laboratorio" (`documentador_predictivo.html`), con los **informes de
  corridas**: tabla de todas las corridas de las cuatro colas agrupadas por
  `run_id` — cola, fecha/hora, cantidad de leads, desglose por estado y
  **tiempo total del bot por corrida**. La configuración del monitor
  (`monitorConfig`, `aperturaPanel`) permanece en la vista Monitor.
- Filtros del informe: por cola (documentar/cierre/distribución/laboratorio),
  por rango de fechas (desde/hasta) y por estado del lead.
- Botón **"Exportar CSV"** que baja el historial filtrado — una fila por lead
  con cola, run_id, fecha, lead_id, estado y campos relevantes por cola —
  para analizar en Excel.
- Nuevo endpoint `GET /api/historial` en `ui_server.py` que devuelve las
  entradas de las cuatro colas normalizadas (`cola`, `run_id`, `at`, `lead_id`,
  `status`, `elapsed_seconds` y extras por cola), leyendo los archivos
  resultado vigentes (JSON array en documentar/cierre/distribución, JSONL en
  laboratorio). Soporta filtro por `desde`/`hasta`/`cola`/`status` como query
  params para no traer todo el histórico.
- En modo sin servidor (carpeta local), el informe lee los mismos archivos por
  `readBotFile` cuando están disponibles; la exportación usa lo ya cargado.

## Capabilities

### New Capabilities

- `historial-corridas`: vista y exportación del historial de corridas del bot
  por cola, corrida, fecha y estado — datos leídos de los archivos resultado
  persistidos, sin escritura en Salesforce.

### Modified Capabilities

<!-- Ninguna: no cambian requisitos de las specs existentes (monitor, distribución, etc.). -->

## Impact

- `documentador_predictivo.html`: vista nueva con navegación desde el header.
- `automation_salesforce/ui_server.py`: endpoint `GET /api/historial`.
- Lectura de `queues/cola_activa.resultado.json`,
  `cola_cierre_activa.resultado.json`, `cola_distribucion_activa.resultado.json`
  y `cola_laboratorio_activa.resultado.json` (JSONL).
- Tests-regla: `tests.test_ui_server` (endpoint: shape normalizado, filtros,
  tolerancia a archivo faltante) y `tests.test_ui_monitor` (vista, filtros y
  export presentes).
