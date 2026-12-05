# cierre-motivo-descripcion — diseño

## Context

`run_close_queue.close_one_lead` cierra Leads en dos modos (`country_fields.py`):
`argentina` reemplaza `Comentario` con el motivo; `colombia_mexico` lo anexa a
`Otra información` vía `append_closure_motive` (edición inline propia + Guardar
+ relectura), y luego `open_qualification_edit` guarda los picklists en el
form de Cualificación.

El negocio pide que en `colombia_mexico` el mismo literal quede también en
`Descripción`. Restricción verificada manualmente por el usuario: tras
guardar una edición inline de `Otra información` **no se puede** abrir otra
edición para `Descripción` — ambos campos deben escribirse en la misma sesión
de edición y persistir con un solo Guardar.

`Descripción` no existe en el código: solo figura como label en
`config.example.json:39`. No se lee en ningún monitor ni corrección.

## Goals / Non-Goals

**Goals:**
- `colombia_mexico`: motivo anexado a `Otra información` y `Descripción` en
  una sola edición + un solo Guardar, verificado en ambos.
- Resume correcto: estados parciales/legado se clasifican sin reescribir
  texto ya persistido.
- `argentina` intacto.

**Non-Goals:**
- Cambiar la mecánica del form de Cualificación (picklists).
- Escribir `Descripción` en Argentina.
- Corregir automáticamente leads ya convertidos por la versión vieja (van a
  `revision` para corrección manual — decisión del usuario).
- Cambios de UI, colas, resultados ni snapshots.

## Decisions

1. **Nuevo `DESCRIPTION_LABELS = ("descripción", "descripcion")` en
   `comment_reader.py`.** Es el patrón de `COMMENT_LABELS` /
   `OTHER_INFORMATION_LABELS`; el label ya está relevado en
   `config.example.json`.

2. **Una sesión de edición, dos `type_editor_value`, un Guardar.** El lápiz
   de `Otra información` abre el form de la sección donde también vive el
   editor de `Descripción`. `append_closure_motive` deja de guardar por
   campo: prepara el texto esperado de cada campo, abre la edición una vez,
   tipea ambos con `type_editor_value` (mecanismo CDP ya probado) y llama a
   `save_edit_form` una vez.
   - *Alternativa descartada:* dos `append_closure_motive` secuenciales —
     viola la restricción del usuario (segundo editor no abre tras Guardar).

3. **Estado leído con `descripcion`.** `read_closure_state` (y
   `wait_closure_state`) agregan la lectura del campo. En `colombia_mexico`,
   `motive_satisfied` exige el motivo como línea propia en `Otra información`
   Y `Descripción`; `fields_saved` lo usa igual que hoy.

4. **Clasificación de previos (solo `colombia_mexico`):**
   - Cerrado+convertido con motivo solo en `Otra información` → `revision`
     (legado de versión vieja, no editable tras conversión).
   - Cerrado sin convertir con motivo solo en `Otra información` → edición
     que escribe solo `Descripción` (append) + Guardar + verificar, luego
     `Convert Lead`.
   - Motivo ya presente en un campo → ese campo no se reescribe (idempotencia
     por `motive_line_present`, igual que hoy).

5. **Verificación post-guardado por campo.** La relectura tras Guardar exige
   `normalized_value(persisted) == normalized_value(expected)` en cada campo
   escrito; falla → `ValueError` → `fail()` (misma política actual).

## Risks / Trade-offs

- `Descripción` podría no compartir el form de edición que abre el lápiz de
  `Otra información` en el layout real → el `type_editor_value` devuelve
  `not_found`, se descarta la edición (`discard_open_edit_form`) y el Lead va
  a revisión con diagnóstico claro. Mitigación: smoke live en un Lead real
  antes del lote.
- El retry/relectura tras Guardar hoy espera estabilidad de UN campo; con dos
  campos la espera es idéntica en tiempo pero duplica lecturas → costo
  despreciable (~1s extra por Lead).
- Leads legados ya convertidos generarán `revision` en corridas viejas
  reprocesadas → esperado y explícito (decisión del usuario).

## Migration Plan

Sin migración: el formato de cola no cambia (`country` ya congela el modo).
Las colas `colombia_mexico` pendientes adoptan el contrato nuevo al correr;
leads ya `verified`/`revision` en resultados previos no se reescriben.
Rollback = revert del commit; no hay estado persistido nuevo.

## Open Questions

- Ninguna bloqueante. En apply se confirma en vivo que el editor de
  `Descripción` aparece en el mismo form que el de `Otra información`.
