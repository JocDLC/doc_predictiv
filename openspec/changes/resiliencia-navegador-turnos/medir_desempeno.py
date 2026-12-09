"""Compara los tiempos reales por lead y por ciclo con los rangos normales.

Solo lectura: lee los resultados locales de cada bot y el historial del monitor.
No abre el navegador, no toca Salesforce y no imprime datos de leads.

Uso (desde la raíz del repo):
    python openspec/changes/resiliencia-navegador-turnos/medir_desempeno.py
    python openspec/changes/resiliencia-navegador-turnos/medir_desempeno.py --desde 2026-12-08

Sale con código 1 si alguna tarea con muestras suficientes quedó fuera de rango.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
APP = RAIZ / "automation_salesforce"
RANGOS = json.loads((APP / "tests" / "fixtures" / "rangos_normales.json").read_text(encoding="utf-8"))
TOLERANCIA = 1.25
MUESTRAS_MINIMAS = 10
RESULTADOS = {
    "documentacion": ["cola_activa.resultado.json"],
    "cierre": ["cola_cierre_activa.resultado.json"],
    "distribucion": ["cola_distribucion_activa.resultado.json"],
    "lectura": ["cola_lectura_activa.resultado.json"],
    "laboratorio": ["cola_laboratorio_activa.resultado.json", "laboratorio_run_*.resultado.json"],
}


def percentil(valores: list[float], fraccion: float) -> float:
    ordenados = sorted(valores)
    return ordenados[min(len(ordenados) - 1, int(len(ordenados) * fraccion))]


def filas_de(archivo: Path) -> list[dict]:
    """Acepta un JSON con lista de resultados o un JSONL con uno por línea."""
    texto = archivo.read_text(encoding="utf-8")
    try:
        contenido = json.loads(texto)
        return contenido if isinstance(contenido, list) else [contenido]
    except json.JSONDecodeError:
        filas = []
        for linea in texto.splitlines():
            try:
                filas.append(json.loads(linea))
            except json.JSONDecodeError:
                continue
        return filas


def duraciones_de_bot(patrones: list[str], desde: str) -> list[float]:
    valores = []
    for patron in patrones:
        for archivo in sorted((APP / "queues").glob(patron)):
            for fila in filas_de(archivo):
                if not isinstance(fila, dict):
                    continue
                momento = str(fila.get("at") or fila.get("timestamp") or "")
                duracion = fila.get("elapsed_seconds")
                if isinstance(duracion, (int, float)) and duracion > 0 and momento[:10] >= desde:
                    valores.append(float(duracion))
    return valores


def duraciones_de_ciclo(desde: str) -> list[float]:
    valores = []
    for archivo in sorted((APP / "ui_output" / "monitor_history").glob("monitor_*.jsonl")):
        for fila in filas_de(archivo):
            es_real = bool((fila.get("origen") or {}).get("usuario"))
            if es_real and fila.get("tipo") == "cycle" and fila.get("dur_s") and str(fila.get("at"))[:10] >= desde:
                valores.append(float(fila["dur_s"]))
    return valores


def evaluar(tarea: str, valores: list[float]) -> dict:
    normal = RANGOS["tareas"][tarea]
    if len(valores) < MUESTRAS_MINIMAS:
        return {"tarea": tarea, "muestras": len(valores), "veredicto": "sin muestras suficientes"}
    p50, p95 = percentil(valores, 0.5), percentil(valores, 0.95)
    en_rango = p50 <= normal["p50"] * TOLERANCIA and p95 <= normal["p95"] * TOLERANCIA
    return {
        "tarea": tarea,
        "muestras": len(valores),
        "p50": round(p50, 1),
        "p50_normal": normal["p50"],
        "p95": round(p95, 1),
        "p95_normal": normal["p95"],
        "veredicto": "en rango" if en_rango else "FUERA DE RANGO",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desde", default="0000-00-00", help="fecha mínima AAAA-MM-DD de las muestras")
    parser.add_argument("--salida", default="")
    args = parser.parse_args()
    informe = [evaluar(tarea, duraciones_de_bot(patrones, args.desde)) for tarea, patrones in RESULTADOS.items()]
    informe.append(evaluar("monitor_ciclo", duraciones_de_ciclo(args.desde)))
    for fila in informe:
        print(json.dumps(fila, ensure_ascii=False))
    if args.salida:
        destino = Path(__file__).resolve().parent / args.salida
        destino.write_text(json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if any(fila["veredicto"] == "FUERA DE RANGO" for fila in informe) else 0


if __name__ == "__main__":
    raise SystemExit(main())
