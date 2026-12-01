## Why

Al terminar la distribución de leads **nada avisa**: `notifyBotCompletion`
no tiene rama para `distribucion` y `runDistribucion` no marca
`botRunInProgress`. Si el operario mira otra cosa, no se entera ni del
resultado ni del tiempo total. Peor: un run que muere (reinicio del
navegador) termina en silencio.

## What Changes

- `runDistribucion` marca `botRunInProgress` + `distRunInProgress` y limpia
  `botCompletionShown`, igual que las otras colas.
- `notifyBotCompletion` suma la rama `distribucion`: conteo por estado del
  **último `run_id`** (el archivo acumula corridas, misma regla que cierre)
  + `Tiempo total` de `cola_distribucion_activa.metricas.json` → alert de
  la app "Distribución finalizada".
- La restauración tras recarga (`restoreDistribucionRun`/`openQueueView`)
  repone los flags para que el aviso también salte si la página se recargó
  a mitad de la corrida.
- El aviso de `exit_code ≠ 0` ya existe y ahora cubre distribución (run
  interrumpido → alerta con el código, no silencio).

## Capabilities

### New Capabilities
- `aviso-fin-distribucion`: alerta de la app al terminar la corrida de
  distribución con resumen por estado del último run y tiempo total.

### Modified Capabilities
- (ninguna — el resto de colas no cambia)

## Impact

- `documentador_predictivo.html`: `runDistribucion`,
  `notifyBotCompletion`, `restoreDistribucionRun`, restore en
  `openQueueView`.
- Tests: `test_ui_monitor.py` (patrón `test_close_summary_*` existente).
