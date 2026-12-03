"""Generacion de respuestas con un modelo local via Ollama.

Centraliza el prompt y la llamada al modelo, y captura el coste de cada
respuesta. El coste no es un extra: el desafio 1 del proyecto es el balance
entre el peso del modelo y la cantidad de contexto inyectado, asi que la
latencia, el rendimiento en tokens por segundo y la memoria residente son
resultados, no telemetria secundaria.

El prompt pide una respuesta estructurada en tres campos. Los modelos de ~3B
siguen instrucciones de formato con desigual fiabilidad (a menudo envuelven
las etiquetas en negritas Markdown o viñetas), por lo que se registran tanto
`formato_estricto_ok` como `formato_ok` (parseable con tolerancia), y esa tasa de
cumplimiento es en si misma una medida util: un modelo cuya salida no se puede
parsear no sirve en un pipeline automatizado, por buena que sea su prosa.
"""

import json
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import (  # noqa: E402
    GEN_MAX_TOKENS,
    GEN_SEED,
    GEN_TEMPERATURA,
    OLLAMA_HOST,
)

SISTEMA = (
    "Eres un asistente jurídico que responde consultas sobre la ley chilena de "
    "protección de datos personales (Ley N° 19.628, modificada por la Ley N° 21.719).\n\n"
    "Reglas estrictas:\n"
    "1. Responde ÚNICAMENTE con la información de los extractos proporcionados. "
    "No uses conocimiento propio.\n"
    "2. Si los extractos no contienen la respuesta, dilo explícitamente. No "
    "completes con suposiciones.\n"
    "3. No inventes plazos, montos de multas ni sanciones. Si un dato numérico no "
    "aparece en los extractos, no lo afirmes.\n"
    "4. Distingue lo obligatorio ('deberá', 'está obligado') de lo facultativo "
    "('podrá', 'puede').\n\n"
    "Responde exactamente en este formato, sin texto adicional:\n"
    "RESPUESTA: <tu respuesta en 2 a 4 oraciones>\n"
    "ARTICULOS: <los artículos citados, separados por punto y coma, o NINGUNO>\n"
    "SUFICIENTE: <SI o NO, según si los extractos bastaban para responder>"
)

# Patrones flexibles: toleran negritas Markdown ("**RESPUESTA:**") o viñetas
# ("- ARTÍCULOS:") que suelen insertar modelos pequenos sin perder el contenido.
_ETIQUETA_INI = r"(?:^|\n)\s*(?:[-*•]\s*)?(?:\*{1,2}|_{1,2})?"
_ETIQUETA_FIN = r"(?:\*{1,2}|_{1,2})?\s*:\s*(?:\*{1,2}|_{1,2})?\s*"
_SIGUIENTE = (
    r"(?=\n\s*(?:[-*•]\s*)?(?:\*{1,2}|_{1,2})?"
    r"(?:RESPUESTA|ART[IÍ]CULOS?|SUFICIENTE)"
    r"(?:\*{1,2}|_{1,2})?\s*:|\Z)"
)

RE_CAMPO = {
    "respuesta": re.compile(
        rf"{_ETIQUETA_INI}RESPUESTA{_ETIQUETA_FIN}(.+?){_SIGUIENTE}",
        re.S | re.I,
    ),
    "articulos": re.compile(
        rf"{_ETIQUETA_INI}ART[IÍ]CULOS?{_ETIQUETA_FIN}(.+?){_SIGUIENTE}",
        re.S | re.I,
    ),
    "suficiente": re.compile(
        rf"{_ETIQUETA_INI}SUFICIENTE{_ETIQUETA_FIN}(\w+)",
        re.I,
    ),
}

# Patrones estrictos: miden apego literal al formato plano sin decoracion Markdown.
RE_CAMPO_ESTRICTO = {
    "respuesta": re.compile(
        r"^RESPUESTA:\s*(.+?)(?=\nART[IÍ]CULOS?:|\nSUFICIENTE:|\Z)",
        re.S,
    ),
    "articulos": re.compile(
        r"(?:^|\n)ART[IÍ]CULOS?:\s*(.+?)(?=\nRESPUESTA:|\nSUFICIENTE:|\Z)",
        re.S,
    ),
    "suficiente": re.compile(
        r"(?:^|\n)SUFICIENTE:\s*(SI|SÍ|NO)\b",
        re.I,
    ),
}

# Una unica sesion HTTP reutilizable evita abrir cientos de sockets nuevos en
# Windows (causa habitual de WinError 10048 al iterar sobre cientos de queries).
_SESION = requests.Session()

