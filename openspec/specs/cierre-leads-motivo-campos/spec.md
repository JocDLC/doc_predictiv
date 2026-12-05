# cierre-leads-motivo-campos Specification

## Purpose
Contrato de escritura del motivo de cierre por país en el runner de cierre de
Leads: campos destino, semántica append/replace, guardado atómico de ambos
campos en `colombia_mexico`, verificación persistida y clasificación de
estados previos (duplicado, ya cerrado, legado sin `Descripción`, revisión).

## Requirements

### Requirement: Escritura dual del motivo en Colombia/México

En el modo de país `colombia_mexico`, el runner de cierre SHALL escribir el
literal del motivo en `Otra información` **y** en `Descripción`. En ambos
campos el motivo MUST anexarse como línea propia conservando el texto previo
(append, sin reemplazar). Las dos escrituras MUST ocurrir dentro de la misma
sesión de edición inline del registro y persistirse con un solo Guardar: el
runner MUST NOT guardar `Otra información` en una edición y luego editar
`Descripción` por separado. Si el motivo ya figura como línea propia en un
campo, el runner MUST NOT duplicarlo.

#### Scenario: Ambos campos vacíos

- **WHEN** un Lead `colombia_mexico` sin texto previo en `Otra información` ni en `Descripción` se cierra con un motivo
- **THEN** tras el Guardar, ambos campos contienen exactamente el literal del motivo

#### Scenario: Texto previo conservado

- **WHEN** un Lead `colombia_mexico` tiene texto previo distinto en `Otra información` y en `Descripción`
- **THEN** tras el Guardar, cada campo conserva su texto previo y termina con el literal del motivo como línea nueva

#### Scenario: Motivo ya presente en un campo

- **WHEN** el literal del motivo ya figura como línea propia en `Otra información` pero falta en `Descripción`, y el Lead aún no está cerrado
- **THEN** el runner agrega el motivo solo en `Descripción` sin duplicarlo en `Otra información`

### Requirement: Verificación persistida en ambos campos

Tras el Guardar, el runner SHALL verificar que el literal del motivo quedó
persistido en `Otra información` y en `Descripción`. Si alguno de los dos
campos no contiene el motivo, el resultado del Lead MUST ser error o revisión
y MUST NOT continuar a la conversión.

#### Scenario: Ambos campos persisten

- **WHEN** tras el Guardar el literal del motivo está en `Otra información` y en `Descripción`
- **THEN** el flujo continúa hacia los picklists y la conversión

#### Scenario: Un campo no persiste

- **WHEN** tras el Guardar el motivo está en `Otra información` pero no en `Descripción` (o viceversa)
- **THEN** el Lead se reporta como error/revisión y no se ejecuta `Convert Lead`

### Requirement: Modo Argentina sin cambios

En el modo `argentina` el motivo SHALL seguir reemplazando el campo
`Comentario` con el literal exacto, y el runner MUST NOT escribir en
`Descripción` ni modificar `Otra información` durante el cierre.

#### Scenario: Cierre Argentina

- **WHEN** un Lead `argentina` se cierra con un motivo
- **THEN** `Comentario` queda con el literal exacto del motivo y `Descripción` no se toca

### Requirement: Clasificación de estados previos sin Descripción

Para `colombia_mexico`, un Lead en estado final cerrado (convertido,
propietario en la cola fría del país) con el motivo en `Otra información`
pero sin el motivo en `Descripción` MUST reportarse como `revision` para
corrección manual, no como `verified`. Un Lead cerrado pero aún no convertido
con el motivo solo en `Otra información` SHALL retomar escribiendo el motivo
en `Descripción` (append) y luego continuar con la conversión.

#### Scenario: Cerrado legado ya convertido

- **WHEN** un Lead `colombia_mexico` ya convertido tiene el motivo en `Otra información` pero no en `Descripción`
- **THEN** el resultado es `revision`

#### Scenario: Cerrado legado sin convertir

- **WHEN** un Lead `colombia_mexico` en estado Cerrado sin convertir tiene el motivo en `Otra información` pero no en `Descripción`
- **THEN** el runner escribe el motivo en `Descripción`, verifica y continúa a `Convert Lead`
