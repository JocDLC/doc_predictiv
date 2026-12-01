# historial-corridas Specification

## Purpose
TBD - created by archiving change historial-corridas. Update Purpose after archive.
## Requirements
### Requirement: Endpoint consolidado del historial de corridas

El servidor SHALL exponer `GET /api/historial` que devuelve las entradas de
resultado de las cuatro colas (documentar, cierre, distribución y laboratorio)
normalizadas como `{cola, run_id, at, lead_id, status, elapsed_seconds, extra}`,
leyendo los archivos `*.resultado.json` activos de `queues/` (array JSON para
documentar/cierre/distribución, JSONL para laboratorio). El endpoint MUST
aceptar los query params `cola`, `status`, `desde` y `hasta` (fechas ISO
inclusivas sobre el campo `at` de cada entrada) y MUST exigir el token de
sesión como el resto de endpoints.

#### Scenario: respuesta consolidada de las cuatro colas

- **WHEN** llega `GET /api/historial` con token válido
- **THEN** responde 200 con una lista donde cada entrada trae `cola` en
  {documentar, cierre, distribucion, laboratorio}, `run_id`, `at`, `lead_id`,
  `status`, `elapsed_seconds` y `extra` con los campos propios de la cola

#### Scenario: laboratorio se parsea como JSONL

- **WHEN** el archivo de laboratorio contiene una entrada JSON por línea
- **THEN** cada línea válida aparece como una entrada con `cola` =
  `laboratorio`, sin mezclarse con el array de otra cola

#### Scenario: filtro por fecha y cola

- **WHEN** llega `GET /api/historial?cola=cierre&desde=2026-11-25&hasta=2026-11-26`
- **THEN** responde solo entradas de la cola cierre cuyo `at` cae dentro del
  rango inclusivo

#### Scenario: archivo faltante o línea inválida

- **WHEN** falta el archivo resultado de una cola, o una línea del JSONL no
  parsea
- **THEN** esa fuente aporta cero entradas y el endpoint responde 200 con las
  demás colas intactas

#### Scenario: entradas legadas sin run_id

- **WHEN** una entrada no tiene `run_id`
- **THEN** se devuelve con `run_id` = `sin_run` para agruparse sin perderse

#### Scenario: sin token

- **WHEN** llega `GET /api/historial` sin token o con token inválido
- **THEN** responde 401/403 sin leer los archivos

### Requirement: Menú de informes en el header

El header SHALL mostrar un menú desplegable a la derecha del botón
"Laboratorio" que aloja los informes de corridas. La configuración del
monitor (`details.monitor-config`: bandejas, horario, equipo y apertura
QUALIF) MUST permanecer en la vista Monitor sin cambios.

#### Scenario: el menú abre con informes

- **WHEN** el usuario pulsa el botón del menú en el header
- **THEN** se despliega un panel con la sección de informes de corridas

#### Scenario: la vista Monitor conserva su configuración

- **WHEN** el usuario abre la vista Monitor
- **THEN** los paneles de configuración (bandejas/horario/equipo y apertura)
  siguen presentes en el cuerpo y funcionando igual que antes

### Requirement: Informe de corridas con tiempos del bot

La UI SHALL mostrar dentro del menú un informe de todas las corridas de las
cuatro colas agrupadas por `run_id` — cola, fecha/hora, cantidad de leads,
desglose por estado y **tiempo total del bot** por corrida (derivado de
`max(at + elapsed_seconds) − min(at)` de sus entradas) — y MUST permitir
filtrar por cola, por rango de fechas (desde/hasta) y por estado. Las corridas
se ordenan de más reciente a más antigua.

#### Scenario: agrupación por corrida con duración

- **WHEN** el usuario abre el informe
- **THEN** cada corrida aparece como un bloque con su `run_id`, cola, fecha,
  cantidad de leads, conteo por estado y tiempo total del bot

#### Scenario: filtro por cola y fecha

- **WHEN** el usuario elige cola "cierre" y rango 2026-11-25 a 2026-11-26
- **THEN** solo se muestran las corridas de cierre cuya fecha cae en el rango

#### Scenario: filtro por estado

- **WHEN** el usuario filtra por estado "cerrado_verificado"
- **THEN** las corridas listan únicamente los leads con ese estado y el conteo
  refleja el filtrado

#### Scenario: sin resultados

- **WHEN** no hay entradas que cumplan los filtros
- **THEN** la vista muestra un mensaje "Sin resultados para esos filtros", no
  una tabla vacía ni un error

### Requirement: Exportación CSV del historial

La vista Historial SHALL incluir un botón "Exportar CSV" que descarga el
subconjunto actualmente filtrado — una fila por lead con columnas `cola`,
`run_id`, `at`, `lead_id`, `status`, `elapsed_seconds` y las columnas
relevantes por cola — en CSV UTF-8 con BOM, valores con comas/comillas
escapados.

#### Scenario: exportar respeta el filtro activo

- **WHEN** el usuario filtra por cola cierre del 2026-11-25 y pulsa Exportar
- **THEN** el CSV contiene solo filas de cierre dentro del rango, con una fila
  por lead

#### Scenario: BOM para Excel

- **WHEN** se descarga el CSV
- **THEN** el archivo empieza con el BOM UTF-8 y abre en Excel con acentos y
  eñes correctos

