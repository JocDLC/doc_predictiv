# dashboard-productividad Specification

## Purpose

Extensión del dashboard: métricas de impacto gerencial (horas delegadas
al bot por tarea) sobre el mismo historial local, con tasas de éxito que
excluyen los casos sin trabajo.

## ADDED Requirements

### Requirement: Métricas de impacto delegado

El dashboard SHALL mostrar como indicador principal las **horas delegadas
al bot** del período: la suma de `elapsed_seconds` de las secciones de
producción, presentada como tiempo que el auxiliar gana para otras
tareas. MUST mostrar también el equivalente en jornadas de auxiliar, los
leads gestionados y la tasa de éxito real, cada uno con la variación
respecto del período anterior de igual duración.

#### Scenario: horas delegadas agregan secciones de producción

- **WHEN** hay entradas con `elapsed_seconds` en documentar, cierre,
  distribución y apertura
- **THEN** el indicador principal muestra la suma total en horas/minutos

#### Scenario: tasa de éxito excluye casos sin trabajo

- **WHEN** una corrida tiene entradas `ya_asignado`, `ya_cerrado` u
  `omitido*`
- **THEN** esas entradas no entran al denominador de la tasa de éxito y
  se muestran aparte como "sin trabajo"

#### Scenario: variación contra período anterior

- **WHEN** el período es 7d u 30d
- **THEN** cada tarjeta muestra la variación porcentual contra el mismo
  largo inmediatamente anterior, o guion si no hay datos anteriores

### Requirement: Ranking de tareas por beneficio

El dashboard SHALL mostrar un ranking de tareas ordenado por horas
delegadas: Documentar, Cierre, Distribución, Apertura y Monitor como
tareas separadas, con Laboratorio informado aparte. Cada fila MUST
mostrar volumen, tasa de éxito real, casos sin trabajo, errores y
variación, y MUST navegar a la pestaña de esa tarea al activarse.

#### Scenario: orden por horas delegadas

- **WHEN** dos tareas tienen horas delegadas distintas
- **THEN** la de mayor tiempo delegado aparece primero

### Requirement: Apertura como sección del informe

Las entradas de los lotes de apertura persistidos SHALL contarse como la
sección "Apertura" del informe, con sus estados (tomado_confirmado,
revisar, error, tomado_por_otro, consumido) y sin fusionar con
Distribución.

#### Scenario: lote tomado suma a Apertura

- **WHEN** existe un lote de apertura con leads `tomado_confirmado`
- **THEN** esos leads cuentan como gestionados en la sección Apertura
