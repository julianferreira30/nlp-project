# Estado del proyecto

**Evaluación de modelos de lenguaje ultraligeros en sistemas RAG locales para
la Ley de Protección de Datos Personales**

CC6205 · Isidora Moncada, Patricio Rivera, Julián Ferreira, Samuel Romero
Última actualización: 30 de octubre de 2026 · 4 commits · 2.597 líneas en 13 módulos

---

## 1. Resumen

El objetivo es determinar el **límite inferior viable de parámetros** para un
LLM que responda consultas jurídicas en un RAG **100% local**. El objeto de
estudio es el **generador**; la recuperación es una capa fija e idéntica para
todos los modelos (`BAAI/bge-m3` sin *fine-tuning*), para que las diferencias sean atribuibles al tamaño.

| Componente | Estado | Evidencia |
|---|---|---|
| Entorno (Python 3.12, `uv`, CUDA / MPS / CPU) | **listo** | `uv sync` reproducible en Windows y macOS |
| Corpus legal desde la BCN | **listo** | 93 artículos vigentes, 589 incisos, 150.943 caracteres |
| Ingesta y anclaje de anotaciones | **listo** | Soporta ordinales en palabras y filtra solo artículos vigentes |
| Capa de recuperación fija + precalculado de pasajes | **listo y probado** | `bge-m3` + `src/rag/precalcular_pasajes.py` (libera VRAM) |
| Generación vía Ollama + telemetría y gestión VRAM | **listo y probado** | `Session`, `127.0.0.1`, parseo tolerante a Markdown, `keep_alive: 0` |
| Verificadores deterministas + polaridad jurídica | **listo y probado** | Citas sin falsos positivos, guarda de error, polaridad Tarea 2 |
| Arnés multi-modelo reanudable (`eval_models.py`) | **listo y probado** | CLI reanudable por modelo, *warmup* y `ollama ps` |
| Agregación ACL y catálogo de *Error Analysis* | **listo y probado** | `src/eval/analizar_resultados.py` (CSV + MD + JSON) |
| Auditoría manual del benchmark definitivo (132 filas) | **en curso** | Bloque 3 revisado (33/132); Bloques 1, 2 y 4 pendientes |
| Corrida definitiva en GPU (2.772 generaciones) | **pendiente** | Bloqueada por congelar el `.xlsx` auditado y correr en GPU |
| Paper ACL (Overleaf) y presentación oral | **pendiente** | Depende de los resultados definitivos |

Estimación: **toda la infraestructura de código está terminada y verificada**.
Solo falta cerrar la auditoría manual de los bloques restantes, ejecutar la
corrida definitiva en una única máquina con GPU y redactar el paper/presentación.

---

## 2. Lo que funciona hoy

### 2.1 Corpus legal

Descargado de la API oficial de la Biblioteca del Congreso Nacional
(`nuevo.leychile.cl/servicios/Navegar/get_norma_json`). Fecha de corte del
corpus congelado: **Ley N° 19.628 versión `2026-12-01`** + artículos propios y
transitorios de la **Ley N° 21.719**.

| | |
|---|---|
| Partes parseadas | 99 |
| **Artículos indexables vigentes** | **93** (83 de la Ley 19.628 + 10 de la Ley 21.719) |
| Incisos | 589 |
| Caracteres de texto normativo | 150.943 |
| Pasajes en el índice | 329 (ventanas de 100 palabras, solape 25) |

Cada artículo conserva su jerarquía (Título → Párrafo), sus incisos con
**offsets de carácter**, y la procedencia: qué numeral de la 21.719 lo
introdujo. Los offsets son los que permiten anclar la evidencia anotada.

### 2.2 Ingesta y precalculado de pasajes

