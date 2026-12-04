# cierres-masivos Specification

## Purpose
Vista dedicada para el cierre masivo de Leads: carga de base, verificación
en vivo del conteo de intentos (solo lectura) y ejecución del cierre por
lote con el contrato vigente, sin depender de la cola de documentación.

## Requirements
### Requirement: Vista "Cierres masivos" con carga de base de Leads

La UI SHALL proveer una vista dedicada llamada **"Cierres masivos"**, separada
de la vista "Documentar predictivo". La vista MUST permitir cargar una base
de Leads (`.csv`, `.txt` o `.xlsx`) usando el mismo parser de campos que la
carga de Documentar, y MUST listar cada Lead con al menos: Lead ID, nombre,
apellido y propietario. La lista de la vista MUST ser independiente de la
cola de documentación: un Lead cargado aquí no requiere el checkbox "Cola"
ni "Documentado" para participar del cierre.

#### Scenario: Carga exitosa de la base

- **WHEN** el auxiliar arrastra o selecciona un archivo de base de Leads válido
- **THEN** la vista muestra los Leads del archivo con su Lead ID, nombre y propietario, sin requerir marca de documentación

#### Scenario: Archivo inválido

- **WHEN** el archivo no puede parsearse o no contiene Lead ID
- **THEN** la vista muestra un error claro y no modifica la lista actual

### Requirement: Verificación en vivo del conteo de intentos

La vista SHALL proveer una acción **"Verificar intentos"** que lance un
runner de lectura en lote sobre los Leads cargados. Por cada Lead el runner
MUST abrir el registro en Salesforce, leer el campo de intentos según el país
activo (`Otra información` en Argentina, `Comentario` en Colombia/México),
contar las líneas que cumplen el patrón `N INT` y publicar por Lead: estado
de la lectura, cantidad de intentos y texto del último intento. La lectura
MUST ser de solo lectura: el runner MUST NOT modificar ningún campo ni
registro de Salesforce.

#### Scenario: Conteo de intentos por Lead

- **WHEN** la lectura de un Lead termina correctamente
- **THEN** la lista muestra la cantidad de líneas `N INT` presentes en el campo del país y el texto del último intento

#### Scenario: Campo sin intentos documentados

- **WHEN** el campo del Lead no contiene ninguna línea `N INT`
- **THEN** la lista muestra 0 intentos para ese Lead

#### Scenario: Lead no accesible en Salesforce

- **WHEN** el Lead no existe, no carga o el campo no puede leerse
- **THEN** el Lead queda marcado con estado de error de lectura y la lista lo señala para revisión manual

### Requirement: Selección manual de motivo de cierre

La vista SHALL permitir marcar por Lead **"Incluir en cierre"** y elegir el
motivo entre `ilocalizable` y `deja_de_interactuar`, con acciones masivas
para marcar todos/ninguno y asignar el mismo motivo a los seleccionados. El
motivo MUST ser siempre decisión manual del auxiliar: la vista MUST NOT
sugerir ni bloquear motivos a partir del conteo de intentos. La selección
MUST persistir en el navegador al recargar (localStorage), igual que en la
vista Documentar.

#### Scenario: Asignación masiva de motivo

- **WHEN** el auxiliar marca "Todos" y asigna el motivo `ilocalizable`
- **THEN** todos los Leads listados quedan incluidos en el cierre con ese motivo

#### Scenario: Persistencia de la selección

- **WHEN** el auxiliar recarga la página tras seleccionar motivos
- **THEN** la selección de cierre se restaura para la misma base cargada

### Requirement: Ejecución del cierre por lote

La vista SHALL escribir `queues/cola_cierre_activa.json` con
`operation='close_leads'`, el país activo y la lista `{lead_id, reason}` de
los Leads con motivo asignado, y MUST pedir confirmación explícita antes de
lanzar `run_close_queue.py`. La ejecución MUST reutilizar el contrato de
cierre vigente (motivo → campos del país → Guardar → verificar
`Estado = Cerrado` → `Convert Lead → Yes` → propietario en la cola fría del
país). Tras la corrida, la vista MUST mostrar el resultado por Lead
(`cerrado_verificado`, `ya_cerrado`, `conversion_pendiente`,
`conversion_no_verificada`, `error`, `revision`) con badge verde solo para
cierres confirmados.

#### Scenario: Cierre confirmado

- **WHEN** el auxiliar confirma "Ejecutar cierre" con sesión de Salesforce activa
- **THEN** el bot procesa cada Lead seleccionado y la vista muestra `cerrado_verificado` en los que se convirtieron

#### Scenario: Ejecución sin motivo completo

- **WHEN** hay Leads incluidos en el cierre sin motivo elegido
- **THEN** la vista bloquea el lanzamiento y señala cuántos Leads faltan por motivar

#### Scenario: Lead ya cerrado

- **WHEN** un Lead seleccionado ya estaba cerrado en Salesforce
- **THEN** el resultado del Lead muestra `ya_cerrado` sin reintentar la conversión a ciegas

### Requirement: Seguridad de la lectura y del cierre

El runner de lectura MUST abortar sin escribir nada si no hay sesión activa
de Salesforce. La cola de cierre MUST validarse antes de ejecutar
(`operation`, país válido, Leads no vacíos, sin duplicados). El cierre MUST
NOT ejecutarse mientras el Monitor de Bandeja está en ciclo, igual que en la
vista Documentar.

#### Scenario: Sin sesión de Salesforce

- **WHEN** el runner de lectura arranca sin sesión autenticada
- **THEN** aborta la corrida, registra el fallo y no modifica ningún Lead

#### Scenario: Cola de cierre inválida

- **WHEN** la cola tiene `operation` incorrecta, país inválido o Lead duplicado
- **THEN** el servidor rechaza la ejecución con error descriptivo