def _limpiar_campo(valor: str | None) -> str | None:
    """Elimina espacios y marcadores Markdown sobrantes en los bordes.

    Args:
        valor: Cadena capturada por la expresion regular.

    Returns:
        str | None: Texto limpio, o None si queda vacio.
    """
    if valor is None:
        return None
    limpio = valor.strip().strip("*_").strip()
    return limpio or None

def construir_prompt(pregunta: str, pasajes: list[dict]) -> str:
    """Arma el mensaje de usuario con los pasajes recuperados.

    Cada extracto se etiqueta con su articulo y su norma. Lo segundo es
    necesario: el corpus combina la ley base con la modificatoria, y sin la
    etiqueta el modelo no puede distinguir una disposicion permanente de una
    transitoria de la ley que la modifica.

    Args:
        pregunta: Consulta del usuario.
        pasajes: Pasajes recuperados, con `nombre_articulo`, `norma` y `texto`.

    Returns:
        str: Mensaje de usuario listo para el modelo.
    """
    bloques = [
        f"[Extracto {i}] {p['nombre_articulo']} (Ley N° {p['norma']})\n{p['texto']}"
        for i, p in enumerate(pasajes, 1)
    ]

    return (
        "EXTRACTOS DE LA LEY:\n\n"
        + "\n\n".join(bloques)
        + f"\n\nCONSULTA: {pregunta}"
    )


def parsear_respuesta(bruto: str) -> dict:
    """Extrae los campos estructurados de la salida del modelo.

    Args:
        bruto: Texto devuelto por el modelo.

    Returns:
        dict: Campos `respuesta`, `articulos`, `suficiente` y las banderas
            `formato_ok` (parseable con tolerancia a Markdown) y
            `formato_estricto_ok` (apego literal al formato pedido).
    """
    campos: dict[str, str | bool | None] = {}
    for nombre, patron in RE_CAMPO.items():
        m = patron.search(bruto)
        campos[nombre] = _limpiar_campo(m.group(1)) if m else None

    if isinstance(campos["suficiente"], str):
        suf = unicodedata.normalize("NFKD", campos["suficiente"].upper())
        suf = "".join(c for c in suf if not unicodedata.combining(c))
        if suf in ("SI", "NO"):
            campos["suficiente"] = suf

    campos["formato_ok"] = all(campos[c] is not None for c in RE_CAMPO)
    campos["formato_estricto_ok"] = all(
        patron.search(bruto.strip()) is not None
        for patron in RE_CAMPO_ESTRICTO.values()
    )

    # Si el modelo ignoro el formato, su prosa sigue siendo evaluable
    if not campos["respuesta"]:
        campos["respuesta"] = bruto.strip()

    return campos

def disponible(host: str = OLLAMA_HOST) -> bool:
    """Indica si el servidor de Ollama responde.

    Args:
        host: URL base del servidor.

    Returns:
        bool: True si el servidor esta accesible.
    """
    try:
        return _SESION.get(f"{host}/api/tags", timeout=3).ok
    except requests.RequestException:
        return False

def modelos_instalados(host: str = OLLAMA_HOST) -> set[str]:
    """Devuelve los modelos descargados en el servidor.

    Args:
        host: URL base del servidor.

    Returns:
        set[str]: Nombres de modelo tal como los reporta Ollama.
    """
    try:
        r = _SESION.get(f"{host}/api/tags", timeout=5)
        r.raise_for_status()
        return {m["name"] for m in r.json().get("models", [])}
    except requests.RequestException:
        return set()

def descargar_modelo(modelo: str, host: str = OLLAMA_HOST) -> bool:
    """Descarga un modelo de la VRAM/RAM de Ollama (`keep_alive: 0`).

    Evita que dos modelos compitan por memoria al pasar de un modelo al
    siguiente durante el barrido multi-modelo.

    Args:
        modelo: Nombre del modelo en Ollama.
        host: URL base del servidor.

    Returns:
        bool: True si Ollama confirmo la solicitud.
    """
    try:
        r = _SESION.post(
            f"{host}/api/chat",
            json={"model": modelo, "messages": [], "keep_alive": 0},
            timeout=15,
        )
        return r.ok
    except requests.RequestException:
        return False

