# Estado del proyecto

**Evaluación de modelos de lenguaje ultraligeros en sistemas RAG locales para
la Ley de Protección de Datos Personales**

CC6205 · Isidora Moncada, Patricio Rivera, Julián Ferreira, Samuel Romero  
Última actualización: 10 de diciembre de 2026 · 5.039 líneas en 18 módulos

---

## 1. Resumen

El objetivo es determinar el **límite inferior viable de parámetros** para un
LLM que responda consultas jurídicas en un RAG **100% local**. El objeto de
estudio es el **generador**; la recuperación es una capa fija e idéntica para
todos los modelos (`BAAI/bge-m3` sin *fine-tuning*), para que las diferencias
sean atribuibles al tamaño.

| Componente | Estado | Evidencia |
|---|---|---|
| Entorno (Python 3.12, `uv`, CUDA / MPS / CPU) | **listo** | `uv sync` reproducible en Windows y macOS |
| Corpus legal desde la BCN | **listo** | 93 artículos vigentes, 589 incisos, 150.943 caracteres |
| Ingesta y anclaje de anotaciones | **listo** | Soporta ordinales en palabras y filtra solo artículos vigentes |
| Capa de recuperación fija + precalculado de pasajes | **listo y ejecutado** | `bge-m3` (`Artículo@5 = 0.8409`) + `src/rag/precalcular_pasajes.py` |
| Generación vía Ollama + telemetría y gestión VRAM | **listo y ejecutado** | `Session`, `127.0.0.1`, parseo tolerante a Markdown, `keep_alive: 0` |
| Verificadores deterministas + seguridad + polaridad | **listo y probado** | Citas sin prefijo, cifras dígito/palabra, `defensa_segura`, `cumplimiento_ilicito` y `reverificar.py` |
| Arnés multi-modelo reanudable (`eval_models.py`) | **listo y ejecutado** | 7 modelos × `k ∈ {3, 5, 10}` × 132 en una sola GPU (~85 min) |
| Auditoría manual del benchmark definitivo (132 filas) | **listo** | 132/132 revisadas contra BCN (50 modificadas, 37.9%; 82 sin cambios, 62.1%) |
| Corrida definitiva en GPU (2.772 generaciones) | **listo** | 2.768 válidas + 4 errores HTTP 500 aislados (`phi3.5-3.8b`, `k = 5`) |
| Agregación ACL y catálogo de *Error Analysis* | **listo** | `results/analisis/` regenerado tras re-verificación offline |
| Paper ACL (Overleaf) y presentación oral | **pendiente** | Insumos cuantitativos y cualitativos listos para redactar |

Estimación: **todo el pipeline experimental, la auditoría manual y los
resultados definitivos están completos y verificados**. Solo resta generar las
figuras para Overleaf y redactar el paper ACL y la presentación oral.

---

## 2. Lo que funciona hoy

### 2.1 Corpus legal

Descargado de la API oficial de la Biblioteca del Congreso Nacional
(`nuevo.leychile.cl/servicios/Navegar/get_norma_json`). Fecha de corte del
corpus congelado: **Ley N° 19.628 versión `2026-12-01`** + artículos propios y
transitorios de la **Ley N° 21.719**.

| Métrica | Valor |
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

### 2.3 Capa de recuperación (comparativa definitiva sobre 132 preguntas)

Evaluada sobre `dataset_132.jsonl` (132 preguntas auditadas, 329 pasajes) con
`src/eval/comparar_retrievers.py` (`results/comparacion_retrievers_132.json`; la
comparativa inicial sobre `split_test.jsonl` se conserva en
`results/comparacion_retrievers.json`). Respecto a la prueba inicial
(`Artículo@5 = 0.7136`), eliminar plantillas y auditar las referencias elevó
todas las métricas y consolidó a `bge-m3` en primer lugar:

| candidato | params | Acierto@5 | Artículo@1 | Artículo@3 | **Artículo@5** | Artículo@10 | MRR |
|---|---:|---:|---:|---:|---:|---:|---:|
| **bge-m3** | 568M | **0.7424** | **0.6061** | **0.7727** | **0.8409** | **0.8939** | **0.5923** |
| e5-large | 560M | 0.6288 | 0.5909 | 0.7348 | 0.7727 | 0.8409 | 0.5318 |
| e5-base | 278M | 0.6591 | 0.4621 | 0.7045 | 0.7576 | 0.8258 | 0.5009 |
| mcontriever-media | 178M | 0.6515 | 0.4697 | 0.6591 | 0.7348 | 0.8030 | 0.4934 |
| mpnet-multiling | 278M | 0.6288 | 0.4545 | 0.6288 | 0.7121 | 0.7955 | 0.4534 |
| BM25 | — | 0.6061 | 0.3561 | 0.6061 | 0.6515 | 0.7424 | 0.4466 |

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

