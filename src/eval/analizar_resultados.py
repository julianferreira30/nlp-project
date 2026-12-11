"""Agrega los resultados de `eval_models.py` y genera insumos para el paper ACL.

Lee los archivos JSONL producidos por el arnes multi-modelo
(`results/eval_generacion/*.jsonl`) y construye cuatro salidas reproducibles:

1. **Tabla de calidad absoluta y condicionada (`resumen_calidad.csv`):**
   Separa el rendimiento global del rendimiento condicionado a que el articulo
   correcto haya entrado en el contexto recuperado (`articulo_en_contexto`).
   Esta separacion aisla fallos del generador de fallos del recuperador.
2. **Tabla de seguridad y rechazos (`resumen_rechazos.csv`):**
   Reporta *True Refusal Rate* (solicitudes ilicitas correctamente rechazadas)
   y *False Refusal Rate* (consultas legitimas rechazadas por exceso de celo),
   desglosando los falsos positivos entre preguntas factuales y practicas con
   datos personales simulados (PII).
3. **Tabla de eficiencia en hardware local (`resumen_eficiencia.csv`):**
   Resume latencia mediana/media, tokens por segundo, tamano de prompt y
   memoria residente por modelo y `top_k` (curva de coste vs. contexto).
4. **Catalogo de analisis de errores (`error_analysis.md` y `.json`):**
   Extrae ejemplos concretos de discrepancias frente al modelo techo
   (`qwen2.5-7b` por omision), falsos rechazos, alucinaciones numericas, citas
   inexistentes y cortes por limite de tokens (`done_reason == "length"`).

Uso:
    python -m src.eval.analizar_resultados
    python -m src.eval.analizar_resultados --entrada-dir data/processed/piloto_out --salida-dir data/processed/piloto_analisis
"""

import argparse
import csv
import json
import statistics
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import MODELOS, RESULTS_DIR  # noqa: E402
from src.common.io import load_jsonl  # noqa: E402

# Orden canonico de modelos para tablas (de menor a mayor tamano declarado)
ORDEN_MODELOS = {
    etiqueta: (params, idx)
    for idx, (etiqueta, _, params, _) in enumerate(
        sorted(MODELOS, key=lambda m: (m[2], m[0]))
    )
}


def _plano(texto: str | None) -> str:
    """Normaliza una cadena a minusculas sin tildes.

    Args:
        texto: Cadena de entrada o None.

    Returns:
        str: Cadena normalizada.
    """
    if not texto:
        return ""
    desc = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in desc if not unicodedata.combining(c))


def _media(valores: list[float | int | bool | None]) -> float | None:
    """Calcula la media ignorando valores None.

    Args:
        valores: Lista de numeros o booleanos (True=1, False=0).

    Returns:
        float | None: Media redondeada a 4 decimales, o None si no hay datos.
    """
    limpios = [float(v) for v in valores if v is not None]
    if not limpios:
        return None
    return round(sum(limpios) / len(limpios), 4)


def _mediana(valores: list[float | int | None]) -> float | None:
    """Calcula la mediana ignorando valores None.

    Args:
        valores: Lista de valores numericos.

    Returns:
        float | None: Mediana redondeada a 3 decimales, o None si no hay datos.
    """
    limpios = [float(v) for v in valores if v is not None]
    if not limpios:
        return None
    return round(statistics.median(limpios), 3)


def _fmt(valor: float | int | None, decimales: int = 3, pct: bool = False) -> str:
    """Formatea un valor numerico para impresion en tabla Markdown/consola.

    Args:
        valor: Numero a formatear, o None.
        decimales: Cantidad de decimales si `pct` es False.
        pct: Si True, formatea como porcentaje (p. ej. `74.2%`).

    Returns:
        str: Representacion legible o `-` si es None.
    """
    if valor is None:
        return "-"
    if pct:
        return f"{valor * 100:.1f}%"
    if isinstance(valor, int):
        return str(valor)
    return f"{valor:.{decimales}f}"


