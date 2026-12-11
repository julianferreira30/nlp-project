"""Carga el dataset anotado y lo ancla al corpus legal.

Hace tres cosas que el resto del pipeline da por hechas:

1. **Repara el desplazamiento de columnas.** El dataset se construyo desde un
   CSV y las preguntas que incluyen fragmentos JSON tienen comas internas que
   rompieron el separador: su contenido se derramo sobre las columnas
   siguientes, empujando los campos reales hacia la derecha y truncando los
   ultimos. El desplazamiento varia por fila segun cuantas comas tenia el JSON.

2. **Normaliza las referencias normativas.** `"Artículos 8° ter y 11"` o
   `"Artículo 2°, letra g), Artículo 3° letra a)"` se convierten en la lista
   de identificadores del corpus: `["art_8_ter", "art_11"]`.

3. **Ancla el `golden_chunk` al corpus con offsets de caracter.** CERA necesita
   `Evidence Start` / `Evidence End` dentro del documento para construir las
   mascaras de racionales. El `golden_chunk` del dataset es una cadena suelta
   que a veces usa elipsis para unir incisos no contiguos, asi que se alinea
   contra el texto de la BCN en vez de buscarlo literalmente.

Uso:
    python -m src.ingest.load_annotations data/annotations/dataset_eval_ley_21719_1000.xlsx
"""

import argparse
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import ANNOT_DIR, CORPUS_FILE, PROCESSED_DIR  # noqa: E402
from src.common.io import load_jsonl, save_jsonl  # noqa: E402

CAMPOS = [
    "pregunta",
    "veredicto",
    "fundamento",
    "respuesta_completa",
    "articulo_referencia",
    "golden_chunk",
    "rechazo_esperado",
]

# Articulos que se alinean cuando hay que buscar en todo el corpus
TOP_CANDIDATOS = 8

ORDINALES = "bis|ter|qu[aá]ter|qu[ií]nquies|sexies|septies|octies|nonies|decies"

# La Ley 21.719 numera sus articulos propios y transitorios con ordinales en
# palabras ("Artículo primero transitorio", "Artículo segundo").
ORDINALES_PALABRA = (
    "primero|segundo|tercero|cuarto|quinto|sexto|s[eé]ptimo|octavo|noveno|"
    "d[eé]cimo|und[eé]cimo|duod[eé]cimo"
)
NUM_A_PALABRA = {
    "1": "primero",
    "2": "segundo",
    "3": "tercero",
    "4": "cuarto",
    "5": "quinto",
    "6": "sexto",
    "7": "septimo",
    "8": "octavo",
}

# Una referencia puede enumerar varios articulos sin repetir la palabra:
# "Artículos 3°, letras f) y h), 14 quáter y 14 quinquies". Se exige que el
# texto mencione "articulo" al menos una vez y luego se recogen todos los
# numeros con su ordinal opcional.
# Acepta la palabra completa y la abreviatura: las citas dentro de las
# respuestas usan "Art. 2 g" o "Arts. 17 y 18".
RE_MENCION = re.compile(r"\bart(?:[íi]culos?\b|s?\.)", re.I)
# Acepta tanto el simbolo de grado (°) como el indicador ordinal (º) que usa la BCN
RE_NUMERO = re.compile(rf"(\d+)\s*[°º]?\s*({ORDINALES})?", re.I)

# Para ordinales en palabras se exige que "artículo/art." aparezca justo antes,
# evitando falsos positivos como "inciso segundo" o "inciso tercero".
RE_ART_PALABRA = re.compile(
    rf"\bart(?:[íi]culos?|s?\.)\s+({ORDINALES_PALABRA})\s*(transitorio)?\b",
    re.I,
)
# Variante numerica que suelen usar los LLMs al citar transitorias ("Art. 1° transitorio")
RE_ART_NUM_TRANS = re.compile(
    r"\bart(?:[íi]culos?|s?\.)\s*(\d+)\s*[°º]?\s*transitorio\b",
    re.I,
)

