## Context

`notifyBotCompletion` alerta al terminar documentación y cierre, pero no
tiene rama para `distribucion`: `runDistribucion` no marca
`botRunInProgress`, así la función sale temprano. El evento `run_finished`
ya llega por SSE (`connectBotEvents` → `pollBotResults`) con `operation` y
`exit_code`. Los resultados viven en `/api/distribucion-results` (archivo
acumulado por corridas) y las métricas en `/api/distribucion-metrics`.

## Goals / Non-Goals

**Goals:**
- Alert de la app al terminar la distribución: conteo por estado del
  último `run_id` + `Tiempo total` del archivo de métricas.
- El aviso también sale si la página se recargó durante la corrida.
- Un run que muere (exit_code ≠ 0) alerta el código — hoy pasa en silencio.

**Non-Goals:**
- Sin toast de Windows (solo alert de la app, según lo pedido).
- No cambian las alertas de documentación ni cierre.
- No se resume la cola entera: solo el último run (regla ya aplicada en
  cierre — el archivo resultado acumula corridas históricas).

## Decisions

1. **Flag `distRunInProgress`** junto a `closeRunInProgress`: lo marca
   `runDistribucion` (con `botRunInProgress = true` y
   `botCompletionShown = false`) y lo repone la restauración
   (`restoreDistribucionRun`/`openQueueView`) cuando
   `status.operation === "distribucion"`.
2. **Rama en `notifyBotCompletion`**: antes de la rama genérica,
   `status.operation === "distribucion" || distRunInProgress` → lee
   `/api/distribucion-results`, cuenta por estado filtrando por el último
   `run_id` del arreglo, suma `/api/distribucion-metrics` con
   `cycleElapsedLine` y muestra `alert("Distribución finalizada…")`.
3. **Etiquetas**: se reusa `distStatusLabel`/`DIST_STATUS_ORDER` para que
   el resumen use las mismas palabras que la tabla.
4. **Error**: la rama `exit_code ≠ 0` existente ya alerta con el código;
   al activar `botRunInProgress` en distribución queda cubierta sin
   duplicar lógica.

## Risks / Trade-offs

- Doble aviso si la pestaña se recarga justo al final: `botCompletionShown`
  lo evita (una sola alert por corrida por pestaña).
- Resultados acumulados: filtrar por último `run_id` — entradas legadas
  sin `run_id` no se cuentan (consistente con cierre).
