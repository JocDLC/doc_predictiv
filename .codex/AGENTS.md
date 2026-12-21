# Metodología para Codex (CLI/IDE)

Este proyecto usa `AGENTS.md` como fuente de verdad. Lee siempre:

1. `AGENTS.md` antes de cualquier cambio.
2. `graphify-out/GRAPH_REPORT.md` para contexto.
3. `MEMORY.md` para decisiones y non-goals.

Flujo de trabajo:

- Fase 0: `graphify update .` si el grafo está desactualizado.
- Fase 0.5: clasifica TDD vs SDD con la checklist de `AGENTS.md`; el usuario confirma la vía.
  TDD: `python harness.py tdd-red <test_id>` → `tdd-green <test_id>` desde `automation_salesforce/`
  (ver skill `tdd`); cierre en `CHANGELOG.md` `[Sin publicar]` + log en Gantt.
- Fase 1 (SDD): `openspec` explore o discute con el usuario.
- Fase 2: `openspec propose <cambio>` para plan.
- Fase 3: verifica `verify-setup` y checklist del harness.
- Fase 4: implementa una tarea a la vez.
- Fase 5: ejecuta tests y linter; luego los adversariales los corre el agente por defecto con output truncado (`harness.py adversarial 2>&1 | tail -30`); si el hilo está pesado, avisar y derivar al usuario o a un hilo nuevo; si pasan, invitar a las in-situ en navegador (el usuario decide esas).
- Fase 6: corrige la causa raíz.
- Fase 7: `openspec archive` y `graphify update .`.

Restricciones:
- No modifiques `AGENTS.md` sin reflejar el cambio en otras reglas por IDE.
- No uses `grep` masivo; usa `graphify query`.
- Verifica determinísticamente antes de reportar "listo".

Control de tokens: ver la sección homónima de `AGENTS.md` — un hilo por tarea, suites largas fuera del agente, output mínimo de comandos.
