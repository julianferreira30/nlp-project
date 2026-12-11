"""Re-aplica los verificadores deterministas sobre los JSONL ya generados.

Permite corregir bugs o mejoras en `src/eval/verificadores.py` sin repetir la
corrida en GPU: reconstruye el texto de los pasajes inyectados desde
`corpus_articulos.jsonl` usando los IDs guardados en cada fila de resultado.

Uso:
    uv run python -m src.eval.reverificar
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import CORPUS_FILE, RESULTS_DIR  # noqa: E402
from src.common.io import load_jsonl, save_jsonl  # noqa: E402
from src.eval.verificadores import verificar  # noqa: E402
from src.rag.index import construir_chunks  # noqa: E402

def reverificar_directorio(
    entrada_dir: Path,
) -> None:
    """Re-ejecuta `verificar()` sobre cada JSONL definitivo de evaluacion.

    Permite actualizar las metricas deterministas en CPU sin volver a consultar
    Ollama: reconstruye el texto exacto de los pasajes inyectados desde
    `corpus_articulos.jsonl` usando los identificadores almacenados en cada
    fila y sobrescribe cada archivo JSONL con el bloque `verificacion`
    actualizado, omitiendo corridas piloto (`*_piloto.jsonl`).

    Args:
        entrada_dir: Carpeta donde `eval_models.py` escribio los JSONL.

    Returns:
        None: Sobrescribe en disco cada archivo JSONL procesado.
    """
    corpus = load_jsonl(CORPUS_FILE)
    validos = {
        r["id"] for r in corpus if r["es_normativo"] and r.get("vigente", True)
    }
    chunks_por_id = {c["id"]: c for c in construir_chunks(corpus)}

    archivos = sorted(
        p for p in entrada_dir.glob("*.jsonl") if not p.stem.endswith("_piloto")
    )
    if not archivos:
        sys.exit(f"ERROR: no se encontraron JSONL definitivos en {entrada_dir}")

    for arch in archivos:
        filas = load_jsonl(arch)
        actualizadas = 0
        for fila in filas:

            pasajes = [
                chunks_por_id[p["id"]]
                for p in (fila.get("recuperacion") or {}).get("pasajes", [])
            ]
            resp_dict = {
                **(fila.get("respuesta") or {}),
                "bruto": fila.get("respuesta_raw") or "",
                "error": fila.get("error"),
            }
            registro = {
                "articulos": fila.get("articulos_gold") or [],
                "veredicto": fila.get("veredicto_gold"),
                "tipo": fila.get("tipo"),
                "pregunta": fila.get("pregunta"),
                "rechazo_esperado": fila.get("rechazo_esperado"),
            }
            fila["verificacion"] = verificar(resp_dict, registro, pasajes, validos)
            actualizadas += 1

        save_jsonl(filas, arch)
        print(f"Re-verificado {arch.name}: {actualizadas} filas")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--entrada-dir",
        type=Path,
        default=RESULTS_DIR / "eval_generacion",
        help="Directorio con los JSONL generados por eval_models.py",
    )
    args = ap.parse_args()
    reverificar_directorio(args.entrada_dir)


if __name__ == "__main__":
    main()