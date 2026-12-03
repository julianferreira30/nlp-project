"""Capa de recuperacion compartida por todos los modelos evaluados.

El proyecto compara generadores, no recuperadores, asi que la recuperacion
tiene que ser identica para todos: el mismo indice, el mismo pooling y los
mismos pasajes para una pregunta dada. De lo contrario, una diferencia en las
respuestas no seria atribuible al tamano del modelo.

Los embeddings del corpus se calculan una vez y se guardan en disco: son 329
pasajes, pero recalcularlos en cada corrida de cada modelo seria tiempo
regalado y una fuente de variacion innecesaria.
"""

import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import (  # noqa: E402
    MAX_LENGTH,
    PROCESSED_DIR,
    RETRIEVER_BASE,
    RETRIEVER_POOLING,
)
from src.common.device import get_device  # noqa: E402
from src.rag.encoder import Codificador  # noqa: E402
from src.rag.index import construir_chunks  # noqa: E402


class Recuperador:
    """Recupera pasajes del corpus legal para una consulta."""

    def __init__(
        self,
        modelo: str = RETRIEVER_BASE,
        pooling: str = RETRIEVER_POOLING,
        cache: Path | None = None,
    ):
        """Carga el indice y los embeddings, calculandolos si hace falta.

        Args:
            modelo: Modelo de embeddings.
            pooling: Pooling del modelo; por omision el configurado.
            cache: Archivo donde guardar los embeddings del corpus. Si se
                omite, se deriva del modelo y el pooling.
        """

        self.modelo = modelo
        self.pooling = pooling
        self.chunks = construir_chunks()
        self.codificador = Codificador(
            modelo, get_device(), pooling=pooling, max_length=MAX_LENGTH
        )

        if cache is None:
            nombre = f"emb_{Path(modelo).name}_{pooling}.pt"
            cache = PROCESSED_DIR / nombre

        if cache.exists():
            # `weights_only=True` evita advertencias de deserializacion en
            # PyTorch 2.4+ y `map_location="cpu"` mantiene la matriz en CPU
            # para no retener VRAM innecesaria.
            self.emb = torch.load(cache, map_location="cpu", weights_only=True)
            if self.emb.shape[0] != len(self.chunks):
                # El corpus cambio desde que se guardo la cache
                self.emb = self._calcular(cache)
        else:
            self.emb = self._calcular(cache)

    def _calcular(self, cache: Path) -> torch.Tensor:
        """Codifica el corpus y guarda el resultado.

        Args:
            cache: Ruta donde escribir los embeddings.

        Returns:
            torch.Tensor: Embeddings de forma (n_chunks, hidden).
        """
        emb = self.codificador.codificar(
            [c["texto"] for c in self.chunks],
            batch_size=64,
            progreso=True,
            es_consulta=False,
        )
        torch.save(emb, cache)
        return emb

    def buscar_lote(
        self,
        preguntas: list[str],
        k: int = 5,
        batch_size: int = 32,
        progreso: bool = False,
    ) -> list[list[dict]]:
        """Devuelve los k pasajes mas similares para cada consulta del lote.

        Codificar en lote es mas rapido que llamar a `buscar` en un bucle y
        permite precalcular todo el benchmark de una sola vez.

        Args:
            preguntas: Consultas en lenguaje natural.
            k: Numero de pasajes a devolver por consulta.
            batch_size: Tamano de lote para el codificador.
            progreso: Si se muestra una barra de progreso al codificar.

        Returns:
            list[list[dict]]: Para cada pregunta, los pasajes ordenados por
                `score` descendente.
        """
        if not preguntas:
            return []

        q = self.codificador.codificar(
            preguntas,
            batch_size=batch_size,
            progreso=progreso,
            es_consulta=True,
        )
        scores = q @ self.emb.T
        top = torch.topk(scores, k=min(k, len(self.chunks)), dim=1)

        resultados: list[list[dict]] = []
        for vals, idxs in zip(top.values.tolist(), top.indices.tolist()):
            resultados.append(
                [
                    {**self.chunks[i], "score": round(float(s), 4)}
                    for s, i in zip(vals, idxs)
                ]
            )

        return resultados
        

    def buscar(self, pregunta: str, k: int = 5) -> list[dict]:
        """Devuelve los k pasajes mas similares a una unica pregunta.

        Args:
            pregunta: Consulta en lenguaje natural.
            k: Numero de pasajes a devolver.

        Returns:
            list[dict]: Pasajes con su `score`, de mayor a menor.
        """

        return self.buscar_lote([pregunta], k=k)[0]


if __name__ == "__main__":
    r = Recuperador()
    pregunta = "¿Cuándo entrará en vigencia la nueva ley de protección de datos personales?"
    print(f"Consulta: {pregunta}\n")
    for i, c in enumerate(r.buscar(pregunta, k=5), 1):
        print(f"{i}. [{c['score']}] {c['nombre_articulo']} ({c['norma']})")
        print(f"   {c['texto'][:150]}...\n")
