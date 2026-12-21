## 1. Estado persistido

- [x] 1.1 `monitor_store.default_state()` agrega `drenajes_pendientes: {}`;
      `load_state` lo tolera ausente (`.get`) — test: estado viejo sin el
      campo carga sin romper.
- [x] 1.2 Helpers en `monitor_store`: `mark_drenaje_pendiente(state,
      bandeja_code, franja_end)`, `consume_drenaje(state, bandeja_code)`,
      `drenajes_pendientes(state) -> set[str]`. Tests unitarios de
      marca/consumo/limpieza por franja nueva.

## 2. Ciclo: marcar al cierre, correr si pendiente

- [x] 2.1 En `_monitor_cycle` (`ui_server.py`): al evaluar pausa por
      `fuera_de_horario`, antes de pausar — marcar `drenajes_pendientes`
      para cada bandeja cuya franja acaba de cerrar (transición activa→
      inactiva detectada comparando con el tick anterior o con
      `schedule_recently_ended` vencido), y limpiar marcas de bandejas con
      franja activa nueva.
- [x] 2.2 Si `drenajes_pendientes` no está vacío y no hay franja activa,
      correr `run_cycle` igual que en gracia (con
      `retry_pending_panel_saves` y cobertura por ingreso) en vez de
      pausar; marcar el evento de ciclo `drenaje: true` en el historial.
- [x] 2.3 Al completar un scan por bandeja (éxito o vacío), consumir su
      marca y persistir estado; si el ciclo falla, la marca queda.
- [x] 2.4 En modo `solo_listar` el drenaje corre como lectura — mismo
      comportamiento que la gracia actual (sin tomas, solo scan/registro).

## 3. Tests (reglas permanentes)

- [x] 3.1 Test: franja cierra → marca queda; siguiente tick fuera de
      gracia corre ciclo de drenaje, no `fuera_de_horario`.
- [x] 3.2 Test: ciclo de gracia falla → marca persiste → el tick
      posterior a cualquier demora corre el drenaje (reproduce el caso
      del 17-dic: ciclo de 10 min se come la gracia).
- [x] 3.3 Test: drain scan completa → marca consumida → siguiente tick
      pausa `fuera_de_horario`.
- [x] 3.4 Test: reinicio con `drenajes_pendientes` en disco → primer
      tick corre el drenaje.
- [x] 3.5 Test: franja nueva de la bandeja limpia la marca pendiente.

## 4. Verificación y cierre

- [x] 4.1 Suite completa + `python harness.py adversarial` + ruff en
      verde; `openspec validate --changes`.
- [ ] 4.2 Verificación in-situ: con el server dev, franja de prueba que
      cierre → confirmar que el drenaje corre tras el cierre y queda
      `drenaje: true` en el historial.
- [x] 4.3 CHANGELOG `[Sin publicar]`, sync `dist/`, log en Gantt,
      `graphify update .`.
