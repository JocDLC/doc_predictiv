# Registro de pruebas adversariales — resiliencia-navegador-turnos

Historial para evaluar cada prueba: qué cubre, si pasó y si es reutilizable.
Corrida de referencia: `python harness.py test` el 2026-12-09 — **1073 tests, 0 fallos**
(HEAD `e3b133b`). Las tres suites adversariales solas: `python harness.py adversarial`.
Puertas por fase: `ADVERSARIAL_FASE=<n>` habilita los tests marcados `@pendiente`
en `tests/sinteticos.py` — hoy todos los decoradores están levantados (fases 0-5 verdes).

## Leyenda de reutilización

- **Sí**: corre contra cualquier implementación equivalente (contrato puro).
- **Parcial**: depende de globales de `ui_server` — requiere el reset de `_EstadoDelServidor`.
- **No**: ligada a la simulación concreta (sintéticos); sirve de regresión, no de contrato.

## Suite 1 — `tests/test_adversarial_turnos.py` (27 pruebas, todas OK)

Contrato T01–T14 corre **dos veces**: sobre el modelo de simulación y sobre el
testigo real SQLite (`TestigoProduccionContratoTests`) — es la parte más
reutilizable del paquete.

| ID | Prueba | Resultado | Reutilizable |
|---|---|---|---|
| T01 | Un solo titular a la vez | ✅ | Sí — contrato de cualquier lease |
| T02 | El titular puede volver a pedir (reentrante) | ✅ | Sí |
| T03 | El monitor pasa antes que un bot llegado primero (prioridad) | ✅ | Sí — regla de negocio clave |
| T04 | Misma prioridad respeta FIFO | ✅ | Sí |
| T05 | Un recién llegado no se cuela delante del monitor | ✅ | Sí |
| T06 | Titular muerto caduca; vivo no | ✅ | Sí — latido 180 s |
| T07 | Solicitante muerto no bloquea la cola | ✅ | Sí |
| T08 | Cancelar la espera libera el lugar | ✅ | Sí |
| T09 | Liberar sin ser titular no cambia nada | ✅ | Sí |
| T10 | El latido ajeno no renueva al titular | ✅ | Sí |
| T11 | El epoch sube y persiste entre titulares | ✅ | Sí — invalidación post-reinicio |
| T12 | Adquirir/liberar < 50 ms | ✅ | Sí — presupuesto de desempeño |
| T13 | Almacenamiento inaccesible → modo solitario | ✅ | Sí — degradación amable |
| T14 | Dos procesos reales nunca tienen el testigo a la vez | ✅ | Sí — contrato multi-proceso |
| S01 | Nunca hay dos usando el navegador | ✅ | No — simulación |
| S02 | La simulación detecta un testigo defectuoso | ✅ | No |
| S03 | El monitor espera como máximo un lead | ✅ | Parcial — regla de cortesía |
| S04 | El monitor no se pausa y el bot termina | ✅ | No |
| S05 | Ningún lead queda a medias | ✅ | Parcial — inmutable de diseño |
| S06 | Bot muerto con testigo no deja ciego al monitor | ✅ | Parcial |
| S07 | Reinicio hace recrear la sesión una vez | ✅ | Parcial |
| S08 | Apertura y bot se alternan sin dejarse sin turno | ✅ | No |
| P01 | Rangos medidos coherentes y caben en un turno | ✅ | No — presupuesto sintético |
| P02 | El bot no se ralentiza más que el presupuesto | ✅ | No |
| P03 | Toma dentro del plazo con un bot corriendo | ✅ | Parcial — SLA de 10 min |
| P04 | Toma dentro del plazo aunque el bot muera | ✅ | Parcial |
| P05 | Peor caso medido todo al máximo | ✅ | No |

## Suite 2 — `tests/test_adversarial_navegador.py` (18 pruebas, todas OK)

Código productivo de `ui_server`/`browser_factory` con fallos inyectados.
Reutilización **parcial** en todas: dependen del reset `_EstadoDelServidor`
(globales del servidor) y de `DOCUMENTADOR_HISTORY_DIR` del harness.

| ID | Prueba | Resultado | Reutilizable |
|---|---|---|---|
| N01 | Error ajeno con la palabra "navegador" no es navegador_trabado | ✅ | Parcial — clasificación tipada |
| N02 | El adjunte fallido lanza excepción tipada | ✅ | Parcial |
| N03 | Fallo dominante por tipo, no por texto | ✅ | Parcial |
| N04 | Error previo a conectar no borra la cuenta de fallos | ✅ | Parcial |
| N05 | Error posterior a conectar sí reinicia la cuenta | ✅ | Parcial |
| N06 | Descartar sesión muerta no bloquea el ciclo | ✅ | Parcial |
| N07 | Excepción en un tick no mata el hilo del monitor | ✅ | Parcial — inmutable de loop |
| N08 | revive_fallido no reusa la sesión liberada | ✅ | Parcial |
| N09 | Ventana perdida ≠ sesión muerta (no gasta reattach) | ✅ | Parcial |
| N10 | Lanzar un bot no reinicia el navegador de otro bot vivo | ✅ | Parcial |
| N11 | Calentamiento exige tiempo mínimo, pestañas y Salesforce | ✅ | Parcial |
| N12 | Incidente 5/12: bot no sale contra navegador frío | ✅ | Parcial — regresión del incidente |
| N13 | El monitor no se adjunta durante el calentamiento | ✅ | Parcial |
| N14 | Reinicio que no abre el puerto se avisa | ✅ | Parcial |
| N15 | El monitor cicla aunque haya un bot corriendo | ✅ | Parcial — TURNOS_ACTIVOS |
| N16 | Un bot distinto se encola mientras otro corre | ✅ | Parcial — MAX_BOTS=1 |
| N17 | sin_vigilancia solo en franja + encendido + >5 min | ✅ | Sí — regla pura en monitor_store |
| N18 | Confirmación de WhatsApp no queda a medias (1 tx) | ✅ | Sí — contrato del store |

