# Design — monitor-observabilidad

## Decisiones

- **JSONL por día** (no sqlite): append atómico y barato, sobrevive a líneas
  rotas, se comprime/exporta tal cual a la futura BD compartida. Un archivo
  por día mantiene la lectura acotada por rango de fechas.
- **Escritura best-effort**: cada hook envuelve el append en try/except —
  un disco lleno o un permiso nunca marcan un ciclo como error.
- **Sin PII**: nombre/teléfono/email del lead quedan fuera; `record_result`
  recibe details con PII y el hook solo toma campos operativos.
- **origen + schema_version** en cada evento: la consolidación multi-PC no
  necesita transformaciones.
- **Agregación en backend**: el endpoint devuelve agregados, no miles de
  ciclos crudos; el export sí devuelve crudo para sincronizar.
- **Uptime**: se calcula como tiempo entre `power:on` y `power:off`
  (o "ahora" si sigue encendido) acotado al rango; "en franja" solo cuenta
  los tramos cubiertos por schedule+equipo.
