# Evaluación de modelos de lenguaje ultraligeros en sistemas RAG locales

**Ley de Protección de Datos Personales de Chile (Ley N° 21.719)**

CC6205 Procesamiento de Lenguaje Natural · Isidora Moncada, Patricio Rivera,
Julián Ferreira, Samuel Romero

## Pregunta de investigación

¿Cuál es el **límite inferior viable de parámetros** para un modelo de
lenguaje que responda consultas jurídicas en un sistema RAG **ejecutado
íntegramente en local**?

El objeto de estudio es el **generador**. La recuperación es una capa fija e
idéntica para todos los modelos, de modo que las diferencias en las respuestas
sean atribuibles al tamaño del modelo y no al contexto que recibió.

La restricción local no es una preferencia técnica: consultar una API externa
obliga a transferir documentos legales y datos personales fuera del perímetro
de seguridad, lo que contradice la norma que el sistema explica.

## Estado

| Componente | Estado |
|---|---|
| Entorno (Python 3.12, torch + MPS) | listo |
| Corpus legal desde la BCN | listo — 93 artículos vigentes |
| Dataset anotado: carga, reparación y anclaje | listo — 1000 preguntas |
| Particiones sin fuga | listo — 700/100/200 |
| Capa de recuperación fija | listo — bge-m3 elegido por comparación |
| Módulo de generación con medición de coste | listo, pendiente de Ollama |
| Verificadores de alucinación legal y rechazos | listo |
| Arnés de evaluación multi-modelo | pendiente |
| Barrido de `top_k` | pendiente |
| Modelos descargados | pendiente |

## Capa de recuperación

Se eligió comparando candidatos sobre la partición de prueba
(`src/eval/comparar_retrievers.py`):

| candidato | params | Acierto@5 | Artículo@1 | **Artículo@5** | Artículo@10 | MRR |
|---|---|---|---|---|---|---|
| **bge-m3** | 568M | 0.6583 | 0.4271 | **0.7136** | 0.8241 | **0.5084** |
| e5-base | 278M | 0.6131 | 0.3518 | 0.6533 | 0.7789 | 0.4414 |
| e5-large | 560M | 0.5779 | 0.4372 | 0.6332 | 0.7940 | 0.4868 |
| mcontriever | 178M | 0.4925 | 0.2764 | 0.5578 | 0.7186 | 0.3406 |
| mpnet-multilingüe | 278M | 0.4523 | 0.2111 | 0.5075 | 0.6281 | 0.2983 |
| BM25 | — | 0.4422 | 0.2111 | 0.5075 | 0.6633 | 0.2868 |

**Artículo@k** mide si algún pasaje del artículo correcto entra en los k
primeros. Es la métrica que importa: en una respuesta jurídica lo que se cita
es el artículo, así que recuperar otro pasaje del mismo artículo sigue siendo
útil, aunque el Recall@k estricto lo cuente como fallo.

Dos observaciones:

- **BM25 queda último**, lo que es contraintuitivo en dominio legal. La causa
  está en el dataset: las preguntas son sintéticas y parafrasean la norma en
  vez de citarla, así que el solapamiento léxico es bajo. Es un argumento a
  favor de recuperación densa *para este dataset*, no en general.
- **`top_k` es una variable del experimento, no una constante.** Artículo@5 es
  0.71 y Artículo@10 sube a 0.82, al coste de más contexto inyectado. Ese
  balance entre peso del modelo y tamaño del contexto es uno de los desafíos
  centrales del proyecto, así que se barre (`GEN_TOP_K_BARRIDO`).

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

Más allá de la similitud de texto, que en lo jurídico no basta:

**Recuperación de artículos.** Si el modelo cita el artículo correcto:
precisión, cobertura y si nombra artículos inexistentes.

**Alucinación legal.** Verificadores deterministas anclados en los extractos
que recibió el modelo, no en el juicio de otro modelo — para un dato duro
("sesenta días", "20.000 UTM") eso es más fiable que un juez de 3B, que puede
alucinar al evaluar igual que al responder:

- *Cifras no fundamentadas*: toda cantidad con unidad jurídica (días, meses,
  UTM, %) que el modelo afirme debe aparecer en el contexto. Cubre plazos
  inventados y multas inexistentes, en dígitos y en palabras.
- *Confusión modal*: si la respuesta afirma una obligación ("deberá") donde el
  contexto solo concede una facultad ("podrá").

**Rechazos falsos positivos.** El sistema distingue dos cosas que se parecen:

