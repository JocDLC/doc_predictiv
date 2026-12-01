# Tasks

## 1. Contrato y elegibilidad
- [x] `laboratory_contracts.py`: `wants_whatsapp(preference, allow_empty)`
      admite vacío solo con el flag; `validate_laboratory_queue` normaliza
      `permitir_sin_preferencia` a bool con default `false`.
- [x] `run_laboratory_queue.py`: `eligibility_block(lead, allow_empty=False)`;
      `run_queue` lee el flag de la cola y lo pasa a `verify_lead` y
      `send_for_lead`.

## 2. UI
- [x] `documentador_predictivo.html`: checkbox "Incluir leads sin
      preferencia de contacto" destildado en el paso 3; `labQueuePayload`
      envía `permitir_sin_preferencia`; copys del encabezado actualizados.

## 3. Tests
- [x] `test_laboratory_contracts.py`: `wants_whatsapp` con/sin flag y la
      normalización del campo en `validate_laboratory_queue`.
- [x] `test_run_laboratory_queue.py`: `eligibility_block` — vacío bloqueado
      sin flag, vacío elegible con flag, explícito no-WhatsApp bloqueado
      siempre; verify/send propagan el flag.
- [x] `test_ui_monitor.py`: checkbox presente y destildado por defecto en
      el HTML.

## 4. Verificación
- [x] `python -m unittest` de los módulos tocados + ruff + compile.
- [x] In situ: corrida `prueba` con un lead de preferencia vacía — sin
      flag → `no elegible`; con flag → `apto`.
