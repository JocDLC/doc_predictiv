# Tasks

## 1. Informe final y alerta (implementado en el árbol)
- [x] `distSummaryMessage`: conteos por estado + tiempo por lead +
      `Tiempo total` del ciclo; `loadDistribucionResults` lo muestra en
      `distRunState` y lo anuncia con `alert` una sola vez
      (`distCompletionShown`).
- [x] `runDistribucion` y `restoreDistribucionRun` arman
      `distCompletionShown` para que el aviso salte también tras una
      recarga a mitad de corrida.

## 2. Aviso de corrida interrumpida
- [x] `run_finished` con `exit_code !== 0` en distribución: alert con el
      código (un run que muere no deja métricas → el informe queda vacío).

## 3. Tests
- [x] `test_ui_monitor.py`: harness JS de `distSummaryMessage`, marca del
      panel `run-report`, alert de corrida muerta.

## 4. Verificación
- [x] `python -m unittest tests.test_ui_monitor` OK.
- [ ] Manual: corrida corta → alert con conteo + tiempo.
