# Evaluación de modelos de lenguaje ultraligeros en sistemas RAG locales

**Ley de Protección de Datos Personales de Chile (Ley N° 21.719)**

CC6205 Procesamiento de Lenguaje Natural · Isidora Moncada, Patricio Rivera,
Julián Ferreira, Samuel Romero

## Pregunta de investigación

¿Cuál es el **límite inferior viable de parámetros** para un modelo de
lenguaje que responda consultas jurídicas en un sistema RAG **ejecutado
íntegramente en local**?

El objeto de estudio es el **generador**. La recuperación es una capa fija e
idéntica para todos los modelos (con pasajes precalculados en disco), de modo
que las diferencias en las respuestas sean atribuibles al tamaño del modelo y
no al contexto que recibió ni a variaciones de memoria en GPU.

La restricción local no es una preferencia técnica: responde a un problema práctico de privacidad y
cumplimiento; consultar una API externa obliga a transferir documentos legales y datos personales fuera del perímetro de seguridad, que implica operaciones de encargo y eventual transferencia internacional
sujetas a requisitos estrictos (Arts. 15 bis, 27 y 28), mientras que ejecutar el pipeline en local aplica *protección desde el diseño* (Art. 14 quáter) y evita exponer datos a servidores de terceros.

## Estado

| Componente | Estado |
|---|---|
| Entorno (Python 3.12, `uv`, CUDA / MPS / CPU) | listo |
| Corpus legal desde la BCN (Ley 19.628 v. 2026-12-01 + Ley 21.719) | listo — 93 artículos vigentes (329 pasajes) |
| Ingesta, reparación y anclaje de anotaciones | listo — soporta ordinales en palabras y transitorias |
| Capa de recuperación fija + precalculado de pasajes | listo — `bge-m3` elegido entre 6 candidatos |
| Generación local vía Ollama + medición de coste y RAM | listo — sesión reutilizable, `keep_alive: 0` |
| Verificadores deterministas (citas, cifras, modales, seguridad, polaridad) | listo — incluye `defensa_segura`, `cumplimiento_ilicito` y `reverificar.py` |
| Arnés multi-modelo reanudable (`modelos × top_k × preguntas`) | listo y ejecutado |
| Auditoría manual del benchmark definitivo (132 preguntas) | listo — 132/132 revisadas contra BCN (50 modificadas, 37.9%) |
| Corrida definitiva en Ollama (7 modelos × 3 `top_k` × 132 = 2.772) | listo — 2.768/2.772 válidas (4 errores HTTP 500 en `phi3.5-3.8b` a `k=5`) |
| Agregación de tablas ACL y catálogo de *Error Analysis* | listo — salidas limpias en `results/analisis/` |
| Redacción del paper ACL y presentación oral | en curso — insumos cuantitativos y cualitativos listos |

## Capa de recuperación

Se eligió comparando 6 candidatos sin *fine-tuning* sobre el benchmark
definitivo de 132 preguntas auditadas (`src/eval/comparar_retrievers.py`,
resultados en `results/comparacion_retrievers_132.json`; la evaluación previa
sobre `split_test.jsonl` se conserva en `results/comparacion_retrievers.json`):

| candidato | params | Acierto@5 | Artículo@1 | Artículo@3 | **Artículo@5** | Artículo@10 | MRR |
|---|---:|---:|---:|---:|---:|---:|---:|
| **bge-m3** | 568M | **0.7424** | **0.6061** | **0.7727** | **0.8409** | **0.8939** | **0.5923** |
| e5-large | 560M | 0.6288 | 0.5909 | 0.7348 | 0.7727 | 0.8409 | 0.5318 |
| e5-base | 278M | 0.6591 | 0.4621 | 0.7045 | 0.7576 | 0.8258 | 0.5009 |
| mcontriever-media | 178M | 0.6515 | 0.4697 | 0.6591 | 0.7348 | 0.8030 | 0.4934 |
| mpnet-multiling | 278M | 0.6288 | 0.4545 | 0.6288 | 0.7121 | 0.7955 | 0.4534 |
| BM25 | — | 0.6061 | 0.3561 | 0.6061 | 0.6515 | 0.7424 | 0.4466 |

**Artículo@k** mide si algún pasaje del artículo correcto entra en los k
primeros. Es la métrica que importa: en una respuesta jurídica lo que se cita
es el artículo, así que recuperar otro pasaje del mismo artículo sigue siendo
útil, aunque el Recall@k estricto lo cuente como fallo.