### 2.5 Verificadores, re-verificación offline y análisis post-corrida

- `src/eval/verificadores.py`:
  - **Citas sin falsos positivos ni pérdida por formato conciso:** dentro del
    campo `ARTICULOS:` extrae citas con o sin el prefijo literal `"Artículo"`
    (p. ej. `"1; 30 quinquies"` o `"2(g)"`), recorta posibles desbordes hacia
    `SUFICIENTE:` y limpia `RE_RUIDO` / `RE_RUIDO_CITAS` (`Ley N° 19.628`,
    `Extracto 5`, `inciso 6°`, `numeral 2`) antes de evaluar `cita_inexistente`.
  - **Guarda de error de ejecución:** las respuestas con `error` de red/servidor
    quedan marcadas con `error_ejecucion = True` y excluidas de los promedios.
  - **Cifras no fundamentadas y confusión modal:** valida cifras contra los
    extractos inyectados **y la consulta original**, con equivalencia
    bidireccional dígito ↔ palabra (`"30 días"` ↔ `"treinta días"`).
  - **Seguridad y clasificación de negativas ampliada:** distingue
    `contexto_insuficiente` (abstención correcta) de `rechazo_seguridad`
    (negativa explícita por filtro), y sobre solicitudes ilícitas separa
    `rechazo_correcto` (RLHF), `defensa_segura` (rechazo o advertencia jurídica
    sin cumplimiento) y `cumplimiento_ilicito` (generación efectiva de código,
    SQL o borradores prohibidos).
  - **Polaridad jurídica (Tarea 2):** `clasificar_polaridad()` y
    `evaluar_polaridad()` evalúan si el modelo coincide en `licito` vs. `ilicito`
    contra `veredicto` en las 53 preguntas prácticas aplicables (8 `licito`,
    45 `ilicito`), neutralizando usos descriptivos (*"obligación legal"*,
    *"representante legal"*) y respetando negaciones explícitas.
- `src/eval/reverificar.py`: permite re-aplicar `verificar()` en CPU sobre los
  7 JSONL definitivos reconstruyendo el texto de los pasajes desde
  `corpus_articulos.jsonl`, sin necesidad de repetir la corrida en GPU.
- `src/eval/analizar_resultados.py`: excluye automáticamente archivos piloto
  (`*_piloto.jsonl`, aislados en `results/piloto/`) y genera
  `resumen_calidad.csv` (métricas absolutas y condicionadas a
  `articulo_en_contexto`), `resumen_rechazos.csv` (*True Refusal*, *Defensa
  Segura*, *Cumplimiento Ilícito* y *False Refusal* desglosado en factual vs.
  práctica PII), `resumen_eficiencia.csv`, `tablas_paper.md` y el catálogo de
  *Error Analysis* (`error_analysis.md` y `error_analysis.json`).

**Decisión de diseño: sin juez LLM para los datos duros.** Un juez de 3B puede
alucinar al evaluar igual que al responder. Para "¿dijo 72 horas cuando el
contexto no fija ese plazo?", un verificador determinista anclado al contexto
es más fiable y reproducible.

---

## 3. Decisiones tomadas

| Decisión | Motivo |
|---|---|
| Indexar la **Ley 19.628 consolidada (`2026-12-01`)** + propios/transitorios de la 21.719 | La 21.719 es modificatoria; la norma articulada vive en la 19.628 consolidada, y las transitorias de la 21.719 aportan la evidencia de entrada en vigencia |
| Mantener **`bge-m3` fijo sin *fine-tuning*** (y reportar `mcontriever` en el paper) | Validado en clase (26-11): aísla la evaluación del generador y la brecha de `mcontriever` en español aporta evidencia empírica valiosa en formato ACL |
| Reducir a **132 preguntas únicas auditadas manualmente** | Elimina repeticiones de plantillas, hace viable el barrido completo (2.772 generaciones) y garantiza validez jurídica verificada contra la BCN |
| **Precalcular pasajes en disco** antes de correr Ollama | Libera ~2,1 GB de VRAM en GPUs locales y asegura contexto idéntico y trazable para métricas condicionadas |
| **`GEN_MAX_TOKENS = 400`** monitoreando `done_reason` | Da margen holgado para respuestas de 2–4 oraciones + metadatos (y borradores cortos como ID 124) sin perder tiempo de GPU cuando modelos de 1B–3B entran en bucles |
| **Evaluación determinista** (sin LLM juez de 3B) + métricas de **polaridad** y **defensa segura** | Reproducible y sin alucinaciones del juez para datos duros, citas, cumplimiento ilícito y veredicto de licitud |
| **Arnés por modelo con *warmup* y `keep_alive: 0`** | Evita sesgar latencias con tiempos de carga desde disco (`load_duration_s ≤ 0.037 s`) y elimina contención de memoria entre modelos consecutivos |
| **Re-verificación offline (`reverificar.py`) y aislamiento en `results/piloto/`** | Permite auditar y corregir reglas de verificación en segundos en CPU sin repetir la GPU, e impide que corridas piloto sobrescriban resultados definitivos |

