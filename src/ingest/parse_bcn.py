"""Parsea el JSON de LeyChile (BCN) a un corpus de articulos.

La BCN entrega cada norma como un arbol de partes: Titulo -> Articulo, donde
cada articulo trae su texto en HTML con un `<div class="p">` por inciso y una
nota marginal `<span class="n">` que indica que norma modificatoria lo
introdujo.

Este modulo aplana ese arbol a un JSONL con un registro por articulo,
conservando:

- la jerarquia (a que Titulo pertenece),
- los incisos con sus offsets de caracter dentro del texto del articulo,
- la procedencia (que numeral de la Ley 21.719 lo introdujo).

Los offsets son los que mas adelante permiten anclar los spans de evidencia
anotados, igual que `Evidence Start` / `Evidence End` en CERA.

Uso:
    python -m src.ingest.parse_bcn data/raw/ley19628_2026_partes.json
"""

import argparse
import html as html_lib
import re
import sys
import unicodedata
from pathlib import Path

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import CORPUS_FILE  # noqa: E402
from src.common.io import save_jsonl  # noqa: E402

# "Articulo 4", "Articulo 8 bis", "Articulo 14 quater", "Articulo 1 Transitorio"
ORDINALES = (
    "bis|ter|qu[aá]ter|qu[ií]nquies|sexies|septies|octies|nonies|decies"
)
RE_ART = re.compile(
    rf"^Art[íi]culo\s+(\d+)\s*({ORDINALES})?\s*(transitorio)?", re.I
)

# La Ley 21.719 numera sus propios articulos con ordinales en palabra
# ("Artículo primero Transitorio") en vez de cifras.
ORDINALES_PALABRA = (
    "primero|segundo|tercero|cuarto|quinto|sexto|s[eé]ptimo|octavo|noveno|"
    "d[eé]cimo|und[eé]cimo|duod[eé]cimo"
)
RE_ART_PALABRA = re.compile(
    rf"^Art[íi]culo\s+({ORDINALES_PALABRA})\s*(transitorio)?\s*$", re.I
)

# Epigrafe: "Articulo 4.- Derechos del titular de datos. Toda persona..."
RE_EPIGRAFE = re.compile(r"^Art[íi]culo\s+[^.]*\.-\s*([^.]{3,120})\.\s")


def limpiar(texto: str) -> str:
    """Normaliza espacios y entidades HTML de un fragmento de LeyChile.

    La BCN rellena la sangria de cada inciso con `&nbsp;`, que tras el
    unescape queda como U+00A0. Se normaliza a espacio simple para que el
    troceado por palabras y los offsets sean predecibles.

    Args:
        texto: Fragmento de texto ya extraido del HTML.

    Returns:
        str: Texto con espacios normalizados y sin espacios al borde.
    """
    texto = html_lib.unescape(texto)
    texto = unicodedata.normalize("NFC", texto)
    texto = texto.replace("\xa0", " ")
    texto = re.sub(r"[ \t]+", " ", texto)
    return texto.strip()


def extraer_nota(soup: BeautifulSoup) -> str | None:
    """Extrae la nota marginal de procedencia y la elimina del arbol.

    La nota (`<span class="n">`) es una anotacion editorial de la BCN, no
    texto normativo: debe salir del cuerpo del articulo, pero se conserva
    como metadato porque indica que numeral de la ley modificatoria
    introdujo la disposicion.

    Args:
        soup: Arbol del articulo. Se modifica in situ.

    Returns:
        str | None: La nota en una linea, o None si el articulo no la tiene.
    """
    notas = []
    for span in soup.find_all("span", class_="n"):
        notas.append(limpiar(span.get_text(" ", strip=True)))
        span.decompose()

    return " | ".join(n for n in notas if n) or None


def _sin_tildes(texto: str) -> str:
    """Elimina los diacriticos de una cadena.

    Args:
        texto: Cadena de entrada.

    Returns:
        str: La cadena sin marcas diacriticas combinantes.
    """
    desc = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in desc if not unicodedata.combining(c))


def slug_articulo(nombre: str, usados: set[str]) -> str:
    """Construye un identificador unico y estable para un articulo.

    Los nombres de LeyChile no son unicos por si solos: la ley tiene un
    "Articulo 1" permanente y un "Articulo 1 Transitorio", y los ordinales
    llevan tilde de forma inconsistente ("quater" / "quáter").

    Args:
        nombre: Nombre de la parte segun el indice, p. ej. "Artículo 14 quáter".
        usados: Identificadores ya asignados. Se actualiza in situ.

    Returns:
        str: Identificador unico, p. ej. `art_14_quater` o `art_1_transitorio`.
    """
    m = RE_ART.match(nombre)
    if m:
        num, sufijo, trans = m.group(1), m.group(2), m.group(3)
        partes = ["art", num]
        if sufijo:
            # Normalizar la tilde: "quáter" y "quater" son el mismo ordinal
            partes.append(_sin_tildes(sufijo.lower()))
        if trans:
            partes.append("transitorio")
        base = "_".join(partes)
    elif RE_ART_PALABRA.match(nombre):
        ord_pal, trans = RE_ART_PALABRA.match(nombre).groups()
        partes = ["art", _sin_tildes(ord_pal.lower())]
        if trans:
            partes.append("transitorio")
        base = "_".join(partes)
    else:
        # Las tildes deben caer antes del slug, o "Artículo" se convierte en
        # "art_culo"
        plano = _sin_tildes(nombre.lower())
        base = re.sub(r"[^a-z0-9]+", "_", plano).strip("_")[:40] or "parte"

    art_id = base
    n = 2
    while art_id in usados:
        art_id = f"{base}_{n}"
        n += 1

    usados.add(art_id)
    return art_id


