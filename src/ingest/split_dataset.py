"""Particiona el dataset en entrenamiento, validacion y prueba.

El dataset esta aumentado por plantillas: 58 preguntas aparecen repetidas 7 u
8 veces, identicas salvo un preambulo ("Para documentar el marco legal,",
"Al consultar la Ley N° 21.719,", ...). Un reparto aleatorio por fila dejaria
la misma pregunta a ambos lados de la particion y las metricas medirian
memorizacion en vez de recuperacion.

Por eso la unidad de reparto es el **nucleo** de la pregunta: el texto a
partir del signo de interrogacion de apertura, sin el preambulo.

Opcionalmente se puede repartir por **articulo**, de modo que los articulos de
prueba no aparezcan nunca durante el entrenamiento. Mide generalizacion a
normas no vistas, que es una condicion mas dura y no es la de despliegue: el
corpus de una ley es cerrado y conocido de antemano.

Uso:
    python -m src.ingest.split_dataset
    python -m src.ingest.split_dataset --agrupar articulo
"""

import argparse
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import PROCESSED_DIR, SEED  # noqa: E402
from src.common.io import load_jsonl, save_jsonl  # noqa: E402


def nucleo_pregunta(pregunta: str) -> str:
    """Devuelve la pregunta sin el preambulo de plantilla.

    Args:
        pregunta: Texto de la pregunta tal como viene del dataset.

    Returns:
        str: El nucleo normalizado, que sirve de clave de agrupamiento.
    """
    i = pregunta.find("¿")
    base = pregunta[i:] if i > 0 else pregunta
    return re.sub(r"\s+", " ", base.lower()).strip()


def clave_grupo(registro: dict, modo: str) -> str:
    """Calcula la clave de agrupamiento de un registro.

    Args:
        registro: Fila del dataset.
        modo: `nucleo` para agrupar por pregunta, `articulo` para agrupar por
            la norma citada.

    Returns:
        str: Clave con la que el registro se asigna a una particion.
    """
    if modo == "articulo":
        return registro["articulos"][0] if registro["articulos"] else "__sin_articulo__"
    return nucleo_pregunta(registro["pregunta"])


def repartir(
    grupos: dict[str, list[dict]],
    proporciones: tuple[float, float, float],
    semilla: int,
) -> dict[str, list[dict]]:
    """Reparte grupos completos entre las tres particiones.

    Los grupos se ordenan de mayor a menor y se asignan de forma voraz a la
    particion que este mas lejos de su cuota. Con grupos muy desiguales (un
    articulo puede concentrar 200 preguntas) esto da un reparto mas cercano a
    las proporciones pedidas que un barajado simple.

    Args:
        grupos: Mapa de clave de grupo a sus registros.
        proporciones: Fracciones de entrenamiento, validacion y prueba.
        semilla: Semilla para desempatar de forma reproducible.

    Returns:
        dict[str, list[dict]]: Registros por particion.
    """
    rng = random.Random(semilla)
    claves = sorted(grupos, key=lambda k: (-len(grupos[k]), k))

    total = sum(len(v) for v in grupos.values())
    objetivo = [p * total for p in proporciones]
    actual = [0.0, 0.0, 0.0]
    cubos: list[list[dict]] = [[], [], []]

    for k in claves:
        registros = grupos[k]
        # Deficit relativo: que particion esta mas lejos de su cuota
        deficit = [
            (objetivo[i] - actual[i]) / max(objetivo[i], 1.0) for i in range(3)
        ]
        mejor = max(range(3), key=lambda i: (deficit[i], rng.random()))

        cubos[mejor].extend(registros)
        actual[mejor] += len(registros)

    return {"train": cubos[0], "val": cubos[1], "test": cubos[2]}


def main() -> None:
    """Punto de entrada: reparte el dataset y verifica que no haya fuga."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--entrada", type=Path, default=PROCESSED_DIR / "dataset.jsonl")
    ap.add_argument(
        "--agrupar",
        choices=["nucleo", "articulo"],
        default="nucleo",
        help="Unidad de reparto (por omision, el nucleo de la pregunta)",
    )
    ap.add_argument("--train", type=float, default=0.70)
    ap.add_argument("--val", type=float, default=0.10)
    ap.add_argument("--sufijo", default="", help="Sufijo para los archivos")
    args = ap.parse_args()

    registros = load_jsonl(args.entrada)

    grupos: dict[str, list[dict]] = defaultdict(list)
    for r in registros:
        grupos[clave_grupo(r, args.agrupar)].append(r)

    test = round(1.0 - args.train - args.val, 4)
    particiones = repartir(grupos, (args.train, args.val, test), SEED)

    print(f"Agrupado por      : {args.agrupar}  ({len(grupos)} grupos)")
    print(f"{'particion':<10}{'filas':>7}{'%':>7}{'grupos':>8}{'articulos':>11}")
    print("-" * 44)

    for nombre, filas in particiones.items():
        arts = {a for r in filas for a in r["articulos"]}
        claves = {clave_grupo(r, args.agrupar) for r in filas}
        pct = 100 * len(filas) / len(registros)
        print(f"{nombre:<10}{len(filas):>7}{pct:>6.1f}%{len(claves):>8}{len(arts):>11}")

        save_jsonl(filas, PROCESSED_DIR / f"split_{nombre}{args.sufijo}.jsonl")

    # Verificacion: ningun grupo puede aparecer en dos particiones
    vistos: dict[str, str] = {}
    fugas = 0
    for nombre, filas in particiones.items():
        for r in filas:
            k = clave_grupo(r, args.agrupar)
            if k in vistos and vistos[k] != nombre:
                fugas += 1
            vistos[k] = nombre

    print(f"\nFuga de grupos    : {fugas}")

    arts_train = {a for r in particiones["train"] for a in r["articulos"]}
    arts_test = {a for r in particiones["test"] for a in r["articulos"]}
    comunes = arts_train & arts_test
    print(
        f"Articulos en train y test: {len(comunes)} de {len(arts_test)} en test"
        + ("  (esperado al agrupar por nucleo)" if args.agrupar == "nucleo" else "")
    )


if __name__ == "__main__":
    main()
