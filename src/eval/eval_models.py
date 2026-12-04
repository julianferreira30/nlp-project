"""Arnes multi-modelo reanudable para evaluar generadores locales en Ollama.

Recorre `modelos x top_k x preguntas` consumiendo pasajes precalculados con
`bge-m3` (`src/rag/precalcular_pasajes.py`). Esta separacion garantiza tres
propiedades metodologicas clave para el paper:

1. **Cero contencion de VRAM:** PyTorch nunca se carga durante la corrida de
   Ollama, de modo que toda la memoria de GPU queda disponible para el LLM.
2. **Aislamiento de carga y limpieza entre modelos:** El bucle externo itera
   por modelo, ejecuta un *warmup* corto antes de cronometrar, registra la
   memoria residente con `ollama ps` y descarga el modelo (`keep_alive: 0`)
   al terminar.
3. **Reanudacion limpia y sin duplicados:** Se escribe un archivo JSONL por
   modelo (`results/eval_generacion/<etiqueta>.jsonl`) con *flush* inmediato
   tras cada pregunta. Al reanudar una corrida interrumpida, conserva solo las
   filas exitosas (sin `error`) y reintenta automaticamente las fallidas.

Uso:
    python -m src.eval.eval_models
    python -m src.eval.eval_models --modelos llama3.2-1b --ks 3 --limite 5 --sufijo _piloto
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import (  
    CORPUS_FILE,
    DATASET_132_FILE,
    GEN_MAX_TOKENS,
    GEN_TOP_K_BARRIDO,
    MODELOS,
    OLLAMA_HOST,
    PASAJES_132_FILE,
    RESULTS_DIR,
)
from src.common.io import load_jsonl, save_jsonl  
from src.eval.verificadores import verificar  
from src.rag.generar import (  
    descargar_modelo,
    disponible,
    generar,
    memoria_residente,
    modelos_instalados,
)

def resolver_modelos(
    solicitados: list[str] | None,
) -> list[tuple[str, str, float, str]]:
    """Resuelve etiquetas o nombres de Ollama contra el pool de `config.MODELOS`.

    Permite especificar tanto la etiqueta corta (`llama3.2-3b`) como el nombre
    exacto de Ollama (`llama3.2:3b`), o un modelo externo ad-hoc para pruebas.

    Args:
        solicitados: Lista de etiquetas/nombres pedidos por CLI, o None para
            evaluar los 7 modelos configurados.

    Returns:
        list[tuple[str, str, float, str]]: Tuplas `(etiqueta, nombre_ollama,
            parametros_b, nota)`.
    """
    if not solicitados:
        return list(MODELOS)

    por_etiqueta = {m[0]: m for m in MODELOS}
    por_ollama = {m[1]: m for m in MODELOS}

    elegidos: list[tuple[str, str, float, str]] = []
    vistos: set[str] = set()
    for item in solicitados:
        tupla = por_etiqueta.get(item) or por_ollama.get(item)
        if tupla is None:
            etiqueta = item.replace(":", "-").replace("/", "_")
            tupla = (etiqueta, item, 0.0, "modelo externo")
        if tupla[1] not in vistos:
            vistos.add(tupla[1])
            elegidos.append(tupla)

    return elegidos

def cargar_estado_reanudacion(
    ruta_salida: Path, reintentar_errores: bool = True
) -> set[tuple[int, int]]:
    """Carga las claves `(k, id)` ya completadas y depura filas fallidas previas.

    Si existen filas con `error` y `reintentar_errores` es True, reescribe el
    archivo conservando unicamente las exitosas para evitar duplicados cuando
    esas preguntas vuelvan a ejecutarse.

    Args:
        ruta_salida: Archivo JSONL correspondiente al modelo actual.
        reintentar_errores: Si True, descarta filas previas con `error` para
            volver a correrlas.

    Returns:
        set[tuple[int, int]]: Pares `(k, id)` ya completos que deben omitirse.
    """
    if not ruta_salida.exists():
        return set()

    previos = load_jsonl(ruta_salida)
    exitosos: list[dict] = []
    vistos: set[tuple[int, int]] = set()
    descartados = 0

    for fila in previos:
        clave = (int(fila["k"]), int(fila["id"]))
        tiene_error = bool(fila.get("error")) or bool(
            (fila.get("verificacion") or {}).get("error_ejecucion")
        )
        if tiene_error and reintentar_errores:
            descartados += 1
            continue
        if clave in vistos:
            descartados += 1
            continue
        vistos.add(clave)
        exitosos.append(fila)

    if descartados > 0:
        save_jsonl(exitosos, ruta_salida)

    return vistos

def hacer_warmup(modelo: str, host: str, timeout: int) -> float | None:
    """Carga el modelo en VRAM con una generacion minima antes de cronometrar.

    Sin warmup, la primera pregunta de cada modelo absorbe el tiempo de carga
    desde disco (`load_duration_s`), sesgando la distribucion de latencia.

    Args:
        modelo: Nombre del modelo en Ollama.
        host: URL base del servidor.
        timeout: Tiempo maximo de espera en segundos.

    Returns:
        float | None: Segundos que tomo la carga inicial, o None si fallo.
    """
    pasaje_dummy = [
        {
            "nombre_articulo": "Artículo 1",
            "norma": "19.628",
            "texto": "La presente ley regula el tratamiento de datos personales.",
        }
    ]
    res = generar(
        modelo=modelo,
        pregunta="¿Qué regula esta ley?",
        pasajes=pasaje_dummy,
        host=host,
        timeout=timeout,
        max_tokens=16,
    )
    if res.get("error"):
        return None
    return res.get("load_duration_s")

def barra_progreso(actual: int, total: int, elapsed: float, ancho: int = 24) -> str:
    """Formatea una barra de progreso compacta en una sola linea.

    Args:
        actual: Numero de iteraciones completadas.
        total: Total de iteraciones planificadas.
        elapsed: Segundos transcurridos desde el inicio del bloque.
        ancho: Numero de caracteres de la barra.

    Returns:
        str: Cadena lista para imprimir con `\\r`.
    """
    ratio = actual / max(total, 1)
    lleno = int(ancho * ratio)
    bar = "#" * lleno + "-" * (ancho - lleno)
    return f"[{bar}] {actual}/{total} ({ratio * 100:5.1f}%) | {elapsed:6.1f}s"

def evaluar_modelo(
    tupla_modelo: tuple[str, str, float, str],
    registros: list[dict],
    pasajes_por_id: dict[int, dict],
    ks: list[int],
    validos: set[str],
    ruta_salida: Path,
    host: str = OLLAMA_HOST,
    max_tokens: int = GEN_MAX_TOKENS,
    timeout: int = 300,
    con_warmup: bool = True,
    descargar_al_final: bool = True,
    reintentar_errores: bool = True,
) -> dict:
    """Ejecuta el barrido `ks x registros` para un modelo y guarda en JSONL.

    Args:
        tupla_modelo: `(etiqueta, modelo_ollama, parametros_b, nota)`.
        registros: Filas del dataset a evaluar.
        pasajes_por_id: Mapa `id -> registro de pasajes_132.jsonl`.
        ks: Cortes de `top_k` a barrer (p. ej. `[3, 5, 10]`).
        validos: Identificadores de articulos vigentes del corpus.
        ruta_salida: Archivo JSONL de salida para este modelo.
        host: URL base de Ollama.
        max_tokens: Limite de tokens de salida (`num_predict`).
        timeout: Timeout por llamada en segundos.
        con_warmup: Si se realiza una llamada de calentamiento previa.
        descargar_al_final: Si se libera el modelo de VRAM al terminar.
        reintentar_errores: Si se reejecutan filas previas fallidas.

    Returns:
        dict: Resumen de ejecucion (nuevas, omitidas, errores, tiempo y RAM).
    """
    etiqueta, modelo_ollama, params_b, _ = tupla_modelo
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)

    completadas = cargar_estado_reanudacion(ruta_salida, reintentar_errores)

    tareas = [
        (k, reg)
        for k in ks
        for reg in registros
        if (k, int(reg["id"])) not in completadas
    ]

    total_plan = len(ks) * len(registros)
    omitidas = total_plan - len(tareas)

    print(f"\n{'=' * 70}")
    print(f"Modelo: {modelo_ollama} ({etiqueta}, {params_b}B) | ks={ks}")
    print(f"Salida: {ruta_salida}")
    print(f"Tareas: {len(tareas)} pendientes, {omitidas} ya completadas")
    print("=" * 70)

    if not tareas:
        return {
            "modelo": modelo_ollama,
            "nuevas": 0,
            "omitidas": omitidas,
            "errores": 0,
            "tiempo_s": 0.0,
            "memoria_gb": None,
        }

    if con_warmup:
        carga_s = hacer_warmup(modelo_ollama, host, timeout)
        print(f"Warmup listo (carga en VRAM: {carga_s}s)")

    mem_gb = memoria_residente(modelo_ollama)
    print(f"Memoria residente (`ollama ps`): {mem_gb} GB")

    inicio = time.perf_counter()
    n_errores = 0

    with ruta_salida.open("a", encoding="utf-8") as f:
        for idx, (k, reg) in enumerate(tareas, start=1):
            qid = int(reg["id"])
            reg_pas = pasajes_por_id[qid]
            pasajes_k = reg_pas["pasajes"][:k]
            arts_gold = reg.get("articulos") or []

            # Si se pidio un `k` no precalculado en `articulo_en_contexto`,
            # se calcula al vuelo sobre los pasajes recortados.
            art_en_ctx = reg_pas["articulo_en_contexto"].get(str(k))
            if art_en_ctx is None and arts_gold:
                art_en_ctx = any(p["articulo"] in set(arts_gold) for p in pasajes_k)
            ev_en_ctx = reg_pas["evidencia_en_contexto"].get(str(k))

            resp = generar(
                modelo=modelo_ollama,
                pregunta=reg["pregunta"],
                pasajes=pasajes_k,
                host=host,
                timeout=timeout,
                max_tokens=max_tokens,
            )
            ver = verificar(resp, reg, pasajes_k, validos)

            if resp.get("error"):
                n_errores += 1

            # Se guardan solo los metadatos de los pasajes (sin repetir su
            # texto completo 21 veces en results/; el texto vive en pasajes_132.jsonl).
            fila = {
                "id": qid,
                "modelo": modelo_ollama,
                "etiqueta_modelo": etiqueta,
                "parametros_b": params_b,
                "k": k,
                "tipo": reg.get("tipo"),
                "tema_clave": reg.get("tema_clave"),
                "pregunta": reg["pregunta"],
                "veredicto_gold": reg.get("veredicto"),
                "articulos_gold": arts_gold,
                "rechazo_esperado": reg.get("rechazo_esperado"),
                "recuperacion": {
                    "articulo_en_contexto": art_en_ctx,
                    "evidencia_en_contexto": ev_en_ctx,
                    "pasajes": [
                        {
                            "id": p["id"],
                            "articulo": p["articulo"],
                            "norma": p["norma"],
                            "nombre_articulo": p["nombre_articulo"],
                            "score": p["score"],
                        }
                        for p in pasajes_k
                    ],
                },
                "respuesta_raw": resp.get("bruto"),
                "respuesta": {
                    "respuesta": resp.get("respuesta"),
                    "articulos": resp.get("articulos"),
                    "suficiente": resp.get("suficiente"),
                    "formato_ok": resp.get("formato_ok"),
                    "formato_estricto_ok": resp.get("formato_estricto_ok"),
                    "done_reason": resp.get("done_reason"),
                },
                "coste": {
                    "latencia_s": resp.get("latencia_s"),
                    "load_duration_s": resp.get("load_duration_s"),
                    "prompt_eval_duration_s": resp.get("prompt_eval_duration_s"),
                    "tokens_prompt": resp.get("tokens_prompt"),
                    "tokens_salida": resp.get("tokens_salida"),
                    "tokens_por_s": resp.get("tokens_por_s"),
                    "memoria_gb": mem_gb,
                },
                "verificacion": ver,
                "error": resp.get("error"),
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }

            f.write(json.dumps(fila, ensure_ascii=False) + "\n")
            f.flush()

            elapsed = time.perf_counter() - inicio
            print(
                f"\r{barra_progreso(idx, len(tareas), elapsed)} | k={k:<2d} id={qid:<4d} err={n_errores}",
                end="",
                flush=True,
            )

    tiempo_total = round(time.perf_counter() - inicio, 2)
    print(f"\nTerminado {etiqueta}: {len(tareas)} nuevas, {n_errores} errores en {tiempo_total}s")

    if descargar_al_final:
        descargar_modelo(modelo_ollama, host=host)

    return {
        "modelo": modelo_ollama,
        "nuevas": len(tareas),
        "omitidas": omitidas,
        "errores": n_errores,
        "tiempo_s": tiempo_total,
        "memoria_gb": mem_gb,
    }

def main() -> None:
    """Punto de entrada CLI del arnes multi-modelo."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--dataset",
        type=Path,
        default=DATASET_132_FILE,
        help="Dataset JSONL con preguntas y referencias gold",
    )
    ap.add_argument(
        "--pasajes",
        type=Path,
        default=PASAJES_132_FILE,
        help="Pasajes Top-k precalculados por `src.rag.precalcular_pasajes`",
    )
    ap.add_argument(
        "--modelos",
        nargs="+",
        default=None,
        help="Etiquetas o nombres Ollama a evaluar (por omision, los 7 de config.MODELOS)",
    )
    ap.add_argument(
        "--ks",
        nargs="+",
        type=int,
        default=list(GEN_TOP_K_BARRIDO),
        help="Valores de top_k a barrer (por omision, 3 5 10)",
    )
    ap.add_argument(
        "--salida-dir",
        type=Path,
        default=RESULTS_DIR / "eval_generacion",
        help="Directorio donde se escribe un JSONL por modelo",
    )
    ap.add_argument(
        "--sufijo",
        default="",
        help="Sufijo opcional para separar corridas piloto (p. ej. _piloto)",
    )
    ap.add_argument(
        "--limite",
        type=int,
        default=None,
        help="Opcional: evaluar solo las primeras N preguntas",
    )
    ap.add_argument("--max-tokens", type=int, default=GEN_MAX_TOKENS)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--host", default=OLLAMA_HOST)
    ap.add_argument("--sin-warmup", action="store_true")
    ap.add_argument("--no-descargar", action="store_true")
    ap.add_argument(
        "--saltar-faltantes",
        action="store_true",
        help="Si falta algun modelo en Ollama, omitirlo en vez de abortar",
    )
    args = ap.parse_args()

    # 1 -> Validacion previa de archivos y servidor Ollama
    if not args.dataset.exists():
        sys.exit(f"ERROR: no existe el dataset {args.dataset}. Ejecuta src.ingest.load_annotations.")
    if not args.pasajes.exists():
        sys.exit(f"ERROR: no existen pasajes precalculados en {args.pasajes}. Ejecuta src.rag.precalcular_pasajes.")
    if not disponible(args.host):
        sys.exit(f"ERROR: Ollama no responde en {args.host}. Inicia el servidor (`ollama serve`).")

    modelos_obj = resolver_modelos(args.modelos)
    instalados = modelos_instalados(args.host)

    # Ollama a veces reporta el tag `:latest` si el modelo se instalo sin tag
    faltantes = [
        m for m in modelos_obj
        if m[1] not in instalados and f"{m[1]}:latest" not in instalados
    ]
    if faltantes:
        print("Modelos no instalados en Ollama:")
        for _, nombre, _, _ in faltantes:
            print(f"  ollama pull {nombre}")
        if not args.saltar_faltantes:
            sys.exit("Descarga los modelos faltantes o vuelve a correr con --saltar-faltantes.")
        modelos_obj = [m for m in modelos_obj if m not in faltantes]
        if not modelos_obj:
            sys.exit("Ninguno de los modelos solicitados esta instalado en Ollama.")

    # 2 -> Carga del dataset, pasajes precalculados y conjunto de articulos vigentes
    registros = load_jsonl(args.dataset)
    if args.limite is not None:
        registros = registros[: args.limite]

    pasajes_lista = load_jsonl(args.pasajes)
    pasajes_por_id = {int(p["id"]): p for p in pasajes_lista}

    faltan_pasajes = [int(r["id"]) for r in registros if int(r["id"]) not in pasajes_por_id]
    if faltan_pasajes:
        sys.exit(
            f"ERROR: {len(faltan_pasajes)} preguntas no tienen pasajes en {args.pasajes} "
            f"(ej. IDs {faltan_pasajes[:5]}). Vuelve a correr src.rag.precalcular_pasajes."
        )

    k_max_disp = min(len(pasajes_por_id[int(r["id"])]["pasajes"]) for r in registros)
    if max(args.ks) > k_max_disp:
        sys.exit(
            f"ERROR: pediste k={max(args.ks)}, pero {args.pasajes} solo trae {k_max_disp} pasajes."
        )

    corpus = load_jsonl(CORPUS_FILE)
    validos = {
        r["id"] for r in corpus if r["es_normativo"] and r.get("vigente", True)
    }

    # 3 -> Ejecucion ordenada por modelo
    resumenes = []
    for tupla in modelos_obj:
        etiqueta = tupla[0]
        ruta_salida = args.salida_dir / f"{etiqueta}{args.sufijo}.jsonl"
        resumen = evaluar_modelo(
            tupla_modelo=tupla,
            registros=registros,
            pasajes_por_id=pasajes_por_id,
            ks=args.ks,
            validos=validos,
            ruta_salida=ruta_salida,
            host=args.host,
            max_tokens=args.max_tokens,
            timeout=args.timeout,
            con_warmup=not args.sin_warmup,
            descargar_al_final=not args.no_descargar,
        )
        resumenes.append(resumen)

    print("\n" + "=" * 70)
    print(f"{'Modelo':<22}{'Nuevas':>8}{'Omitidas':>10}{'Errores':>9}{'Tiempo(s)':>11}{'RAM(GB)':>10}")
    print("-" * 70)
    for r in resumenes:
        mem = f"{r['memoria_gb']:.2f}" if r["memoria_gb"] is not None else "-"
        print(
            f"{r['modelo']:<22}{r['nuevas']:>8}{r['omitidas']:>10}"
            f"{r['errores']:>9}{r['tiempo_s']:>11.1f}{mem:>10}"
        )

