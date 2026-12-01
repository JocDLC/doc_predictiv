## 1. Vista y navegación

- [x] 1.1 Reemplazar `<details id="headerMenu">` por un botón que llame `showView("viewDashboard")`; agregar `viewDashboard` a `VIEW_IDS` y su `<section>` en el cuerpo.
- [x] 1.2 Al entrar a la vista cargar `/api/historial` con período por defecto "Últimos 30 días"; estados de carga, vacío y error distinguibles; epoch para ignorar respuestas tardías.
- [x] 1.3 Fix de contraste en `.lab-header-btn` (reposo/hover/focus/activo) verificable en Edge.

## 2. Indicadores, filtros y gráficos

- [x] 2.1 Tarjetas: registros procesados operativos (doc+cierre+dist), confirmados por mapa de éxito por cola (`DASH_SUCCESS`, excluye `prueba_ok:*` y `modo=="prueba"`), tiempo registrado con cobertura medidos/total; `0` vs `Sin medición`.
- [x] 2.2 Períodos rápidos (7d, 30d inicial, Todo) + rango desde/hasta inclusivo + filtro de estado solo para detalle/CSV + botón Actualizar.
- [x] 2.3 Barras horizontales SVG por sección (volumen; mediana si hay medición) con clic → sección; tendencia diaria de volumen; etiquetas accesibles sin depender del color; Laboratorio separado.

## 3. Informes por sección y detalle

- [x] 3.1 Pestañas Resumen/Documentar/Cierre/Distribución/Laboratorio; corridas por `run_id` ordenadas desc, conteo por estado con etiqueta legible, marca "simulación"; límite inicial ~20 con "Ver más".
- [x] 3.2 Detalle por lead renderizado al primer `toggle` del `<details>` de la corrida (Lead/Estado/Tiempo/Fecha); corridas que cruzan el rango muestran solo entradas dentro.
- [x] 3.3 Mantener "Exportar CSV" (UTF-8 BOM, mismas columnas) sobre el subconjunto filtrado; renombrar handlers `historial*` → `dash*`.

## 4. Resumen para Dirección y créditos

- [x] 4.1 Bloque `#dashResumen` con cifras agregadas del período + notas metodológicas ("tiempo medido del bot" ≠ ahorro; "Ahorro aún no estimado"); `@media print` que muestre solo ese bloque; botón que abre `window.print()`. Sin lead IDs, sin créditos.
- [x] 4.2 Créditos "Diseño y desarrollo: José Manuel de la Colina · jose.de-la-colina@renault.com" en Inicio (tarjeta/pie de `viewHome`) y en el dashboard.

## 5. Tests y cierre

- [x] 5.1 Escenario UI: navegación menú→vista→Inicio, F5 (dp_view), período por defecto, clic en barra→sección, filtro de estado no altera tarjetas, prueba_ok excluido, detalle bajo demanda, CSV respeta filtros, resumen sin IDs/correo, créditos presentes.
- [x] 5.2 `python harness.py test` y `python harness.py lint` en `automation_salesforce/`; `openspec validate dashboard-productividad-impacto --strict`.
- [x] 5.3 Sincronizar `dist/DocumentadorPredictivo/app/` (ambas copias del HTML); CHANGELOG `[Sin publicar]`; `graphify update .`; log en Gantt `wv-monitor`.
- [ ] 5.4 Revisión visual con el usuario: Edge escritorio + ancho móvil + vista previa de impresión antes de cerrar el cambio.
