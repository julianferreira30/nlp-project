"""Evaluacion de recuperacion sobre una particion del dataset.

Reporta las metricas de CERA (Recall@k y nDCG@k) y dos mas que importan en el
dominio juridico:

- **Acierto@k**: si entre los k primeros trozos aparece al menos uno de la
  evidencia. Es lo que decide si el generador va a tener con que responder.
- **Articulo@k**: si entre los k primeros aparece un trozo del articulo
  correcto. En una respuesta legal lo que se cita es el articulo, de modo que
  recuperar otro trozo del mismo articulo sigue siendo util, aunque el
  Recall@k estricto lo cuente como fallo.

Uso:
    python -m src.eval.eval_retrieval --pooling cls --particion test
    python -m src.eval.eval_retrieval --entrada data/processed/dataset_132.jsonl
"""

import argparse
import json
import math
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import (  # noqa: E402
    K_VALUES,
    MAX_LENGTH,
    PROCESSED_DIR,
    RESULTS_DIR,
    RETRIEVER_BASE,
    RETRIEVER_POOLING,
)
from src.common.device import get_device  # noqa: E402
from src.common.io import load_jsonl  # noqa: E402
from src.rag.encoder import Codificador  # noqa: E402
from src.rag.index import construir_chunks, positivos_de  # noqa: E402


def ndcg_en_k(ranking: list[int], positivos: set[int], k: int) -> float:
    """Calcula el nDCG en el corte k para un unico ranking.

    Args:
        ranking: Indices de trozos ordenados de mas a menos relevante.
        positivos: Indices que cuentan como relevantes.
        k: Corte de la evaluacion.

    Returns:
        float: nDCG en k, o 0.0 si no hay positivos.
    """
    if not positivos:
        return 0.0

    dcg = sum(
        1.0 / math.log2(i + 2)
        for i, idx in enumerate(ranking[:k])
        if idx in positivos
    )
    ideal = sum(
        1.0 / math.log2(i + 2) for i in range(min(len(positivos), k))
    )

    return dcg / ideal if ideal > 0 else 0.0


def evaluar(
    modelo: str,
    pooling: str,
    particion: str = "test",
    sufijo: str = "",
    entrada: Path | None = None,
) -> dict:
    """Evalua un retriever sobre una particion o archivo JSONL arbitrario.

    Args:
        modelo: Nombre o ruta del modelo a evaluar.
        pooling: `media` o `cls`.
        particion: `train`, `val` o `test` (se ignora si se pasa `entrada`).
        sufijo: Sufijo del archivo de particion (se ignora si se pasa `entrada`).
        entrada: Ruta explicita a un JSONL de preguntas (p. ej. `dataset_132.jsonl`).

    Returns:
        dict: Metricas agregadas y metadatos de la corrida.
    """
    dispositivo = get_device()
    chunks = construir_chunks()

    ruta_datos = (
        entrada
        if entrada is not None
        else PROCESSED_DIR / f"split_{particion}{sufijo}.jsonl"
    )
    nombre_datos = entrada.stem if entrada is not None else particion
    registros = load_jsonl(ruta_datos)

    # Solo tienen sentido las preguntas con evidencia localizable
    evaluables = [r for r in registros if r.get("evidencia")]

    codificador = Codificador(
        modelo, dispositivo, pooling=pooling, max_length=MAX_LENGTH
    )

    emb_chunks = codificador.codificar(
        [c["texto"] for c in chunks], batch_size=64, progreso=True, es_consulta=False
    )
    emb_queries = codificador.codificar(
        [r["pregunta"] for r in evaluables], batch_size=64, progreso=True, es_consulta=True
    )

    scores = emb_queries @ emb_chunks.T
    k_max = max(K_VALUES)
    rankings = torch.topk(scores, k=min(k_max, len(chunks)), dim=1).indices

    art_de_chunk = [c["articulo"] for c in chunks]

    acum = {
        f"{m}@{k}": 0.0 for k in K_VALUES for m in ("recall", "ndcg", "acierto", "articulo")
    }
    mrr = 0.0
    sin_positivos = 0

    for fila, registro in enumerate(evaluables):
        positivos = positivos_de(registro, chunks)
        if not positivos:
            sin_positivos += 1
            continue

        arts_ok = set(registro["articulos"])
        ranking = rankings[fila].tolist()

        primer_acierto = next(
            (i for i, idx in enumerate(ranking) if idx in positivos), None
        )
        if primer_acierto is not None:
            mrr += 1.0 / (primer_acierto + 1)

        for k in K_VALUES:
            top = ranking[:k]
            recuperados = sum(1 for idx in top if idx in positivos)

            acum[f"recall@{k}"] += recuperados / len(positivos)
            acum[f"ndcg@{k}"] += ndcg_en_k(ranking, positivos, k)
            acum[f"acierto@{k}"] += 1.0 if recuperados else 0.0
            acum[f"articulo@{k}"] += (
                1.0 if any(art_de_chunk[idx] in arts_ok for idx in top) else 0.0
            )

    n = len(evaluables) - sin_positivos
    if n == 0:
        raise ValueError(f"Ninguna pregunta evaluable en {ruta_datos}")

    return {
        "modelo": modelo,
        "pooling": pooling,
        "particion": nombre_datos,
        "entrada": str(ruta_datos),
        "n_preguntas": n,
        "n_descartadas": len(registros) - n,
        "n_chunks": len(chunks),
        "mrr": round(mrr / n, 4),
        **{k: round(v / n, 4) for k, v in acum.items()},
    }


def main() -> None:
    """Punto de entrada: evalua y guarda el resultado."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--modelo", default=RETRIEVER_BASE)
    ap.add_argument("--pooling", choices=["media", "cls"], default=RETRIEVER_POOLING)
    ap.add_argument("--particion", default="test")
    ap.add_argument("--sufijo", default="")
    ap.add_argument(
        "--entrada",
        type=Path,
        default=None,
        help="Archivo JSONL directo (p. ej. data/processed/dataset_132.jsonl); reemplaza --particion",
    )
    ap.add_argument("--etiqueta", default="", help="Nombre para el archivo de salida")
    ap.add_argument(
        "--salida",
        type=Path,
        default=None,
        help="Ruta explicita de salida JSON (si se omite, se deriva de --etiqueta)",
    )
    args = ap.parse_args()

    res = evaluar(args.modelo, args.pooling, args.particion, args.sufijo, args.entrada)

    if args.salida is not None:
        destino = args.salida
    else:
        etiqueta = args.etiqueta or f"{Path(args.modelo).name}_{args.pooling}_{res['particion']}"
        destino = RESULTS_DIR / f"retrieval_{etiqueta}.json"

    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n{'='*58}")
    print(f"{res['modelo']}  |  pooling={res['pooling']}  |  {res['particion']}")
    print(f"preguntas={res['n_preguntas']}  descartadas={res['n_descartadas']}  trozos={res['n_chunks']}")
    print("=" * 58)
    print(f"{'k':>4}{'Recall':>10}{'nDCG':>10}{'Acierto':>10}{'Articulo':>11}")
    for k in K_VALUES:
        print(
            f"{k:>4}{res[f'recall@{k}']:>10.4f}{res[f'ndcg@{k}']:>10.4f}"
            f"{res[f'acierto@{k}']:>10.4f}{res[f'articulo@{k}']:>11.4f}"
        )
    print(f"\nMRR: {res['mrr']:.4f}")
    print(f"Guardado en: {destino}")


if __name__ == "__main__":
    main()
