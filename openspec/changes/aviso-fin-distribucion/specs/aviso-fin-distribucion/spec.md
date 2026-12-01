## ADDED Requirements

### Requirement: Alerta de finalización de la distribución
Al terminar la corrida de distribución (evento `run_finished` + estado no
corriendo) la app SHALL mostrar un `alert` "Distribución finalizada" con el
conteo por estado **del último `run_id`** del archivo de resultados y, si
hay métricas, la línea `Tiempo total: …`.

#### Scenario: Corrida exitosa resume el último run
- **WHEN** el run de distribución termina con `exit_code` 0
- **THEN** el alert lista `N <estado>` por estado del último `run_id` y
  agrega `Tiempo total` cuando `cycle_elapsed_seconds` está presente

#### Scenario: Corrida interrumpida alerta el código
- **WHEN** el run termina con `exit_code` distinto de 0
- **THEN** el alert informa que el bot terminó con error y el código

#### Scenario: Recarga durante la corrida conserva el aviso
- **WHEN** la página se recarga mientras `status.operation` es
  `distribucion` y el run sigue corriendo
- **THEN** al terminar el alert se muestra igual (los flags se reponen en
  la restauración)

#### Scenario: Una sola alerta por corrida
- **WHEN** `notifyBotCompletion` corre más de una vez para la misma
  finalización
- **THEN** el alert se muestra una sola vez (`botCompletionShown`)