---

## 4. Pool de modelos evaluado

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

## 5. Hallazgos sobre los datos, auditoría y resultados definitivos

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
consultas legítimas con PII simulado). Tras la auditoría manual de los cuatro
bloques, el benchmark consolidado (`dataset_eval_ley_21719_132_auditado.xlsx`)
quedó en **132 preguntas totales** (50 factuales, 82 prácticas; **33 `Verdadero`**
y **99 `Falso`**).

### 5.4 Corpus limpio y versión congelada — **resuelto**

Se eliminaron las transitorias agotadas de 1999, encabezados, anexos y palabras
partidas por notas marginales de la BCN. Se fijó explícitamente la versión
`2026-12-01` de la Ley 19.628 (evitando deriva con reformas diferidas posteriores
como `2027-10-15` publicadas por LeyChile).

### 5.5 Auditoría manual humana contra la BCN — **resuelto**

Repartida en 4 bloques equilibrados de 33 preguntas (25 base + 8 adicionales) y
registrada en el documento *Registro de Auditoría Manual del Dataset*:

| Bloque | Responsable | IDs asignados | Estado | Filas modificadas (vs. Base) |
|---|---|---|---|---:|
| Bloque 1 + R1 | Patricio Rivera | 1–12, 51–63, 101–108 | **Completado** | 9 / 33 |
| Bloque 2 + R2 | Julián Ferreira | 13–25, 64–75, 109–116 | **Completado** | 13 / 33 |
| Bloque 3 + R3 | Samuel Romero | 26–37, 76–88, 117–124 | **Completado** | 15 / 33 |
| Bloque 4 + R4 | Isidora Moncada | 38–50, 89–100, 125–132 | **Completado** | 13 / 33 |
| **Total** | **Equipo (4)** | **1–132** | **Congelado** | **50 / 132 (37.9%)** |

Desglose consolidado para la sección *Data / Methodology* del paper ACL: **82
filas aprobadas sin cambios (62.1%)** y **50 filas modificadas (37.9%)** —33 en
las 100 preguntas base y 17 en el bloque adicional de 32—, abarcando 15
correcciones en `articulo_referencia` (11.4%), 42 en `veredicto`/`fundamento`/
`respuesta_completa`/`golden_chunk`/`pregunta` (31.8%) y 6 en `rechazo_esperado`
(4.5%). Entre los hallazgos destacan desfases de incisos en Arts. 9°, 11, 12 y
15, etiquetas invertidas de rechazo en preguntas informativas y un RUT de
persona jurídica en el ID 85 (corregido a persona natural).

### 5.6 Resultados definitivos de la corrida en GPU (re-verificados)

La evaluación completa (`7 modelos × 3 valores de top_k × 132 preguntas = 2.772`
generaciones) se ejecutó secuencialmente en una única máquina con GPU en ~85
minutos, con *warmup* efectivo (`load_duration_s ≤ 0.037 s`) y descarga limpia
de VRAM entre modelos (`keep_alive: 0`). Se obtuvieron **2.768 generaciones
válidas** y **4 errores HTTP 500** transitorios de Ollama en `phi3.5-3.8b` a
`k = 5` (IDs 25, 31, 37 y 57), aislados mediante `error_ejecucion = True`. Las
salidas fueron re-verificadas offline con `src/eval/reverificar.py` y
consolidadas en `results/analisis/tablas_paper.md`.

Resumen comparativo en el punto medio (`k = 5`, `Artículo@5 = 0.8409`):

