# historial-corridas — diseño

## Context

Los runners ya persisten todo lo necesario y nada se escribe nuevo en disco:

| Cola | Archivo | Formato |
|------|---------|---------|
| Documentar | `queues/cola_activa.resultado.json` | array JSON |
| Cierre | `queues/cola_cierre_activa.resultado.json` | array JSON |
| Distribución | `queues/cola_distribucion_activa.resultado.json` | array JSON |
| Laboratorio | `queues/cola_laboratorio_activa.resultado.json` | JSONL |

Campos comunes útiles: `lead_id`, `run_id`, `status`, `at`, `elapsed_seconds`;
por cola: `country`/`source_file`/`next_int` (documentar), `reason` (cierre),
`persona`/`modo`/`nombre` (distribución), `engine`/`stages`/`detail` (laboratorio).

La UI tiene vistas separadas por sección (home, prepare, documentar, monitor,
distribuir, laboratorio) con `<section id="viewX">` + navegación por header; en
modo servidor lee archivos vía endpoints `/api/*-results` (mapa
`RESULT_FILES`/`readBotFile`) y en modo carpeta vía File System Access.

## Goals / Non-Goals

**Goals:**

- Vista "Historial" con todas las corridas (las 4 colas), agrupada por `run_id`,
  filtrable por cola, rango de fechas y estado; con total por estado.
- Export CSV del subconjunto filtrado, UTF-8 con BOM (Excel).
- Endpoint único `GET /api/historial` con filtros server-side.
- Cero escritura: solo lectura de archivos existentes.

**Non-Goals:**

- No genera ni reescribe resultados; no toca Salesforce.
- No incluye los archivos congelados `*_run_*.json` (los `.resultado` activos ya
  acumulan todas las corridas; duplicaría filas).
- No gráficos/estadísticas agregadas avanzadas (queda para un cambio futuro).

## Decisions

1. **Endpoint consolidado en el servidor, no merge en JS.** Un solo
   `GET /api/historial?desde=&hasta=&cola=&status=` normaliza las 4 fuentes:
   el cliente no duplica parsing ni conoce formatos. Laboratorio se parsea
   línea a línea (JSONL); archivo faltante o línea rota → esa fuente queda
   vacía, no rompe el resto.
   Alternativa considerada: reutilizar `/api/results`, `/api/close-results`,
   `/api/distribucion-results`, `/api/laboratorio/results` y mergear en la
   página — descartado: 4 requests + parsing heterogéneo en JS por cada filtro.
2. **Normalización mínima en el payload**: `{cola, run_id, at, lead_id, status,
   elapsed_seconds, extra}` donde `extra` trae los campos propios de cada cola
   sin aplastar: la vista muestra columnas comunes y detalle por fila.
3. **Menú desplegable en el header, no vista nueva**: un `<details>`/panel
   anclado a la derecha de "Laboratorio" aloja los informes — el historial
   cruza las 4 colas y no pertenece a una sola vista. La configuración del
   monitor (`monitorConfig`, `aperturaPanel`) **permanece en la vista
   Monitor**: se evaluó moverla al menú y se descartó para no ocultar
   controles operativos de la bandeja.
4. **Tiempo total por corrida derivado de los datos ya persistidos**: los
   `.metricas.json` activos solo guardan la última corrida y los per-run solo
   existen para laboratorio — así que la duración de cada corrida se calcula
   como `max(at + elapsed_seconds) - min(at)` de sus entradas, y se expone en
   el payload por corrida (el endpoint agrupa o la vista lo deriva).
5. **Export client-side del subconjunto ya filtrado**: CSV generado en la
   página (mismo patrón que otros exports del proyecto); no hay endpoint de
   export — el payload filtrado del endpoint ya llegó.
6. **Fechas en el `at` de cada entrada** (ISO de la entrada, no del archivo):
   "por día" agrupa por `at` en la vista.

## Risks / Trade-offs

- [Archivo resultado grande en producción (~300 entradas hoy)] → filtro
  server-side por query params + la vista pide el rango elegido; el JSON se
  parsea una vez por request, no hay caché que mantener.
- [Entradas sin `run_id` (legado)] → se agrupan como `historico`/`sin_run`;
  nunca se descartan en silencio.
- [Falta un archivo de cola] → la fuente responde vacía; la vista marca esa
  cola "sin datos", no falla el endpoint.
