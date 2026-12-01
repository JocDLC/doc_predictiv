## ADDED Requirements

### Requirement: Opción de elegibilidad para preferencia vacía
La cola del laboratorio SHALL declarar `permitir_sin_preferencia` (bool,
default `false`). Cuando es `true`, un lead cuya `preferencia` está vacía
MUST considerarse elegible para WhatsApp; un valor explícito distinto de
WhatsApp SHALL seguir bloqueado con `sin_preferencia_whatsapp:<valor>`.

#### Scenario: Flag ausente o falso mantiene el bloqueo
- **WHEN** la cola no declara `permitir_sin_preferencia` o lo trae en `false`
- **THEN** un lead con `preferencia` vacía devuelve
  `sin_preferencia_whatsapp:vacío` en `eligibility_block`

#### Scenario: Flag activo admite el vacío
- **WHEN** la cola declara `permitir_sin_preferencia: true`
- **THEN** un lead con `preferencia` vacía pasa `eligibility_block` (None)

#### Scenario: Flag activo no admite explícitos no-WhatsApp
- **WHEN** la cola declara `permitir_sin_preferencia: true`
- **THEN** un lead con `preferencia` "Email" devuelve
  `sin_preferencia_whatsapp:Email`

### Requirement: Checkbox por corrida en la vista Laboratorio
La vista SHALL mostrar "Incluir leads sin preferencia de contacto" en el paso de
selección y ejecución, **destildado por defecto**. Su estado MUST viajar en el
payload de la cola tanto para Verificar como para Ejecutar.

#### Scenario: Por defecto el flag no viaja activo
- **WHEN** el usuario carga una base y no tilda el checkbox
- **THEN** el payload de la cola lleva `permitir_sin_preferencia: false`

#### Scenario: Tildado propaga a la cola
- **WHEN** el usuario tilda el checkbox y lanza Verificar o Ejecutar
- **THEN** el payload lleva `permitir_sin_preferencia: true` y los leads
  de preferencia vacía se procesan como elegibles
