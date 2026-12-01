## ADDED Requirements

### Requirement: Búsqueda del panel sin activar ventanas
`_save_panel_in_other_handles` SHALL buscar y guardar el panel "Contact
Client" en targets de fondo vía CDP plano (`Target.attachToTarget` +
`Runtime.evaluate`), sin `switch_to.window` ni `Page.bringToFront`. Solo
targets `page` cuya URL coincida con el dominio de Salesforce.

#### Scenario: Panel en otra pestaña se guarda sin activarla
- **WHEN** el panel no está en la pestaña activa y sí en otro target de
  Salesforce
- **THEN** se evalúa `PANEL_SAVE_CLICK_SCRIPT` en ese target por sesión
  plana y se devuelve `panel_otra_tab_guardado` — sin ningún
  `switch_to.window`

#### Scenario: Ninguna pestaña tiene el panel
- **WHEN** ningún target de Salesforce contiene el panel
- **THEN** devuelve `None` y el flujo sigue por el camino "sin panel"

#### Scenario: Pestañas ajenas no se tocan
- **WHEN** el navegador tiene pestañas con URLs no-Salesforce
- **THEN** esos targets se omiten del listado y nunca se les evalúa

#### Scenario: Canal CDP caído degrada sin robo
- **WHEN** la sesión plana no puede abrirse (puerto, ws)
- **THEN** devuelve `None` sin ejecutar `switch_to.window`
