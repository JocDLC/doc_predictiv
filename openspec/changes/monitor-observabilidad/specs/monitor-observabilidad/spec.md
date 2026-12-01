# monitor-observabilidad Specification

## Purpose

Historial persistente y agregable de la operación del monitor de bandeja:
tiempo encendido, ciclos, leads tomados, latencias y errores — sin datos
personales, con origen por equipo para su futura centralización.

## ADDED Requirements

### Requirement: Historial persistente de eventos del monitor

El sistema SHALL registrar eventos del monitor en archivos JSONL diarios
en `ui_output/monitor_history/`, append-only, sin límite de retención y
tolerantes a líneas rotas. Cada evento MUST incluir `schema_version`,
`tipo`, `at` y `origen` con usuario, equipo y versión de la app. Los
eventos MUST NOT incluir datos personales del lead (nombre, teléfono,
email). Un fallo de escritura MUST NOT interrumpir ni marcar como error
el ciclo del monitor.

#### Scenario: fin de ciclo registra evento

- **WHEN** un ciclo del monitor termina (con o sin leads)
- **THEN** se agrega un evento `cycle` con duración, franjas y conteos
  por bandeja
- **AND** si el ciclo falló, se agrega un evento `error` con su tipo

#### Scenario: toma de lead registra evento

- **WHEN** `record_result` guarda el estado de un lead
- **THEN** se agrega un evento `lead` con bandeja, estado, created_at y
  latencia creación→toma cuando ambas fechas existen

#### Scenario: encendido y apagado registran power

- **WHEN** el usuario enciende o apaga el monitor, cambia solo_listar, o
  el servidor arranca con el monitor encendido o se cae
- **THEN** se agrega un evento `power` con el estado resultante y motivo

#### Scenario: fallo de disco no rompe el ciclo

- **WHEN** el archivo de historial no puede escribirse
- **THEN** el ciclo del monitor completa igual y `paused_reason` no se
  marca por causa del historial

### Requirement: API de agregados del monitor

`GET /api/monitor/historial` SHALL requerir token y devolver agregados
del rango `desde`/`hasta` (inclusivos): uptime total y dentro de franja,
ciclos ok/error, leads por estado, mediana y p90 de latencia, matriz
día-semana×hora de entrantes y tomados, errores agrupados por tipo y los
últimos errores. `GET /api/monitor/historial/export` SHALL devolver los
eventos JSONL crudos del rango.

#### Scenario: sin token

- **WHEN** se pide `/api/monitor/historial` sin token
- **THEN** responde 403

#### Scenario: rango sin datos

- **WHEN** el rango no contiene eventos
- **THEN** responde agregados en cero/vacío, no un error

### Requirement: Sección Monitor en el dashboard

El dashboard SHALL incluir una pestaña "Monitor" que muestre uptime,
disponibilidad, leads tomados, latencia de reacción, matriz día×hora de
entrantes, timeline de disponibilidad y errores por tipo — alimentada por
`/api/monitor/historial`.

#### Scenario: pestaña muestra observabilidad

- **WHEN** el usuario abre la pestaña Monitor con datos del rango
- **THEN** ve las horas encendido, la disponibilidad y el heatmap de
  entrantes por día y hora
