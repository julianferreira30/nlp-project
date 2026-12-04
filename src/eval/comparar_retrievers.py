"""Compara candidatos para la capa de recuperacion.

El proyecto compara generadores, asi que la recuperacion debe estar fijada de
antemano y ser lo bastante buena para no ser el cuello de botella: si el
pasaje correcto no entra en la ventana de contexto, todos los modelos
responden mal y la comparacion mide el recuperador, no el tamano del modelo.

Se evaluan modelos densos y BM25. El lexico importa en lo juridico: las
consultas reutilizan terminologia literal de la norma ("datos sensibles",
"responsable de datos"), que es donde BM25 suele ser competitivo.

Uso:
    python -m src.eval.comparar_retrievers
    python -m src.eval.comparar_retrievers --entrada data/processed/dataset_132.jsonl --salida results/comparacion_retrievers_132.json
"""
import argparse
import gc
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import MAX_LENGTH, PROCESSED_DIR, RESULTS_DIR  # noqa: E402
from src.common.device import get_device  # noqa: E402
from src.common.io import load_jsonl  # noqa: E402
from src.eval.eval_retrieval import ndcg_en_k  # noqa: E402
from src.rag.encoder import Codificador  # noqa: E402
from src.rag.index import construir_chunks, positivos_de  # noqa: E402

CORTES = [1, 3, 5, 10]

CANDIDATOS = [
    {"etiqueta": "mcontriever-media", "modelo": "facebook/mcontriever-msmarco", "pooling": "media"},
    {"etiqueta": "e5-base", "modelo": "intfloat/multilingual-e5-base", "pooling": "media",
     "prefijo_consulta": "query: ", "prefijo_pasaje": "passage: "},
    {"etiqueta": "e5-large", "modelo": "intfloat/multilingual-e5-large", "pooling": "media",
     "prefijo_consulta": "query: ", "prefijo_pasaje": "passage: "},
    {"etiqueta": "bge-m3", "modelo": "BAAI/bge-m3", "pooling": "cls"},
    {"etiqueta": "mpnet-multiling", "modelo": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
     "pooling": "media"},
]

RE_PALABRA = re.compile(r"\w+", re.UNICODE)


def tokenizar_lexico(texto: str) -> list[str]:
    """Tokeniza para BM25: minusculas y solo caracteres de palabra.

    Args:
        texto: Texto de entrada.

    Returns:
        list[str]: Tokens en minuscula.
    """
    return RE_PALABRA.findall(texto.lower())


class BM25:
    """Implementacion minima de BM25 Okapi."""

    def __init__(self, documentos: list[str], k1: float = 1.5, b: float = 0.75):
        """Indexa los documentos.

        Args:
            documentos: Textos a indexar.
            k1: Saturacion de la frecuencia de termino.
            b: Peso de la normalizacion por longitud.
        """
        self.k1, self.b = k1, b
        self.docs = [tokenizar_lexico(d) for d in documentos]
        self.largos = [len(d) for d in self.docs]
        self.largo_medio = sum(self.largos) / max(len(self.docs), 1)
        self.frecuencias = [Counter(d) for d in self.docs]

        aparece = Counter()
        for d in self.docs:
            aparece.update(set(d))

        n = len(self.docs)
        self.idf = {
            t: math.log(1 + (n - df + 0.5) / (df + 0.5)) for t, df in aparece.items()
        }

    def puntuar(self, consulta: str) -> torch.Tensor:
        """Puntua todos los documentos frente a una consulta.

        Args:
            consulta: Consulta en lenguaje natural.

        Returns:
            torch.Tensor: Puntuaciones de forma (n_documentos,).
        """
        terminos = tokenizar_lexico(consulta)
        scores = torch.zeros(len(self.docs))

        for i, (frec, largo) in enumerate(zip(self.frecuencias, self.largos)):
            s = 0.0
            for t in terminos:
                f = frec.get(t, 0)
                if not f:
                    continue
                denom = f + self.k1 * (
                    1 - self.b + self.b * largo / max(self.largo_medio, 1e-9)
                )
                s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / denom
            scores[i] = s

        return scores