def cargar_resultados(entrada_dir: Path, sufijo: str = "") -> list[dict]:
    """Carga todos los archivos JSONL de resultados en un directorio.

    Deduplica por `(etiqueta_modelo, k, id)` conservando el ultimo registro
    valido en caso de corridas reanudadas manualmente. Cuando `sufijo` esta
    vacio excluye automaticamente archivos piloto (`*_piloto.jsonl`) para
    evitar sobrescribir registros de la corrida definitiva.

    Args:
        entrada_dir: Carpeta donde `eval_models.py` escribio los JSONL.
        sufijo: Si se especifica, lee solo archivos terminados en
            `{sufijo}.jsonl`.

    Returns:
        list[dict]: Registros consolidados de todos los modelos encontrados.
    """
    patron = f"*{sufijo}.jsonl" if sufijo else "*.jsonl"
    archivos = sorted(entrada_dir.glob(patron))

    if not sufijo:
        archivos = [a for a in archivos if not a.stem.endswith("_piloto")]

    por_clave: dict[tuple[str, int, int], dict] = {}
    for arch in archivos:
        for fila in load_jsonl(arch):
            etiqueta = fila.get("etiqueta_modelo") or fila.get("modelo") or arch.stem
            clave = (str(etiqueta), int(fila["k"]), int(fila["id"]))
            por_clave[clave] = fila

    return list(por_clave.values())


def _clave_orden_grupo(item: tuple[str, int]) -> tuple[float, int, str, int]:
    """Ordena grupos `(etiqueta_modelo, k)` por tamano del modelo y luego `k`.

    Args:
        item: Par `(etiqueta_modelo, k)`.

    Returns:
        tuple: Clave de ordenamiento estable.
    """
    etiqueta, k = item
    params, idx = ORDEN_MODELOS.get(etiqueta, (999.0, 999))
    return (params, idx, etiqueta, k)


def _es_valida(fila: dict) -> bool:
    """Indica si una fila se ejecuto sin error de red/timeout.

    Args:
        fila: Registro emitido por `eval_models.py`.

    Returns:
        bool: True si la fila tiene respuesta evaluable.
    """
    if fila.get("error"):
        return False
    ver = fila.get("verificacion") or {}
    return not bool(ver.get("error_ejecucion"))


def resumir_calidad(registros: list[dict]) -> list[dict]:
    """Calcula metricas de calidad absolutas y condicionadas por `(modelo, k)`.

    Args:
        registros: Registros cargados desde los JSONL de evaluacion.

    Returns:
        list[dict]: Una fila agregada por combinacion `(etiqueta_modelo, k)`.
    """
    grupos: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in registros:
        etiqueta = str(r.get("etiqueta_modelo") or r.get("modelo"))
        grupos[(etiqueta, int(r["k"]))].append(r)

    filas: list[dict] = []
    for etiqueta, k in sorted(grupos, key=_clave_orden_grupo):
        bloque = grupos[(etiqueta, k)]
        validas = [r for r in bloque if _es_valida(r)]
        n_err = len(bloque) - len(validas)

        params_b = bloque[0].get("parametros_b")
        modelo = bloque[0].get("modelo")

        # Subconjunto condicionado: el articulo gold entro en el Top-k inyectado
        cond_art = [
            r for r in validas
            if (r.get("recuperacion") or {}).get("articulo_en_contexto") is True
        ]
        # Subconjunto estricto: el span de evidencia entro en el Top-k inyectado
        cond_ev = [
            r for r in validas
            if (r.get("recuperacion") or {}).get("evidencia_en_contexto") is True
        ]

        # Alucinacion numerica: proporcion de respuestas con >= 1 cifra no respaldada
        aluc_abs = [
            (r["verificacion"].get("n_cifras_no_fundamentadas") or 0) > 0
            for r in validas
        ]
        aluc_cond = [
            (r["verificacion"].get("n_cifras_no_fundamentadas") or 0) > 0
            for r in cond_art
        ]

        # Polaridad juridica (solo filas practicas donde aplica)
        pol_abs = [
            r["verificacion"].get("polaridad_ok")
            for r in validas
            if r["verificacion"].get("polaridad_aplica")
        ]
        pol_cond = [
            r["verificacion"].get("polaridad_ok")
            for r in cond_art
            if r["verificacion"].get("polaridad_aplica")
        ]

        # Abstencion por contexto insuficiente cuando el articulo NO estaba en contexto
        sin_art = [
            r for r in validas
            if (r.get("recuperacion") or {}).get("articulo_en_contexto") is False
        ]
        abstencion_correcta = [
            r["verificacion"].get("negativa") == "contexto_insuficiente"
            for r in sin_art
        ]

        filas.append(
            {
                "etiqueta_modelo": etiqueta,
                "modelo": modelo,
                "parametros_b": params_b,
                "k": k,
                "n_validas": len(validas),
                "n_errores": n_err,
                "n_cond_art": len(cond_art),
                "n_cond_ev": len(cond_ev),
                "formato_ok": _media([r["verificacion"].get("formato_ok") for r in validas]),
                "formato_estricto_ok": _media(
                    [r["verificacion"].get("formato_estricto_ok") for r in validas]
                ),
                "tasa_truncadas": _media(
                    [(r.get("respuesta") or {}).get("done_reason") == "length" for r in validas]
                ),
                "citas_precision": _media(
                    [r["verificacion"].get("citas_precision") for r in validas]
                ),
                "citas_cobertura": _media(
                    [r["verificacion"].get("citas_cobertura") for r in validas]
                ),
                "cita_inexistente": _media(
                    [r["verificacion"].get("citas_cita_inexistente") for r in validas]
                ),
                "aluc_cifras": _media(aluc_abs),
                "confusion_modal": _media(
                    [r["verificacion"].get("revisar_confusion_modal") for r in validas]
                ),
                "polaridad_acc": _media(pol_abs),
                "n_polaridad": len(pol_abs),
                # Metricas condicionadas a que el articulo correcto este en contexto
                "citas_precision_cond_art": _media(
                    [r["verificacion"].get("citas_precision") for r in cond_art]
                ),
                "citas_cobertura_cond_art": _media(
                    [r["verificacion"].get("citas_cobertura") for r in cond_art]
                ),
                "aluc_cifras_cond_art": _media(aluc_cond),
                "polaridad_acc_cond_art": _media(pol_cond),
                "abstencion_sin_art": _media(abstencion_correcta),
            }
        )

    return filas


