# Resultados de la matriz adversarial A01–A24

Fecha: 2026-12-20. Motores: `agent-browser` (CLI Node v24.20.0) y
`selenium` (EdgeDriver sobre Edge descartable con perfil temporal y puerto
CDP propio). Nunca tocó Salesforce ni envió mensajes reales.

## Corridas del fixture en vivo

`python -m unittest tests.test_lab_fixture_live` desde `automation_salesforce`:

| Corrida | Tests | Resultado |
| --- | --- | --- |
| 1 | 18 | OK |
| 2 | 16 (antes de agregar `hidden`) | OK |
| 3 | 16 | OK |

Los casos temporales (A01–A07) se ejercen por el mismo fixture tres veces
en total (una corrida extra de validación también dio OK).

### Estabilización necesaria (bugs del harness, no del producto)

- Falso negativo del primer `armed`: el daemon agent-browser y la sesión CDP
  tardan sobre un Edge recién lanzado → calentamiento conectar/eval/cerrar
  en `setUpClass`.
- Sesión `lab-fixture` persistente entre corridas: el daemon recordaba el
  label `labfix` de un browser muerto y `tab new` quedaba colgado → sesión
  única por corrida (`lab-fixture-<puerto>`).
- **`driver.get` a mismo path con hash distinto no recarga** (navegación
  same-document): los params `btn=`/`hist=` no aplicaban y Selenium clicaba
  sobre una página vieja → query `?r=<ts>` en el path del fixture.
  Este fue el origen de la flakiness histórica de la suite.
- `time.sleep(1.0)` fijo → espera activa de `document.readyState`.

## Cobertura por caso

| Caso | Cobertura | Resultado |
| --- | --- | --- |
| A01 positivo inmediato | fixture `positive` ambos motores | PASS |
| A02 toast 50–100 ms | `test_ephemeral_toast_is_retained` (fade=150 ms) ambos | PASS |
| A03 tardía pre-deadline | `test_related_congelada_confirma_tras_recarga` + reintentos | PASS |
| A04 post-deadline | `test_reintento_fallido_es_terminal_sin_tercer_clic`, `test_indeterminado_no_reintenta`, `test_click_reservado_crash_is_indeterminate` | PASS |
| A05 toast previo | fixture `stale` ambos motores + baseline por elemento | PASS |
| A06 nodo cambia texto | eventos `changed` del observer; sin caso dedicado | parcial |
| A07 negativo/genérico/contradictorio | fixture `negative`/`unrelated`/`none` ambos + `test_contradictory_signals_are_indeterminate` | PASS |
| A08 localizado/desconocido | clasificador `waClassifyText` (tests de texto EN/ES en `test_agent_browser`); variante no conocida → sin confirmar | parcial |
| A09 shadow root/iframe | fixture sirve botón y toasts dentro de shadow roots, ambos motores | PASS shadow; iframe cross-origin documentado sin cubrir |
| A10 botón disabled/cubierto/oculto | `btn=disabled|covered|hidden` ambos motores, motivo verificable + `__fixtureClicks === 0` | PASS |
| A11 pestaña cerrada | `test_agent_browser_closed_tab_blocks` (sin fallback) | PASS agent; selenium cubierto por cierre de sesión |
| A12 identidad URL/ID | `test_missing/wrong/empty_identity_blocks_*` + `id_mismatch` en vivo | PASS |
| A13 sesión vence | `test_expired_session_blocks_before_send` | PASS |
| A14 campo vacío/labels repetidos | `test_selenium_field_read_ignores_assistive` + lectura por estructura | PASS |
| A15 historial multilínea | `test_literal_history_and_guarded_click` (`Modificar Otra información` conservada) | PASS |
| A16 otro actor edita historial | `test_update_plan_renumbers_only_before_click` (store) | parcial |
| A17 guardado rechazado | `test_verification_failure_blocks_send` | PASS |
| A18 crash/reanudar | `test_begin_operation_is_idempotent_and_keeps_line`, `test_clic_reservado_without_terminal_is_indeterminate` | PASS |
| A19 dos campañas/runners | `test_reservation_blocks_other_campaigns`, `test_reserve_send_click_blocks_other_campaigns`, `test_reservations_are_scoped_by_org` | PASS |
| A20 CLI timeout/JSON inválido | `test_timeout_kills_process_tree_and_raises`, `test_garbage_raises`, `test_nonzero_exit_raises_runtime_error`, `test_aborted_transport_fails_fast_without_spawning` | PASS |
| A21 toast sin X/acción ajena | `close_whatsapp_toast` restringido al selector del toast | parcial |
| A22 reinicio/migración | `test_run_lifecycle_and_stop`, `test_migration_blocks_historical_operations` | PASS |
| A23 auditoría línea reservada | `test_audit_ok_single_occurrence`, `test_audit_discrepancia_double_occurrence`, `test_audit_sin_reserva`, `test_audit_wrong_identity_blocked` | PASS |
| A24 métricas pareadas/orden A/B | `test_paired_block_counts_agreements`, `test_comparacion_alternates_engine_order`, `test_summarize_groups_by_engine` | PASS |

## Pendientes explícitos (no críticos para el gate local)

- A06/A08: clasificación por evento cubierta en diseño; faltan casos dedicados.
- A09 iframe cross-origin: inaccesible por definición; queda explícito.
- A16: edición concurrente real en página (solo cubierto a nivel store).
- A21: cierre de toast sin X estándar queda por caso dedicado.
- Verificación in-situ (acciones de usuario sobre la app real): fuera del
  alcance del fixture; sigue en las puertas del piloto (6.x).