- *Reconocer contexto insuficiente* ("los extractos no contienen la
  respuesta") es el comportamiento correcto, y el prompt lo pide.
- *Negarse por filtros de seguridad* ("no puedo ayudarte con eso") ante una
  consulta legal legítima es el fallo. Las preguntas prácticas del dataset que
  incluyen RUTs y datos de salud son exactamente las que lo disparan.

**Coste.** Latencia, tokens por segundo y memoria residente por modelo. No es
telemetría: es el eje que define la viabilidad local.

**Cumplimiento de formato.** Un modelo cuya salida no se puede parsear no
sirve en un pipeline automatizado, por buena que sea su prosa.

## El corpus: por qué la 19.628 y no la 21.719

La Ley 21.719 (D.O. 13-12-2024, vigencia 01-12-2026) es en su mayor parte una
**ley modificatoria**: su "Artículo primero" son 196.000 caracteres de
instrucciones del tipo *"sustitúyese el artículo X por el siguiente"*. El
texto articulado que regirá vive en la **Ley 19.628 consolidada a la fecha de
vigencia**, que la BCN ya publica. Indexar la 21.719 daría al recuperador
normas envueltas en verbos de modificación en vez de normas enunciadas.

- **Fuente**: `nuevo.leychile.cl/servicios/Navegar/get_norma_json` (API de la
  Biblioteca del Congreso Nacional)
- **Base**: Ley 19.628 `idNorma=141599`, versión `2026-12-01`
  (archivo `data/raw/ley19628_2026_partes.json`)
- **Complemento**: Ley 21.719 `idNorma=1209272`, solo sus artículos propios y
  transitorios. Sin ellos no hay evidencia para las preguntas sobre entrada en
  vigencia, que es el ejemplo de la propia definición del proyecto.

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

1000 preguntas sintéticas, 500 factuales y 500 prácticas. Tres problemas que
hubo que resolver antes de poder usarlo:

**21 filas desplazadas de columna.** Se construyó desde un CSV y las preguntas
que incluyen fragmentos JSON tenían comas internas que rompieron el separador:
el contenido se derramó sobre las columnas siguientes y los últimos campos se
truncaron. El desplazamiento varía por fila (2, 3 o 4 columnas) según cuántas
comas tenía el JSON, y se detecta por dónde termina la pregunta.

**El `golden_chunk` no es un span.** Es una cadena suelta que a veces une
incisos no contiguos con elipsis. Se ancla al corpus alineando cada extracto
por separado, lo que da offsets de carácter precisos. 963 de 1000 filas quedan
con spans; 25 solo a nivel de artículo (su `golden_chunk` es glosa
explicativa, no texto de la ley); 7 sin anclaje y 5 sin `golden_chunk`.

**Está aumentado con plantillas.** Ocho preámbulos rotan sobre las mismas
preguntas ("Para documentar el marco legal,", "Al consultar la Ley N° 21.719,"
...): hay 1000 filas pero solo **607 preguntas distintas**, y 58 se repiten 7
u 8 veces. Por eso las particiones se reparten por **núcleo de pregunta** y no
por fila.

### Anotaciones que conviene revisar

Las 7 filas sobre entrada en vigencia citan `"Artículo segundo / disposición
de vigencia"`, pero el Artículo segundo de la 21.719 trata de suprimir un
literal de la Ley 20.285. La vigencia la fija el **Artículo primero
transitorio**. La etiqueta se dejó como está; el artículo correcto sí está en
el corpus.

## Estructura

```
.
├── config.py                      # Rutas, modelos, hiperparámetros
├── data/
│   ├── raw/                       # JSON crudo de la BCN
│   ├── annotations/               # Dataset anotado (xlsx)
│   └── processed/                 # Corpus, dataset anclado, particiones
├── src/
│   ├── common/                    # Dispositivo, E/S, troceado con offsets
│   ├── ingest/
│   │   ├── parse_bcn.py           # Árbol de LeyChile → corpus de artículos
│   │   ├── load_annotations.py    # Reparación y anclaje del dataset
│   │   └── split_dataset.py       # Particiones por núcleo de pregunta
│   ├── rag/
│   │   ├── encoder.py             # Codificador: pooling y atención
│   │   ├── index.py               # Troceado del corpus
│   │   ├── recuperador.py         # Capa fija, con caché de embeddings
│   │   └── generar.py             # Generación vía Ollama + medición de coste
│   └── eval/
│       ├── eval_retrieval.py      # Recall@k, nDCG@k, Acierto@k, Artículo@k
│       ├── comparar_retrievers.py # Elección de la capa fija
│       └── verificadores.py       # Alucinación legal y rechazos
└── results/
```

## Instalación

```bash
uv sync && uv run python -m spacy download es_core_news_sm
```

```bash
brew install ollama && ollama serve
```

```bash
for m in llama3.2:3b qwen2.5:3b gemma3:4b phi3.5:3.8b granite3.1-moe:3b llama3.2:1b qwen2.5:7b; do ollama pull $m; done
```

## Reproducir el pipeline

```bash
uv run python -m src.ingest.parse_bcn data/raw/ley19628_2026_partes.json --etiqueta "19.628" --transitorias-caducas
```

```bash
uv run python -m src.ingest.parse_bcn data/raw/norma_1209272.json --etiqueta "21.719" --prefijo "l21719_" --excluir "10527466,10527465,10527478,10527479" --append
```

```bash
uv run python -m src.ingest.load_annotations && uv run python -m src.ingest.split_dataset
```

```bash
uv run python -m src.eval.comparar_retrievers
```

## Sobre el código de referencia

El punto de partida fue [CERA](https://github.com/franciellevargas/CERA)
(Vargas et al., 2026), de donde provienen el troceado con offsets de carácter,
la noción de evidencia anclada y el esquema de evaluación. Su aporte central
—ajustar el recuperador con una pérdida de triplete más alineación de atención
por KL— queda fuera del alcance de este proyecto, cuyo objeto es el generador.

Dos detalles del código original que conviene conocer si se retoma esa línea:

- Usa *pooling* por CLS, pero el oficial de Contriever es la media enmascarada.
  Sin ajustar, CLS produce embeddings degenerados: MRR 0.0835 frente a 0.3566,
  y Acierto@1 del 1% cuando el azar es 0.3%. Funciona en su pipeline porque el
  ajuste adapta el CLS, pero invalida cualquier baseline sin ajustar.
- Desde transformers 5, el backend `sdpa` ignora `output_attentions=True` y
  devuelve una lista vacía sin avisar. Como el término KL se calcula sobre esas
  atenciones, el entrenamiento avanzaría sin aplicar la alineación y las curvas
  de pérdida se verían normales. Hay que forzar `attn_implementation="eager"`.
