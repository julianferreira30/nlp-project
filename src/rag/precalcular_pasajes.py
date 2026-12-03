"""Precalcula los pasajes recuperados por bge-m3 y los guarda en disco.

Separar la recuperacion de la generacion cumple dos objetivos del experimento:

1. **Liberar VRAM para Ollama.** Mantener `BAAI/bge-m3` (~2,1 GB) residente en
   GPU mientras se evaluan los generadores obliga a Ollama a descargar capas a
   CPU en tarjetas de 8 GB, distorsionando la latencia y los tokens/s.
2. **Garantizar contexto identico y trazable.** Todos los modelos (y todas las
   maquinas) consumen exactamente los mismos pasajes para cada `k` del barrido
   (`GEN_TOP_K_BARRIDO = [3, 5, 10]`), junto con las banderas que indican si el
   articulo y la evidencia entraron en el contexto. Esas banderas son la base
   de las metricas condicionadas al recuperador en el informe.

Uso:
    python -m src.rag.precalcular_pasajes
    python -m src.rag.precalcular_pasajes --entrada data/processed/split_test.jsonl --salida data/processed/pasajes_test.jsonl --limite 10
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import (  # noqa: E402
    DATASET_132_FILE,
    GEN_TOP_K_BARRIDO,
    PASAJES_132_FILE,
    RETRIEVER_BASE,
    RETRIEVER_POOLING,
)
from src.common.io import load_jsonl, save_jsonl  # noqa: E402
from src.rag.index import positivos_de  # noqa: E402
from src.rag.recuperador import Recuperador  # noqa: E402


def evaluar_cobertura_contexto(
    pasajes: list[dict],
    arts_gold: set[str],
    positivos_ids: set[str],
    cortes: list[int],
) -> tuple[dict[str, bool | None], dict[str, bool | None]]:
    """Determina si el articulo y el span de evidencia entraron en cada Top-k.

    Args:
        pasajes: Pasajes recuperados ordenados de mayor a menor similitud.
        arts_gold: Identificadores de los articulos anotados como correctos.
        positivos_ids: Identificadores de chunks (`art_id#idx`) que solapan con
            la evidencia anclada de la pregunta.
        cortes: Valores de `k` a evaluar (p. ej. `[3, 5, 10]`).

    Returns:
        tuple: Dos diccionarios indexados por `str(k)`:
            - `articulo_en_contexto`: True si algun chunk del Top-k pertenece a
              `arts_gold`, o None si la pregunta no tiene articulos anotados.
            - `evidencia_en_contexto`: True si algun chunk del Top-k esta en
              `positivos_ids`, o None si no hay evidencia anclada.
    """
    articulo_en_ctx: dict[str, bool | None] = {}
    evidencia_en_ctx: dict[str, bool | None] = {}

    for k in cortes:
        top = pasajes[:k]
        clave = str(k)

        articulo_en_ctx[clave] = (
            any(p["articulo"] in arts_gold for p in top) if arts_gold else None
        )
        evidencia_en_ctx[clave] = (
            any(p["id"] in positivos_ids for p in top) if positivos_ids else None
        )

    return articulo_en_ctx, evidencia_en_ctx


def precalcular(
    entrada: Path,
    salida: Path,
    modelo: str = RETRIEVER_BASE,
    pooling: str = RETRIEVER_POOLING,
    k_max: int = max(GEN_TOP_K_BARRIDO),
    batch_size: int = 32,
    limite: int | None = None,
) -> list[dict]:
    """Recupera el Top-k_max de cada pregunta y escribe el JSONL de pasajes.

    Args:
        entrada: Archivo JSONL producido por `src.ingest.load_annotations`.
        salida: Ruta de destino para el JSONL de pasajes precalculados.
        modelo: Modelo denso de embeddings.
        pooling: Estrategia de pooling (`cls` o `media`).
        k_max: Cantidad maxima de pasajes a guardar por pregunta.
        batch_size: Tamano de lote al codificar consultas.
        limite: Si se indica, procesa solo las primeras N filas (util para
            pruebas piloto).

    Returns:
        list[dict]: Registros escritos en `salida`.
    """
    registros = load_jsonl(entrada)
    if limite is not None:
        registros = registros[:limite]

    cortes = sorted({k for k in GEN_TOP_K_BARRIDO if k <= k_max})
    if k_max not in cortes:
        cortes.append(k_max)

    recuperador = Recuperador(modelo=modelo, pooling=pooling)
    chunks = recuperador.chunks

    preguntas = [r["pregunta"] for r in registros]
    lotes_pasajes = recuperador.buscar_lote(
        preguntas, k=k_max, batch_size=batch_size, progreso=True
    )

    salida_registros: list[dict] = []
    for reg, pasajes in zip(registros, lotes_pasajes):
        arts_gold = set(reg.get("articulos") or [])
        positivos_idx = positivos_de(reg, chunks) if reg.get("evidencia") else set()
        positivos_ids = {chunks[i]["id"] for i in positivos_idx}

        art_ctx, ev_ctx = evaluar_cobertura_contexto(
            pasajes, arts_gold, positivos_ids, cortes
        )

        salida_registros.append(
            {
                "id": reg["id"],
                "pregunta": reg["pregunta"],
                "articulos_gold": reg.get("articulos") or [],
                "retriever": modelo,
                "pooling": pooling,
                "k_max": k_max,
                "articulo_en_contexto": art_ctx,
                "evidencia_en_contexto": ev_ctx,
                "pasajes": [
                    {
                        "id": p["id"],
                        "articulo": p["articulo"],
                        "norma": p["norma"],
                        "nombre_articulo": p["nombre_articulo"],
                        "titulo": p.get("titulo"),
                        "char_start": p["char_start"],
                        "char_end": p["char_end"],
                        "score": p["score"],
                        "texto": p["texto"],
                    }
                    for p in pasajes
                ],
            }
        )

    save_jsonl(salida_registros, salida)
    return salida_registros


def _imprimir_resumen(registros: list[dict], cortes: list[int], salida: Path) -> None:
    """Imprime un resumen de cobertura del recuperador por corte k.

    Args:
        registros: Registros devueltos por `precalcular`.
        cortes: Valores de `k` reportados.
        salida: Ruta donde se guardo el archivo.
    """
    print(f"\nPasajes precalculados : {len(registros)} preguntas")
    print(f"Archivo escrito en    : {salida}\n")
    print(f"{'k':>4}{'Articulo@k':>14}{'Evidencia@k':>14}{'N eval':>10}")
    print("-" * 42)

    for k in cortes:
        clave = str(k)
        vals_art = [
            r["articulo_en_contexto"][clave]
            for r in registros
            if r["articulo_en_contexto"].get(clave) is not None
        ]
        vals_ev = [
            r["evidencia_en_contexto"][clave]
            for r in registros
            if r["evidencia_en_contexto"].get(clave) is not None
        ]
        tasa_art = sum(vals_art) / len(vals_art) if vals_art else 0.0
        tasa_ev = sum(vals_ev) / len(vals_ev) if vals_ev else 0.0
        print(f"{k:>4}{tasa_art:>14.4f}{tasa_ev:>14.4f}{len(vals_ev):>10}")


def main() -> None:
    """Punto de entrada CLI para precalcular pasajes en disco."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--entrada",
        type=Path,
        default=DATASET_132_FILE,
        help="Dataset JSONL de entrada (por omision, dataset_132.jsonl)",
    )
    ap.add_argument(
        "--salida",
        type=Path,
        default=PASAJES_132_FILE,
        help="Ruta de salida para los pasajes precalculados",
    )
    ap.add_argument("--modelo", default=RETRIEVER_BASE)
    ap.add_argument("--pooling", choices=["cls", "media"], default=RETRIEVER_POOLING)
    ap.add_argument("--k-max", type=int, default=max(GEN_TOP_K_BARRIDO))
    ap.add_argument("--batch-size", type=int, default=32)
    ap.add_argument(
        "--limite",
        type=int,
        default=None,
        help="Opcional: procesar solo las primeras N preguntas para pruebas",
    )
    args = ap.parse_args()

    cortes = sorted({k for k in GEN_TOP_K_BARRIDO if k <= args.k_max})
    if args.k_max not in cortes:
        cortes.append(args.k_max)

    registros = precalcular(
        entrada=args.entrada,
        salida=args.salida,
        modelo=args.modelo,
        pooling=args.pooling,
        k_max=args.k_max,
        batch_size=args.batch_size,
        limite=args.limite,
    )
    _imprimir_resumen(registros, cortes, args.salida)


if __name__ == "__main__":
    main()