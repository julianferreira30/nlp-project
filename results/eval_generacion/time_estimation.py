import json
from pathlib import Path

archivos = list(Path("results/eval_generacion").glob("*_piloto.jsonl"))
filas = []

for archivo in archivos:
    with archivo.open("r", encoding="utf-8") as f:
        for linea in f:
            fila = json.loads(linea)
            latencia = fila.get("coste", {}).get("latencia_s")
            if latencia is not None:
                filas.append(latencia)

promedio = sum(filas) / len(filas)
estimado = promedio * 2772

print(f"Generaciones piloto: {len(filas)}")
print(f"Latencia promedio: {promedio:.2f} s")
print(f"Estimación 2772 generaciones: {estimado / 3600:.2f} h")
print(f"Más ~1.8 minutos de warmup por modelo: {(estimado + 109.32) / 3600:.2f} h")