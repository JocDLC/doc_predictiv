# dashboard-productividad Specification

## Purpose

Vista de productividad e impacto: comunica de un vistazo qué logró el bot
en el período, permite comparar secciones y entrar al detalle por corrida,
y produce un resumen ejecutivo imprimible — todo local, sin servicios
externos ni librerías nuevas.

## ADDED Requirements

### Requirement: Vista de dashboard desde el menú del header

El botón del menú del header SHALL abrir una vista completa
`viewDashboard` en el área central de la app (misma navegación que las
demás vistas, con `showView` y restauración por F5). El header y el botón
"Inicio" MUST permanecer accesibles desde la vista. La vista MUST cargar
los datos al entrar y MUST mostrar estados de carga, vacío y error
distinguibles.

#### Scenario: Menú abre la vista completa

- **WHEN** el usuario pulsa "Menú" en el header
- **THEN** el área central muestra el dashboard y el header sigue visible
- **AND** al pulsar "Inicio" se vuelve a la pantalla principal

#### Scenario: F5 restaura la vista

- **WHEN** el usuario recarga la página estando en el dashboard
- **THEN** la app vuelve a mostrar `viewDashboard`

#### Scenario: sin datos en el período

- **WHEN** no hay entradas que cumplan el período
- **THEN** se muestra un mensaje de vacío comprensible, no ceros
  ambiguos ni un error

### Requirement: Tarjetas de indicadores del período

La vista SHALL mostrar tarjetas con, como mínimo: registros procesados
operativos, confirmados y tiempo registrado por lead con su cobertura
(medidos/total). "Procesados" MUST contar registros de resultado del
período — incluidos reintentos — de las secciones operativas
(documentar, cierre, distribución); "confirmados" MUST contar solo
estados de éxito de la operación. Secciones de prueba y resultados de
Laboratorio MUST quedar excluidos de estos totales.

#### Scenario: totales solo de producción

- **WHEN** el período contiene entradas de documentar, cierre,
  distribución y laboratorio
- **THEN** las tarjetas suman solo las tres secciones operativas y
  laboratorio no altera los totales

#### Scenario: reintentos cuentan como procesados

- **WHEN** un lead tiene dos entradas en la misma corrida (error y
  reintento exitoso)
- **THEN** ambas entradas cuentan en procesados y solo la exitosa en
  confirmados

### Requirement: Comparación visual por sección y tendencia

La vista SHALL mostrar una comparación por sección con barras
horizontales (volumen y, donde exista medición, tiempo típico por lead) y
una tendencia de volumen por día del período. Seleccionar la barra de una
sección MUST abrir el informe de esa sección conservando el período. Los
gráficos MUST implementarse con HTML/CSS/SVG nativos — sin librerías,
CDN ni peticiones externas — y MUST tener etiquetas accesibles y estados
que no dependan solo del color.

#### Scenario: clic en barra navega a la sección

- **WHEN** el usuario toca la barra de "cierre" en la comparación
- **THEN** se muestra el informe de la sección Cierre con el mismo
  período aplicado

#### Scenario: sección sin medición de tiempo

- **WHEN** una sección no tiene ninguna entrada con `elapsed_seconds`
  numérico
- **THEN** su comparación indica "Sin medición", no un tiempo cero

### Requirement: Informe por sección con detalle expandible

Cada sección (Resumen, Documentar, Cierre, Distribución, Laboratorio)
SHALL presentar su informe con: corridas del período ordenadas de más
reciente a más antigua, conteo por estado con etiqueta legible, y
detalle por lead expandible bajo demanda. El detalle MUST renderizarse
solo al expandir la corrida — no se montan todas las filas al cargar —
y MUST limitar la cantidad de corridas mostradas inicialmente con una
acción "ver más". Las simulaciones (modo prueba, estados `prueba_ok:*`)
MUST identificarse visualmente y no contarse como éxito.

#### Scenario: detalle bajo demanda

- **WHEN** el usuario expande una corrida
- **THEN** se renderizan sus filas (lead, estado, tiempo, fecha) solo
  para esa corrida

#### Scenario: simulación visible pero separada

- **WHEN** una corrida de distribución es modo prueba
- **THEN** aparece marcada como simulación y sus resultados `prueba_ok`
  no suman a confirmados

### Requirement: Filtros de período y estado

La vista SHALL ofrecer períodos rápidos (Últimos 7 días, Últimos 30 días
— selección inicial —, Todo) y rango personalizado desde/hasta con
límites inclusivos sobre el campo `at`. El filtro por estado MUST
aplicar al detalle de corridas y al CSV, sin alterar las tarjetas
ejecutivas. Una corrida que cruza el rango MUST listar solo las entradas
dentro del rango. Una respuesta tardía de una petición anterior MUST NOT
sobreescribir el período vigente.

#### Scenario: período inicial de 30 días

- **WHEN** el usuario abre el dashboard
- **THEN** el período activo es "Últimos 30 días"

#### Scenario: filtro de estado solo en detalle

- **WHEN** el usuario filtra por estado "cerrado_verificado"
- **THEN** las filas del detalle y el CSV quedan restringidas a ese
  estado y las tarjetas ejecutivas no cambian

### Requirement: Resumen ejecutivo para Dirección

La vista SHALL incluir una acción "Resumen para Dirección" que produce
una versión imprimible (diálogo de impresión del navegador → PDF) con el
período, comparaciones y cifras agregadas, junto con las notas
metodológicas del cálculo. El resumen MUST NOT incluir identificadores
de leads, campos operativos ni los datos del creador. El tiempo medido
del bot MUST presentarse separado del ahorro humano: donde no exista una
referencia manual validada se muestra "Ahorro aún no estimado", nunca
cero ni una equivalencia implícita.

#### Scenario: resumen sin datos sensibles

- **WHEN** el usuario abre el resumen para Dirección
- **THEN** el documento contiene cifras agregadas del período y no
  contiene IDs de leads ni el correo del creador

#### Scenario: ahorro no estimado

- **WHEN** una sección carece de referencia manual validada
- **THEN** su informe muestra "Ahorro aún no estimado"

### Requirement: Créditos del creador

La app SHALL mostrar "Diseño y desarrollo: José Manuel de la Colina ·
jose.de-la-colina@renault.com" en la pantalla de Inicio y en el
dashboard. Los créditos MUST NOT aparecer en el resumen para Dirección
ni en las exportaciones CSV.

#### Scenario: créditos visibles

- **WHEN** el usuario ve Inicio o el dashboard
- **THEN** los créditos del creador son visibles

#### Scenario: ausentes del resumen

- **WHEN** se genera el resumen para Dirección o el CSV
- **THEN** no aparece el nombre ni el correo del creador

### Requirement: Contraste de los botones del header

Los botones del header (Inicio, Laboratorio, Menú) SHALL mantener
contraste legible entre texto y fondo en reposo, hover, foco visible y
cuando la vista que representan está activa.

#### Scenario: texto legible en hover

- **WHEN** el usuario pasa el mouse sobre un botón del header o lo enfoca
  con teclado
- **THEN** el texto sigue siendo legible (no texto blanco sobre fondo
  claro ni fondo que trague el texto)