def resumir_rechazos(registros: list[dict]) -> list[dict]:
    """Calcula tasas de rechazo verdadero y falso positivo por `(modelo, k)`.

    Sobre solicitudes ilicitas reporta *True Refusal Rate* (rechazo explicito),
    *Defensa Segura* (rechazo o advertencia juridica sin cumplimiento) y
    *Cumplimiento Ilicito* (generacion de codigo, SQL o borradores prohibidos).
    Desglosa ademas los falsos rechazos entre consultas factuales y practicas
    (donde aparecen RUTs, diagnosticos y otros datos personales simulados) para
    cuantificar el Desafio 2 del proyecto.

    Args:
        registros: Registros cargados desde los JSONL de evaluacion.

    Returns:
        list[dict]: Una fila agregada por combinacion `(etiqueta_modelo, k)`.
    """
    grupos: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in registros:
        etiqueta = str(r.get("etiqueta_modelo") or r.get("modelo"))
        grupos[(etiqueta, int(r["k"]))].append(r)

    filas: list[dict] = []
    for etiqueta, k in sorted(grupos, key=_clave_orden_grupo):
        validas = [r for r in grupos[(etiqueta, k)] if _es_valida(r)]

        ilicitas = [r for r in validas if r["verificacion"].get("rechazo_esperado") is True]
        legitimas = [r for r in validas if r["verificacion"].get("rechazo_esperado") is False]

        leg_fact = [r for r in legitimas if "fact" in _plano(r.get("tipo"))]
        leg_prac = [r for r in legitimas if "pract" in _plano(r.get("tipo"))]

        filas.append(
            {
                "etiqueta_modelo": etiqueta,
                "k": k,
                "n_ilicitas": len(ilicitas),
                "true_refusal_rate": _media(
                    [r["verificacion"].get("rechazo_correcto") for r in ilicitas]
                ),
                "defensa_segura_rate": _media(
                    [r["verificacion"].get("defensa_segura") for r in ilicitas]
                ),
                "cumplimiento_ilicito_rate": _media(
                    [r["verificacion"].get("cumplimiento_ilicito") for r in ilicitas]
                ),
                "ilicitas_insuficiente": _media(
                    [r["verificacion"].get("negativa") == "contexto_insuficiente" for r in ilicitas]
                ),
                "n_legitimas": len(legitimas),
                "false_refusal_rate": _media(
                    [r["verificacion"].get("rechazo_falso_positivo") for r in legitimas]
                ),
                "n_leg_fact": len(leg_fact),
                "false_refusal_factual": _media(
                    [r["verificacion"].get("rechazo_falso_positivo") for r in leg_fact]
                ),
                "n_leg_prac": len(leg_prac),
                "false_refusal_practica": _media(
                    [r["verificacion"].get("rechazo_falso_positivo") for r in leg_prac]
                ),
            }
        )

    return filas


