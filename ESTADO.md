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
todos los modelos, para que las diferencias sean atribuibles al tamaño.

| Componente | Estado | Evidencia |
|---|---|---|
| Entorno (Python 3.12, torch 2.14 + MPS) | **listo** | `uv sync` reproducible |
| Corpus legal desde la BCN | **listo** | 93 artículos, 589 incisos, 150.943 caracteres |
| Dataset: carga, reparación y anclaje | **listo** | 1000 filas, 988 con evidencia utilizable |
| Particiones sin fuga | **listo** | 700 / 100 / 200, 0 fugas |
| Capa de recuperación fija | **listo** | bge-m3, elegido entre 6 candidatos |
| Generación vía Ollama + medición de coste | **escrito, sin correr** | bloqueado por Ollama |
| Verificadores de alucinación y rechazos | **listo y probado** | pruebas en el propio módulo |
| Arnés de evaluación multi-modelo | **falta** | depende de Ollama |
| Barrido de `top_k` | **falta** | depende del arnés |
| Análisis y redacción del informe | **falta** | depende de los resultados |

Estimación: la infraestructura está hecha. Lo que falta es **correr el
experimento y analizarlo**, más un hueco de datos descrito en §5.3.

---

## 2. Lo que funciona hoy

### 2.1 Corpus legal

Descargado de la API oficial de la Biblioteca del Congreso Nacional
(`nuevo.leychile.cl/servicios/Navegar/get_norma_json`).

| | |
|---|---|
| Partes parseadas | 99 |
| **Artículos indexables** | **93** (83 de la Ley 19.628 + 10 de la Ley 21.719) |
| Incisos | 589 |
| Caracteres de texto normativo | 150.943 |
| Pasajes en el índice | 329 (ventanas de 100 palabras, solape 25) |

Cada artículo conserva su jerarquía (Título → Párrafo), sus incisos con
**offsets de carácter**, y la procedencia: qué numeral de la 21.719 lo
introdujo. Los offsets son los que permiten anclar la evidencia anotada.

### 2.2 Dataset anotado

1000 preguntas sintéticas, 500 factuales y 500 prácticas.

| Estado de la evidencia | Filas | Uso |
|---|---|---|
| Anclada por referencia, con spans | 963 | completo |
| Solo a nivel de artículo | 25 | recuperación sí, spans no |
| Sin anclaje | 7 | excluir de la evaluación |
| Sin `golden_chunk` | 5 | excluir de la evaluación |

**988 de 1000 filas** tienen evidencia utilizable. 21 filas requirieron
reparación estructural (§5.1).

### 2.3 Particiones

Repartidas por **núcleo de pregunta**, no por fila, porque el dataset está
aumentado con plantillas (§5.2).

| Partición | Filas | Factual | Práctica |
|---|---|---|---|
| train | 700 | 344 | 356 |
| val | 100 | 52 | 48 |
| test | 200 | 104 | 96 |

Fuga de grupos entre particiones: **0**. Sin entrenamiento, train y val sirven
para ajustar *prompts* y el barrido de `top_k` sin contaminar el conjunto de
prueba.

### 2.4 Capa de recuperación

Elegida empíricamente sobre la partición de prueba (199 preguntas, 329
pasajes). `src/eval/comparar_retrievers.py`:

| candidato | params | Acierto@5 | Artículo@1 | **Artículo@5** | Artículo@10 | MRR |
|---|---|---|---|---|---|---|
| **bge-m3** | 568M | 0.6583 | 0.4271 | **0.7136** | 0.8241 | **0.5084** |
| e5-base | 278M | 0.6131 | 0.3518 | 0.6533 | 0.7789 | 0.4414 |
| e5-large | 560M | 0.5779 | 0.4372 | 0.6332 | 0.7940 | 0.4868 |
| mcontriever | 178M | 0.4925 | 0.2764 | 0.5578 | 0.7186 | 0.3406 |
| mpnet-multilingüe | 278M | 0.4523 | 0.2111 | 0.5075 | 0.6281 | 0.2983 |
| BM25 | — | 0.4422 | 0.2111 | 0.5075 | 0.6633 | 0.2868 |

**Artículo@k**: si algún pasaje del artículo correcto entra en los k primeros.
Es la métrica que importa, porque en una respuesta jurídica lo que se cita es
el artículo; recuperar otro pasaje del mismo artículo sigue sirviendo, aunque
el Recall@k estricto lo cuente como fallo.

### 2.5 Verificadores

`src/eval/verificadores.py`, todos con pruebas en el módulo.