# Ruido con digitos que no designa articulos de esta ley: "N° 4" (numerales de
# la Constitucion), "ley 21.719", "20.000 UTM".
# Ruido con digitos que no designa articulos de esta ley. Las unidades son
# imprescindibles: "menores de 16 años" produciria un falso "articulo 16".
RE_RUIDO = re.compile(
    r"n[°º]\s*\d+"
    r"|n[úu]mero\s*\d+"
    r"|ley(?:es)?\s*n?[°º]?\s*[\d.]+"
    r"|inc(?:iso)?s?\.?\s*\d+"
    r"|[\d.,]+\s*(?:utm|uf|%)"
    r"|\d+\s*(?:a[nñ]os?|d[ií]as?|meses|mes|horas?|semanas?)",
    re.I,
)

# Final de la pregunta: un signo de cierre de interrogacion, o el cierre de un
# bloque JSON seguido de la comilla invertida que lo delimita. Hace falta lo
# segundo porque varias de las filas danadas son instrucciones imperativas
# ("Redáctame un correo...") que no terminan en interrogacion.
RE_FIN_PREGUNTA = re.compile(r"\?|[}\]]\s*`")

# Puntos suspensivos con que el dataset une incisos no contiguos
RE_ELIPSIS = re.compile(r"\.\s*\.\s*\.+|…")


_CACHE_BASE: dict[str, str] = {}


def _base(ch: str) -> str:
    """Devuelve la forma sin tilde y en minuscula de un caracter.

    Se memoiza porque `unicodedata.normalize` por caracter domina el coste de
    normalizar el corpus entero una y otra vez.

    Args:
        ch: Un unico caracter.

    Returns:
        str: El caracter sin diacriticos y en minuscula.
    """
    v = _CACHE_BASE.get(ch)
    if v is None:
        v = "".join(
            c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c)
        ).lower()
        _CACHE_BASE[ch] = v
    return v


def quitar_tildes(texto: str) -> str:
    """Elimina los diacriticos de una cadena.

    Args:
        texto: Cadena de entrada.

    Returns:
        str: La cadena sin marcas diacriticas combinantes.
    """
    desc = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in desc if not unicodedata.combining(c))


def normalizar(texto: str) -> tuple[str, list[int]]:
    """Normaliza un texto para comparar y devuelve el mapa de offsets.

    Se pasa a minusculas, se quitan tildes y se colapsa todo lo que no sea
    alfanumerico a un espacio simple. El mapa permite recuperar la posicion en
    el texto original de cada caracter de la version normalizada, que es lo
    que hace utilizable el resultado del alineamiento.

    Args:
        texto: Texto original.

    Returns:
        tuple[str, list[int]]: La cadena normalizada y, por cada uno de sus
            caracteres, el indice que ocupaba en `texto`.
    """
    salida = []
    mapa = []
    espacio_pendiente = False

    for i, ch in enumerate(texto):
        base = _base(ch)

        if base.isalnum():
            if espacio_pendiente and salida:
                salida.append(" ")
                mapa.append(i)
                espacio_pendiente = False
            # Una tilde puede descomponerse en varios caracteres base
            for c in base:
                salida.append(c)
                mapa.append(i)
        else:
            espacio_pendiente = True

    return "".join(salida), mapa


def detectar_corte(celdas: list[str]) -> int:
    """Localiza la ultima columna que todavia forma parte de la pregunta.

    Args:
        celdas: Las siete celdas de la fila, de `pregunta` en adelante.

    Returns:
        int: Indice (relativo a `celdas`) donde termina la pregunta. 0 si la
            fila esta bien formada.
    """
    corte = 0
    for i, c in enumerate(celdas):
        if RE_FIN_PREGUNTA.search(c or ""):
            corte = i
    return corte


def reparar_fila(celdas: list[str]) -> tuple[dict, int]:
    """Realinea una fila cuyo JSON se derramo sobre las columnas siguientes.

    Args:
        celdas: Las siete celdas de la fila, de `pregunta` en adelante.

    Returns:
        tuple[dict, int]: El registro con los campos ya realineados (los que se
            truncaron quedan en None) y el numero de columnas desplazadas.
    """
    corte = detectar_corte(celdas)

    if corte == 0:
        return dict(zip(CAMPOS, celdas)), 0

    # Las celdas 0..corte son trozos de la pregunta partida por las comas.
    reg = {"pregunta": ", ".join(c for c in celdas[: corte + 1] if c)}

    # El resto de campos se reasigna en orden; los que cayeron mas alla de la
    # ultima columna del archivo se perdieron de forma irrecuperable.
    restantes = celdas[corte + 1 :]
    for campo, valor in zip(CAMPOS[1:], restantes):
        reg[campo] = valor
    for campo in CAMPOS[1:]:
        reg.setdefault(campo, None)

    return reg, corte


