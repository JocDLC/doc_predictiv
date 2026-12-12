## ADDED Requirements

### Requirement: Reintento diferido del Save pendiente

Cuando la finalización de una toma no confirma el guardado del panel
"Contact Client" (`sin_panel`, `panel_sin_save`, `panel_sin_cuerpo`,
`panel_tardio_sin_save`, `panel_tardio_sin_cuerpo`, `panel_error`), el
Monitor MUST marcar el resultado como `panel_pendiente` con un contador
de reintentos persistido, y MUST reintentar el guardado en ciclos
siguientes: reabrir la ficha del lead y ejecutar la detección del panel
una vez por lead por ciclo, sin recargar la página. El reintento MUST NOT
ejecutarse más de `PANEL_RETRY_MAX` (5) veces por lead ni después de
`PANEL_RETRY_WINDOW_SECONDS` (900 s) desde la toma; al agotar la cota el
pendiente se limpia y queda señalado para revisión manual. El reintento
MUST NOT repetir el clic si el panel no se detecta con su Save.

#### Scenario: panel monta en un ciclo posterior
- **WHEN** una toma quedó `sin_panel` y en un ciclo siguiente el panel ya está renderizado con su Save
- **THEN** el Monitor pulsa el Save, registra `panel_guardado_diferido` y limpia `panel_pendiente`

#### Scenario: panel sigue sin montar
- **WHEN** el reintento no detecta el panel ni su Save
- **THEN** el intento se cuenta, el pendiente se conserva y no se pulsa nada a ciegas

#### Scenario: cota agotada
- **WHEN** el lead llega a `PANEL_RETRY_MAX` reintentos o vence `PANEL_RETRY_WINDOW_SECONDS` sin guardado
- **THEN** `panel_pendiente` se limpia, la `finalizacion` original se conserva y el resultado se señala "revisar Save manual"

#### Scenario: ciclo pausado
- **WHEN** el ciclo queda pausado (fuera de franja, sin turno, bot en curso) con pendientes vivos
- **THEN** no se reintenta: la ventana de frescura los deja expirar señalados para revisión manual

### Requirement: Marca re-verificada tras guardado diferido

Tras un guardado diferido, el Monitor MUST re-verificar la marca de
`Otra información` prevista (intento de WhatsApp o limpieza de "Asignado"
inyectado), de forma idempotente y sin duplicar líneas.

#### Scenario: el Save tardío pisó la marca
- **WHEN** el panel se guardó diferido y "Asignado" u otra marca del panel quedó escrita
- **THEN** el Monitor deja el campo con el contenido previsto para la toma

### Requirement: Señal visible del Save pendiente

La vista del Monitor MUST distinguir en el resultado del lead un Save
pendiente en reintento de un guardado fallido definitivo.

#### Scenario: pendiente en curso
- **WHEN** el resultado tiene `panel_pendiente` activo
- **THEN** la fila muestra "Save pendiente" con el conteo de reintentos

#### Scenario: pendiente agotado
- **WHEN** la cota se agotó sin guardado
- **THEN** la fila muestra "revisar Save manual" junto a la `finalizacion` original