## Suite 3 — `tests/test_adversarial_integracion.py` (14 pruebas, todas OK)

Integración sobre el código real: aislamiento del historial, testigo por lead
en los runners, alertas persistentes.

| ID | Prueba | Resultado | Reutilizable |
|---|---|---|---|
| I01 | El historial se redirige fuera de los datos reales | ✅ | Sí — harness lo usa |
| I02 | El reintento de apertura no bloquea al descartar sesión | ✅ | Parcial |
| I03 | Sin sonda de adjunte si el monitor cicló bien hace <180 s | ✅ | Parcial |
| I04 | Si el monitor no cicló hace poco, la sonda se conserva | ✅ | Parcial |
| I05 | El bot adquiere antes de cada lead y libera al terminar | ✅ | Parcial — patrón de los 5 runners |
| I06 | Un lead que falla igual libera el testigo | ✅ | Parcial |
| I07 | Tras reinicio, el bot recrea la sesión antes del lead | ✅ | Parcial |
| I08 | La apertura de qualif cede el navegador entre leads | ✅ | Parcial |
| I09 | El reinicio toma el testigo en exclusivo y sube el epoch | ✅ | Parcial |
| I10 | Monitor y bot reales se turnan sin pisarse | ✅ | Parcial — corrida conjunta |
| I11 | Activar dos veces la misma alerta avisa una sola vez | ✅ | Sí — modelo puro |
| I12 | Resolver devuelve duración; resolver de nuevo no hace nada | ✅ | Sí |
| I13 | Las alertas sobreviven a guardar/leer el estado | ✅ | Sí |
| I14 | El evento de alerta no lleva datos del lead (sin PII) | ✅ | Sí — privacidad |

## Suite 4 — `tests/test_whatsapp_related.py` (20 pruebas, todas OK)

Fallback de verificación WhatsApp por pestaña Relacionado + casos adversariales
agregados el 2026-12-09. Reutilización **sí** para los clasificadores puros
(`related_row_confirms`, `confirm_whatsapp_by_related` — JS + fechas inyectadas);
**parcial** para las que cruzan `lead_monitor.send_whatsapp`.

| Prueba | Resultado | Reutilizable |
|---|---|---|
| waiting status confirma (con y sin fecha) | ✅×2 | Sí |
| fila vieja / fila de ayer no confirma | ✅×2 | Sí — ventana 30 min |
| estado negativo rechaza (solo y mezclado con waiting) | ✅×2 | Sí — la falla manda |
| fila sin estado de envío rechaza | ✅ | Sí |
| formato fecha US confirma | ✅ | Sí — ambigüedad dd/mm |
| celdas vacías no rompen ni confirman | ✅ | Sí |
| confirma con fila fresca / ya_activo / fila tardía | ✅×3 | Sí |
| sin_tab / sin_lista / sin_fila_fresca | ✅×3 | Sí — motivos de fallo |
| error en clic y en sondeo → outcome error:Tipo | ✅×2 | Sí |
| payload no-dict sigue sondeando → sin_lista | ✅ | Sí |
| send_whatsapp: fallback confirma / sin evidencia no confirma | ✅×2 | Parcial |

## Adversariales del panel Contact Client — `tests/test_lead_monitor.py` (todas OK)

| Prueba | Resultado | Reutilizable |
|---|---|---|
| shell sin cuerpo espera extra y distingue `panel_sin_cuerpo` | ✅ | Parcial — timing inyectado |
| `_exec_panel_script` cae al escaneo profundo de iframes | ✅ | Parcial |
| `panel_sin_cuerpo` corre el mismo reintento que `sin_panel` | ✅ | Sí — regla pura |
| vía ligera recarga cuando el panel no aparece → `panel_tras_reload` | ✅ | Parcial |
| vía ligera shell→reload; vía feliz no paga reload | ✅×2 | Parcial |
| reload re-verifica la marca del intento | ✅ | Parcial |

## Cómo re-correrlas

```bash
cd automation_salesforce
python harness.py adversarial          # las 3 suites adversariales (61 pruebas)
python -m unittest tests.test_whatsapp_related -v   # fallback Relacionado
python -m unittest tests.test_lead_monitor -v       # panel + reload
python harness.py test                 # suite completa (1073)
```

## Notas de reutilización

- **El contrato del testigo (T01–T14) es el activo más reutilizable**: si el
  lease migra a servidor central, las mismas pruebas validan la nueva
  implementación sin tocarlas (corren contra una fábrica inyectada).
- N17, N18, I11–I14 y los clasificadores de `whatsapp_related` son funciones
  puras — se pueden mover a otra capa sin cambiar sus tests.
- Las pruebas "Parcial" dependen de globales de `ui_server`; para reusarlas en
  un proceso distinto hay que replicar el reset de `_EstadoDelServidor`.
