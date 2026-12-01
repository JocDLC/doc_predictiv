## Why

El informe de Menú hoy es una lista plana de corridas dentro de un panel
flotante: no permite leer de un vistazo qué logró el bot, comparar secciones
ni producir un resumen presentable a Dirección. Se necesita una vista
visual e interactiva (estilo dashboard) que comunique el impacto medido
sin abrir otra pestaña ni depender de servicios externos.

## What Changes

- El botón **Menú** del header abre una vista completa `viewDashboard`
  (Productividad e impacto) dentro de la app, integrada a `showView` y a la
  restauración de vista con F5. Reemplaza el panel flotante con el listado
  plano de corridas.
- La vista muestra tarjetas de indicadores del período (registros
  procesados, confirmados, tiempo registrado por lead con cobertura),
  barras comparativas por sección, tendencia de volumen por día y un
  informe por sección (Resumen, Documentar, Cierre, Distribución,
  Laboratorio) con corridas expandibles a detalle por lead bajo demanda.
- Laboratorio queda como sección separada y se excluye de los totales de
  producción. Simulaciones/pruebas se identifican por `modo` y estados
  `prueba_ok:*` y no cuentan como éxito.
- Filtros: períodos rápidos (7 días, 30 días inicial, Todo), rango
  personalizado desde/hasta y filtro por estado aplicado al detalle y al
  CSV. Seleccionar una barra abre su sección conservando el período.
- Botón "Resumen para Dirección": vista imprimible (PDF vía diálogo del
  navegador) con cifras agregadas del período, sin créditos, sin
  identificadores de leads ni campos operativos.
- Créditos visibles: "Diseño y desarrollo: José Manuel de la Colina ·
  jose.de-la-colina@renault.com" en Inicio y en el dashboard. **No** en el
  resumen para Dirección.
- Fix de contraste: botones del header (Inicio, Laboratorio, Menú) con
  texto legible en reposo, hover, foco y vista activa.
- Se mantiene el endpoint `GET /api/historial` sin cambios de contrato y
  la exportación CSV del subconjunto filtrado (UTF-8 BOM).
- Sin librerías nuevas, sin CDN, sin polling adicional, sin fuentes
  externas: gráficos con HTML/CSS/SVG nativos.

## Capabilities

### New Capabilities
- `dashboard-productividad`: vista de productividad e impacto con KPIs,
  comparación por sección, tendencia, informes por sección con detalle
  expandible, filtros de período/estado y resumen ejecutivo imprimible.

### Modified Capabilities
- `historial-corridas`: el informe deja de ser una lista plana en panel
  flotante y pasa a ser una vista completa navegable; la exportación CSV
  y los filtros se conservan bajo la nueva presentación.

## Impact

- `documentador_predictivo.html`: header (botones), nueva vista
  `viewDashboard`, `VIEW_IDS`, `showView`, refactor de `historialLoad`/
  `historialRender`/exportación, CSS nuevo.
- `automation_salesforce/tests/test_ui_monitor.py` (o escenario UI nuevo):
  navegación, filtros, agrupación, CSV, créditos y exclusiones.
- `automation_salesforce/ui_server.py`: sin cambios funcionales (endpoint
  existente suficiente).
- `CHANGELOG.md` `[Sin publicar]` al implementar.