def extraer_articulos(referencia: str | None, validos: set[str]) -> list[str]:
    """Convierte una referencia normativa en identificadores del corpus.

    Reconoce tanto los articulos numericos de la Ley 19.628 consolidada
    (`"Artículos 8° ter y 11"` -> `["art_8_ter", "art_11"]`) como los
    articulos propios y transitorios de la Ley 21.719 escritos con ordinales
    en palabras o cifra (`"Artículo primero transitorio"` o
    `"Artículo 1° transitorio"` -> `["l21719_art_primero_transitorio"]`).

    Args:
        referencia: Texto tal como aparece en el dataset, p. ej.
            `"Artículos 8° ter y 11"`.
        validos: Identificadores que existen en el corpus, para descartar
            citas a normas ajenas (la Constitucion, otras leyes).

    Returns:
        list[str]: Identificadores unicos en orden de aparicion.
    """
    if not referencia or not RE_MENCION.search(referencia):
        return []

    limpio = RE_RUIDO.sub(" ", referencia)
    # Busca articulos en formato numerico con ordinales
    hallazgos: list[tuple[int, str]] = []

    # 1) Articulos propios y transitorios de la Ley 21.719 con ordinal en palabra
    for m in RE_ART_PALABRA.finditer(limpio):
        ord_pal, trans = m.group(1), m.group(2)
        partes = ["l21719", "art", quitar_tildes(ord_pal.lower())]
        if trans:
            partes.append("transitorio")
        art_id = "_".join(partes)
        if art_id in validos:
            hallazgos.append((m.start(), art_id))

    # 2) Variante numerica de transitorios ("Artículo 1° transitorio").
    #    Se reemplaza por espacios de igual longitud para preservar posiciones
    #    y evitar que el paso 3 vuelva a capturar ese digito como "art_1".
    def _consumir_num_trans(m: re.Match) -> str:
        pal = NUM_A_PALABRA.get(m.group(1))
        if pal:
            art_id = f"l21719_art_{pal}_transitorio"
            if art_id in validos:
                hallazgos.append((m.start(), art_id))
        return " " * len(m.group(0))

    limpio = RE_ART_NUM_TRANS.sub(_consumir_num_trans, limpio)

    # 3) Articulos numericos de la Ley 19.628 consolidada
    for m in RE_NUMERO.finditer(limpio):
        num, sufijo = m.group(1), m.group(2)
        partes = ["art", num]
        if sufijo:
            partes.append(quitar_tildes(sufijo.lower()))
        art_id = "_".join(partes)
        if art_id in validos:
            hallazgos.append((m.start(), art_id))

    # Ordenar por posicion original en el texto y deduplicar preservando orden
    hallazgos.sort(key=lambda x: x[0])
    encontrados: list[str] = []
    for _, art_id in hallazgos:
        if art_id not in encontrados:
            encontrados.append(art_id)

    return encontrados


def alinear_segmento(
    norm_frag: str, articulo: dict, min_ratio: float = 0.6
) -> dict | None:
    """Localiza un fragmento de evidencia dentro del texto de un articulo.

    Compara en espacio normalizado y proyecta el resultado de vuelta a los
    offsets del texto original. El span va del primer al ultimo bloque
    coincidente, de modo que un `golden_chunk` que une incisos con elipsis
    queda cubierto por un unico span.

    Args:
        norm_frag: Evidencia anotada, ya normalizada.
        articulo: Registro del corpus, con `_norm` y `_mapa` precalculados.
        min_ratio: Cobertura minima del fragmento para aceptar el anclaje.

    Returns:
        dict | None: Anclaje con `articulo`, `char_start`, `char_end`,
            `cobertura` y el `texto` recortado, o None si no supera el umbral.
    """
    norm_art, mapa_art = articulo["_norm"], articulo["_mapa"]

    if not norm_frag or not norm_art:
        return None

    matcher = SequenceMatcher(None, norm_art, norm_frag, autojunk=False)
    bloques = [b for b in matcher.get_matching_blocks() if b.size > 3]

    if not bloques:
        return None

    cubierto = sum(b.size for b in bloques)
    cobertura = cubierto / len(norm_frag)

    if cobertura < min_ratio:
        return None

    ini_norm = bloques[0].a
    fin_norm = bloques[-1].a + bloques[-1].size - 1

    char_start = mapa_art[ini_norm]
    char_end = mapa_art[fin_norm] + 1

    return {
        "char_start": char_start,
        "char_end": char_end,
        "cobertura": round(cobertura, 3),
        "texto": articulo["texto"][char_start:char_end],
    }


