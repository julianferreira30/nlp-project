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
RAW_DIR = DATA_DIR / "raw"                  # Texto fuente de la ley (BCN)
ANNOT_DIR = DATA_DIR / "annotations"        # Preguntas con evidencia anotadas y auditadas
PROCESSED_DIR = DATA_DIR / "processed"      # Tripletas, splits, indices

MODELS_DIR = ROOT / "models"                # Checkpoints del retriever
RESULTS_DIR = ROOT / "results"              # Metricas y juicios

for _d in (RAW_DIR, ANNOT_DIR, PROCESSED_DIR, MODELS_DIR, RESULTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Corpus legal parseado: un registro por articulo, con offsets de caracter
CORPUS_FILE = PROCESSED_DIR / "corpus_articulos.jsonl"

# Benchmark definitivo de 132 preguntas auditadas manualmente y sus pasajes
# Top-10 precalculados con bge-m3. Precalcular los pasajes desacopla PyTorch
# de Ollama (libera ~2,1 GB de VRAM para los generadores locales) y garantiza
# que todos los modelos reciban exactamente el mismo contexto.
DATASET_132_FILE = PROCESSED_DIR / "dataset_132.jsonl"
PASAJES_132_FILE = PROCESSED_DIR / "pasajes_132.jsonl"

# --------------------------------------------------------------------------
# Retriever 
# --------------------------------------------------------------------------
# La recuperacion es la capa FIJA del experimento: el objeto de estudio es el
# generador, asi que todos los modelos deben recibir exactamente los mismos
# pasajes. Se eligio comparando candidatos sobre la particion de prueba
# (ver src/eval/comparar_retrievers.py y results/comparacion_retrievers.json):
#
#   candidato            Articulo@5    MRR
#   bge-m3                   0.7136   0.4951   <- elegido
#   e5-base                  0.6533   0.4414
#   e5-large                 0.6332   0.4868
#   mcontriever (CERA)       0.5578   0.3406
#   BM25                     0.5075   0.2868
#
# mContriever es el punto de partida de CERA, pero rinde un 28% menos que
# bge-m3 en este corpus. Como el recuperador no es la variable del estudio,
# conviene el mejor disponible para que no sea el cuello de botella.
RETRIEVER_BASE = "BAAI/bge-m3"
RETRIEVER_POOLING = "cls"       # El pooling oficial de bge-m3

# Alternativas, conservadas para reproducir la comparacion
RETRIEVER_ALTERNATIVAS = {
    "mcontriever": ("facebook/mcontriever-msmarco", "media"),
    "e5-base": ("intfloat/multilingual-e5-base", "media"),
    "e5-large": ("intfloat/multilingual-e5-large", "media"),
}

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

# Pool bajo evaluacion: la banda objetivo son los ~3B de parametros. Cada
# modelo aporta un contraste distinto, no solo un punto mas en la curva.
MODELOS_BANDA = [
    # (etiqueta, modelo en Ollama, parametros declarados, nota)
    ("llama3.2-3b", "llama3.2:3b", 3.2, "referencia de la banda"),
    ("qwen2.5-3b", "qwen2.5:3b", 3.1, "fuerte en espanol a este tamano"),
    ("gemma3-4b", "gemma3:4b", 4.0, "techo de la banda"),
    ("phi3.5-3.8b", "phi3.5:3.8b", 3.8, "filtros de seguridad agresivos"),
    ("granite3.1-moe-3b", "granite3.1-moe:3b", 3.0, "MoE: ~800M activos"),
]

# Anclas fuera de la banda. Sin un punto que falle por debajo y otro que
# acote por arriba, se puede afirmar que 3B funciona, pero no que 3B sea el
# limite inferior viable, que es la pregunta del proyecto.
MODELOS_ANCLA = [
    ("llama3.2-1b", "llama3.2:1b", 1.2, "piso: debe degradarse"),
    ("qwen2.5-7b", "qwen2.5:7b", 7.6, "techo de referencia"),
]

MODELOS = MODELOS_BANDA + MODELOS_ANCLA

# Generacion determinista: el objeto de estudio es el modelo, no el muestreo.
GEN_TEMPERATURA = 0.0
# El prompt pide 2 a 4 oraciones + 2 lineas de metadatos (~70-160 tokens; la
# respuesta gold mas larga ronda ~100 tokens). 400 tokens da margen holgado
# sin perder tiempo de GPU cuando un modelo de 1B-3B entra en bucles.
GEN_MAX_TOKENS = 400 
GEN_SEED = 42
# El numero de pasajes inyectados NO es una constante del diseno, es una
# variable del experimento: con el recuperador elegido, Articulo@5 es 0.71 y
# Articulo@10 sube a 0.83, pero al coste de mas contexto. Ese balance entre
# peso del modelo y contexto inyectado es el desafio 1 del proyecto, asi que
# se barre en vez de fijarse.
GEN_TOP_K = 5
GEN_TOP_K_BARRIDO = [3, 5, 10]

OLLAMA_HOST = "http://127.0.0.1:11434" # Uso de IPv4 explicito (en vez de "Localhost") para evitar problemas de resolucion
