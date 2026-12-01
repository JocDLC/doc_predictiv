# Informe de impacto gerencial

## Why

El dashboard actual cuenta actividad (registros, confirmados, tiempo del
bot) pero no responde lo que Gerencia pregunta: cuántas horas de trabajo
delegó el equipo al bot y qué tarea rinde más. Además, los casos "sin
trabajo" (ya estaba asignado, ya estaba cerrado, omitidos) se cuentan como
fracasos y deprimen la tasa de éxito.

## What Changes

- Hero de impacto: **horas delegadas al bot** (suma de `elapsed_seconds`
  de producción — tiempo que el auxiliar gana para otras tareas),
  equivalente en jornadas de auxiliar, leads gestionados y **tasa de
  éxito real** (confirmados / procesados excluyendo no-ops). Cada cifra
  se compara con el período anterior de igual largo.
- Ranking de tareas por horas delegadas: una fila por tarea
  (Documentar, Cierre, Distribución, Apertura, Monitor, Laboratorio
  aparte) con volumen, éxito real, errores y variación.
- Estados no-op explícitos por cola (ya_asignado, ya_cerrado, omitidos)
  excluidos del denominador de éxito pero visibles como "sin trabajo".
- Apertura se suma como sección propia (lotes persistidos), sin fusionar
  con Distribución.
- Resumen para Dirección actualizado: impacto + ranking + notas
  metodológicas ("horas delegadas" ≠ tiempo que tomaría a mano).

## Impact

- `documentador_predictivo.html` (UI del dashboard) y `ui_server.py`
  (período anterior y lotes de apertura en el payload, si aplica).
- Sin cambios en la mecánica de Salesforce ni nuevas dependencias.