- `src/ingest/load_annotations.py`: filtra únicamente los 93 artículos vigentes
  (en sincronía con `index.py`), repara desplazamientos heredados si existieran
  y reconoce referencias con ordinales en palabras o cifra (*"Artículo primero
  transitorio"*, *"Artículo 1° transitorio"*, *"Artículo segundo"*).
- `src/rag/recuperador.py`: agrega `buscar_lote()` y carga segura de caché
  (`torch.load(..., map_location="cpu", weights_only=True)`).
- `src/rag/precalcular_pasajes.py`: ejecuta `bge-m3` **una sola vez** y guarda
  en disco el Top-10 de cada pregunta (`data/processed/pasajes_132.jsonl`) con
  las banderas `articulo_en_contexto` y `evidencia_en_contexto` para
  $k \in \{3, 5, 10\}$. Desacopla PyTorch de Ollama y libera ~2,1 GB de VRAM
  para los modelos generativos.

### 2.3 Capa de recuperación (comparativa inicial)

Evaluada inicialmente sobre `split_test.jsonl` (199 preguntas, 329 pasajes) con
`src/eval/comparar_retrievers.py` (ahora con soporte CLI `--entrada`, `--salida`,
`--candidatos` y limpieza de VRAM entre modelos para re-ejecutarse sobre
`dataset_132.jsonl`):

| candidato | params | Acierto@5 | Artículo@1 | **Artículo@5** | Artículo@10 | MRR |
|---|---|---|---|---|---|---|
| **bge-m3** | 568M | 0.6583 | 0.4271 | **0.7136** | 0.8241 | **0.5003** |
| e5-base | 278M | 0.6332 | 0.3518 | 0.6683 | 0.7789 | 0.4451 |
| e5-large | 560M | 0.5779 | 0.4372 | 0.6332 | 0.8090 | 0.4892 |
| mcontriever-media | 178M | 0.4824 | 0.2764 | 0.5528 | 0.7085 | 0.3420 |
| mpnet-multiling | 278M | 0.4523 | 0.2211 | 0.5075 | 0.6382 | 0.3002 |
| BM25 | — | 0.4271 | 0.2111 | 0.4925 | 0.6633 | 0.2849 |

### 2.4 Generación local y arnés multi-modelo

- `src/rag/generar.py`:
  - Usa `http://127.0.0.1:11434` y una `requests.Session()` reutilizable para
    evitar resolución IPv6 lenta y errores `WinError 10048` en Windows.
  - Parsea respuestas con tolerancia a Markdown (`formato_ok` vs.
    `formato_estricto_ok`) y captura `done_reason`, `load_duration_s` y
    `prompt_eval_duration_s`.
  - Expone `descargar_modelo()` (`keep_alive: 0`) y `memoria_residente()` con
    coincidencia exacta por nombre de modelo (distingue `llama3.2:1b` de
    `llama3.2:3b`).
- `src/eval/eval_models.py`: arnés CLI reanudable que itera
  `modelo → top_k → pregunta` leyendo `pasajes_132.jsonl` sin cargar PyTorch.
  Realiza un *warmup* inicial antes de cronometrar, registra memoria residente
  en `ollama ps`, hace `flush()` por fila en `results/eval_generacion/<etiqueta>.jsonl`,
  descarga el modelo al terminar y, al reanudar, depura y reintenta solo filas
  con `error`.

### 2.5 Verificadores y análisis post-corrida

- `src/eval/verificadores.py`:
  - **Citas sin falsos positivos:** limpia `RE_RUIDO` y `RE_RUIDO_CITAS`
    (`Ley N° 19.628`, `inciso 6°`, `numeral 2`) antes de evaluar
    `cita_inexistente`.
  - **Guarda de error de ejecución:** las respuestas con `error` de red/timeout
    quedan marcadas con `error_ejecucion = True` y excluidas de los promedios.
  - **Cifras no fundamentadas y confusión modal:** verificadores deterministas
    anclados a los extractos inyectados.
  - **Clasificación de negativas ampliada:** distingue `contexto_insuficiente`
    (abstención correcta) de `rechazo_seguridad` (con patrones ampliados para
    fórmulas jurídicas en español).
  - **Polaridad jurídica (Tarea 2):** `clasificar_polaridad()` y
    `evaluar_polaridad()` evalúan si el modelo coincide en `licito` vs. `ilicito`
    contra `veredicto` en preguntas prácticas aplicables, neutralizando usos
    descriptivos (*"obligación legal"*, *"representante legal"*).
- `src/eval/analizar_resultados.py`: genera `resumen_calidad.csv` (métricas
  absolutas y condicionadas a `articulo_en_contexto`), `resumen_rechazos.csv`
  (*True Refusal* y *False Refusal* desglosado en factual vs. práctica PII),
  `resumen_eficiencia.csv`, `tablas_paper.md` y el catálogo de *Error Analysis*
  (`error_analysis.md` y `error_analysis.json`) con discrepancias frente a
  `qwen2.5-7b`, falsos rechazos, alucinaciones numéricas, citas inexistentes y
  respuestas truncadas.

**Decisión de diseño: sin juez LLM para los datos duros.** Un juez de 3B puede
alucinar al evaluar igual que al responder. Para "¿dijo 60 días cuando el
contexto dice 30?", un verificador determinista anclado al contexto es más
fiable y además reproducible.

---

## 3. Decisiones tomadas

| Decisión | Motivo |
|---|---|
| Indexar la **Ley 19.628 consolidada (`2026-12-01`)** + propios/transitorios de la 21.719 | La 21.719 es modificatoria; la norma articulada vive en la 19.628 consolidada, y las transitorias de la 21.719 aportan la evidencia de entrada en vigencia |
| Mantener **`bge-m3` fijo sin *fine-tuning*** (y reportar `mcontriever` en el paper) | Validado en clase (26-11): aísla la evaluación del generador y la caída de `mcontriever` en español aporta evidencia empírica valiosa en formato ACL |
| Reducir a **132 preguntas únicas auditadas manualmente** | Elimina repeticiones de plantillas, hace viable el barrido completo (2.772 generaciones) y garantiza validez jurídica verificada contra la BCN |
| **Precalcular pasajes en disco** antes de correr Ollama | Libera ~2,1 GB de VRAM en GPUs de 8 GB y asegura contexto idéntico y trazable para métricas condicionadas |
| **`GEN_MAX_TOKENS = 350`** monitoreando `done_reason` | Respuestas gold rondan 55–100 tokens; corta bucles repetitivos en modelos de 1B–3B sin alterar respuestas válidas (`done_reason` audita si hubo truncamiento) |
| **Evaluación determinista** (sin LLM juez de 3B) + métrica de **polaridad** | Reproducible y sin alucinaciones del juez para datos duros, citas, rechazos y veredicto de licitud |
| **Arnés por modelo con *warmup* y `keep_alive: 0`** | Evita sesgar latencias con tiempos de carga desde disco y evita contención de memoria entre modelos consecutivos |

---

## 4. Pool de modelos propuesto

**Pendiente de validación con el equipo docente.**

Banda objetivo ~3B, validada para explorar el límite inferior local:

| Modelo | Params | Rol |
|---|---|---|
| `llama3.2:3b` | 3.2B | Referencia de la banda |
| `qwen2.5:3b` | 3.1B | De los mejores en español a ese tamaño |
| `gemma3:4b` | 4.0B | Techo de la banda: ¿cuánto compra 1B extra? |
| `phi3.5:3.8b` | 3.8B | Filtros de seguridad agresivos; candidato a fallar por falsos rechazos |
| `granite3.1-moe:3b` | 3.0B (~800M activos) | MoE: contrasta parámetros totales vs. activos |

Anclas fuera de banda:

| Modelo | Params | Rol |
|---|---|---|
| `llama3.2:1b` | 1.2B | Piso: debe degradarse |
| `qwen2.5:7b` | 7.6B | Techo: ¿qué se resigna al bajar a 3B? |

**Las anclas no son opcionales.** Sin un punto que falle por debajo y otro que
acote por arriba, el informe puede concluir que 3B funciona, pero no que 3B
*sea el límite*, que es lo que promete el objetivo del proyecto.

---

## 5. Hallazgos sobre los datos

Todo el equipo debería conocer estos cuatro puntos: tres ya están resueltos,
el cuarto es un hueco abierto.

## 5. Hallazgos sobre los datos y estado de la auditoría

### 5.1 Las 21 filas desplazadas por JSON — **resuelto**

Las 21 filas originalmente rotas por comas dentro de fragmentos JSON (incluidas
las 5 truncadas: IDs 66, 77, 86, 96 y 98) fueron reparadas y completadas en la
planilla consolidada de 132 preguntas.

### 5.2 Aumento con plantillas — **resuelto**

Se abandonó el archivo inflado de 1.000 filas (donde 8 preámbulos repetían las
mismas preguntas) para trabajar exclusivamente sobre **132 preguntas únicas**
sin plantillas.

### 5.3 Escasez de casos de rechazo (`rechazo_esperado = Verdadero`) — **resuelto**

El conjunto original tenía solo 6 casos de rechazo esperado. Se amplió con 32
casos prácticos nuevos (IDs 101–132: 24 solicitudes ilícitas de rechazo + 8
consultas legítimas con PII simulado), dejando el benchmark en **132 preguntas
totales** (50 factuales, 82 prácticas; **37 `Verdadero`** y **95 `Falso`**).

### 5.4 Corpus limpio y versión congelada — **resuelto**

Se eliminaron las transitorias agotadas de 1999, encabezados, anexos y palabras
partidas por notas marginales de la BCN. Se fijó explícitamente la versión
`2026-12-01` de la Ley 19.628 (evitando deriva con reformas diferidas posteriores
como `2027-10-15` publicadas por LeyChile).

### 5.5 Auditoría manual humana contra la BCN — **en curso**

Repartida en 4 bloques equilibrados de 33 preguntas (25 base + 8 adicionales) en
el documento *Registro de Auditoría Manual del Dataset*:

| Bloque | Responsable | IDs asignados | Estado | Hallazgos registrados |
|---|---|---|---|---|
| Bloque 1 + R1 | Patricio Rivera | 1–12, 51–63, 101–108 | Pendiente | — |
| Bloque 2 + R2 | Julián Ferreira | 13–25, 64–75, 109–116 | Pendiente | — |
| Bloque 3 + R3 | Samuel Romero | 26–37, 76–88, 117–124 | Revisado (pendiente aplicar) | 18 sin cambios; 6 errores claros (4 incisos desfasados, 1 `rechazo_esperado` invertido, 1 RUT de empresa); 9 mejoras de completitud |
| Bloque 4 + R4 | Isidora Moncada | 38–50, 89–100, 125–132 | Pendiente | — |

Los errores detectados por auditoría humana (p. ej., desfase de incisos en
Arts. 11 y 12, etiqueta invertida en ID 82 y RUT de persona jurídica en ID 85)
se documentarán en la sección *Data* del paper ACL como respaldo metodológico.

---

## Ejecución definitiva en GPU - Resumen resultados v1

Los resultados agregados actuales permiten comparar los siete modelos sobre las
132 preguntas y sus tres valores de recuperación (`k=3`, `k=5` y `k=10`).
Debe considerarse que corresponden a una primera versión consolidada y no
reemplazan todavía la corrida definitiva descrita en este documento.

### Top 3 de mejores modelos

| Puesto | Configuración | Evidencia principal |
|---|---|---|
| 1 | `qwen2.5:7b`, especialmente `k=3` y `k=5` | Mejor desempeño global. Con `k=3`, formato estricto del 100 %, precisión de citas del 100 % y cero truncamiento. Con `k=10`, polaridad del 73.58 %. Consume 4.8 GB y presenta mayor latencia. |
| 2 | `llama3.2:3b`, especialmente `k=3` y `k=5` | Mejor equilibrio entre calidad y recursos. Con `k=3`, cobertura de citas del 82.61 %; con `k=5`, formato estricto del 82.58 % y cobertura del 74.41 %. Consume 2.6 GB. |
| 3 | `qwen2.5:3b`, especialmente `k=3` | Formato estricto del 96.97 %, solo 0.76 % de truncamiento y polaridad entre 33.96 % y 41.51 % según `k`. Alternativa eficiente, con 2.2 GB de memoria. |

Otras observaciones relevantes:

- `phi3.5:3.8b` con `k=3` logra formato estricto del 89.39 % y cobertura de
  citas del 78.69 %, pero tiende a rechazar consultas legítimas o a declarar
  información insuficiente con más frecuencia.
- `qwen2.5:7b` con `k=10` alcanza 99.24 % de formato estricto, 73.58 % de
  polaridad y 0 % de truncamiento, pero requiere mayor memoria y latencia.
- La calidad tiende a disminuir al aumentar `k` en varios modelos de 3B–4B:
  aparecen más contexto, pero también mayor truncamiento y menor formato o
  cobertura, por ejemplo en Granite y Phi.

### Top 3 de peores resultados

| Puesto | Configuración | Motivo principal |
|---|---|---|
| 1 | `llama3.2:1b` | Es la peor ancla: formato estricto entre 0 % y 0.76 %, citas prácticamente inexistentes y polaridad baja. Su única ventaja es baja memoria (1.5 GB) y alta velocidad. |
| 2 | `granite3.1-moe:3b`, especialmente `k=10` | Formato estricto de solo 27.27 %, truncamiento del 46.97 % y cobertura de citas de 9.32 %. La degradación crece claramente con más contexto. |
| 3 | `phi3.5:3.8b` con `k=10` | Conservadurismo excesivo: rechaza información insuficiente en el 51.52 % de los casos y obtiene solo 6.98 % de polaridad en esa configuración. |

### Lectura para el proyecto

- **Mejor calidad global:** `qwen2.5:7b`.
- **Mejor equilibrio calidad-recursos:** `llama3.2:3b`.
- **Mejor modelo pequeño:** `qwen2.5:3b`.
- **Ancla inferior que confirma degradación:** `llama3.2:1b`.
- Para un posible despliegue local, el compromiso preliminar más razonable está
  en `qwen2.5:3b` o `llama3.2:3b` con `k=3` o `k=5`, antes de decidir si el
  coste adicional de 7B justifica su mejora.

Estas conclusiones deben mantenerse separadas de los resultados definitivos
hasta aplicar las correcciones pendientes de auditoría humana y ejecutar el
barrido completo en una única máquina con GPU.

---

## 6. Lo que falta

En orden estricto de ejecución:

1. **Cerrar auditoría manual y congelar el dataset:** Completar Bloques 1, 2 y
   4, aplicar las correcciones acordadas en la planilla de 132 filas, llenar la
   tabla consolidada de auditoría y guardar
   `data/annotations/dataset_eval_ley_21719_132_auditado.xlsx`.
2. **Congelar recuperadores y precalcular pasajes:** Ejecutar
   `load_annotations`, `comparar_retrievers` (sobre `dataset_132.jsonl`) y
   `precalcular_pasajes`.
3. **Ejecutar la corrida definitiva en una sola máquina con GPU:** Descargar
   los 7 modelos en Ollama, correr una prueba piloto rápida (`--limite 10`) para
   verificar `done_reason` y calibrar `PATRONES_RECHAZO` si hace falta, y luego
   lanzar el barrido completo (`7 × 3 × 132 = 2.772` generaciones) con
   `src/eval/eval_models.py`.
4. **Generar tablas, gráficos y *Error Analysis*:** Correr
   `src/eval/analizar_resultados.py`, inspeccionar `error_analysis.md` y elegir
   los 4–5 ejemplos cualitativos clave para el informe.
5. **Redactar el paper ACL y preparar la presentación oral:** Escribir en
   Overleaf (plantilla oficial ACL: 4 u 8 páginas + apéndice, incluyendo
   *Limitations*, *Ethics Statement* y ~5–6 referencias de *ACL Anthology*) y
   armar las diapositivas del Milestone 2.

---

## 7. Riesgos abiertos

| Riesgo | Mitigación implementada / planificada |
|---|---|
| **Techo del recuperador** (`Artículo@5 ≈ 0.71`) | `analizar_resultados.py` reporta métricas absolutas y **condicionadas** a `articulo_en_contexto == True`, además de `abstencion_sin_art` |
| **Cobertura parcial de la ley** (no todos los 93 artículos tienen preguntas) | Declarar explícitamente en la sección *Limitations* del paper ACL |
| **Hardware dispar entre integrantes** | Ejecutar toda la corrida definitiva de los 7 modelos en **una sola máquina con GPU** para mantener comparables latencias y `tokens/s` |
| **Incumplimiento de formato o cortes en 1B–3B** | Parseo tolerante a Markdown (`formato_ok` vs. `formato_estricto_ok`), *fallback* sobre prosa bruta y monitoreo explícito de `done_reason == "length"` |
| **Interrupciones durante las 2.772 generaciones** | Arnés reanudable por modelo con `flush()` por pregunta y reintento automático de filas con `error` |

---

## 8. Cómo correr el pipeline definitivo

```bash
# Entorno
uv sync && uv run python -m spacy download es_core_news_sm
```

```bash
# 1. Corpus legal (93 artículos vigentes)
uv run python -m src.ingest.parse_bcn data/raw/ley19628_2026_partes.json --etiqueta "19.628" --transitorias-caducas
uv run python -m src.ingest.parse_bcn data/raw/norma_1209272.json --etiqueta "21.719" --prefijo "l21719_" --excluir "10527466,10527465,10527478,10527479" --append

# 2. Ingesta del benchmark auditado de 132 preguntas
uv run python -m src.ingest.load_annotations data/annotations/dataset_eval_ley_21719_132_auditado.xlsx --salida data/processed/dataset_132.jsonl

# 3. Comparación de recuperadores congelada sobre las 132 preguntas
uv run python -m src.eval.comparar_retrievers --entrada data/processed/dataset_132.jsonl --salida results/comparacion_retrievers_132.json

# 4. Precalculado de pasajes bge-m3 en disco (libera VRAM antes de Ollama)
uv run python -m src.rag.precalcular_pasajes

# 5. Comprobar Ollama y modelos instalados
uv run python -m src.rag.generar

# 6. Corrida multi-modelo reanudable (7 modelos x top_k [3, 5, 10] x 132 preguntas)
uv run python -m src.eval.eval_models

# 7. Tablas ACL (CSV + Markdown) y catálogo de Error Analysis
uv run python -m src.eval.analizar_resultados
```

---

## 9. Mapa del código

| Módulo | Qué hace |
|---|---|
| `config.py` | Rutas, capa fija `bge-m3`, pool de 7 modelos Ollama e hiperparámetros |
| `src/common/io.py` | Lectura y escritura JSONL UTF-8, deduplicación ordenada |
| `src/common/device.py` | Selección automática de hardware (`CUDA → MPS → CPU`) |
| `src/common/chunking.py` | Ventanas de palabras con offsets exactos de carácter |
| `src/ingest/parse_bcn.py` | Aplana el árbol HTML de LeyChile a corpus de artículos vigentes |
| `src/ingest/load_annotations.py` | Repara filas desplazadas, normaliza referencias (cifras y palabras) y ancla evidencia |
| `src/ingest/split_dataset.py` | Particiones por núcleo de pregunta sin fuga (usado en el dataset inicial de 1.000) |
| `src/rag/encoder.py` | Codificador denso con *pooling* configurable (`cls`/`media`) y atención |
| `src/rag/index.py` | Troceado del corpus (329 pasajes) y determinación de pasajes positivos |
| `src/rag/recuperador.py` | Capa fija `bge-m3` con caché en CPU y búsqueda en lote |
| `src/rag/precalcular_pasajes.py` | Precalcula Top-10 en disco y banderas de evidencia en contexto |
| `src/rag/generar.py` | Prompt jurídico, cliente Ollama (`Session`), parseo tolerante y telemetría |
| `src/eval/eval_retrieval.py` | Evaluación de un recuperador (`Recall@k`, `nDCG@k`, `Acierto@k`, `Artículo@k`, `MRR`) |
| `src/eval/comparar_retrievers.py` | Comparativa de 6 recuperadores (BM25 propio + 5 densos) con limpieza de VRAM |
| `src/eval/verificadores.py` | Verificadores deterministas: citas, cifras, modales, rechazos y polaridad jurídica |
| `src/eval/eval_models.py` | Arnés multi-modelo CLI reanudable sobre pasajes precalculados |
| `src/eval/analizar_resultados.py` | Tablas CSV/Markdown absolutas y condicionadas + catálogo de *Error Analysis* |