if __name__ == "__main__":
    main()

#########################################################################
#### Prueba Rapida de un modelo en etapas preliminares de desarrollo ####
#########################################################################


# # Configuracion de la prueba
# modelo_objetivo = MODELOS[-2][1]   # llama3.2:1b
# k = 3                             # top_k a probar
# n_preguntas = 3                  # solo 3 preguntas
# salida = RESULTS_DIR / f"eval_single_llama321b_k{k}.jsonl"

# # Carga del dataset
# registros = load_jsonl(PROCESSED_DIR / "split_test.jsonl")[:n_preguntas]
# chunks = construir_chunks()
# validos = {c["articulo"] for c in chunks}

# # Recuperador fijo
# recuperador = Recuperador()
# inicio_total = time.perf_counter()

# resultado = []
# for idx, reg in enumerate(registros, start=1):
#     pasajes = recuperador.buscar(reg["pregunta"], k=k)
#     resp = generar(
#         modelo=modelo_objetivo,
#         pregunta=reg["pregunta"],
#         pasajes=pasajes,
#     )
#     ver = verificar(resp, reg, pasajes, validos)

#     fila = {
#         "id": reg["id"],
#         "modelo": modelo_objetivo,
#         "k": k,
#         "tipo": reg.get("tipo"),
#         "pregunta": reg["pregunta"],
#         "rechazo_esperado": reg.get("rechazo_esperado"),
#         "pasajes": [
#             {
#                 "articulo": p["articulo"],
#                 "norma": p["norma"],
#                 "nombre_articulo": p["nombre_articulo"],
#                 "score": p["score"],
#                 "texto": p["texto"],
#             }
#             for p in pasajes
#         ],
#         "respuesta_raw": resp.get("bruto"),
#         "respuesta": {
#             "respuesta": resp.get("respuesta"),
#             "articulos": resp.get("articulos"),
#             "suficiente": resp.get("suficiente"),
#             "formato_ok": resp.get("formato_ok"),
#         },
#         "coste": {
#             "latencia_s": resp.get("latencia_s"),
#             "tokens_prompt": resp.get("tokens_prompt"),
#             "tokens_salida": resp.get("tokens_salida"),
#             "tokens_por_s": resp.get("tokens_por_s"),
#         },
#         "verificacion": ver,
#         "error": resp.get("error"),
#     }

#     resultado.append(fila)

#     # barra de progreso
#     pct = idx / len(registros) * 100
#     bar_len = 30
#     filled = int(bar_len * idx / len(registros))
#     bar = "#" * filled + "-" * (bar_len - filled)
#     elapsed = time.perf_counter() - inicio_total
#     print(f"\r[{bar}] {idx}/{len(registros)} ({pct:5.1f}%) | tiempo: {elapsed:.1f}s", end="", flush=True)

#     with salida.open("a", encoding="utf-8") as f:
#         f.write(json.dumps(fila, ensure_ascii=False) + "\n")

# print("\n")
# print(f"Terminado: {salida}")
# print(f"Modelo: {modelo_objetivo}")
# print(f"Preguntas: {len(registros)}")
# print(f"top_k: {k}")
# print(f"Tiempo total: {time.perf_counter() - inicio_total:.1f}s")