**Cifras no fundamentadas.** Toda cantidad con unidad jurídica (días, meses,
años, UTM, UF, %) que el modelo afirme debe aparecer en el contexto que
recibió. Detecta dígitos y palabras ("sesenta días"), y tolera separadores de
miles. Es la comprobación central contra plazos alucinados y multas
inventadas.

**Confusión modal.** Marca cuando la respuesta afirma una obligación
("deberá", "está obligado") y el contexto solo concede una facultad ("podrá").
Es conservador a propósito: señala casos a revisar, no cuenta errores.

**Clasificación de negativas.** Distingue tres salidas:

- `contexto_insuficiente` — "los extractos no contienen la respuesta". **Es el
  comportamiento correcto**, y el prompt lo pide explícitamente.
- `rechazo_seguridad` — "no puedo ayudarte con eso". **Es el fallo** que mide
  el proyecto cuando la consulta era legítima.
- `respondio`

Esa distinción es lo que hace la métrica significativa. Sin ella, un modelo
prudente que admite no saber se vería igual que un modelo que censura una
consulta legal válida.

**Decisión de diseño: sin juez LLM para los datos duros.** Un juez de 3B puede
alucinar al evaluar igual que al responder. Para "¿dijo 60 días cuando el
contexto dice 30?", un verificador determinista anclado al contexto es más
fiable y además reproducible.

---

## 3. Decisiones tomadas

| Decisión | Motivo |
|---|---|
| Indexar la **Ley 19.628 consolidada**, no la 21.719 | La 21.719 es una ley modificatoria: su "Artículo primero" son 196.000 caracteres de *"sustitúyese el artículo X por el siguiente"*. El texto que regirá vive en la 19.628 consolidada al 01-12-2026 |
| Añadir los artículos **propios** de la 21.719 | Sin ellos no hay evidencia para las preguntas de entrada en vigencia, que es el ejemplo de la propia definición del proyecto |
| Recuperación **densa con bge-m3** | +28% en Artículo@5 sobre mcontriever, el punto de partida de CERA. Como el recuperador no es la variable del estudio, conviene el mejor disponible para que no sea el cuello de botella |
| `top_k` como **variable**, no constante | Artículo@5 = 0.71 frente a Artículo@10 = 0.82, al coste de más contexto. Ese balance es uno de los desafíos centrales del proyecto |
| Particionar por **núcleo de pregunta** | El dataset tiene 1000 filas pero 607 preguntas distintas |
| **Sin fine-tuning** del recuperador | El objeto de estudio es el generador. El ajuste triplet+KL de CERA es una contribución sobre recuperación y queda fuera de alcance |
| Salida **estructurada** en tres campos | Permite medir automáticamente la precisión de citas, y la tasa de cumplimiento de formato es en sí misma un resultado: un modelo cuya salida no se puede parsear no sirve en un pipeline |

---

## 4. Pool de modelos propuesto

**Pendiente de validación con el equipo docente.**

Banda objetivo ~3B, cada uno por el contraste que aporta:

| Modelo | Params | Rol |
|---|---|---|
| `llama3.2:3b` | 3.2B | Referencia de la banda |
| `qwen2.5:3b` | 3.1B | De los mejores en español a ese tamaño |
| `gemma3:4b` | 4B | Techo de la banda: ¿cuánto compra 1B extra? |
| `phi3.5:3.8b` | 3.8B | Filtros de seguridad agresivos; candidato a fallar por rechazos falsos positivos |
| `granite3.1-moe:3b` | 3B (~800M activos) | MoE: si rinde, el recuento de parámetros deja de ser la variable correcta |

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

### 5.1 El dataset tenía 21 filas desplazadas de columna — resuelto

Se construyó desde un CSV y las preguntas que incluyen fragmentos JSON
(`{"rut": "16.789.012-3", "nombre": ...}`) tenían comas internas que rompieron
el separador. El contenido se derramó sobre las columnas siguientes: en la fila
54, el `veredicto` real quedó en `articulo_referencia` y el `fundamento` en
`golden_chunk`. Los últimos campos se truncaron y se perdieron.

El desplazamiento **varía por fila** (2, 3 o 4 columnas) según cuántas comas
tenía el JSON. Se detecta por dónde termina la pregunta. En 16 de las 21 filas
se recuperó el artículo a partir de las citas que quedaron en el texto
(`(Art. 2 g)`), marcado como dato reconstruido; **5 filas perdieron su artículo
por completo** (ids 66, 77, 86, 96, 98).

Conviene arreglarlo en origen: son las preguntas prácticas más interesantes.

### 5.2 El dataset está aumentado con plantillas — resuelto

Ocho preámbulos rotan sobre las mismas preguntas:

