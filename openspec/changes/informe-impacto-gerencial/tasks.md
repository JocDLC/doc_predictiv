## 1. Modelo de datos

- [x] 1.1 Mapa por tarea: success / noop / review / error; no-ops de
      Distribución (ya_asignado) y Cierre (ya_cerrado) fuera del
      denominador de éxito pero visibles.
- [x] 1.2 Período anterior de igual largo para variaciones; apertura se
      alimenta de /api/apertura/disponibles (lotes con estados por lead).

## 2. UI del hero y ranking

- [x] 2.1 Tarjetas: horas delegadas, equivalente auxiliar, leads
      gestionados, tasa de éxito real — cada una con variación vs período
      anterior (sube/baja) y tooltip de qué mide.
- [x] 2.2 Ranking de tareas por horas delegadas con barra, volumen, éxito
      real, no-ops ("sin trabajo"), errores y variación; clic abre pestaña.
- [x] 2.3 Pestañas por tarea: agregar Apertura y Monitor (datos de
      monitor-observabilidad); Laboratorio separado.

## 3. Resumen para Dirección

- [x] 3.1 Una página: período, 4 tarjetas de impacto, ranking, notas
      metodológicas actualizadas ("horas delegadas" es tiempo que el bot
      trabajó, no lo que tardaría una persona; tasa excluye casos sin
      trabajo).

## 4. Cierre

- [x] 4.1 Tests de estructura/JS en test_ui_monitor.py; suite + ruff +
      openspec validate --strict; dist sync; CHANGELOG; Gantt.
- [ ] 4.2 Revisión visual con el usuario.
