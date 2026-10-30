"""Construccion del indice de pasajes sobre el corpus legal.

Trocea cada articulo en ventanas solapadas y conserva los offsets de caracter
de cada trozo dentro del articulo. Esos offsets son los que permiten decidir
que trozos son positivos para una pregunta: los que solapan con el span de
evidencia anotado, igual que en CERA.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import CHUNK_OVERLAP, CHUNK_SIZE, CORPUS_FILE  # noqa: E402
from src.common.chunking import chunk_text_with_offsets, overlaps  # noqa: E402
from src.common.io import load_jsonl  # noqa: E402


def construir_chunks(
    corpus: list[dict] | None = None,
    chunk_size: int = CHUNK_SIZE,
    chunk_overlap: int = CHUNK_OVERLAP,
) -> list[dict]:
    """Trocea los articulos normativos del corpus.

    Args:
        corpus: Articulos ya cargados. Si se omite, se lee de `CORPUS_FILE`.
        chunk_size: Palabras por trozo.
        chunk_overlap: Palabras compartidas entre trozos consecutivos.

    Returns:
        list[dict]: Trozos con `id`, `articulo`, `norma`, `titulo`, `texto`,
            `char_start` y `char_end`.
    """
    if corpus is None:
        corpus = load_jsonl(CORPUS_FILE)

    chunks = []
    for art in corpus:
        if not art["es_normativo"] or not art.get("vigente", True):
            continue

        for i, c in enumerate(
            chunk_text_with_offsets(art["texto"], chunk_size, chunk_overlap)
        ):
            chunks.append(
                {
                    "id": f"{art['id']}#{i}",
                    "articulo": art["id"],
                    "norma": art["norma"],
                    "titulo": art.get("titulo"),
                    "nombre_articulo": art["articulo"],
                    "texto": c["text"],
                    "char_start": c["char_start"],
                    "char_end": c["char_end"],
                }
            )

    return chunks


def positivos_de(registro: dict, chunks: list[dict]) -> set[int]:
    """Determina que trozos cuentan como evidencia de una pregunta.

    Un trozo es positivo si solapa con alguno de los spans anclados. Cuando la
    fila no tiene spans (su `golden_chunk` era glosa y no texto de la ley) se
    aceptan todos los trozos del articulo citado: sirve para medir
    recuperacion, aunque sea una supervision mas gruesa.

    Args:
        registro: Fila del dataset con `articulos` y `evidencia`.
        chunks: Trozos del indice, en orden.

    Returns:
        set[int]: Indices de los trozos positivos.
    """
    positivos: set[int] = set()

    spans_por_art: dict[str, list[tuple[int, int]]] = {}
    for ev in registro["evidencia"]:
        if ev["spans"]:
            spans_por_art.setdefault(ev["articulo"], []).extend(
                (s["char_start"], s["char_end"]) for s in ev["spans"]
            )

    arts_sin_span = {
        ev["articulo"] for ev in registro["evidencia"] if not ev["spans"]
    }

    for i, c in enumerate(chunks):
        art = c["articulo"]

        if art in spans_por_art:
            if any(
                overlaps(s, e, c["char_start"], c["char_end"])
                for s, e in spans_por_art[art]
            ):
                positivos.add(i)
        elif art in arts_sin_span:
            positivos.add(i)

    return positivos


if __name__ == "__main__":
    chunks = construir_chunks()
    arts = {c["articulo"] for c in chunks}
    largos = [len(c["texto"].split()) for c in chunks]

    print(f"Trozos      : {len(chunks)}")
    print(f"Articulos   : {len(arts)}")
    print(f"Palabras por trozo: min={min(largos)} media={sum(largos)/len(largos):.0f} max={max(largos)}")
    print(f"Trozos por articulo: max={max(sum(1 for c in chunks if c['articulo']==a) for a in arts)}")
