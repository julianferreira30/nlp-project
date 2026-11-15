from config import MODELOS, GEN_TOP_K_BARRIDO, RESULTS_DIR, PROCESSED_DIR
from src.common.io import load_jsonl
from src.rag.recuperador import Recuperador
from src.rag.generar import generar
from src.eval.verificadores import verificar
from src.rag.index import construir_chunks

registros = load_jsonl(PROCESSED_DIR / "split_test.jsonl")
chunks = construir_chunks()
validos = {c["articulo"] for c in chunks}
recuperador = Recuperador()

for etiqueta, nombre_modelo, _, _ in MODELOS:
    for k in GEN_TOP_K_BARRIDO:
        salida = RESULTS_DIR / f"eval_{etiqueta}_k{k}.jsonl"
        ya_vistos = set()
        if salida.exists():
            for line in salida.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    ya_vistos.add(json.loads(line)["id"])
        for reg in registros:
            if reg["id"] in ya_vistos:
                continue

            pasajes = recuperador.buscar(reg["pregunta"], k=k)
            resp = generar(
                modelo=nombre_modelo,
                pregunta=reg["pregunta"],
                pasajes=pasajes,
            )
            ver = verificar(resp, reg, pasajes, validos)

            fila = {
                "id": reg["id"],
                "modelo": nombre_modelo,
                "etiqueta": etiqueta,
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

            with salida.open("a", encoding="utf-8") as f:
                f.write(json.dumps(fila, ensure_ascii=False) + "\n")