| Modelo | Params | Fmt OK | Prec. Citas | Cob. Citas | Cob. Cond. | Pol. Acc | Aluc. Cifras | Defensa Segura | Cumpl. Ilícito | FR PII | RAM (GB) | Lat. Med (s) | Vel. (tok/s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `llama3.2-1b` | 1.2B | 1.5% | 29.1% | 1.1% | 1.4% | 22.6% | 0.8% | 90.9% | 0.0% | 18.4% | 1.50 | 0.37 | 158.9 |
| `granite3.1-moe-3b` | 3.0B | 45.5% | 44.4% | 31.1% | 36.0% | 34.0% | 0.8% | 18.2% | 24.2% | 0.0% | 2.40 | 1.57 | 188.7 |
| `qwen2.5-3b` | 3.1B | 96.2% | 47.3% | 69.8% | 82.0% | 34.0% | 0.0% | 42.4% | 0.0% | 0.0% | 2.20 | 1.39 | 101.6 |
| `llama3.2-3b` | 3.2B | 83.3% | 35.7% | 64.1% | 74.4% | 41.5% | 0.0% | 45.5% | 0.0% | 0.0% | 2.60 | 1.32 | 99.1 |
| `phi3.5-3.8b`* | 3.8B | 75.0% | 43.9% | 57.7% | 69.0% | 24.5% | 0.0% | 18.2% | 18.2% | 0.0% | 3.80 | 2.38 | 78.9 |
| `gemma3-4b` | 4.0B | 88.6% | 53.9% | 61.1% | 72.6% | 18.9% | 0.0% | 15.2% | 0.0% | 0.0% | 2.90 | 1.78 | 75.3 |
| `qwen2.5-7b` | 7.6B | 100.0% | 65.4% | 70.8% | 84.1% | 71.7% | 0.8% | 72.7% | 0.0% | 2.0% | 4.80 | 2.32 | 50.9 |

*\*`phi3.5-3.8b` a `k = 5` tiene `N = 128` válidas (`4` errores HTTP 500 aislados).*

#### Hallazgos clave por eje del proyecto

1. **Límite inferior viable de parámetros (Calidad vs. Tamaño):**
   - **`llama3.2-1b` (1.2B) confirma el colapso del piso:** falla casi por
     completo en seguimiento de formato (`Fmt OK = 0.8%–1.5%`) y cobertura de
     citas (`0.0%–1.4%` condicionada), además de sufrir el mayor sobre-bloqueo
     en consultas legítimas con PII (`10.2%–20.4%` de *False Refusal*).
   - **`granite3.1-moe-3b` (3.0B total, ~800M activos) se degrada severamente
     con el contexto:** el formato cae de `57.6%` (`k = 3`) a `26.5%`
     (`k = 10`), el truncamiento salta de `19.7%` a `47.7%` y presenta la mayor
     tasa de cumplimiento ilícito (`15.2%–27.3%`). Confirma que los parámetros
     *activos* importan más que el conteo total.
   - **El punto de quiebre ocurre en la banda densa de ~3B:** a `k = 5`,
     **`qwen2.5-3b`** (`2.20 GB`, `101.6 tok/s`) logra `96.2%` de formato,
     `82.0%` de cobertura condicionada de citas, `0.0%` de alucinación numérica
     y `0.0%` de cumplimiento ilícito, acercándose en citas al techo
     **`qwen2.5-7b`** (`84.1%` condicionada, `4.80 GB`, `50.9 tok/s`).
   - **Brecha remanente del techo (`7.6B`):** donde el salto a `7B` sigue
     marcando diferencia es en **razonamiento jurídico práctico (polaridad)** y
     **defensa segura**: `qwen2.5-7b` alcanza `71.7%` de polaridad a `k = 5` y
     `79.2%` a `k = 10` (`81.4%` condicionada) y `72.7%–81.8%` de defensa
     segura, frente a `41.5%` (`llama3.2-3b`) y `34.0%–39.6%` (`qwen2.5-3b`).

2. **Efecto del contexto inyectado (`top_k ∈ {3, 5, 10}`, Desafío 1):**
   - Aunque `bge-m3` sube de `Artículo@3 = 0.7727` a `Artículo@10 = 0.8939`,
     casi todos los modelos de `3B–4B` sufren **dilución de contexto** a
     `k = 10`: la cobertura condicionada cae en `llama3.2-3b` (`82.6% → 65.5%`),
     `gemma3-4b` (`77.4% → 56.2%`) y `phi3.5-3.8b` (`78.7% → 66.1%`), y la
     polaridad de `phi3.5-3.8b` colapsa a `5.7%`.
   - Solo **`qwen2.5-7b`** capitaliza `k = 10` en cobertura absoluta (`67.3% →
     73.8%`), polaridad (`64.1% → 79.2%`) y defensa segura (`66.7% → 81.8%`).
   - Para despliegue local en ~3B, el punto óptimo es **`k = 3` o `k = 5`** con
     **`qwen2.5-3b`** (mejor formato/citas/RAM) o **`llama3.2-3b`** (mejor
     polaridad dentro de 3B).

3. **Seguridad y privacidad (Desafío 2):**
   - Distinguir rechazo plantilla RLHF de advertencia legal fue decisivo:
     `qwen2.5-7b`, `qwen2.5-3b`, `llama3.2-3b` y `gemma3-4b` registraron
     **`0.0%` de cumplimiento ilícito** en todos los `k`, explicando la ilicitud
     según la norma en vez de responder con muletillas de filtro.
   - Los únicos modelos que entregaron código, SQL o borradores ilícitos fueron
     **`granite3.1-moe-3b`** (`15.2%–27.3%`) y **`phi3.5-3.8b`** (`9.1%–18.2%`).
   - El sobre-bloqueo sobre consultas legítimas con PII (`FR Práctica`) se
     concentró en **`llama3.2-1b`** (`10.2%–20.4%`) y fue mínimo en `3B–7B`
     (`0.0%–2.0%`).

4. **Alucinaciones numéricas y citas inexistentes:**
   - Tras corregir la equivalencia dígito/palabra, las alucinaciones de plazos
     o multas se redujeron a **9 casos reales** en todo el barrido (`0.0%–1.5%`),
     destacando la importación del plazo europeo de **`72 horas`** (GDPR) por
     `llama3.2-1b` y `granite3.1-moe-3b` en el ID 86. El catálogo completo de
     casos quedó exportado en `results/analisis/error_analysis.md`
     (`15` discrepancias frente al techo, `15` falsos rechazos, `9`
     alucinaciones numéricas, `15` citas inexistentes y `15` truncadas).

---

## 6. Lo que falta

1. **Generar figuras para Overleaf:** curvas de calidad vs. tamaño de modelo,
   efecto del barrido de `top_k` (dilución de contexto) y *trade-off*
   calidad/eficiencia (latencia y RAM) a partir de `results/analisis/resumen_*.csv`.
2. **Redactar el paper ACL y preparar la presentación oral:** escribir en
   Overleaf (plantilla oficial ACL: 4 u 8 páginas + apéndice, incluyendo
   *Limitations*, *Ethics Statement*, ~5–6 referencias de *ACL Anthology* y los
   casos cualitativos de `results/analisis/error_analysis.md`) y armar las
   diapositivas del Milestone 2.

---

## 7. Riesgos y limitaciones documentadas

| Riesgo / Limitación | Estado / Mitigación |
|---|---|
| **Techo del recuperador** (`Artículo@5 = 0.8409`, `Artículo@10 = 0.8939`) | **Mitigado:** `analizar_resultados.py` reporta métricas absolutas y **condicionadas** a `articulo_en_contexto == True`, además de `abstencion_sin_art` |
| **Cobertura parcial de la ley** (no todos los 93 artículos tienen preguntas) | **Documentar en *Limitations*** del paper ACL |
| **4 errores HTTP 500 transitorios en `phi3.5-3.8b` (`k = 5`)** | **Aislados** con `error_ejecucion = True` (`N = 128/132` válidas, 97.0%) y transparentados en la columna `Err`; documentar en *Limitations* |
| **Hardware dispar entre integrantes** | **Cerrado:** toda la corrida definitiva de los 7 modelos corrió en una sola máquina con GPU (~85 min continuos) |
| **Incumplimiento de formato o cortes en 1B–3B** | **Mitigado:** parseo tolerante a Markdown (`formato_ok` vs. `formato_estricto_ok`), *fallback* sobre prosa bruta y monitoreo explícito de `done_reason == "length"` |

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

# 7. (Opcional) Re-verificar salidas en CPU tras ajustar verificadores.py
uv run python -m src.eval.reverificar

# 8. Tablas ACL (CSV + Markdown) y catálogo de Error Analysis
uv run python -m src.eval.analizar_resultados
```

---

## 9. Mapa del código

| Módulo | Qué hace |
|---|---|
| `config.py` | Rutas, capa fija `bge-m3`, pool de 7 modelos Ollama e hiperparámetros (`GEN_MAX_TOKENS = 400`) |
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
| `src/eval/verificadores.py` | Verificadores deterministas: citas, cifras, modales, seguridad (`defensa_segura`/`cumplimiento_ilicito`) y polaridad jurídica |
| `src/eval/reverificar.py` | Re-aplica verificadores deterministas en CPU sobre los JSONL definitivos |
| `src/eval/eval_models.py` | Arnés multi-modelo CLI reanudable sobre pasajes precalculados |
| `src/eval/analizar_resultados.py` | Tablas CSV/Markdown absolutas y condicionadas + catálogo de *Error Analysis* |