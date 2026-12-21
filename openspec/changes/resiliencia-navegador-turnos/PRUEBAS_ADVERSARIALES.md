# Pruebas adversariales: guía para el agente que las ejecuta

Cambio: `resiliencia-navegador-turnos`. Leer antes `PLAN.md` y `design.md` (D8 y D12).

## Contrato permanente

Esta metodología **no es solo de este cambio**: por AGENTS.md (Fase 5 —
verificación adversaria), tras cada desarrollo el agente DEBE preguntar al
usuario si se corre `python harness.py adversarial` (el usuario decide quién
lo ejecuta) y, si pasa, avisar el resultado e invitar a las pruebas in-situ en
navegador. Todo riesgo nuevo que introduzca un desarrollo debe sumar casos a
estas suites; ningún test se borra ni se debilita sin autorización explícita
del usuario.

## Qué son y qué garantizan

- **No tocan Salesforce ni abren Edge.** Usan navegador simulado, IDs sintéticos
  (`00QSYN…`, no existen en Salesforce), reloj virtual y SQLite en carpetas
  temporales.
- **No escriben en datos reales.** Redirigen el estado y el historial del
  monitor a un temporal. (La suite vieja sí contamina el historial: tarea 0.5.)
- **Se escribieron antes que el código.** Las que describen comportamiento
  futuro llevan `@pendiente(fase, tarea)`.

## Archivos

Todos en `automation_salesforce/tests/`:

| Archivo | Contenido | Pruebas |
| --- | --- | --- |
| `sinteticos.py` | Soporte (no es una suite) | — |
| `fixtures/rangos_normales.json` | Tiempos normales medidos y presupuestos | — |
| `test_adversarial_turnos.py` | Contrato del testigo, simulación, desempeño | T01–T14, S01–S08, P01–P05 |
| `test_adversarial_navegador.py` | Código productivo, fases 1 a 5 | N01–N18 |
| `test_adversarial_integracion.py` | Aislamiento, apertura, testigo en el producto, alertas, corrida conjunta | I01–I14 |
| `test_run_close_queue.py` · `test_run_read_intentos.py` · `test_run_document_queue.py` | Réplica de N08 en cada runner (clase `MainReviveAdversarialTests`) | 1 por runner |

Scripts de medición (solo lectura), en esta carpeta:

| Script | Para qué |
| --- | --- |
| `medir_linea_base.py` | Salud del monitor: ciclos fallidos, rachas, pausas, latencia de toma |
| `medir_desempeno.py` | Tiempo real por lead y por ciclo contra los rangos normales |

## Cómo correr las pruebas adversariales

Desde `automation_salesforce`, en PowerShell:

```powershell
# 1. Estado actual: debe dar OK con fallos esperados (expected failures)
python -m unittest tests.test_adversarial_turnos tests.test_adversarial_navegador tests.test_adversarial_integracion

# 2. Exigir una fase ya implementada (ejemplo: puerta G1)
$env:ADVERSARIAL_FASE = "1"
python -m unittest tests.test_adversarial_turnos tests.test_adversarial_navegador tests.test_adversarial_integracion
Remove-Item Env:ADVERSARIAL_FASE

# 3. Una sola prueba
python -m unittest tests.test_adversarial_navegador.DeteccionAdversarialTests.test_n01_error_ajeno_con_la_palabra_navegador_no_es_navegador_trabado
```

Cómo leer el resultado:

| Salida | Significado | Qué hacer |
| --- | --- | --- |
| `OK (expected failures=N)` | Lo pendiente sigue pendiente | Nada |
| `unexpected success` | Se implementó la tarea y la prueba ya pasa | Quitar la marca `@pendiente` de esa prueba |
| `FAIL` o `ERROR` sin `ADVERSARIAL_FASE` | Regresión real, o prueba sin marca rota | Corregir el código |
| `FAIL` con `ADVERSARIAL_FASE=n` | La fase `n` no está completa | Terminar la tarea indicada en la marca |

Las tres suites también corren dentro de `python harness.py test`.

## Estado de validación de las propias pruebas

| Grupo | Estado al entregar (2026-12-07) |
| --- | --- |
| T01–T11 contra el modelo, S01–S08, P01–P05 | Ejecutadas: 24 en verde |
| T01–T13 contra `BrowserLease` | Ejecutadas: 13 fallos esperados (el módulo no existe) |
| N01–N18 | Ejecutadas: N05 en verde, 17 fallos esperados. Con `ADVERSARIAL_FASE=9` cada una falló por el defecto que ataca |
| T14 e I01–I14 | **Escritas sin ejecutar** (solo lint y compilación) |
| Réplicas de N08 (tarea 1.6) | Ejecutadas: 3 fallos esperados; con `ADVERSARIAL_FASE=1` cada una falló por el defecto que ataca (sesión liberada reutilizada) |
| `_monitor_aislado` (ayudante compartido) | Cambió una línea después de la última ejecución (inyecta `open_lease`) |
| Corrida vía `python harness.py test` (modo discover) | No verificada con los archivos nuevos |