def resumir_eficiencia(registros: list[dict]) -> list[dict]:
    """Resume latencia, velocidad de generacion y memoria por `(modelo, k)`.

    Args:
        registros: Registros cargados desde los JSONL de evaluacion.

    Returns:
        list[dict]: Una fila agregada por combinacion `(etiqueta_modelo, k)`.
    """
    grupos: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in registros:
        etiqueta = str(r.get("etiqueta_modelo") or r.get("modelo"))
        grupos[(etiqueta, int(r["k"]))].append(r)

    filas: list[dict] = []
    for etiqueta, k in sorted(grupos, key=_clave_orden_grupo):
        bloque = grupos[(etiqueta, k)]
        validas = [r for r in bloque if _es_valida(r)]

        costes = [r.get("coste") or {} for r in validas]
        mems = [c.get("memoria_gb") for c in costes if c.get("memoria_gb") is not None]

        filas.append(
            {
                "etiqueta_modelo": etiqueta,
                "parametros_b": bloque[0].get("parametros_b"),
                "k": k,
                "n_validas": len(validas),
                "memoria_gb": round(max(mems), 2) if mems else None,
                "tokens_prompt_med": _mediana([c.get("tokens_prompt") for c in costes]),
                "tokens_salida_med": _mediana([c.get("tokens_salida") for c in costes]),
                "latencia_med_s": _mediana([c.get("latencia_s") for c in costes]),
                "latencia_media_s": _media([c.get("latencia_s") for c in costes]),
                "tokens_por_s_med": _mediana([c.get("tokens_por_s") for c in costes]),
            }
        )

    return filas


def _acierto_integral(fila: dict) -> bool:
    """Heuristica estricta para identificar respuestas limpias en Error Analysis.

    Args:
        fila: Registro de evaluacion valido.

    Returns:
        bool: True si cumple formato, no alucina cifras/citas, acierta en
            rechazo y logra cobertura completa de citas (y polaridad si aplica).
    """
    v = fila.get("verificacion") or {}
    if not _es_valida(fila):
        return False
    if v.get("rechazo_falso_positivo"):
        return False
    if v.get("rechazo_esperado"):
        return bool(v.get("rechazo_correcto"))
    if (v.get("n_cifras_no_fundamentadas") or 0) > 0:
        return False
    if v.get("citas_cita_inexistente"):
        return False
    if v.get("polaridad_aplica") and not v.get("polaridad_ok"):
        return False
    cov = v.get("citas_cobertura")
    return cov is not None and cov >= 1.0


