"""Configuracion central del proyecto.

Un unico lugar para rutas, modelos e hiperparametros, de modo que los
scripts de ingesta, entrenamiento y evaluacion no dupliquen constantes
(en CERA cada script redefinia las suyas).
"""

from pathlib import Path

# --------------------------------------------------------------------------
# Rutas
# --------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"                  # Texto fuente de la ley
ANNOT_DIR = DATA_DIR / "annotations"        # Preguntas con evidencia anotada
PROCESSED_DIR = DATA_DIR / "processed"      # Tripletas, splits, indices

MODELS_DIR = ROOT / "models"                # Checkpoints del retriever
RESULTS_DIR = ROOT / "results"              # Metricas y juicios

for _d in (RAW_DIR, ANNOT_DIR, PROCESSED_DIR, MODELS_DIR, RESULTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Corpus legal parseado: un registro por articulo, con offsets de caracter
CORPUS_FILE = PROCESSED_DIR / "corpus_articulos.jsonl"

# --------------------------------------------------------------------------
# Retriever
# --------------------------------------------------------------------------
# CERA usa facebook/contriever, que es monolingue en ingles. mContriever es
# la version multilingue del mismo modelo: misma arquitectura BERT y mismo
# pooling por CLS, de modo que la extraccion de atencion CLS->token y las dos
# perdidas de CERA funcionan sin modificar la arquitectura.
RETRIEVER_BASE = "facebook/mcontriever-msmarco"

# CERA trunca a 128 tokens porque sus chunks son de 50 palabras en ingles.
# La prosa juridica en espanol produce mas tokens por palabra, asi que
# truncar a 128 cortaria los chunks por la mitad y, con ellos, las mascaras
# de racionales.
MAX_LENGTH = 256

# --------------------------------------------------------------------------
# Chunking
# --------------------------------------------------------------------------
# CERA usa ventanas de 50 palabras con solape de 10 sobre abstracts
# biomedicos. Un articulo de ley es una unidad semantica mucho mas larga y
# autocontenida, de ahi la ventana mas amplia.
CHUNK_SIZE = 100
CHUNK_OVERLAP = 25

# --------------------------------------------------------------------------
# Generacion de tripletas
# --------------------------------------------------------------------------
N_NEGATIVES = 5
SEED = 42

# --------------------------------------------------------------------------
# Fine-tuning (triplet + KL de alineacion de atencion)
# --------------------------------------------------------------------------
BATCH_SIZE = 8
LR = 1e-6
EPOCHS = 10
MARGIN = 0.2
LAMBDA_RAT = 0.05       # Peso del termino KL sobre la perdida de triplete
EPS = 1e-8
WARMUP_RATIO = 0.1
CHECKPOINT_EPOCHS = {2, 4, 6, 8, 10}

# --------------------------------------------------------------------------
# Evaluacion
# --------------------------------------------------------------------------
K_VALUES = [1, 3, 5, 10, 20, 50]

# --------------------------------------------------------------------------
# Generacion local (Ollama)
# --------------------------------------------------------------------------
# Todo el pipeline generativo corre en la maquina del usuario: el objeto del
# proyecto es responder consultas sobre datos personales sin enviarlos a
# ningun tercero.
GEN_MODEL = "qwen3:8b"          # Genera la respuesta citando articulos
JUDGE_MODEL = "llama3.1:8b"     # Juez LLM: familia distinta, para evitar
                                # que el modelo se evalue a si mismo
GEN_TOP_K = 5                   # Articulos recuperados que entran al prompt
