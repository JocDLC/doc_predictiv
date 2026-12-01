## Context

La app es un único `documentador_predictivo.html` (JS vanilla) servido por
`ui_server.py`. El header tiene un `<details id="headerMenu">` con un
panel flotante `.header-menu-panel` que lista corridas agrupadas por
`run_id` (`historialLoad`/`historialRender`, datos de `GET
/api/historial`). Las vistas se conmutan con `showView(id)` sobre
`VIEW_IDS` y la última se restaura con `localStorage.dp_view`. El usuario
quiere una experiencia tipo Power BI — pero local, liviana y sin
dependencias.

## Goals / Non-Goals

**Goals:**

- `viewDashboard` como vista completa: KPIs del período, comparación por
  sección (barras SVG), tendencia diaria, pestañas Resumen/Documentar/
  Cierre/Distribución/Laboratorio, detalle por corrida bajo demanda.
- Resumen ejecutivo imprimible sin datos sensibles ni créditos.
- Créditos del creador en Inicio y dashboard; fix de contraste de botones
  del header.
- Cero dependencias nuevas; sin polling; render incremental.

**Non-Goals:**

- Power BI real, iframes, librerías de charts, CDN, fuentes externas.
- Cambios al contrato de `GET /api/historial`, a runners ni a colas.
- Persistencia adicional de métricas históricas.
- Estimación monetaria o de horas ahorradas (solo "medido del bot" +
  "Ahorro aún no estimado" hasta tener baseline validado).
- Métricas del Monitor o de Preparar (fuera del historial de colas).

## Decisions

1. **Una sola fuente de datos**: `GET /api/historial` con los filtros que
   ya soporta (`cola` se omite — se filtra por sección en cliente para
   que la comparación vea todas). `desde`/`hasta` en formato `YYYY-MM-DD`
   sobre `at[:10]`, inclusivos, igual que hoy. El filtro `status` se
   aplica en cliente al detalle para que las tarjetas no se vean
   afectadas.
2. **Agregación en cliente**: `historyRuns(entries)` agrupa por
   `(cola, run_id)`; `run_id` vacío → grupo "sin corrida identificable"
   por cola. `dashboardStats(entries)` computa: procesados (conteo de
   filas operativas del período), confirmados (estados de éxito por
   cola), tiempo registrado (suma/mediana de `elapsed_seconds` numéricos
   finitos ≥ 0; cobertura = medidos/total). Diferenciar `0` de
   `Sin medición`.
3. **Clasificación de éxito por cola** (mapa `DASH_SUCCESS`):
   `documentar → guardado`; `cierre → cerrado_verificado`;
   `distribucion → reasignado`; `laboratorio → enviado` (revisar estados
   reales al implementar). Todo estado `prueba_ok:*` o entrada con
   `modo == "prueba"` se excluye de producción y se marca "simulación".
   Estados desconocidos nunca cuentan como éxito.
4. **Gráficos SVG inline**: barras horizontales por sección (volumen +
   mediana si hay medición) y sparkline/serie diaria de volumen. Clic en
   barra → `dashSetSection(cola)`. Accesibles con `role="img"` +
   `<title>` y texto alternativo.
5. **Render incremental**: secciones muestran las primeras N corridas
   (~20) con botón "Ver más"; las filas por lead se construyen dentro del
   `<details>` al primer `toggle`, no al cargar. Sin `innerHTML` masivo
   de leads.
6. **Petición con epoch**: contador `dashReq` — solo la última petición
   escribe el DOM (evita que una respuesta tardía pise el período
   vigente). Sin timers ni polling; recarga solo al entrar, cambiar
   período/rango o pulsar "Actualizar".
7. **Resumen para Dirección**: bloque `#dashResumen` oculto con cifras
   agregadas + metodología; `window.print()` con `@media print` que
   muestra solo ese bloque (oculta el resto de la app). Sin leads IDs ni
   créditos en ese bloque.
8. **Contraste header**: `.lab-header-btn` en reposo mantiene texto
   blanco sobre fondo translúcido del header oscuro; en
   `:hover`/`:focus-visible` el fondo se aclara — el texto pasa a un
   color oscuro (o el fondo queda oscuro) garantizando contraste; la
   vista activa se marca con un estado visual distinto del hover.
9. **Refactor, no duplicación**: `historialLoad`/`historialExportCsv`
   siguen sirviendo al CSV desde las entradas filtradas del dashboard;
   se renombran a `dashLoad`/`dashExportCsv` conservando el formato de
   columnas (cola, run_id, at, lead_id, status, elapsed_seconds, extra).
   `historialRunDuration`/`formatElapsedTotal` se reutilizan.

## Risks / Trade-offs

- **HTML único de ~5,5k líneas**: el dashboard suma ~400-500 líneas de
  JS+CSS. Mitigación: funciones `dash*` prefijadas, estilos agrupados en
  un solo bloque, sin frameworks.
- **Historial grande**: miles de entradas pueden ser lentas de filtrar.
  Mitigación: agregación O(n) en memoria, render incremental, límite de
  corridas visibles.
- **`at` con zona horaria heterogénea** entre colas: los filtros usan el
  string `YYYY-MM-DD` como hoy — se documenta que el período sigue la
  semántica existente sin reinterpretar zonas.
- **Éxito por estado** puede variar por cola/versión: el mapa de estados
  queda en una constante única y los desconocidos van a "revisión/otros"
  — nunca a confirmados.
- **Impresión**: `@media print` con un contenedor dedicado evita depender
  del render de la vista; se verifica con vista previa de impresión.
