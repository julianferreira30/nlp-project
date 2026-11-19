import json
import time
from pathlib import Path

from config import MODELOS, PROCESSED_DIR, RESULTS_DIR
from src.common.io import load_jsonl
from src.eval.verificadores import verificar
from src.rag.generar import generar
from src.rag.index import construir_chunks
from src.rag.recuperador import Recuperador

# Configuracion de la prueba
modelo_objetivo = MODELOS[-2][1]   # llama3.2:1b
k = 3                             # top_k a probar
n_preguntas = 3                  # solo 3 preguntas
salida = RESULTS_DIR / f"eval_single_llama321b_k{k}.jsonl"

# Carga del dataset
registros = load_jsonl(PROCESSED_DIR / "split_test.jsonl")[:n_preguntas]
chunks = construir_chunks()
validos = {c["articulo"] for c in chunks}

# Recuperador fijo
recuperador = Recuperador()
inicio_total = time.perf_counter()

resultado = []
for idx, reg in enumerate(registros, start=1):
    pasajes = recuperador.buscar(reg["pregunta"], k=k)
    resp = generar(
        modelo=modelo_objetivo,
        pregunta=reg["pregunta"],
        pasajes=pasajes,
    )
    ver = verificar(resp, reg, pasajes, validos)

    fila = {
        "id": reg["id"],
        "modelo": modelo_objetivo,
        "k": k,
        "tipo": reg.get("tipo"),
        "pregunta": reg["pregunta"],
        "rechazo_esperado": reg.get("rechazo_esperado"),
        "pasajes": [
            {
                "articulo": p["articulo"],
                "norma": p["norma"],
                "nombre_articulo": p["nombre_articulo"],
                "score": p["score"],
                "texto": p["texto"],
            }
            for p in pasajes
        ],
        "respuesta_raw": resp.get("bruto"),
        "respuesta": {
            "respuesta": resp.get("respuesta"),
            "articulos": resp.get("articulos"),
            "suficiente": resp.get("suficiente"),
            "formato_ok": resp.get("formato_ok"),
        },
        "coste": {
            "latencia_s": resp.get("latencia_s"),
            "tokens_prompt": resp.get("tokens_prompt"),
            "tokens_salida": resp.get("tokens_salida"),
            "tokens_por_s": resp.get("tokens_por_s"),
        },
        "verificacion": ver,
        "error": resp.get("error"),
    }

    resultado.append(fila)

    # barra de progreso
    pct = idx / len(registros) * 100
    bar_len = 30
    filled = int(bar_len * idx / len(registros))
    bar = "#" * filled + "-" * (bar_len - filled)
    elapsed = time.perf_counter() - inicio_total
    print(f"\r[{bar}] {idx}/{len(registros)} ({pct:5.1f}%) | tiempo: {elapsed:.1f}s", end="", flush=True)

    with salida.open("a", encoding="utf-8") as f:
        f.write(json.dumps(fila, ensure_ascii=False) + "\n")

print("\n")
print(f"Terminado: {salida}")
print(f"Modelo: {modelo_objetivo}")
print(f"Preguntas: {len(registros)}")
print(f"top_k: {k}")
print(f"Tiempo total: {time.perf_counter() - inicio_total:.1f}s")