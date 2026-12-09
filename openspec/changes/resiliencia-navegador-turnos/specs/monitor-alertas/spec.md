## ADDED Requirements

### Requirement: Alerta de bandeja sin vigilancia

El sistema SHALL alertar al analista cuando el monitor está encendido, dentro
de una franja vigente, y lleva más de 5 minutos sin completar un ciclo
correcto. La alerta MUST emitirse una sola vez al activarse y MUST permanecer
visible en la UI hasta resolverse.

#### Scenario: cinco minutos sin ciclo correcto

- **WHEN** el monitor está en franja y pasaron más de 5 minutos desde su último ciclo correcto
- **THEN** se emite un aviso de Windows y la UI muestra la alerta `monitor_sin_vigilancia`

#### Scenario: recuperación

- **WHEN** el monitor completa un ciclo correcto con la alerta activa
- **THEN** la alerta desaparece de la UI
- **AND** el historial registra su resolución con la duración

#### Scenario: fuera de franja

- **WHEN** el monitor está fuera de franja o apagado
- **THEN** no se emite la alerta `monitor_sin_vigilancia`

### Requirement: Alertas de causa conocida

El sistema SHALL emitir alertas con código propio para sesión de Salesforce
vencida, reinicio del navegador fallido y calentamiento fallido. Cada alerta
MUST indicar al analista la acción a realizar en una frase.

#### Scenario: sesión de Salesforce vencida

- **WHEN** un ciclo detecta que la sesión de Salesforce se perdió
- **THEN** la UI muestra la alerta `sesion_salesforce_vencida` con la instrucción de iniciar sesión en la pestaña de Salesforce

#### Scenario: sin repetición

- **WHEN** una alerta sigue activa durante varios ciclos
- **THEN** el aviso de Windows no se repite en cada ciclo

### Requirement: Alertas en el historial

Cada activación y resolución de alerta SHALL registrarse en el historial del
monitor como evento `alerta`, sin datos personales del lead.

#### Scenario: evento de activación

- **WHEN** se activa una alerta
- **THEN** el historial recibe un evento `alerta` con código, instante y estado `activa`
