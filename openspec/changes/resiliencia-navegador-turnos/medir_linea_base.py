"""Mide la salud del monitor a partir del historial local. Solo lectura.

Uso (desde la raíz del repo):
    python openspec/changes/resiliencia-navegador-turnos/medir_linea_base.py
    python openspec/changes/resiliencia-navegador-turnos/medir_linea_base.py --desde 20261207 --hasta 20261211 --salida despues-fase2.json

No abre el navegador, no toca Salesforce y no escribe fuera del archivo de salida.

Excluye los eventos sin ``origen.usuario``: los genera la suite de tests, que hoy
escribe en el historial real (ver PLAN.md, hallazgo "historial contaminado"). El
servidor real siempre registra el usuario del bot.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
HISTORIAL = RAIZ / "automation_salesforce" / "ui_output" / "monitor_history"
TOMADOS = {"tomado", "reasignado"}
PLAZO_TOMA_SEGUNDOS = 600


def percentil(valores: list[float], fraccion: float) -> float | None:
    if not valores:
        return None
    ordenados = sorted(valores)
    return ordenados[min(len(ordenados) - 1, int(len(ordenados) * fraccion))]


EXCLUIDOS = {"sinteticos": 0}


def es_sintetico(evento: dict) -> bool:
    return not (evento.get("origen") or {}).get("usuario")


def leer_eventos(desde: str, hasta: str):
    EXCLUIDOS["sinteticos"] = 0
    for archivo in sorted(HISTORIAL.glob("monitor_*.jsonl")):
        dia = archivo.stem.removeprefix("monitor_")
        if not (desde <= dia <= hasta):
            continue
        for linea in archivo.read_text(encoding="utf-8").splitlines():
            try:
                evento = json.loads(linea)
            except json.JSONDecodeError:
                continue
            if es_sintetico(evento):
                EXCLUIDOS["sinteticos"] += 1
                continue
            yield evento


def medir(desde: str, hasta: str) -> dict:
    ciclos = Counter()
    pausas = Counter()
    errores = Counter()
    rachas: list[int] = []
    racha = 0
    duraciones: list[float] = []
    latencias: list[float] = []
    estados_lead = Counter()
    for evento in leer_eventos(desde, hasta):
        tipo = evento.get("tipo")
        if tipo == "cycle":
            if evento.get("pausa"):
                pausas[evento["pausa"]] += 1
                continue
            if evento.get("ok"):
                ciclos["ok"] += 1
                if racha:
                    rachas.append(racha)
                racha = 0
                if evento.get("dur_s"):
                    duraciones.append(evento["dur_s"])
            else:
                ciclos["fallidos"] += 1
                racha += 1
        elif tipo == "error":
            errores[str(evento.get("mensaje") or evento.get("clase"))[:60]] += 1
        elif tipo == "lead":
            estados_lead[evento.get("status")] += 1
            latencia = evento.get("latencia_s")
            if isinstance(latencia, (int, float)) and evento.get("status") in TOMADOS:
                latencias.append(latencia)
    if racha:
        rachas.append(racha)
    en_franja = ciclos["ok"] + ciclos["fallidos"]
    return {
        "periodo": {"desde": desde, "hasta": hasta},
        "eventos_sinteticos_excluidos": EXCLUIDOS["sinteticos"],
        "ciclos_en_franja": en_franja,
        "ciclos_ok": ciclos["ok"],
        "ciclos_fallidos": ciclos["fallidos"],
        "porcentaje_fallidos": round(100 * ciclos["fallidos"] / en_franja, 1) if en_franja else None,
        "pausas": dict(pausas),
        "errores_top": errores.most_common(8),
        "rachas_fallidas": {
            "cantidad": len(rachas),
            "maxima": max(rachas, default=0),
            "de_3_o_mas": sum(1 for r in rachas if r >= 3),
            "de_10_o_mas": sum(1 for r in rachas if r >= 10),
        },
        "duracion_ciclo_s": {"p50": percentil(duraciones, 0.5), "p95": percentil(duraciones, 0.95)},
        "leads_por_estado": dict(estados_lead),
        "latencia_toma_min": {
            "muestras": len(latencias),
            "p50": round(percentil(latencias, 0.5) / 60, 1) if latencias else None,
            "p90": round(percentil(latencias, 0.9) / 60, 1) if latencias else None,
            "sobre_10_min": sum(1 for valor in latencias if valor > PLAZO_TOMA_SEGUNDOS),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desde", default="20261201")
    parser.add_argument("--hasta", default="20261205")
    parser.add_argument("--salida", default="linea-base.json")
    args = parser.parse_args()
    resultado = medir(args.desde, args.hasta)
    destino = Path(__file__).resolve().parent / args.salida
    destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
