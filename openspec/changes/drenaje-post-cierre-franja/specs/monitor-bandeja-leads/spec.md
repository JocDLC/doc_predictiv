## MODIFIED Requirements

### Requirement: REQ-818: Ventana de gracia post-cierre para rezagados

El monitor SHALL garantizar **al menos un scan de drenaje** tras el
cierre de cada franja que estuvo activa, por bandeja, sin importar
cuánto tiempo transcurra ni cuántos ciclos fallen antes de lograrlo.

Al cerrar una franja, el monitor registra un drenaje pendiente por
bandeja (persistido en `monitor_state.json` como `drenajes_pendientes`,
con el `franja_end` que lo generó). Mientras la marca exista y no haya
franja activa, el siguiente tick corre un ciclo normal en vez de
pausar; al completar un scan de la bandeja (con o sin tomas) la marca
se consume. Si el ciclo falla, la marca permanece para el próximo
tick; si el servidor se reinicia, la marca sobrevive en disco. Una
franja nueva de la misma bandeja limpia la marca pendiente — los ciclos
normales ya cumplen el drenaje.

Durante el drenaje se toman solo leads ingresados en-franja o dentro de
la gracia por tolerancia de reloj (REQ-817); leads ingresados después
del cierre no se toman. La gracia temporal existente
(~`MONITOR_INTERVAL_SECONDS`) se conserva como el camino feliz: el
drenaje suele correr inmediatamente tras el cierre.

#### Scenario: Rezagado del último minuto se recupera en gracia

- **WHEN** un lead ingresó 09:59 en una franja que cerró 10:00, no apareció
  en la lectura previa al cierre, y un ciclo corre a las 10:02 dentro de la
  gracia
- **THEN** el lead se re-verifica y se toma

#### Scenario: Lead ingresado post-cierre no se toma en drenaje

- **WHEN** un lead ingresó 10:03 (franja cerrada 10:00) y el ciclo de
  drenaje corre a las 10:02
- **THEN** el lead no se toma

#### Scenario: Ciclo trabado no consume el drenaje

- **WHEN** la franja cerró 12:00, el primer ciclo de gracia falló tras
  10 minutos y el próximo tick es 12:11 — fuera de la ventana de gracia
- **THEN** la marca `drenajes_pendientes` sigue presente, el tick corre
  un ciclo de drenaje (no `fuera_de_horario`) y un lead ingresado 11:55
  se re-verifica y se toma

#### Scenario: El drenaje sobrevive un reinicio

- **WHEN** la franja cerró con drenaje pendiente y el servidor se
  reinicia antes de que el drenaje complete
- **THEN** al arrancar, el primer tick corre el drenaje pendiente desde
  `monitor_state.json`

#### Scenario: Una franja nueva limpia el drenaje viejo

- **WHEN** quedó un drenaje pendiente del cierre de la mañana y arranca
  la franja de la tarde de la misma bandeja
- **THEN** la marca se limpia y los ciclos corren normales, sin drenaje
  extra

#### Scenario: El drenaje corre una sola vez

- **WHEN** el ciclo de drenaje completó un scan de la bandeja (con o sin
  tomas) y sigue sin haber franja activa
- **THEN** la marca quedó consumida y el monitor pausa con
  `fuera_de_horario` igual que hoy
