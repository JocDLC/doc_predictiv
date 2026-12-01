# historial-corridas Specification Delta

## MODIFIED Requirements

### Requirement: Menú de informes en el header

El header SHALL mostrar un botón de menú a la derecha del botón
"Laboratorio" que abre la vista completa de informes en el área central
(ya no un panel flotante). La configuración del monitor
(`details.monitor-config`: bandejas, horario, equipo y apertura QUALIF)
MUST permanecer en la vista Monitor sin cambios.

#### Scenario: el menú abre la vista de informes

- **WHEN** el usuario pulsa el botón del menú en el header
- **THEN** el área central muestra la vista de productividad e impacto
  con los informes de corridas

#### Scenario: la vista Monitor conserva su configuración

- **WHEN** el usuario abre la vista Monitor
- **THEN** los paneles de configuración (bandejas/horario/equipo y
  apertura) siguen presentes en el cuerpo y funcionando igual que antes

### Requirement: Informe de corridas con tiempos del bot

La UI SHALL mostrar dentro de la vista de informes las corridas de las
cuatro colas agrupadas por `run_id` — cola, fecha/hora, cantidad de
leads, desglose por estado y **tiempo registrado por lead** por corrida
(suma de `elapsed_seconds` válidos; la duración de la corrida se deriva
de `max(at + elapsed_seconds) − min(at)` solo como referencia, nunca como
sustituto del tiempo medido) — y MUST permitir filtrar por cola/sección,
por rango de fechas (desde/hasta) y por estado. Las corridas se ordenan
de más reciente a más antigua y el detalle por lead se renderiza bajo
demanda al expandir cada corrida.

#### Scenario: agrupación por corrida con duración

- **WHEN** el usuario abre el informe
- **THEN** cada corrida aparece como un bloque con su `run_id`, cola,
  fecha, cantidad de leads, conteo por estado y tiempo registrado por
  lead

#### Scenario: filtro por cola y fecha

- **WHEN** el usuario elige sección "cierre" y rango 2026-11-25 a
  2026-11-26
- **THEN** solo se muestran las corridas de cierre cuya fecha cae en el
  rango

#### Scenario: filtro por estado

- **WHEN** el usuario filtra por estado "cerrado_verificado"
- **THEN** las corridas listan únicamente los leads con ese estado y el
  conteo refleja el filtrado

#### Scenario: sin resultados

- **WHEN** no hay entradas que cumplan los filtros
- **THEN** la vista muestra un mensaje "Sin resultados para esos
  filtros", no una tabla vacía ni un error
