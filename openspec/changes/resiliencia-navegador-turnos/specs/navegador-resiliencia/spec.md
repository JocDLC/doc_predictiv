## ADDED Requirements

### Requirement: Fallo de adjunte tipado

El sistema SHALL señalar el fallo de conexión al navegador dedicado con una
excepción tipada `BrowserAttachError`, y MUST clasificar un ciclo o un lead
como "navegador trabado" únicamente por tipo de excepción o por
`is_driver_wedge`, nunca por subcadenas del mensaje.

#### Scenario: adjunte que no forma sesión

- **WHEN** `create_driver` agota su tiempo de adjunte contra el puerto de depuración
- **THEN** lanza `BrowserAttachError` con `wedged` verdadero
- **AND** el ciclo del monitor queda registrado como `navegador_trabado`

#### Scenario: error ajeno al navegador con la palabra "navegador"

- **WHEN** un ciclo falla con un `ValueError` cuyo mensaje contiene "navegador"
- **THEN** el ciclo queda registrado como `error:ValueError`
- **AND** la sesión del monitor no se descarta

### Requirement: Recuperación acotada en tiempo

El sistema SHALL recuperar la vigilancia de la bandeja sin intervención humana
en menos de 5 minutos desde el primer fallo de conexión. El contador de fallos
consecutivos MUST aumentar solo con fallos de conexión, MUST volver a cero solo
con evidencia de conexión, y MUST NOT cambiar con errores ocurridos antes de
intentar conectar.

#### Scenario: dos fallos de conexión seguidos

- **WHEN** dos ciclos consecutivos fallan por conexión al navegador
- **THEN** el segundo intento ocurre a los 30 s del primero
- **AND** el sistema reinicia el navegador dedicado si el cooldown lo permite

#### Scenario: error de lead entre dos fallos de conexión

- **WHEN** un ciclo falla por conexión, el siguiente falla antes de intentar conectar y el siguiente falla por conexión
- **THEN** el contador vale 2 y el reinicio automático dispara

#### Scenario: error posterior a conectar

- **WHEN** un ciclo conecta al navegador y luego falla leyendo la bandeja
- **THEN** el contador vuelve a 0

### Requirement: Descarte de sesión sin bloqueo

El sistema MUST descartar una sesión WebDriver sospechosa sin esperar su
respuesta. Ningún descarte SHALL retener `cycle_lock` ni el hilo del monitor
más de 10 segundos.

#### Scenario: sesión que no responde a la sonda

- **WHEN** la sonda de la sesión persistente no responde en 10 s
- **THEN** la sesión se descarta en segundo plano y se intenta un adjunte nuevo

#### Scenario: reintento de la apertura

- **WHEN** la lectura de la apertura falla en su primer intento
- **THEN** la sesión se descarta en segundo plano antes de reintentar

### Requirement: El hilo del monitor sobrevive a cualquier excepción

El sistema SHALL mantener vivo el hilo del monitor ante cualquier excepción de
un tick, registrándola en el log y en el historial, y MUST dejar
`monitor_cycle_active` en falso al terminar cada ciclo, falle donde falle.

#### Scenario: excepción fuera del cuerpo del ciclo

- **WHEN** la lectura del estado o el reinicio programado lanzan una excepción
- **THEN** el tick queda registrado como fallido
- **AND** el siguiente tick ocurre en el intervalo normal

### Requirement: Revive seguro en runners

Un runner cuya sesión muere MUST dejar de usar la sesión liberada. Si no logra
una sesión nueva, SHALL detener el lote dejando los leads no procesados como
`pendiente` y terminar con código distinto de cero.

#### Scenario: revive fallido

- **WHEN** la sesión de un runner muere y el adjunte de reemplazo falla
- **THEN** ningún lead posterior se intenta con la sesión liberada
- **AND** los leads restantes quedan `pendiente`, no `error`

#### Scenario: ventana cerrada con sesión viva

- **WHEN** un runner recibe `NoSuchWindowException`
- **THEN** abre una pestaña nueva en la misma sesión y reintenta
- **AND** no consume presupuesto de sesiones de repuesto

### Requirement: Reinicio seguro del navegador

El sistema MUST NOT reiniciar el navegador dedicado mientras un bot esté a
mitad de un lead. Un reinicio que no logra abrir el puerto de depuración SHALL
quedar visible en la UI y en el historial.

#### Scenario: lanzar un bot con otro bot vivo y el puerto lento

- **WHEN** se pide una corrida, hay otra operación viva y la sonda del navegador falla
- **THEN** el navegador no se reinicia
- **AND** la corrida pedida queda encolada con aviso

#### Scenario: reinicio que no levanta el puerto

- **WHEN** tras reiniciar el puerto de depuración no abre en el tiempo previsto
- **THEN** se registra un evento de historial y la UI muestra la alerta `reinicio_fallido`

### Requirement: Barrera de calentamiento

Tras relanzar el navegador, el sistema SHALL esperar a que Salesforce esté
cargado y autenticado antes de usarlo. Mientras dure el calentamiento MUST NOT
iniciar ciclos del monitor ni despachar bots.

#### Scenario: corrida pedida durante el calentamiento

- **WHEN** se pide una corrida 15 s después de un reinicio
- **THEN** la corrida espera encolada hasta que el navegador esté listo

#### Scenario: calentamiento que no termina

- **WHEN** pasan 120 s sin una pestaña de Salesforce cargada y autenticada
- **THEN** el estado pasa a `calentamiento_fallido` y se emite la alerta correspondiente
