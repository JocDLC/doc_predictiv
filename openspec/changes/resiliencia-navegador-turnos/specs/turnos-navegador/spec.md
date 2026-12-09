## ADDED Requirements

### Requirement: Un solo titular del navegador

El sistema SHALL serializar el uso del navegador dedicado mediante un testigo
persistente: en todo momento a lo sumo un proceso envía comandos al navegador.
El sistema MUST operar con un único navegador y un único perfil.

#### Scenario: monitor y bot piden el navegador a la vez

- **WHEN** el monitor y un bot solicitan el testigo en el mismo instante
- **THEN** exactamente uno lo obtiene y el otro espera

#### Scenario: titular muerto

- **WHEN** el titular del testigo deja de renovar su latido por 180 s
- **THEN** el testigo se considera libre y otro solicitante puede tomarlo

### Requirement: Prioridad del monitor

El monitor (ciclo, apertura y revisión manual) SHALL tener prioridad sobre los
bots al solicitar el testigo. Con un bot en curso, el monitor MUST esperar como
máximo la duración del lead que el bot esté procesando.

#### Scenario: ciclo vencido con bot corriendo

- **WHEN** vence el intervalo del monitor mientras un bot procesa un lead
- **THEN** el monitor obtiene el testigo apenas el bot termina ese lead
- **AND** el ciclo queda registrado como ejecutado, no como pausado

#### Scenario: monitor esperando y otro bot en cola

- **WHEN** el testigo se libera con el monitor y un bot esperando
- **THEN** lo obtiene el monitor

### Requirement: Cesión entre leads

Un bot SHALL adquirir el testigo antes de cada lead y liberarlo al terminarlo.
Un bot MUST NOT liberar el testigo a mitad de un lead.

#### Scenario: escritura en curso

- **WHEN** un bot está escribiendo o guardando un lead y el monitor solicita el testigo
- **THEN** el bot termina y verifica ese lead antes de liberar

#### Scenario: navegador reiniciado entre leads

- **WHEN** un bot adquiere el testigo y el `epoch` del navegador cambió desde su última adquisición
- **THEN** el bot recrea su sesión antes de procesar el lead

### Requirement: El monitor no se pausa por un bot

El sistema MUST NOT omitir ciclos del monitor por el solo hecho de que haya un
bot en curso. El motivo de pausa `run_activo` SHALL dejar de emitirse.

#### Scenario: bot de documentación de 15 minutos en franja

- **WHEN** corre un bot de documentación durante 15 minutos con el monitor encendido y en franja
- **THEN** el monitor ejecuta sus ciclos durante ese lapso
- **AND** ningún ciclo queda registrado con pausa `run_activo`

### Requirement: Un bot a la vez con cola visible

El sistema SHALL ejecutar un único bot a la vez. Un bot pedido mientras otro
corre, sea del mismo tipo o de otro, MUST quedar encolado, con su posición
visible en la UI, y arrancar solo al liberarse el turno.

#### Scenario: cierre pedido con documentación corriendo

- **WHEN** se pide un cierre mientras corre una documentación
- **THEN** la respuesta indica `encolado` con posición
- **AND** el cierre arranca solo cuando la documentación termina

#### Scenario: texto para el analista

- **WHEN** hay un bot encolado
- **THEN** la UI muestra que corre un bot a la vez y que el monitor sigue activo

### Requirement: Degradación segura del testigo

Si el almacenamiento del testigo no está disponible, el sistema SHALL continuar
el trabajo sin coordinación y dejarlo registrado; MUST NOT bloquear ni abortar
la tarea por esa causa.

#### Scenario: archivo del testigo inaccesible

- **WHEN** un runner no puede abrir el archivo del testigo
- **THEN** procesa su lote en modo solitario y lo registra en el log