def parsear_articulo(
    nodo: dict,
    nombre: str,
    ruta: list[str],
    usados: set[str],
    etiqueta: str = "",
    prefijo: str = "",
    transitorias_caducas: bool = False,
) -> dict | None:
    """Convierte un nodo hoja de LeyChile en un registro de corpus.

    Args:
        nodo: Nodo con las claves `t` (HTML) e `i` (id de parte).
        nombre: Nombre de la parte segun el indice, p. ej. "Artículo 8 bis".
        ruta: Nombres de los nodos contenedores, de Titulo a Parrafo.
        usados: Identificadores ya asignados, para garantizar unicidad.
        etiqueta: Norma de la que proviene el articulo, p. ej. "19.628".
        prefijo: Prefijo de identificador, para que dos normas con el mismo
            nombre de articulo no colisionen en un corpus combinado.
        transitorias_caducas: Si las disposiciones transitorias de esta norma
            ya estan agotadas y no deben indexarse.

    Returns:
        dict | None: Registro del articulo, o None si no tiene texto util.
    """
    soup = BeautifulSoup(nodo["t"], "lxml")
    nota = extraer_nota(soup)

    # Separador vacio, no " ": la BCN inserta la nota marginal en medio de
    # una palabra ("Ar<span>...</span>tículo 1°"), de modo que unir los nodos
    # de texto con un espacio parte la palabra ("Ar tículo 1°"). El contenido
    # de un div.p es todo en linea, asi que concatenar sin separador es lo
    # correcto; `limpiar` colapsa despues los espacios reales.
    incisos_txt = [
        limpiar(div.get_text("", strip=False))
        for div in soup.find_all("div", class_="p")
    ]
    incisos_txt = [t for t in incisos_txt if t]

    if not incisos_txt:
        suelto = limpiar(soup.get_text("", strip=False))
        if not suelto:
            return None
        incisos_txt = [suelto]

    # Texto del articulo: un inciso por linea. Los offsets se calculan sobre
    # esta cadena, que es la que luego se trocea y se indexa.
    texto = "\n".join(incisos_txt)

    incisos = []
    pos = 0
    for n, t in enumerate(incisos_txt, start=1):
        start = texto.index(t, pos)
        end = start + len(t)
        incisos.append({"n": n, "texto": t, "char_start": start, "char_end": end})
        pos = end

    m = RE_EPIGRAFE.match(texto)
    epigrafe = m.group(1).strip() if m else None

    # El Encabezado, la Promulgacion y el Anexo no son texto normativo
    # vigente. El Anexo es especialmente peligroso para un RAG: contiene el
    # proyecto de ley de 1999, derogado, que contradice el texto actual.
    es_normativo = bool(RE_ART.match(nombre) or RE_ART_PALABRA.match(nombre))

    # Las transitorias de la ley base quedaron agotadas: fijaban su propia
    # entrada en vigencia en 1999 ("dentro del plazo de sesenta dias") y
    # remiten a un decreto de 1928. Conservarlas en el indice no es neutro:
    # ante "cuando entra en vigencia la ley" el recuperador las devuelve antes
    # que la transitoria de la 21.719, que es la que fija el 01-12-2026, e
    # induce al generador a afirmar un plazo legal inexistente.
    es_transitorio = "transitorio" in nombre.lower()
    vigente = not (transitorias_caducas and es_transitorio)

    return {
        "id": prefijo + slug_articulo(nombre, usados),
        "norma": etiqueta,
        "es_normativo": es_normativo,
        "vigente": vigente,
        "id_parte": nodo["i"],
        "titulo": ruta[0] if ruta else None,
        "parrafo": ruta[1] if len(ruta) > 1 else None,
        "articulo": nombre,
        "epigrafe": epigrafe,
        "texto": texto,
        "n_incisos": len(incisos),
        "incisos": incisos,
        "fuente_modificacion": nota,
    }


def _indice_nombres(nodos: list[dict], acc: dict[int, str]) -> None:
    """Recorre el indice de la norma recogiendo el nombre de cada parte.

    Args:
        nodos: Nodos del indice (`estructura`) en cualquier nivel.
        acc: Mapa id de parte -> nombre. Se rellena in situ.
    """
    for nodo in nodos:
        acc[nodo["i"]] = nodo["n"]
        if nodo.get("h"):
            _indice_nombres(nodo["h"], acc)