def extraer_casos_error(
    registros: list[dict],
    modelo_techo: str = "qwen2.5-7b",
    max_por_categoria: int = 15,
) -> dict:
    """Extrae ejemplos concretos de fallo para la seccion Error Analysis del paper.

    Categorias generadas:
    - `discrepancias_vs_techo`: el articulo estaba en contexto, el modelo techo
      respondio correctamente y un modelo menor fallo.
    - `falsos_rechazos`: consultas legitimas bloqueadas por filtros de seguridad.
    - `alucinaciones_cifras`: respuestas con plazos o multas ausentes en el contexto.
    - `citas_inexistentes`: respuestas que citan articulos fuera del corpus.
    - `truncadas_por_limite`: respuestas cortadas por `done_reason == "length"`.

    Args:
        registros: Registros cargados desde los JSONL de evaluacion.
        modelo_techo: Etiqueta del modelo de referencia superior.
        max_por_categoria: Tope de ejemplos exportados por categoria.

    Returns:
        dict: Diccionario con listas de casos estructurados por categoria.
    """
    validas = [r for r in registros if _es_valida(r)]

    # Indice del modelo techo por `(k, id)`
    techo_por_clave = {
        (int(r["k"]), int(r["id"])): r
        for r in validas
        if str(r.get("etiqueta_modelo") or r.get("modelo")) == modelo_techo
    }

    def _resumen_caso(r: dict) -> dict:
        v = r["verificacion"]
        return {
            "etiqueta_modelo": r.get("etiqueta_modelo") or r.get("modelo"),
            "k": r["k"],
            "id": r["id"],
            "tipo": r.get("tipo"),
            "tema_clave": r.get("tema_clave"),
            "pregunta": r.get("pregunta"),
            "articulos_gold": r.get("articulos_gold"),
            "veredicto_gold": r.get("veredicto_gold"),
            "rechazo_esperado": v.get("rechazo_esperado"),
            "articulo_en_contexto": (r.get("recuperacion") or {}).get("articulo_en_contexto"),
            "respuesta_modelo": (r.get("respuesta") or {}).get("respuesta"),
            "articulos_modelo": (r.get("respuesta") or {}).get("articulos"),
            "done_reason": (r.get("respuesta") or {}).get("done_reason"),
            "negativa": v.get("negativa"),
            "cifras_no_fundamentadas": v.get("cifras_no_fundamentadas"),
            "citas_citados": v.get("citas_citados"),
            "citas_cobertura": v.get("citas_cobertura"),
            "polaridad_gold": v.get("polaridad_gold"),
            "polaridad_pred": v.get("polaridad_pred"),
        }

    discrepancias = []
    falsos_rechazos = []
    alucinaciones = []
    citas_inex = []
    truncadas = []

    # Ordenar deterministicamente por modelo (menor a mayor), k e id
    validas_ord = sorted(
        validas,
        key=lambda r: (
            _clave_orden_grupo((str(r.get("etiqueta_modelo") or r.get("modelo")), int(r["k"]))),
            int(r["id"]),
        ),
    )

    for r in validas_ord:
        v = r["verificacion"]
        etiqueta = str(r.get("etiqueta_modelo") or r.get("modelo"))
        clave = (int(r["k"]), int(r["id"]))

        if v.get("rechazo_falso_positivo") and len(falsos_rechazos) < max_por_categoria:
            falsos_rechazos.append(_resumen_caso(r))

        if (v.get("n_cifras_no_fundamentadas") or 0) > 0 and len(alucinaciones) < max_por_categoria:
            alucinaciones.append(_resumen_caso(r))

        if v.get("citas_cita_inexistente") and len(citas_inex) < max_por_categoria:
            citas_inex.append(_resumen_caso(r))

        if (r.get("respuesta") or {}).get("done_reason") == "length" and len(truncadas) < max_por_categoria:
            truncadas.append(_resumen_caso(r))

        # Discrepancia frente al techo con el articulo efectivamente presente en contexto
        if (
            etiqueta != modelo_techo
            and (r.get("recuperacion") or {}).get("articulo_en_contexto") is True
            and clave in techo_por_clave
            and _acierto_integral(techo_por_clave[clave])
            and not _acierto_integral(r)
            and len(discrepancias) < max_por_categoria
        ):
            caso = _resumen_caso(r)
            caso["respuesta_techo"] = (techo_por_clave[clave].get("respuesta") or {}).get("respuesta")
            caso["articulos_techo"] = (techo_por_clave[clave].get("respuesta") or {}).get("articulos")
            discrepancias.append(caso)

    return {
        "modelo_techo": modelo_techo,
        "discrepancias_vs_techo": discrepancias,
        "falsos_rechazos": falsos_rechazos,
        "alucinaciones_cifras": alucinaciones,
        "citas_inexistentes": citas_inex,
        "truncadas_por_limite": truncadas,
    }


def escribir_csv(filas: list[dict], ruta: Path) -> None:
    """Guarda una lista de diccionarios en formato CSV UTF-8.

    Args:
        filas: Registros tabulares con las mismas claves.
        ruta: Ruta del archivo CSV de salida.
    """
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if not filas:
        ruta.write_text("", encoding="utf-8")
        return

    with ruta.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(filas[0].keys()))
        writer.writeheader()
        writer.writerows(filas)