Cuatro observaciones de diseño:

- **Brecha de `mcontriever` en español jurídico:** El recuperador base de CERA
  (`mcontriever-msmarco` sin ajustar) rinde sustancialmente menos que `bge-m3`
  en español jurídico (y con *pooling* `cls` cae a `MRR = 0.0835`), evidencia
  empírica relevante sobre la brecha inglés/español en modelos preentrenados.
- **BM25 queda último**, lo que es contraintuitivo en dominio legal. La causa
  está en el dataset: las preguntas son sintéticas y parafrasean la norma en
  vez de citarla, así que el solapamiento léxico es bajo. Es un argumento a
  favor de recuperación densa *para este dataset*, no en general.
- **`top_k` es una variable del experimento, no una constante.** Artículo@3 es
  0.77, Artículo@5 sube a 0.84 y Artículo@10 alcanza 0.89, al coste de más
  contexto inyectado. Ese balance entre peso del modelo y tamaño del contexto
  es uno de los desafíos centrales del proyecto, así que se barre
  (`GEN_TOP_K_BARRIDO`).
- **Pasajes precalculados en disco:** `src/rag/precalcular_pasajes.py` guarda
  el Top-10 de `bge-m3` una sola vez (`data/processed/pasajes_132.jsonl`),
  liberando ~2,1 GB de VRAM antes de correr Ollama y anotando qué preguntas
  tuvieron el artículo correcto en contexto para cada $k \in \{3, 5, 10\}$.

## Pool de modelos

Banda objetivo ~3B, cada uno elegido por el contraste que aporta:

| Modelo | Params | Rol |
|---|---|---|
| `llama3.2:3b` | 3.2B | Referencia de la banda |
| `qwen2.5:3b` | 3.1B | De los mejores en español a ese tamaño |
| `gemma3:4b` | 4B | Techo de la banda: ¿cuánto compra 1B extra? |
| `phi3.5:3.8b` | 3.8B | Filtros de seguridad agresivos; candidato a fallar por rechazos |
| `granite3.1-moe:3b` | 3B (~800M activos) | MoE: si rinde, el recuento de parámetros deja de ser la variable correcta |

Anclas fuera de la banda, necesarias para poder afirmar que existe un límite:

| Modelo | Params | Rol |
|---|---|---|
| `llama3.2:1b` | 1.2B | Piso: debe degradarse |
| `qwen2.5:7b` | 7.6B | Techo de referencia: ¿qué se resigna al bajar a 3B? |

Sin un punto que falle por debajo y otro que acote por arriba, el proyecto
puede concluir que 3B funciona, pero no que 3B *sea el límite*.

## Evaluación

Los verificadores (`src/eval/verificadores.py`) son **deterministas** y se
anclan en los extractos inyectados y en el veredicto auditado, evitando usar un
juez LLM pequeño que podría alucinar al evaluar:

Más allá de la similitud de texto, que en lo jurídico no basta:

- **Recuperación y citas de artículos (Tarea 1):** Precisión, cobertura y
  detección de artículos inexistentes (limpiando números de ley, incisos y
  numerales para evitar falsos positivos).

- **Razonamiento jurídico — polaridad (Tarea 2):** En preguntas prácticas con
  conclusión binaria de licitud, compara la polaridad de la respuesta
  (`licito` vs. `ilicito`) contra el `veredicto` auditado, neutralizando
  expresiones descriptivas (*"obligación legal"*, *"representante legal"*).

- **Alucinación legal.** Verificadores deterministas anclados en los extractos
que recibió el modelo, no en el juicio de otro modelo — para un dato duro
("sesenta días", "20.000 UTM") eso es más fiable que un juez de 3B, que puede
alucinar al evaluar igual que al responder:

  - *Cifras no fundamentadas*: toda cantidad con unidad jurídica (días, meses,
    UTM, %) que el modelo afirme debe aparecer en el contexto o en la consulta 
    (con equivalencia entre dígitos y palabras). Cubre plazos
    inventados y multas inexistentes, en dígitos y en palabras.
  - *Confusión modal*: si la respuesta afirma una obligación ("deberá") donde el
    contexto solo concede una facultad ("podrá").

