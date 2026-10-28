"""Lectura y escritura de JSON Lines."""

import json
from pathlib import Path


def load_jsonl(path: str | Path) -> list[dict]:
    """Carga un archivo JSONL como lista de registros.

    Args:
        path: Ruta del archivo. Las lineas en blanco se ignoran.

    Returns:
        list[dict]: Un registro por linea no vacia.
    """
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def save_jsonl(records: list[dict], path: str | Path) -> None:
    """Escribe registros en formato JSONL, uno por linea.

    `ensure_ascii=False` es necesario para no destrozar las tildes y la enie
    del corpus en espanol.

    Args:
        records: Registros a serializar.
        path: Ruta de destino.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def dedup_preserve_order(items: list) -> list:
    """Elimina duplicados conservando el orden de primera aparicion.

    Args:
        items: Elementos hashables que pueden contener duplicados.

    Returns:
        list: Elementos unicos en su orden original.
    """
    seen = set()
    result = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result