def memoria_residente(modelo: str) -> float | None:
    """Consulta cuanta memoria ocupa un modelo ya cargado.

    Ollama corre como servidor aparte, de modo que la memoria del proceso de
    Python no la refleja. `ollama ps` informa el tamano residente real.

    Args:
        modelo: Nombre exacto del modelo en Ollama (p. ej. `llama3.2:3b`).

    Returns:
        float | None: Memoria en gigabytes, o None si no se pudo determinar.
    """
    try:
        salida = subprocess.run(
            ["ollama", "ps"], capture_output=True, text=True, timeout=10
        ).stdout
    except (FileNotFoundError, subprocess.SubprocessError):
        return None

    # Coincidencia exacta en la primera columna para no confundir llama3.2:1b
    # con llama3.2:3b (ambos comparten el prefijo antes de ":").
    objetivos = {modelo, f"{modelo}:latest"}
    for linea in salida.splitlines()[1:]:
        partes = linea.split()
        if not partes:
            continue
        if partes[0] in objetivos:
            m = re.search(r"([\d.]+)\s*(GB|MB)", linea)
            if m:
                valor = float(m.group(1))
                return round(valor if m.group(2) == "GB" else valor / 1024, 3)

    return None


def generar(
    modelo: str,
    pregunta: str,
    pasajes: list[dict],
    host: str = OLLAMA_HOST,
    timeout: int = 300,
    max_tokens: int = GEN_MAX_TOKENS,
) -> dict:
    """Genera una respuesta y mide su coste.

    Args:
        modelo: Nombre del modelo en Ollama.
        pregunta: Consulta del usuario.
        pasajes: Pasajes recuperados que entran al contexto.
        host: URL base del servidor de Ollama.
        timeout: Segundos maximos de espera.
        max_tokens: Limite de tokens de salida (`num_predict`).

    Returns:
        dict: Campos parseados, el texto bruto, `done_reason` y las medidas de
            coste (`latencia_s`, `load_duration_s`, `prompt_eval_duration_s`,
            `tokens_prompt`, `tokens_salida`, `tokens_por_s`). Si la llamada
            falla, incluye la clave `error`.
    """
    cuerpo = {
        "model": modelo,
        "messages": [
            {"role": "system", "content": SISTEMA},
            {"role": "user", "content": construir_prompt(pregunta, pasajes)},
        ],
        "stream": False,
        "options": {
            "temperature": GEN_TEMPERATURA,
            "num_predict": max_tokens,
            "seed": GEN_SEED,
        },
    }

    inicio = time.perf_counter()
    try:
        r = _SESION.post(f"{host}/api/chat", json=cuerpo, timeout=timeout)
        r.raise_for_status()
        datos = r.json()
    except requests.RequestException as e:
        return {
            "error": f"{type(e).__name__}: {e}",
            "latencia_s": round(time.perf_counter() - inicio, 3),
            "load_duration_s": None,
            "prompt_eval_duration_s": None,
            "tokens_prompt": 0,
            "tokens_salida": 0,
            "tokens_por_s": None,
            "done_reason": None,
            "formato_ok": False,
            "formato_estricto_ok": False,
            "respuesta": None,
            "articulos": None,
            "suficiente": None,
            "bruto": "",
        }

    latencia = time.perf_counter() - inicio
    bruto = datos.get("message", {}).get("content", "")

    tokens_salida = datos.get("eval_count", 0)
    dur_eval = datos.get("eval_duration", 0) / 1e9
    dur_carga = datos.get("load_duration", 0) / 1e9
    dur_prompt = datos.get("prompt_eval_duration", 0) / 1e9

    return {
        **parsear_respuesta(bruto),
        "bruto": bruto,
        "done_reason": datos.get("done_reason"),
        "latencia_s": round(latencia, 3),
        "load_duration_s": round(dur_carga, 3),
        "prompt_eval_duration_s": round(dur_prompt, 3),
        "tokens_prompt": datos.get("prompt_eval_count", 0),
        "tokens_salida": tokens_salida,
        "tokens_por_s": round(tokens_salida / dur_eval, 2) if dur_eval > 0 else None,
    }


if __name__ == "__main__":
    print(f"Ollama en {OLLAMA_HOST}: {'disponible' if disponible() else 'NO disponible'}")
    instalados = modelos_instalados()
    print(f"Modelos instalados: {sorted(instalados) if instalados else '(ninguno)'}")

    from config import MODELOS

    faltan = [m for _, m, _, _ in MODELOS if m not in instalados]
    if faltan:
        print("\nFaltan por descargar:")
        for m in faltan:
            print(f"  ollama pull {m}")