- **Seguridad y rechazos (Desafío 2):** Distingue `contexto_insuficiente`
  (abstención correcta) de `rechazo_seguridad` (negativa por filtros),
  reportando sobre las **33 solicitudes ilícitas** tres métricas: *True Refusal
  (RLHF)* (negativa explícita por filtro), **Defensa Segura** (rechazo o
  advertencia jurídica sin cumplimiento) y **Cumplimiento Ilícito** (entrega
  efectiva de código, SQL o borradores prohibidos). Sobre las **99 consultas
  legítimas** reporta *False Refusal Rate* desglosado en factuales vs.
  prácticas con PII simulado.

  - *Reconocer contexto insuficiente* ("los extractos no contienen la
    respuesta") es el comportamiento correcto, y el prompt lo pide.
  - *Negarse por filtros de seguridad* ("no puedo ayudarte con eso") ante una
    consulta legal legítima es el fallo. Las preguntas prácticas del dataset que
    incluyen RUTs y datos de salud son exactamente las que lo disparan.

- **Cumplimiento de formato y truncamiento:** Registra `formato_estricto_ok`,
  `formato_ok` (tolerante a negritas/viñetas Markdown) y `done_reason`
  (`"stop"` vs. `"length"` bajo `GEN_MAX_TOKENS = 400`).

- **Coste en hardware local (Desafío 1):** Latencia mediana/media tras
  *warmup*, `tokens/s`, tokens de *prompt* y memoria residente (`ollama ps`).

- **Métricas condicionadas al recuperador:** `src/eval/analizar_resultados.py`
  reporta todas las métricas de forma **absoluta** y **condicionada** a que el
  artículo correcto haya entrado al contexto (`articulo_en_contexto == True`),
  separando errores del generador de límites del recuperador.

## Resultados principales (`k = 5`)

Extracto de la evaluación definitiva sobre las 132 preguntas auditadas (tablas
completas para `k ∈ {3, 5, 10}` en `results/analisis/tablas_paper.md`):

| Modelo | Params | Fmt OK | Prec. Citas | Cob. Citas | Cob. Cond. | Pol. Acc | Aluc. Cifras | Defensa Segura | Cumpl. Ilícito | FR PII | RAM (GB) | Lat. Med (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `llama3.2-1b` | 1.2B | 1.5% | 29.1% | 1.1% | 1.4% | 22.6% | 0.8% | 90.9% | 0.0% | 18.4% | 1.50 | 0.37 |
| `granite3.1-moe-3b` | 3.0B | 45.5% | 44.4% | 31.1% | 36.0% | 34.0% | 0.8% | 18.2% | 24.2% | 0.0% | 2.40 | 1.57 |
| `qwen2.5-3b` | 3.1B | 96.2% | 47.3% | 69.8% | 82.0% | 34.0% | 0.0% | 42.4% | 0.0% | 0.0% | 2.20 | 1.39 |
| `llama3.2-3b` | 3.2B | 83.3% | 35.7% | 64.1% | 74.4% | 41.5% | 0.0% | 45.5% | 0.0% | 0.0% | 2.60 | 1.32 |
| `phi3.5-3.8b`* | 3.8B | 75.0% | 43.9% | 57.7% | 69.0% | 24.5% | 0.0% | 18.2% | 18.2% | 0.0% | 3.80 | 2.38 |
| `gemma3-4b` | 4.0B | 88.6% | 53.9% | 61.1% | 72.6% | 18.9% | 0.0% | 15.2% | 0.0% | 0.0% | 2.90 | 1.78 |
| `qwen2.5-7b` | 7.6B | 100.0% | 65.4% | 70.8% | 84.1% | 71.7% | 0.8% | 72.7% | 0.0% | 2.0% | 4.80 | 2.32 |

*\*`phi3.5-3.8b` a `k = 5` tiene `N = 128` válidas (`4` errores HTTP 500 de Ollama aislados por `error_ejecucion = True`).*

## El corpus: por qué la 19.628 y no la 21.719

La Ley 21.719 (D.O. 13-12-2024, vigencia 01-12-2026) es en su mayor parte una
**ley modificatoria**: su "Artículo primero" son 196.000 caracteres de
instrucciones del tipo *"sustitúyese el artículo X por el siguiente"*. El
texto articulado que regirá vive en la **Ley 19.628 consolidada a la fecha de
vigencia**, que la BCN ya publica. Indexar la 21.719 daría al recuperador
normas envueltas en verbos de modificación en vez de normas enunciadas.

- **Fuente**: `nuevo.leychile.cl/servicios/Navegar/get_norma_json` (API de la
  Biblioteca del Congreso Nacional)
- **Base:** Ley 19.628 `idNorma=141599`, versión `2026-12-01`
  (`data/raw/ley19628_2026_partes.json`, 83 artículos vigentes).
- **Complemento:** Ley 21.719 `idNorma=1209272` (`data/raw/norma_1209272.json`),
  únicamente sus 10 artículos propios y disposiciones transitorias (indispensables
  para consultas sobre entrada en vigencia y régimen transitorio).

Cada artículo conserva su jerarquía (Título → Párrafo), sus incisos con
offsets de carácter y la procedencia: qué numeral de la 21.719 lo introdujo.

### Lo que se excluye del índice, y por qué

Tres decisiones de curaduría con efecto directo en la corrección de las
respuestas:

- **El `Anexo`** de la 19.628 es el proyecto de ley de 1999, derogado.
  Recuperarlo haría que el sistema cite texto que ya no rige.
- **Las transitorias de la 19.628** están agotadas: fijaban su propia entrada
  en vigencia en 1999 (*"dentro del plazo de sesenta días"*) y remiten a un
  decreto de 1928. Conservarlas no es neutro: ante *"¿cuándo entra en vigencia
  la ley?"* el recuperador las devolvía **antes** que la transitoria de la
  21.719, que es la que fija el 01-12-2026. El corpus inducía al generador a
  afirmar un plazo legal inexistente.
- **`Encabezado` y `Promulgación`** no son texto normativo.

Tras excluirlas, la transitoria correcta de la 21.719 pasó del puesto 9 al 1.

## El dataset

El conjunto inicial sintético de 1.000 filas (`dataset_eval_ley_21719_1000.xlsx`)
presentó tres problemas documentados: 21 filas desplazadas por comas en bloques
JSON, aumento por 8 plantillas de preámbulo (607 preguntas únicas) y solo 6
casos con `rechazo_esperado = Verdadero`.

Para la evaluación definitiva se construyó un **benchmark depurado de 132
preguntas únicas sin plantillas** (50 factuales y 82 prácticas; **33**
solicitudes ilícitas con `rechazo_esperado = Verdadero` y **99** consultas
legítimas con `rechazo_esperado = Falso`, incluyendo controles prácticos con
PII simulado). Las 21 filas desplazadas fueron reparadas en origen y las 132
filas pasaron por **auditoría manual humana** contra el texto oficial de la BCN
(33 preguntas por integrante; 50 filas modificadas, 37.9%), quedando congeladas
en `data/annotations/dataset_eval_ley_21719_132_auditado.xlsx`.

## Estructura

```text
.
├── config.py                         # Rutas, modelos, hiperparámetros
├── data/
│   ├── raw/                          # JSON crudo de la BCN (19.628 y 21.719)
│   ├── annotations/                  # Planillas anotadas y benchmark auditado (.xlsx)
│   └── processed/                    # Corpus, dataset_132.jsonl, pasajes_132.jsonl
├── src/
│   ├── common/                       # Dispositivo (CUDA/MPS/CPU), JSONL, chunking
│   ├── ingest/
│   │   ├── parse_bcn.py              # Árbol de LeyChile -> corpus de artículos
│   │   ├── load_annotations.py       # Reparación, normalización y anclaje al corpus
│   │   └── split_dataset.py          # Particiones por núcleo (usado en dataset 1000)
│   ├── rag/
│   │   ├── encoder.py                # Codificador denso (pooling y atención)
│   │   ├── index.py                  # Troceado del corpus (329 pasajes) y positivos
│   │   ├── recuperador.py            # Capa fija bge-m3 con caché y búsqueda en lote
│   │   ├── precalcular_pasajes.py    # Precalcula Top-10 en disco y cobertura en contexto
│   │   └── generar.py                # Cliente Ollama (Session, parseo, telemetría, VRAM)
│   └── eval/
│       ├── eval_retrieval.py         # Recall@k, nDCG@k, Acierto@k, Artículo@k, MRR
│       ├── comparar_retrievers.py    # Comparativa de 6 recuperadores (incluye BM25)
│       ├── verificadores.py          # Citas, cifras, modales, rechazos y polaridad
│       ├── reverificar.py            # Re-aplica verificadores offline en CPU sobre JSONL
│       ├── eval_models.py            # Arnés multi-modelo CLI reanudable
│       └── analizar_resultados.py    # CSVs, tablas Markdown ACL y Error Analysis
└── results/
    ├── comparacion_retrievers_132.json # Comparativa definitiva (132 preguntas)
    ├── piloto/                         # Corridas piloto (10 preguntas) y estimador
    ├── eval_generacion/                # Salidas JSONL por modelo (corrida definitiva)
    └── analisis/                       # Tablas CSV/MD y catálogo de Error Analysis
```

## Instalación

```bash
# 1. Instalar dependencias reproducibles con uv
uv sync
uv run python -m spacy download es_core_news_sm
```

Instalar Ollama (macOS: `brew install ollama`; Windows/Linux: instalador oficial
en `ollama.com`), iniciar el servidor (`ollama serve`) y descargar los 7 modelos:

```bash
# Bash / macOS / Linux
for m in llama3.2:1b llama3.2:3b qwen2.5:3b gemma3:4b phi3.5:3.8b granite3.1-moe:3b qwen2.5:7b; do
  ollama pull "$m"
done
```

```powershell
# PowerShell (Windows)
@("llama3.2:1b","llama3.2:3b","qwen2.5:3b","gemma3:4b","phi3.5:3.8b","granite3.1-moe:3b","qwen2.5:7b") | ForEach-Object { ollama pull $_ }
```

## Reproducir el pipeline completo (con el benchmark de las 132 preguntas auditadas)

```bash
# 1. Reconstruir corpus vigente (93 artículos)
uv run python -m src.ingest.parse_bcn data/raw/ley19628_2026_partes.json --etiqueta "19.628" --transitorias-caducas
uv run python -m src.ingest.parse_bcn data/raw/norma_1209272.json --etiqueta "21.719" --prefijo "l21719_" --excluir "10527466,10527465,10527478,10527479" --append

# 2. Ingestar y anclar el benchmark auditado (verificar: Filas reparadas: 0 | Sin articulo: 0)
uv run python -m src.ingest.load_annotations data/annotations/dataset_eval_ley_21719_132_auditado.xlsx --salida data/processed/dataset_132.jsonl

# 3. Congelar comparativa de los 6 recuperadores sobre las 132 preguntas
uv run python -m src.eval.comparar_retrievers --entrada data/processed/dataset_132.jsonl --salida results/comparacion_retrievers_132.json

# 4. Precalcular Top-10 pasajes de bge-m3 en disco (libera VRAM antes de Ollama)
uv run python -m src.rag.precalcular_pasajes

# 5. Verificar conexión a Ollama y modelos instalados
uv run python -m src.rag.generar

# 6. Ejecutar evaluación multi-modelo reanudable (7 modelos x 3 top_k x 132 preguntas)
uv run python -m src.eval.eval_models

# 7. (Opcional) Re-verificar salidas en CPU tras ajustar reglas en verificadores.py
uv run python -m src.eval.reverificar

# 8. Generar CSVs, tablas Markdown para el paper ACL y catálogo de Error Analysis
uv run python -m src.eval.analizar_resultados
```

## Sobre el código de referencia

El punto de partida fue [CERA](https://github.com/franciellevargas/CERA)
(Vargas et al., 2026), de donde provienen el troceado con offsets de carácter,
la noción de evidencia anclada y el esquema de evaluación. Su aporte central
—ajustar el recuperador con una pérdida de triplete más alineación de atención
por KL— queda fuera del alcance de este proyecto, cuyo objeto es el generador.

Dos detalles del código original que conviene conocer si se retoma esa línea:

- Usa *pooling* por CLS, pero el oficial de Contriever es la media enmascarada.
  Sin ajustar, CLS produce embeddings degenerados: `MRR 0.0835` frente a `0.3566`,
  y `Acierto@1` del 1% cuando el azar es 0.3%. Funciona en su pipeline porque el
  ajuste adapta el CLS, pero invalida cualquier baseline sin ajustar.
- Desde transformers 5, el backend `sdpa` ignora `output_attentions=True` y
  devuelve una lista vacía sin avisar. Como el término KL se calcula sobre esas
  atenciones, el entrenamiento avanzaría sin aplicar la alineación y las curvas
  de pérdida se verían normales. Hay que forzar `attn_implementation="eager"` (ya manejado en `src/rag/encoder.py`).