def metricas(rankings: torch.Tensor, evaluables: list[dict], chunks: list[dict]) -> dict:
    """Agrega las metricas de recuperacion sobre un conjunto de rankings.

    Args:
        rankings: Indices ordenados por relevancia, de forma (n_consultas, k).
        evaluables: Filas del dataset correspondientes a cada ranking.
        chunks: Pasajes del indice.

    Returns:
        dict: Metricas promediadas.
    """
    art_de_chunk = [c["articulo"] for c in chunks]
    acum = {f"{m}@{k}": 0.0 for k in CORTES for m in ("acierto", "articulo", "ndcg")}
    mrr = 0.0
    n = 0

    for fila, registro in enumerate(evaluables):
        positivos = positivos_de(registro, chunks)
        if not positivos:
            continue

        n += 1
        arts_ok = set(registro["articulos"])
        ranking = rankings[fila].tolist()

        primero = next((i for i, idx in enumerate(ranking) if idx in positivos), None)
        if primero is not None:
            mrr += 1.0 / (primero + 1)

        for k in CORTES:
            top = ranking[:k]
            acum[f"acierto@{k}"] += 1.0 if any(i in positivos for i in top) else 0.0
            acum[f"articulo@{k}"] += (
                1.0 if any(art_de_chunk[i] in arts_ok for i in top) else 0.0
            )
            acum[f"ndcg@{k}"] += ndcg_en_k(ranking, positivos, k)

    if n == 0:
        raise ValueError("Ninguna pregunta evaluable con positivos en el corpus.")

    return {"n": n, "mrr": round(mrr / n, 4), **{k: round(v / n, 4) for k, v in acum.items()}}


def main() -> None:
    """Punto de entrada: evalua cada candidato y ordena por Articulo@5."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--entrada",
        type=Path,
        default=PROCESSED_DIR / "split_test.jsonl",
        help="Dataset JSONL sobre el que comparar recuperadores",
    )
    ap.add_argument(
        "--salida",
        type=Path,
        default=RESULTS_DIR / "comparacion_retrievers.json",
        help="Archivo JSON donde guardar la tabla comparativa",
    )
    ap.add_argument(
        "--candidatos",
        nargs="+",
        default=None,
        help="Subconjunto opcional de etiquetas a evaluar (p. ej. bm25 bge-m3)",
    )
    args = ap.parse_args()

    filtro = set(args.candidatos) if args.candidatos else None

    chunks = construir_chunks()
    registros = load_jsonl(args.entrada)
    evaluables = [r for r in registros if r.get("evidencia")]

    textos = [c["texto"] for c in chunks]
    preguntas = [r["pregunta"] for r in evaluables]
    k_max = min(max(CORTES), len(chunks))

    resultados = []

    if filtro is None or "bm25" in filtro:
        bm25 = BM25(textos)
        rank_bm25 = torch.stack(
            [torch.topk(bm25.puntuar(q), k=k_max).indices for q in preguntas]
        )
        resultados.append({"etiqueta": "bm25", "params": "-", **metricas(rank_bm25, evaluables, chunks)})
        print("  bm25 listo")

    for cand in CANDIDATOS:
        if filtro is not None and cand["etiqueta"] not in filtro:
            continue
        try:
            cod = Codificador(
                cand["modelo"],
                get_device(),
                pooling=cand["pooling"],
                max_length=MAX_LENGTH,
                prefijo_consulta=cand.get("prefijo_consulta", ""),
                prefijo_pasaje=cand.get("prefijo_pasaje", ""),
            )
            emb_c = cod.codificar(textos, batch_size=32, es_consulta=False)
            emb_q = cod.codificar(preguntas, batch_size=32, es_consulta=True)
            rank = torch.topk(emb_q @ emb_c.T, k=k_max, dim=1).indices

            n_par = sum(p.numel() for p in cod.modelo.parameters()) / 1e6
            resultados.append(
                {
                    "etiqueta": cand["etiqueta"],
                    "params": f"{n_par:.0f}M",
                    **metricas(rank, evaluables, chunks),
                }
            )
            print(f"  {cand['etiqueta']} listo")
            del cod
            # Liberar VRAM entre candidatos densos en GPUs (Util para casos con GPU de 8 GB o menos)
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception as e:  # noqa: BLE001
            print(f"  {cand['etiqueta']} FALLO: {type(e).__name__}: {e}")

    resultados.sort(key=lambda r: -r["articulo@5"])

    print(f"\nEntrada: {args.entrada} ({len(evaluables)} evaluables)")
    print(f"{'='*86}")
    print(f"{'candidato':<20}{'params':>8}{'Acierto@5':>11}{'Art@1':>8}{'Art@5':>8}{'Art@10':>9}{'nDCG@10':>10}{'MRR':>9}")
    print("=" * 86)
    for r in resultados:
        print(
            f"{r['etiqueta']:<20}{r['params']:>8}{r['acierto@5']:>11.4f}"
            f"{r['articulo@1']:>8.4f}{r['articulo@5']:>8.4f}{r['articulo@10']:>9.4f}"
            f"{r['ndcg@10']:>10.4f}{r['mrr']:>9.4f}"
        )

    args.salida.parent.mkdir(parents=True, exist_ok=True)
    args.salida.write_text(json.dumps(resultados, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nGuardado en: {args.salida}")


if __name__ == "__main__":
    main()