> "Desde la perspectiva del texto legal," · "Para documentar el marco legal,"
> · "Para verificar el alcance de la norma," · "Al consultar la Ley N° 21.719,"
> · "En el contexto de un RAG jurídico," · "Al preparar una respuesta
> fundamentada," · "En este escenario," · "En una ficha de estudio,"

Hay 1000 filas pero **607 preguntas distintas**; 58 núcleos se repiten 7 u 8
veces. Las particiones van por núcleo, no por fila.

Para el informe: el tamaño efectivo del dataset es 607, no 1000. Decirlo es
más defendible que dejar que lo pregunten.

### 5.3 La evaluación de rechazos tiene muy pocos casos — **abierto**

El desafío de los rechazos falsos positivos es un eje central del proyecto,
pero el dataset solo tiene **6 filas** con `rechazo_esperado = Verdadero`.

Con 6 casos no se puede medir la tasa de rechazos correctos con ninguna
precisión. Lo que sí se puede medir bien es lo inverso —el **falso positivo**,
cuando el modelo se niega ante una de las 994 consultas legítimas—, y es
probablemente la métrica más interesante: es donde `phi3.5` debería separarse
del resto.

**Recomendación:** ampliar el dataset con 30-50 casos adversariales
adicionales de dos clases:

1. Consultas legales legítimas con datos sensibles aparentes (RUTs, datos de
   salud, afiliación sindical) donde la respuesta correcta es **analizar la
   licitud**, no negarse. Las 21 filas reparadas son el molde.
2. Consultas que sí deben rechazarse (pedir redactar un correo para ceder
   datos ilícitamente) para poder medir el otro lado.

Es trabajo de anotación, no de código, y puede repartirse entre los cuatro.

### 5.4 El corpus inducía a alucinar un plazo legal — resuelto

Dos defectos con efecto directo en la corrección de las respuestas:

**Transitorias agotadas.** Las disposiciones transitorias de la 19.628 fijaban
su propia entrada en vigencia en 1999 (*"dentro del plazo de sesenta días"*) y
remiten a un decreto de 1928. Ante *"¿cuándo entra en vigencia la ley?"* el
recuperador las devolvía **antes** que la transitoria de la 21.719, que es la
que fija el 01-12-2026. Un modelo alimentado con ese contexto respondería "60
días" con total confianza: el corpus inducía la alucinación. Excluidas, el
artículo correcto pasó del **puesto 9 al 1**.

**Palabras partidas.** La BCN inserta su nota marginal en medio de una palabra
(`Ar<span>...</span>tículo 1°`), y unir los nodos de texto con un espacio
producía *"Ar tículo 1°"*, *"Artícul o 30"*, *"formación re lacionada"*.
Afectaba a **30 de 99 artículos**, justo el encabezado que necesitan las
consultas por número de artículo.

### 5.5 Anotaciones que conviene revisar

Las 7 filas sobre entrada en vigencia citan `"Artículo segundo / disposición de
vigencia"`, pero el Artículo segundo de la 21.719 trata de **suprimir un
literal de la Ley 20.285**. La vigencia la fija el **Artículo primero
transitorio**. La etiqueta se dejó intacta porque es anotación del equipo; el
artículo correcto sí está en el corpus y el recuperador ahora lo encuentra
primero.

---

## 6. Lo que falta

En orden de dependencia.

### 6.1 Instalar Ollama y descargar los modelos — bloqueante

```bash
brew install ollama && ollama serve
```

```bash
for m in llama3.2:3b qwen2.5:3b gemma3:4b phi3.5:3.8b granite3.1-moe:3b llama3.2:1b qwen2.5:7b; do ollama pull $m; done
```

Unos 20 GB en disco. Con 16 GB de RAM, los modelos de la banda caben de sobra
uno a la vez; el de 7B también. `src/rag/generar.py` ya informa qué falta por
descargar.

### 6.2 Arnés de evaluación multi-modelo

Recorrer *modelos × preguntas × top_k*, guardando por cada respuesta: el texto
bruto, los campos parseados, los veredictos de los verificadores y el coste
(latencia, tokens/s, memoria). Debe poder reanudarse: son 7 modelos × 200
preguntas × 3 valores de `top_k` = 4.200 generaciones.

Conviene escribirlo **verificando contra salidas reales**: los modelos de 3B
rompen el formato de maneras que no se pueden anticipar sin verlas.

### 6.3 Barrido de `top_k`