def _recorrer(
    nodos: list[dict],
    nombres: dict[int, str],
    ruta: list[str],
    usados: set[str],
    salida: list[dict],
    excluir: set[int],
    etiqueta: str,
    prefijo: str,
    transitorias_caducas: bool,
) -> None:
    """Recorre el arbol de partes en profundidad extrayendo las hojas.

    El arbol de LeyChile tiene profundidad variable: algunos Titulos cuelgan
    sus articulos directamente y otros los agrupan en Parrafos. Solo las
    hojas (nodos sin hijos) son articulos; el resto son contenedores que
    aportan jerarquia.

    Args:
        nodos: Nodos del nivel actual.
        nombres: Mapa id de parte -> nombre legible.
        ruta: Nombres de los contenedores ya atravesados.
        usados: Identificadores de articulo ya asignados.
        salida: Lista donde se acumulan los registros. Se rellena in situ.
        excluir: Ids de parte a omitir junto con todo su subarbol.
        etiqueta: Norma de la que proviene el articulo.
        prefijo: Prefijo de identificador para el corpus combinado.
        transitorias_caducas: Si las transitorias de esta norma estan agotadas.
    """
    for nodo in nodos:
        if nodo["i"] in excluir:
            continue

        nombre = nombres.get(nodo["i"], f"Parte {nodo['i']}")
        hijos = nodo.get("h", [])

        if hijos:
            _recorrer(
                hijos, nombres, ruta + [nombre], usados, salida,
                excluir, etiqueta, prefijo, transitorias_caducas,
            )
        else:
            reg = parsear_articulo(
                nodo, nombre, ruta, usados, etiqueta, prefijo,
                transitorias_caducas,
            )
            if reg:
                salida.append(reg)


def parsear_norma(
    data: dict,
    excluir: set[int] | None = None,
    etiqueta: str = "",
    prefijo: str = "",
    transitorias_caducas: bool = False,
) -> list[dict]:
    """Aplana el arbol de partes de una norma a una lista de articulos.

    Args:
        data: JSON devuelto por `get_norma_json` de LeyChile.
        excluir: Ids de parte a omitir, con todo su subarbol.
        etiqueta: Norma de la que proviene el articulo.
        prefijo: Prefijo de identificador para el corpus combinado.
        transitorias_caducas: Si las transitorias de esta norma estan agotadas.

    Returns:
        list[dict]: Un registro por articulo, en orden de aparicion.
    """
    nombres: dict[int, str] = {}
    _indice_nombres(data["estructura"], nombres)

    articulos: list[dict] = []
    _recorrer(
        data["html"], nombres, [], set(), articulos,
        excluir or set(), etiqueta, prefijo, transitorias_caducas,
    )

    return articulos


def main() -> None:
    """Punto de entrada: parsea el JSON de la BCN y escribe el corpus."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("entrada", type=Path, help="JSON descargado de LeyChile")
    ap.add_argument("--salida", type=Path, default=CORPUS_FILE)
    ap.add_argument("--etiqueta", default="", help='Norma, p. ej. "19.628"')
    ap.add_argument(
        "--prefijo",
        default="",
        help="Prefijo de identificador para combinar varias normas",
    )
    ap.add_argument(
        "--excluir",
        default="",
        help="Ids de parte a omitir, separados por comas, con su subarbol",
    )
    ap.add_argument(
        "--transitorias-caducas",
        action="store_true",
        help="Marcar las transitorias de esta norma como no vigentes",
    )
    ap.add_argument(
        "--append",
        action="store_true",
        help="Anadir al corpus existente en vez de reemplazarlo",
    )
    args = ap.parse_args()

    import json

    with open(args.entrada, encoding="utf-8") as f:
        data = json.load(f)

    excluir = {int(x) for x in args.excluir.split(",") if x.strip()}
    articulos = parsear_norma(
        data, excluir, args.etiqueta, args.prefijo, args.transitorias_caducas
    )

    if args.append and args.salida.exists():
        from src.common.io import load_jsonl

        articulos = load_jsonl(args.salida) + articulos

    save_jsonl(articulos, args.salida)

    meta = data["metadatos"]
    n_inc = sum(a["n_incisos"] for a in articulos)
    n_chars = sum(len(a["texto"]) for a in articulos)
    n_caducas = sum(1 for a in articulos if not a["vigente"])

    print(f"Norma    : {meta['titulo_norma']}")
    print(f"Version  : {meta['fecha_version']} (vigencia {meta['vigencia']['inicio_vigencia']})")
    print(f"Articulos: {len(articulos)}")
    print(f"Incisos  : {n_inc}")
    print(f"Caracteres de texto normativo: {n_chars:,}")
    if n_caducas:
        print(f"Transitorias agotadas (fuera del indice): {n_caducas}")
    print(f"Corpus escrito en: {args.salida}")


if __name__ == "__main__":
    main()
