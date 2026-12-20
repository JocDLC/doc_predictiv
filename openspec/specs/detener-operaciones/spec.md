# Detener operaciones

## Purpose

Permite al usuario cortar cualquier operación del bot al instante —
distribución, documentación, cierres, lectura, apertura — desde un botón
global en el header, sin depender de matar procesos a mano cuando un
runner se wedgea. Los resultados parciales se conservan.

## Requirements

### Requirement: Detener una operación en curso vía API

El servidor SHALL exponer `POST /api/operations/stop` que acepta
`{"operation": "<nombre>"}` y detiene la operación indicada matando el
árbol de procesos de su runner. La ruta MUST requerir el token de sesión
igual que el resto de acciones mutantes.

#### Scenario: Operación viva se detiene
- **WHEN** hay un runner vivo en `running_operations` y llega `POST
  /api/operations/stop` con su nombre y token válido
- **THEN** el proceso del runner y sus hijos mueren (taskkill `/T`), la
  operación desaparece de `live_operations` y el endpoint responde 200
  con `{"status": "detenido"}`

#### Scenario: Sin token válido
- **WHEN** la petición llega sin `X-Bot-Token` válido
- **THEN** responde 403 y no toca ningún proceso

#### Scenario: Operación inexistente
- **WHEN** se pide detener una operación que no corre ni está encolada
- **THEN** responde 409 con `{"error": "no hay operación en curso"}`

### Requirement: La detención vacía las encoladas de esa operación

Al detener, el servidor MUST eliminar de `pending_operations` los
elementos cuya `operation` coincida, para que la cola no relance lo que
el usuario acaba de frenar.

#### Scenario: Operación encolada se descarta sin arrancar
- **WHEN** la operación pedida está solo en `pending_operations`
- **THEN** se quita de la cola, responde 200 `{"status": "detenido"}` y
  el despachador no la inicia luego

#### Scenario: Viva y encolada a la vez
- **WHEN** la misma operación está corriendo y además encolada (doble
  clic)
- **THEN** se mata el proceso y se quitan sus encoladas en la misma
  respuesta

### Requirement: La detención libera el turno del testigo

Tras matar el runner, el servidor MUST liberar el titular `<operation>-<pid>`
del testigo del navegador, sin esperar el TTL, para que monitor u otros
bots retomen el navegador enseguida. Si el release falla el flujo no se
rompe: el TTL termina liberando.

#### Scenario: Turno libre al instante
- **WHEN** el runner muerto era titular del testigo
- **THEN** `holder` queda libre y el próximo ciclo del monitor puede
  tomar el turno sin esperar 180 s

### Requirement: Resultados parciales se conservan

La detención MUST NOT borrar `*.resultado.json` ni las métricas ya
escritas: los leads procesados quedan visibles y el lead en vuelo queda
pendiente para la próxima corrida.

#### Scenario: Lista conservada tras detener
- **WHEN** una corrida con N resultados parciales se detiene
- **THEN** el archivo de resultados sigue intacto y la UI muestra esos N
  leads con su estado

### Requirement: Botón global "Detener" en la UI

La app MUST mostrar un botón "⏹ Detener" en el header, visible en todas
las secciones mientras exista una operación corriendo o encolada, que
pida confirmación antes de llamar al endpoint y refleje el resultado.

#### Scenario: Botón visible solo con operación activa
- **WHEN** `/status` reporta una operación corriendo o encolada
- **THEN** el botón aparece en el header con el nombre de la operación;
  sin operación, el botón no se muestra

#### Scenario: Detención confirmada desde la UI
- **WHEN** el usuario confirma "Detener" sobre una operación viva
- **THEN** la UI llama al endpoint, la operación deja de figurar como
  corriente y los resultados parciales siguen visibles