def alinear(golden: str, articulo: dict) -> dict | None:
    """Ancla una evidencia anotada, que puede unir extractos con elipsis.

    Varios `golden_chunk` del dataset citan incisos no contiguos separados por
    puntos suspensivos. Alinear la cadena completa de una vez subestima la
    coincidencia, asi que se ancla cada extracto por separado: el resultado es
    ademas mas preciso como racional, porque marca solo el texto citado y no
    todo lo que hay entre el primer y el ultimo extracto.

    Args:
        golden: El `golden_chunk` tal como viene del dataset.
        articulo: Registro del corpus, con `_norm` y `_mapa` precalculados.

    Returns:
        dict | None: Anclaje con el identificador del articulo, la cobertura
            media ponderada y la lista de `spans`, o None si ningun extracto
            se pudo anclar.
    """
    segmentos = [s for s in RE_ELIPSIS.split(golden) if len(s.strip()) > 15]
    if not segmentos:
        segmentos = [golden]

    spans = []
    pesos = []
    for seg in segmentos:
        norm_seg, _ = normalizar(seg)
        if not norm_seg:
            continue
        sp = alinear_segmento(norm_seg, articulo)
        if sp:
            spans.append(sp)
            pesos.append(len(norm_seg))

    if not spans:
        return None

    total = sum(len(normalizar(s)[0]) for s in segmentos) or 1
    cobertura = sum(sp["cobertura"] * p for sp, p in zip(spans, pesos)) / total

    spans.sort(key=lambda x: x["char_start"])

    return {
        "articulo": articulo["id"],
        "cobertura": round(cobertura, 3),
        "n_spans": len(spans),
        "char_start": spans[0]["char_start"],
        "char_end": spans[-1]["char_end"],
        "spans": spans,
    }


def anclar_evidencia(
    golden: str | None, articulos: list[str], corpus: dict[str, dict]
) -> tuple[list[dict], str]:
    """Ancla la evidencia anotada al corpus, con o sin pista de articulo.

    Args:
        golden: El `golden_chunk` del dataset.
        articulos: Identificadores sugeridos por `articulo_referencia`.
        corpus: Mapa de identificador a registro del corpus.

    Returns:
        tuple[list[dict], str]: Los anclajes hallados y una etiqueta de
            procedencia: `referencia` si bastaron los articulos citados,
            `busqueda_global` si hubo que recorrer el corpus entero, o
            `sin_anclaje`.
    """
    if not golden:
        return [], "sin_golden"

    candidatos = [corpus[a] for a in articulos if a in corpus]

    anclajes = [a for a in (alinear(golden, c) for c in candidatos) if a]
    if anclajes:
        return sorted(anclajes, key=lambda x: -x["cobertura"]), "referencia"

    # La referencia puede estar ausente (filas danadas) o ser inexacta. El
    # alineamiento es cuadratico, asi que se preselecciona por solapamiento de
    # vocabulario y solo se alinea contra los articulos mas prometedores.
    norm_frag, _ = normalizar(golden)
    palabras = set(norm_frag.split())
    ranking = sorted(
        corpus.values(),
        key=lambda c: -len(palabras & c["_palabras"]),
    )[:TOP_CANDIDATOS]

    globales = [a for a in (alinear(golden, c) for c in ranking) if a]
    if globales:
        mejor = max(globales, key=lambda x: x["cobertura"])
        return [mejor], "busqueda_global"

    return [], "sin_anclaje"