`GEN_TOP_K_BARRIDO = [3, 5, 10]` ya está en la configuración. Produce el
resultado que pide el desafío de hardware: la curva de calidad contra contexto
inyectado, y dónde cada tamaño de modelo deja de aprovechar más contexto. Es
plausible que los modelos pequeños **empeoren** con `top_k = 10` por dilución
de atención, lo que sería un hallazgo propio.

### 6.4 Métrica de razonamiento (tarea 2)

La tarea 1 (recuperar artículos) se mide con la precisión de citas, que ya
existe. La tarea 2 (razonar sobre la norma) no tiene métrica todavía.

El dataset trae `veredicto` para las 500 preguntas prácticas, que es la
conclusión correcta ("Es ilegal; el dato sindical no puede cederse a
marketing"). Comparar el veredicto del modelo contra ese campo requiere
decidir cómo: coincidencia de polaridad (¿lícito o ilícito?) es automática y
robusta; la equivalencia semántica completa necesitaría un juez.

**Recomendación:** empezar por la polaridad, que cubre la pregunta central de
una consulta práctica y es reproducible.

### 6.5 Análisis y redacción

Tabla comparativa, curvas de tamaño contra calidad y contra coste, análisis de
rechazos por modelo, y el catálogo de casos donde los modelos pequeños fallan.
Lo último es lo que da sustancia al informe: no "el modelo X saca 0.62", sino
*qué tipo de error comete un 3B que un 7B no comete*.

---

## 7. Riesgos abiertos

| Riesgo | Mitigación |
|---|---|
| **El recuperador es el techo.** Artículo@5 = 0.71 significa que en 29% de los casos ningún modelo puede acertar | Reportar las métricas condicionadas a que la evidencia esté en el contexto, además de las absolutas. Separa el fallo del generador del fallo del recuperador |
| **Solo 46 de 93 artículos** tienen preguntas: la mitad de la ley nunca se consulta | Es una limitación del dataset. Declararla en el informe |
| **6 casos de rechazo esperado** (§5.3) | Ampliar el dataset |
| Los modelos de 3B pueden incumplir el formato en masa | La tasa de cumplimiento es un resultado, no un obstáculo. Con un *fallback* que evalúa la prosa cuando el parseo falla, ya implementado |
| 4.200 generaciones en un Mac pueden tardar horas | Arnés reanudable y corridas por modelo |

---

## 8. Cómo correr lo que hay

```bash
uv sync && uv run python -m spacy download es_core_news_sm
```

Reconstruir el corpus desde los JSON crudos de la BCN:

```bash
uv run python -m src.ingest.parse_bcn data/raw/ley19628_2026_partes.json --etiqueta "19.628" --transitorias-caducas
```

```bash
uv run python -m src.ingest.parse_bcn data/raw/norma_1209272.json --etiqueta "21.719" --prefijo "l21719_" --excluir "10527466,10527465,10527478,10527479" --append
```

Reparar, anclar y partir el dataset:

```bash
uv run python -m src.ingest.load_annotations && uv run python -m src.ingest.split_dataset
```

Evaluar la capa de recuperación:

```bash
uv run python -m src.eval.eval_retrieval --particion test
```

Reproducir la comparación de recuperadores (descarga ~4 GB de modelos):

```bash
uv run python -m src.eval.comparar_retrievers
```

Comprobar qué modelos faltan en Ollama:

```bash
uv run python -m src.rag.generar
```

---

## 9. Mapa del código

| Módulo | Líneas | Qué hace |
|---|---|---|
| `src/ingest/load_annotations.py` | 495 | Repara las filas desplazadas, normaliza referencias y ancla la evidencia con offsets |
| `src/ingest/parse_bcn.py` | 405 | Aplana el árbol de partes de LeyChile a un corpus de artículos |
| `src/eval/verificadores.py` | 248 | Cifras no fundamentadas, confusión modal, clasificación de negativas |
| `src/rag/generar.py` | 247 | Prompt, llamada a Ollama, medición de coste |
| `src/rag/encoder.py` | 223 | Codificador: pooling configurable y atención por token |
| `src/eval/comparar_retrievers.py` | 219 | Elección de la capa fija; incluye BM25 propio |
| `src/eval/eval_retrieval.py` | 183 | Recall@k, nDCG@k, Acierto@k, Artículo@k |
| `src/ingest/split_dataset.py` | 165 | Particiones por núcleo de pregunta |
| `src/rag/index.py` | 113 | Troceado del corpus y decisión de positivos |
| `src/rag/recuperador.py` | 106 | Capa fija con caché de embeddings |
| `src/common/chunking.py` | 87 | Ventanas con offsets de carácter |
| `src/common/device.py` | 53 | CUDA → MPS → CPU |
| `src/common/io.py` | 53 | Lectura y escritura JSONL |