**WhatsApp diferido por decisión del usuario:** las pruebas de la fase 5 (N18
y las que cubran `mark_confirmed` atómico) quedan pendientes mientras otro
frente implementa `endurecer-confirmacion-whatsapp-laboratorio`. No quitar
sus marcas ni exigir `ADVERSARIAL_FASE=5` hasta que ese trabajo se cierre.

Al ejecutar por primera vez: si T14 o una I falla después de implementar su
tarea, revisar primero el andamiaje de la prueba contra el contrato de D12.

## Matriz

Ataque → resultado exigido. "Fase/tarea" indica cuándo debe pasar.

### Contrato del testigo (`test_adversarial_turnos.py`)

| ID | Ataque | Resultado exigido | Fase/tarea |
| --- | --- | --- | --- |
| T01 | Dos piden a la vez | Un solo titular | 3 / 3.1 |
| T02 | El titular vuelve a pedir | Se le concede | 3 / 3.1 |
| T03 | Un bot llegó antes que el monitor | Pasa el monitor | 3 / 3.1 |
| T04 | Bot y apertura esperando | Orden de llegada | 3 / 3.1 |
| T05 | Un bot nuevo intenta colarse | No pasa delante del monitor | 3 / 3.1 |
| T06 | El titular muere sin liberar | Caduca a los 180 s; con latido no | 3 / 3.1 |
| T07 | Un solicitante muere esperando | No bloquea para siempre | 3 / 3.1 |
| T08 | Se cancela una espera | Libera su lugar | 3 / 3.1 |
| T09 | Libera quien no es titular | Sin efecto | 3 / 3.1 |
| T10 | Latido de un intruso | No renueva al titular | 3 / 3.1 |
| T11 | Reinicio del navegador | El `epoch` sube y persiste | 3 / 3.1 |
| T12 | 200 adquirir+liberar seguidos | p95 menor a 50 ms | 3 / 3.1 |
| T13 | Archivo del testigo inaccesible | Modo solitario, el trabajo sigue | 3 / 3.1 |
| T14 | Dos procesos reales compitiendo | Nunca los dos adentro | 3 / 3.1 |

### Simulación con fallas inyectadas (modelo)

| ID | Ataque | Resultado exigido |
| --- | --- | --- |
| S01 | Monitor + cada tipo de bot durante ~90 min | Cero usos simultáneos del navegador |
| S02 | Testigo defectuoso que concede siempre | La simulación lo detecta (prueba de la prueba) |
| S03 | Ciclo vencido con el bot a mitad de un lead | El monitor espera como máximo un lead |
| S04 | Bot largo en franja | El monitor sigue ciclando y el bot termina todo |
| S05 | Monitor pide en cualquier momento | Ningún lead queda a medias |
| S06 | El bot muere con el testigo tomado | El monitor retoma en menos de intervalo + 180 s |
| S07 | Reinicio del navegador a mitad del lote | El bot recrea la sesión exactamente una vez |
| S08 | Apertura de QUALIF + distribución + monitor | Se alternan; nadie se queda sin turno |

### Desempeño y rangos normales

| ID | Qué mide | Presupuesto |
| --- | --- | --- |
| P01 | Rangos medidos coherentes | p50 ≤ p95 ≤ máx y p95 menor al intervalo de 120 s |
| P02 | Ralentización del bot por ceder turnos | Tope 1,5× (esperado 1,25–1,30×) |
| P03 | Latencia ingreso→toma con un bot corriendo | Máximo ≤ 10 min, p90 ≤ 5 min |
| P04 | Latencia con un bot muerto reteniendo el testigo | Máximo ≤ 10 min |
| P05 | Peor caso: todo al máximo medido | Espera ≤ un lead y toma ≤ 10 min |
| T12 | Costo del testigo real | p95 menor a 50 ms por turno |
| I10 | Monitor y bot reales con testigo real | Sin pisadas; sobrecosto acotado |

Valores de la simulación al entregar: ralentización 1,26–1,30×; espera máxima
del monitor 27–43 s; toma p90 ~3,4 min y máximo ~4,3 min.

Rangos normales medidos (segundos; `fixtures/rangos_normales.json`):

| Tarea | Muestras | p50 | p95 | Máx |
| --- | --- | --- | --- | --- |
| Documentación (por lead) | 534 | 17,5 | 22,8 | 47,9 |
| Cierre (por lead) | 392 | 32,5 | 42,6 | 78,2 |
| Distribución (por lead) | 40 | 34,7 | 38,9 | 39,6 |
| Lectura (por lead) | 14 | 6,3 | 8,3 | 8,3 |
| Laboratorio (por lead) | 6 | 36,3 | 70,5 | 70,5 |
| Ciclo del monitor | 331 | 19,3 | 57,0 | 90,3 |

El rango del laboratorio es provisorio (6 muestras).

### Código productivo (`test_adversarial_navegador.py`)

