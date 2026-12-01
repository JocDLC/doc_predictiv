## Context

`eligibility_block` (run_laboratory_queue.py) bloquea todo lead cuya
`preferencia` (columna "Preferred mean of contact" de la base cargada) no
contiene "whatsapp" — incluida la vacía. El bloqueo ocurre antes de abrir
la ficha, en Verificar y en Ejecutar.

## Goals / Non-Goals

**Goals:**
- Opción por corrida para tratar la preferencia vacía como elegible.
- Solo el vacío se relaja: un valor explícito no-WhatsApp (Email, Teléfono)
  sigue bloqueado con `sin_preferencia_whatsapp:<valor>`.
- Default conservador: checkbox destildado → comportamiento actual idéntico.

**Non-Goals:**
- No se relee la preferencia desde Salesforce (hoy tampoco se hace).
- No se envía WhatsApp a preferencias explícitas distintas de WhatsApp.
- No se cambia el Monitor de Bandeja (su regla AR + preferencia sigue igual).

## Decisions

1. **Flag en la cola**: `permitir_sin_preferencia: bool` en el payload del
   laboratorio (`labQueuePayload`), persistido en `cola_laboratorio_activa`.
   `validate_laboratory_queue` lo normaliza a bool con default `false` —
   colas viejas sin el campo conservan el comportamiento.
2. **`wants_whatsapp(preference, allow_empty)`**: el criterio vive en
   `laboratory_contracts` junto al resto de la elegibilidad; `allow_empty`
   es keyword-only para que los call sites digan la intención.
3. **`eligibility_block(lead, allow_empty=False)`**: firma ampliada;
   `verify_lead` y `send_for_lead` reciben el flag desde `run_queue`.
4. **Detalle de bloqueo**: con el flag activo, un explícito no-WhatsApp
   sigue reportando `sin_preferencia_whatsapp:<valor>` — el operario ve
   que no fue por vacío.
5. **UI**: checkbox en la tarjeta "3. Selección y ejecución" junto a
   `labEngine`/`labBatch`, tildable antes de Verificar/Ejecutar. El copy
   del encabezado menciona la opción.

## Risks / Trade-offs

- Enviar WhatsApp a quien no lo pidió: el usuario asume ese criterio de
  campaña; por eso el flag es por corrida y destildado por defecto, no
  un default global.
- Modo comparación: el flag aplica igual a ambos motores (es de la cola,
  no del engine) — la comparación sigue pareada.
