# RAG local sobre la Ley 21.719 (protección de datos personales, Chile)

Sistema de *retrieval-augmented generation* que responde consultas sobre la
normativa chilena de protección de datos **ejecutándose íntegramente en local**.

La decisión de no usar APIs externas no es solo técnica: el sistema está
pensado para resolver consultas que pueden incluir datos personales o casos
reales, y enviarlos a un tercero contradiría la norma misma que el sistema
explica.

El proyecto toma como base [CERA](https://github.com/franciellevargas/CERA)
(Vargas et al., 2026), adaptando su método de recuperación contrastiva de
evidencia con alineación interpretable de atención al dominio jurídico en
español.

## Qué aporta CERA y por qué importa aquí

Un retriever denso estándar recupera por **similitud temática**: ante
"¿puedo negarme a que me perfilen?" devuelve pasajes que *hablan* de
perfilamiento. CERA lo entrena para recuperar pasajes que **contienen la
evidencia** que responde la pregunta, mediante dos pérdidas combinadas:

```
loss = triplet_loss(query, positivo, negativos)  +  λ · KL(racional ‖ atención CLS→token)
```

El segundo término alinea la atención del modelo con el span de evidencia
anotado. El efecto es doble: mejora el ranking y hace la recuperación
**interpretable**, porque la atención del modelo señala qué parte del artículo
sustenta la respuesta. En un dominio legal eso es justamente lo que se exige:
no basta con acertar el artículo, hay que poder mostrar el inciso.

## Estado

| Etapa | Estado |
|---|---|
| Entorno (Python 3.12, torch + MPS) | listo |
| Ingesta del corpus legal desde la BCN | listo |
| Dataset de preguntas con evidencia anotada | pendiente |
| Generación de tripletas | pendiente |
| Máscaras de racionales ponderadas por POS | pendiente |
| Fine-tuning triplet + KL | pendiente |
| Evaluación (Recall@k, nDCG, faithfulness, juez LLM) | pendiente |
| Capa generativa local | pendiente |

## El corpus: por qué la 19.628 y no la 21.719

La Ley 21.719 (D.O. 13-12-2024, vigencia 01-12-2026) es en su mayor parte una
**ley modificatoria**: su "Artículo primero" son 196.000 caracteres de
instrucciones del tipo *"sustitúyese el artículo X por el siguiente"*. El texto
articulado que efectivamente regirá vive en la **Ley 19.628 consolidada a la
fecha de vigencia**, que la BCN ya publica.

Indexar la 21.719 directamente le daría al retriever texto envuelto en verbos
de modificación en vez de normas enunciadas. Por eso el corpus es:

- **Fuente**: `nuevo.leychile.cl/servicios/Navegar/get_norma_json`
  (API de la Biblioteca del Congreso Nacional)
- **Norma**: Ley 19.628 `idNorma=141599`, versión `2026-12-01`
- **Contenido**: 86 artículos normativos (1 a 55 + ordinales *bis/ter/quáter/…*
  + 3 transitorios), 591 incisos, 146.214 caracteres
- Se conserva además la 21.719 (`idNorma=1209272`) por sus disposiciones
  transitorias y como trazabilidad

Cada artículo queda con su jerarquía (Título → Párrafo), sus incisos con
offsets de carácter, y la **procedencia**: qué numeral de la 21.719 lo
introdujo. Los offsets son los que permiten anclar los spans de evidencia,
igual que `Evidence Start` / `Evidence End` en CERA.

El `Anexo` (proyecto de ley de 1999, derogado), el `Encabezado` y la
`Promulgación` se marcan con `es_normativo: false` y quedan fuera del índice:
recuperar el anexo haría que el sistema cite texto que ya no rige.

## Diferencias respecto del código original

| CERA | Este proyecto | Motivo |
|---|---|---|
| `facebook/contriever` | `facebook/mcontriever-msmarco` | El original es monolingüe en inglés. mContriever conserva la arquitectura BERT y el *pooling* por CLS, así que la extracción de atención y ambas pérdidas funcionan sin cambios |
| `MAX_LENGTH = 128` | `256` | La prosa jurídica en español produce más *tokens* por palabra; truncar a 128 cortaría los chunks y, con ellos, las máscaras de racionales |
| Chunks de 50 palabras / solape 10 | 100 / 25 | Un artículo de ley es una unidad semántica más larga y autocontenida que un *abstract* biomédico |
| spaCy `en_core_web_sm` | `es_core_news_sm` | POS *tagging* en español para las máscaras ponderadas |
| `get_free_gpu()` vía `nvidia-smi` | CUDA → MPS → CPU | El desarrollo es en Apple Silicon |
| Juez LLM por API (OpenAI / Mistral) | Modelos locales vía Ollama | Requisito de privacidad del proyecto |
| Documentos sin estructura (`.txt` plano) | Artículos con jerarquía e incisos | La estructura de la ley es información aprovechable, no ruido |

## Estructura

```
.
├── config.py                  # Rutas, modelos e hiperparámetros centralizados
├── data/
│   ├── raw/                   # JSON crudo de la BCN
│   ├── annotations/           # Preguntas con evidencia anotada
│   └── processed/             # Corpus parseado, tripletas, splits
├── src/
│   ├── common/                # Dispositivo, E/S, troceado con offsets
│   ├── ingest/parse_bcn.py    # Árbol de LeyChile → corpus de artículos
│   ├── triplets/              # Construcción de tripletas
│   ├── rationales/            # Máscaras de racionales ponderadas por POS
│   ├── finetune/              # Entrenamiento triplet + KL
│   ├── eval/                  # Recall@k, nDCG, faithfulness, juez LLM
│   └── rag/                   # Índice, recuperación y generación
├── models/                    # Checkpoints del retriever
└── results/                   # Métricas y juicios
```

## Instalación

```bash
uv sync
```

```bash
uv run python -m spacy download es_core_news_sm
```

Para la capa generativa hace falta [Ollama](https://ollama.com):

```bash
brew install ollama && ollama serve
```

```bash
ollama pull qwen3:8b && ollama pull llama3.1:8b
```

## Reproducir la ingesta

```bash
uv run python -m src.ingest.parse_bcn data/raw/ley19628_2026_partes.json
```

## Referencia

> Vargas, F., Robiatti, J., Alves, D., Valem, L. P., Seeth, M., Ferrada, S.,
> Agrawal, A., Pedronette, D., y Freitas, A. (2026). *Beyond Topical
> Similarity: Contrastive Evidence Retrieval with Interpretable Attention
> Alignment in RAG*. arXiv:2606.01482.