| ID | Ataque | Resultado exigido | Fase/tarea |
| --- | --- | --- | --- |
| N01 | Error ajeno cuyo mensaje dice "navegador" | No se clasifica como navegador trabado | 1 / 1.2 |
| N02 | El adjunte no forma sesión | Excepción tipada `BrowserAttachError` | 1 / 1.1 |
| N03 | Fallo de adjunte con mensaje sin palabras clave | Se detecta por tipo | 1 / 1.2 |
| N04 | Error previo a conectar entre dos fallos de conexión | La cuenta no se borra; reinicia al segundo | 1 / 1.3 |
| N05 | Error posterior a conectar entre dos fallos | La cuenta sí se reinicia (guarda de regresión) | hoy |
| N06 | Sesión muerta cuyo cierre cuelga | El ciclo no espera | 1 / 1.4 |
| N07 | Excepción en un tick | El hilo del monitor sigue vivo | 1 / 1.5 |
| N08 | Revive fallido en distribución | No se reusa la sesión liberada | 1 / 1.6 |
| N09 | Ventana cerrada con sesión viva | No es sesión muerta | 1 / 1.7 |
| N10 | Lanzar un bot con otro vivo y la sonda fallando | El navegador no se reinicia | 2 / 2.1 |
| N11 | Navegador recién relanzado | Calentando hasta 20 s + pestañas + Salesforce | 2 / 2.2 |
| N12 | Incidente del 5/12: corrida 15 s tras reiniciar | Queda encolada | 2 / 2.3 |
| N13 | Ciclo del monitor durante el calentamiento | No se adjunta | 2 / 2.3 |
| N14 | El reinicio no abre el puerto | Se avisa (`reinicio_fallido`) | 2 / 2.4 |
| N15 | Monitor con un bot corriendo | Cicla; no hay pausa `run_activo` | 3 / 3.5 |
| N16 | Pedir un cierre con documentación corriendo | Responde `encolado` | 3 / 3.5 |
| N17 | Regla de bandeja sin vigilancia | Solo en franja, encendido y pasados 5 min | 4 / 4.2 |
| N18 | Falla a mitad de confirmar un WhatsApp | Nada queda a medias | 5 / 5.1 |

### Integración local (`test_adversarial_integracion.py`)

| ID | Ataque | Resultado exigido | Fase/tarea |
| --- | --- | --- | --- |
| I01 | La suite escribe en el historial real | Se puede redirigir por variable de entorno | 1 / 0.5 |
| I02 | Reintento de la apertura con cierre de sesión colgado | No bloquea | 1 / 1.4 |
| I03 | Lanzar un bot con el monitor sano hace poco | Sin adjunte de sonda | 2 / 2.5 |
| I04 | Lanzar un bot sin ciclo reciente | La sonda se conserva | 2 / 2.5 |
| I05 | Bot de distribución con 4 leads | Adquiere antes de cada lead y libera después | 3 / 3.4 |
| I06 | Un lead falla | Igual libera el testigo | 3 / 3.4 |
| I07 | Reinicio del navegador durante un lead | Recrea la sesión antes del siguiente | 3 / 3.4 |
| I08 | Toma de QUALIF (apertura) de 3 leads | Cede el navegador entre leads | 3 / 3.3 |
| I09 | Reinicio del navegador | Toma el testigo en exclusivo y sube el `epoch` | 3 / 3.6 |
| I10 | Monitor y bot reales a la vez, testigo real | Sin pisadas, todos terminan, sobrecosto acotado | 3 / 3.8 |
| I11 | Activar dos veces la misma alerta | Avisa una sola vez | 4 / 4.1 |
| I12 | Resolver y volver a resolver | Devuelve duración; la segunda no hace nada | 4 / 4.1 |
| I13 | Guardar y leer el estado | Las alertas persisten | 4 / 4.1 |
| I14 | Evento de alerta en el historial | Sin datos del lead | 4 / 4.4 |

## Pruebas que debe escribir el agente ejecutor

No se entregan porque dependen de andamiaje o de interfaz que todavía no existe:

| Tarea | Prueba a escribir | Exigencia |
| --- | --- | --- |
| 2.6 | Spike del adjunte colgado | Reproducir con Edge de prueba, sin Salesforce |
| 3.7 | UI: texto de cola y estado `espera_turno` | En `tests/test_ui_monitor.py` |
| 4.2–4.3 | Vigía de alertas dentro del servidor | Aviso de Windows solo al activarse |
| 4.5 | UI: franja de alerta | En `tests/test_ui_monitor.py` |

## Medición con datos reales (después de cada despliegue)

Desde la raíz del repo. Ninguno de los dos abre el navegador:

```powershell
python openspec/changes/resiliencia-navegador-turnos/medir_linea_base.py --desde AAAAMMDD --hasta AAAAMMDD --salida despues-faseN.json
python openspec/changes/resiliencia-navegador-turnos/medir_desempeno.py --desde AAAA-MM-DD
```

`medir_desempeno.py` sale con código 1 si una tarea con 10 o más muestras
supera en 25 % su p50 o su p95 normal. Con menos de 10 muestras informa "sin
muestras suficientes" y no falla.