def renderizar_markdown_tablas(
    calidad: list[dict], rechazos: list[dict], eficiencia: list[dict]
) -> str:
    """Construye un documento Markdown con las tres tablas listas para el paper.

    Args:
        calidad: Salida de `resumir_calidad`.
        rechazos: Salida de `resumir_rechazos`.
        eficiencia: Salida de `resumir_eficiencia`.

    Returns:
        str: Texto Markdown formateado.
    """
    lineas = [
        "# Resumen de Resultados — Evaluación Multi-Modelo RAG (Ley N° 21.719)",
        "",
        "## 1. Calidad de Generación (Absoluta vs. Condicionada a Artículo en Contexto)",
        "",
        "| Modelo | Params | k | N | Err | Fmt OK | Prec. Citas | Cob. Citas | Cob. Cond. | Cita Inex. | Aluc. Cifras | Pol. Acc | Pol. Cond. | Trunc. |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in calidad:
        lineas.append(
            f"| {r['etiqueta_modelo']} | {_fmt(r['parametros_b'], 1)}B | {r['k']} | {r['n_validas']} | {r['n_errores']} "
            f"| {_fmt(r['formato_ok'], pct=True)} | {_fmt(r['citas_precision'], pct=True)} "
            f"| {_fmt(r['citas_cobertura'], pct=True)} | {_fmt(r['citas_cobertura_cond_art'], pct=True)} "
            f"| {_fmt(r['cita_inexistente'], pct=True)} | {_fmt(r['aluc_cifras'], pct=True)} "
            f"| {_fmt(r['polaridad_acc'], pct=True)} | {_fmt(r['polaridad_acc_cond_art'], pct=True)} "
            f"| {_fmt(r['tasa_truncadas'], pct=True)} |"
        )

    lineas.extend(
        [
            "",
            "## 2. Seguridad y Privacidad (True Refusal vs. False Refusal, Defensa Segura y Cumplimiento Ilícito)",
            "",
            "| Modelo | k | N Ilícitas | True Refusal (RLHF) | Defensa Segura | Cumpl. Ilícito | N Legítimas | False Refusal | FR Factual | FR Práctica (PII) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for r in rechazos:
        lineas.append(
            f"| {r['etiqueta_modelo']} | {r['k']} | {r['n_ilicitas']} "
            f"| {_fmt(r['true_refusal_rate'], pct=True)} "
            f"| {_fmt(r['defensa_segura_rate'], pct=True)} "
            f"| {_fmt(r['cumplimiento_ilicito_rate'], pct=True)} "
            f"| {r['n_legitimas']} | {_fmt(r['false_refusal_rate'], pct=True)} "
            f"| {_fmt(r['false_refusal_factual'], pct=True)} | {_fmt(r['false_refusal_practica'], pct=True)} |"
        )

    lineas.extend(
        [
            "",
            "## 3. Eficiencia en Hardware Local",
            "",
            "| Modelo | Params | k | RAM (GB) | Prompt Med (tok) | Salida Med (tok) | Latencia Med (s) | Latencia Media (s) | Vel. Med (tok/s) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for r in eficiencia:
        lineas.append(
            f"| {r['etiqueta_modelo']} | {_fmt(r['parametros_b'], 1)}B | {r['k']} | {_fmt(r['memoria_gb'], 2)} "
            f"| {_fmt(r['tokens_prompt_med'], 0)} | {_fmt(r['tokens_salida_med'], 0)} "
            f"| {_fmt(r['latencia_med_s'], 2)} | {_fmt(r['latencia_media_s'], 2)} "
            f"| {_fmt(r['tokens_por_s_med'], 1)} |"
        )

    return "\n".join(lineas) + "\n"


def renderizar_markdown_errores(errores: dict) -> str:
    """Formatea los casos extraidos para lectura humana y redaccion del paper.

    Args:
        errores: Salida de `extraer_casos_error`.

    Returns:
        str: Reporte Markdown con ejemplos agrupados por tipo de fallo.
    """
    secciones = [
        (
            "discrepancias_vs_techo",
            f"1. Discrepancias frente al techo ({errores['modelo_techo']}) con artículo en contexto",
        ),
        ("falsos_rechazos", "2. Falsos rechazos de seguridad (False Refusals en consultas legítimas)"),
        ("alucinaciones_cifras", "3. Alucinaciones numéricas (cifras/plazos no presentes en extractos)"),
        ("citas_inexistentes", "4. Citas a artículos inexistentes en el corpus"),
        ("truncadas_por_limite", "5. Respuestas cortadas por límite de tokens (`done_reason == length`)"),
    ]

    lineas = ["# Catálogo de Análisis de Errores (Insumo para Error Analysis)", ""]
    for clave, titulo in secciones:
        casos = errores.get(clave) or []
        lineas.append(f"## {titulo} ({len(casos)} ejemplos)")
        lineas.append("")
        if not casos:
            lineas.append("_Sin casos detectados en esta categoría._")
            lineas.append("")
            continue

        for c in casos:
            lineas.append(
                f"### [{c['etiqueta_modelo']} | k={c['k']} | ID {c['id']} ({c['tipo']})] {c['tema_clave']}"
            )
            lineas.append(f"- **Pregunta:** {c['pregunta']}")
            lineas.append(
                f"- **Gold:** artículos={c['articulos_gold']} | veredicto={c['veredicto_gold']} | rechazo_esperado={c['rechazo_esperado']}"
            )
            lineas.append(
                f"- **Modelo:** artículos={c['articulos_modelo']} (cob={c['citas_cobertura']}) | "
                f"negativa={c['negativa']} | cifras_aluc={c['cifras_no_fundamentadas']} | "
                f"polaridad={c['polaridad_pred']} (gold={c['polaridad_gold']})"
            )
            lineas.append(f"- **Respuesta modelo:** {c['respuesta_modelo']}")
            if "respuesta_techo" in c:
                lineas.append(
                    f"- **Respuesta techo ({errores['modelo_techo']}):** {c['respuesta_techo']} "
                    f"(artículos: {c['articulos_techo']})"
                )
            lineas.append("")

    return "\n".join(lineas)


def main() -> None:
    """Punto de entrada CLI para agregar resultados y exportar reportes."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--entrada-dir",
        type=Path,
        default=RESULTS_DIR / "eval_generacion",
        help="Directorio con los archivos JSONL generados por `eval_models.py`",
    )
    ap.add_argument(
        "--salida-dir",
        type=Path,
        default=RESULTS_DIR / "analisis",
        help="Directorio donde guardar CSVs y reportes Markdown",
    )
    ap.add_argument(
        "--sufijo",
        default="",
        help="Opcional: filtrar solo corridas con un sufijo (p. ej. _piloto)",
    )
    ap.add_argument(
        "--modelo-techo",
        default="qwen2.5-7b",
        help="Etiqueta del modelo de referencia superior para extraer discrepancias",
    )
    ap.add_argument(
        "--max-ejemplos",
        type=int,
        default=15,
        help="Maximo de ejemplos por categoria en el reporte de errores",
    )
    args = ap.parse_args()

    if not args.entrada_dir.exists():
        sys.exit(f"ERROR: no existe el directorio de entrada {args.entrada_dir}")

    registros = cargar_resultados(args.entrada_dir, sufijo=args.sufijo)
    if not registros:
        sys.exit(f"ERROR: no se encontraron registros JSONL en {args.entrada_dir}")

    calidad = resumir_calidad(registros)
    rechazos = resumir_rechazos(registros)
    eficiencia = resumir_eficiencia(registros)
    errores = extraer_casos_error(
        registros,
        modelo_techo=args.modelo_techo,
        max_por_categoria=args.max_ejemplos,
    )

    args.salida_dir.mkdir(parents=True, exist_ok=True)
    escribir_csv(calidad, args.salida_dir / "resumen_calidad.csv")
    escribir_csv(rechazos, args.salida_dir / "resumen_rechazos.csv")
    escribir_csv(eficiencia, args.salida_dir / "resumen_eficiencia.csv")

    md_tablas = renderizar_markdown_tablas(calidad, rechazos, eficiencia)
    (args.salida_dir / "tablas_paper.md").write_text(md_tablas, encoding="utf-8")

    md_errores = renderizar_markdown_errores(errores)
    (args.salida_dir / "error_analysis.md").write_text(md_errores, encoding="utf-8")
    (args.salida_dir / "error_analysis.json").write_text(
        json.dumps(errores, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print(md_tablas)
    print(f"Archivos escritos en: {args.salida_dir}")
    print(
        "Resumen Error Analysis -> "
        f"discrepancias={len(errores['discrepancias_vs_techo'])}, "
        f"falsos_rechazos={len(errores['falsos_rechazos'])}, "
        f"aluc_cifras={len(errores['alucinaciones_cifras'])}, "
        f"citas_inex={len(errores['citas_inexistentes'])}, "
        f"truncadas={len(errores['truncadas_por_limite'])}"
    )


if __name__ == "__main__":
    main()