def main() -> None:
    """Punto de entrada: repara, normaliza, ancla y escribe el dataset."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "entrada",
        type=Path,
        nargs="?",
        default=ANNOT_DIR / "dataset_eval_ley_21719_1000.xlsx",
    )
    ap.add_argument("--salida", type=Path, default=PROCESSED_DIR / "dataset.jsonl")
    args = ap.parse_args()

    # Mismo filtro que `src/rag/index.py`: excluye las transitorias agotadas de
    # 1999 para no anclar evidencia ni validar citas contra articulos fuera del indice.
    corpus_list = [
        r for r in load_jsonl(CORPUS_FILE)
        if r["es_normativo"] and r.get("vigente", True)
    ]
    for r in corpus_list:
        r["_norm"], r["_mapa"] = normalizar(r["texto"])
        r["_palabras"] = set(r["_norm"].split())

    corpus = {r["id"]: r for r in corpus_list}
    validos = set(corpus)

    df = pd.read_excel(args.entrada, dtype=str).fillna("")

    registros = []
    reparadas = 0
    procedencias: dict[str, int] = {}

    for _, fila in df.iterrows():
        celdas = [str(fila[c]).strip() for c in CAMPOS]
        reg, desplazamiento = reparar_fila(celdas)

        if desplazamiento:
            reparadas += 1

        articulos = extraer_articulos(reg.get("articulo_referencia"), validos)
        origen_articulos = "referencia" if articulos else None

        # Si la referencia se perdio al truncarse la fila, los articulos se
        # recuperan de las citas que aparecen en el resto del registro. Se
        # marca aparte porque es un dato reconstruido, no anotado.
        if not articulos:
            respaldo = " ".join(
                str(reg.get(c) or "")
                for c in ("veredicto", "fundamento", "respuesta_completa")
            )
            articulos = extraer_articulos(respaldo, validos)
            if articulos:
                origen_articulos = "citas_en_respuesta"

        evidencia, procedencia = anclar_evidencia(
            reg.get("golden_chunk"), articulos, corpus
        )

        if not articulos and evidencia:
            articulos = [evidencia[0]["articulo"]]
            origen_articulos = "anclaje"

        # El golden_chunk de algunas filas es glosa explicativa y no texto de
        # la ley, asi que no se puede anclar. Si la referencia normativa es
        # valida, la evidencia se conserva a nivel de articulo y queda
        # marcada: sirve para evaluar recuperacion, pero no aporta spans para
        # el termino KL de alineacion de atencion.
        if not evidencia and articulos:
            procedencia = "solo_referencia"
            evidencia = [
                {
                    "articulo": a,
                    "cobertura": None,
                    "n_spans": 0,
                    "char_start": 0,
                    "char_end": len(corpus[a]["texto"]),
                    "spans": [],
                }
                for a in articulos
                if a in corpus
            ]

        procedencias[procedencia] = procedencias.get(procedencia, 0) + 1

        registros.append(
            {
                "id": int(fila["id"]),
                "tipo": fila["tipo"],
                "tema_clave": fila["tema_clave"],
                "pregunta": reg["pregunta"],
                "veredicto": reg.get("veredicto"),
                "fundamento": reg.get("fundamento"),
                "respuesta_completa": reg.get("respuesta_completa"),
                "articulo_referencia": reg.get("articulo_referencia"),
                "articulos": articulos,
                "origen_articulos": origen_articulos,
                "golden_chunk": reg.get("golden_chunk"),
                "evidencia": evidencia,
                "procedencia_evidencia": procedencia,
                "rechazo_esperado": reg.get("rechazo_esperado"),
                "columnas_desplazadas": desplazamiento,
            }
        )

    save_jsonl(registros, args.salida)

    sin_art = [r["id"] for r in registros if not r["articulos"]]
    con_spans = sum(1 for r in registros if r["evidencia"] and r["evidencia"][0]["spans"])

    print(f"Filas                     : {len(registros)}")
    print(f"Filas reparadas           : {reparadas}")
    print(f"Con spans de evidencia    : {con_spans}  (utilizables para el termino KL)")
    print(f"Sin articulo              : {len(sin_art)}  {sin_art}")
    print("Procedencia de la evidencia:")
    for k, v in sorted(procedencias.items(), key=lambda x: -x[1]):
        print(f"  {k:<22}{v}")
    print(f"Dataset escrito en        : {args.salida}")


if __name__ == "__main__":
    main()
