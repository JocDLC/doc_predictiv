# Reintentar el Save del panel "Contact Client" en ciclos siguientes

## Why

Cuando el adaptador CTI tarda más que la ventana de reintentos (~50 s:
espera inicial + chequeo tardío + recarga), el panel queda abierto sin su
Save y el lead queda "tomado a medias": `Estado del candidato` sigue en
"Nuevo" aunque el propietario ya cambió. El 9-dic fueron 3 de 13 tomas
(~23 %) — en todos los casos el cuerpo del panel montó varios minutos
después y el usuario tuvo que pulsar Save a mano. La recarga incluso
reinicia el montaje del adaptador: esperar más dentro de la misma toma no
alcanza.

## What Changes

- Las tomas cuyo panel no quedó guardado (`sin_panel`, `panel_sin_save`,
  `panel_sin_cuerpo`, `panel_tardio_sin_*`, `panel_error`) quedan marcadas
  como `panel_pendiente` en el resultado del monitor, con contador de
  reintentos.
- En ciclos siguientes, antes de escanear bandejas, el monitor reabre la
  ficha de cada lead con panel pendiente y reintenta
  `save_contact_panel_if_present` una vez por lead (ventana fresca: el
  cuerpo suele ya estar montado; sin recarga — el tab de la consola sigue
  vivo).
- Cota de persistencia: máximo N reintentos / T minutos desde la toma.
  Al agotarse, el aviso "revisar Save manual" ya existente queda firme.
- Si el Save sale en un reintento, `finalizacion` pasa a
  `panel_guardado_diferido` y la marca se re-verifica contra `Otra
  información` (idempotente).
- Sin cambios en Pick Up, cobertura, reasignación ni envío de WhatsApp.
  Fuera de alcance: la cola de distribución (su corrida termina y se va;
  ya señala `revisar Save manual`).

## Capabilities

### New Capabilities

### Modified Capabilities

- `panel-contact-client`: el guardado del panel ya no se agota dentro de
  la toma — un Save pendiente se reintenta en ciclos siguientes del
  monitor dentro de una cota de tiempo/intentos. (Capacidad definida en
  `panel-contact-client-recarga`, aún sin archivar.)

## Impact

- `automation_salesforce/lead_monitor.py`: seguimiento del panel pendiente
  en `run_cycle`/`take_lead` + reintento diferido por ficha.
- `automation_salesforce/monitor_store.py`: campos `panel_pendiente` /
  `panel_reintentos` en el resultado persistido.
- `automation_salesforce/ui_server.py` / `documentador_predictivo.html`:
  el Detalle del resultado distingue "Save pendiente (reintentando)" de
  "revisar Save manual" definitivo.
- `automation_salesforce/tests/test_lead_monitor.py` y
  `tests/test_ui_server.py`: regresiones del reintento, la cota y la
  re-verificación de la marca.
