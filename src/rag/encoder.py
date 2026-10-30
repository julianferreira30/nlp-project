"""Codificador denso con pooling configurable y atencion por token.

Envuelve el modelo de Hugging Face y centraliza dos detalles de los que
depende todo lo demas:

**El pooling.** CERA promedia por el token CLS (`last_hidden_state[:, 0]`),
pero el pooling oficial de Contriever es la media enmascarada de los estados
ocultos. Con CLS, el modelo sin ajustar produce embeddings degenerados y el
ranking llega a invertirse, asi que el baseline honesto necesita la media.
Ambos modos estan disponibles para poder contrastarlos.

**La implementacion de la atencion.** Desde transformers 5, el backend `sdpa`
ignora `output_attentions=True` y devuelve una lista vacia en vez de fallar.
Como el termino KL de CERA se calcula sobre esas atenciones, el entrenamiento
parecería avanzar mientras la alineacion no se aplica en absoluto. Por eso se
fuerza `eager` cuando se piden atenciones.
"""

import torch
import torch.nn.functional as F
from transformers import AutoModel, AutoTokenizer


def pooling_cls(hidden: torch.Tensor, attn_mask: torch.Tensor) -> torch.Tensor:
    """Representa la secuencia con el estado oculto del token CLS.

    Args:
        hidden: Estados ocultos de forma (batch, seq, hidden).
        attn_mask: Mascara de atencion, no utilizada en este modo.

    Returns:
        torch.Tensor: Embeddings de forma (batch, hidden).
    """
    return hidden[:, 0]


def pooling_media(hidden: torch.Tensor, attn_mask: torch.Tensor) -> torch.Tensor:
    """Promedia los estados ocultos ignorando el relleno.

    Args:
        hidden: Estados ocultos de forma (batch, seq, hidden).
        attn_mask: Mascara de atencion de forma (batch, seq).

    Returns:
        torch.Tensor: Embeddings de forma (batch, hidden).
    """
    mask = attn_mask.unsqueeze(-1).to(hidden.dtype)
    return (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-9)


POOLINGS = {"cls": pooling_cls, "media": pooling_media}


def importancia_tokens(
    attentions: tuple[torch.Tensor, ...],
    attn_mask: torch.Tensor,
    modo: str,
) -> torch.Tensor:
    """Calcula cuanta atencion recibe cada token en la ultima capa.

    El objetivo de alineacion de CERA compara esta distribucion con la mascara
    de racionales. Que token mide "la atencion del modelo" depende del pooling:

    - Con CLS, el embedding es el estado del token CLS, asi que lo pertinente
      es cuanto atiende CLS a cada token (fila 0 de la matriz).
    - Con media, todos los tokens contribuyen al embedding, de modo que lo
      pertinente es la atencion que cada token *recibe* del resto, promediada
      sobre las posiciones de consulta validas.

    Args:
        attentions: Atenciones por capa, cada una de forma
            (batch, cabezas, seq, seq).
        attn_mask: Mascara de atencion de forma (batch, seq).
        modo: `cls` o `media`.

    Returns:
        torch.Tensor: Distribucion sobre tokens de forma (batch, seq).

    Raises:
        ValueError: Si no se recibieron atenciones, senal de que el modelo se
            cargo sin `attn_implementation="eager"`.
    """
    if not attentions:
        raise ValueError(
            "El modelo no devolvio atenciones. Cargalo con "
            'attn_implementation="eager": el backend sdpa ignora '
            "output_attentions sin avisar."
        )

    # (batch, cabezas, seq, seq) -> (batch, seq, seq), promediando cabezas
    att = attentions[-1].mean(dim=1)

    if modo == "cls":
        return att[:, 0, :]

    # Atencion recibida: se promedia sobre las posiciones de consulta reales
    # para que el relleno no diluya el resultado.
    mask = attn_mask.to(att.dtype)
    recibida = (att * mask.unsqueeze(-1)).sum(dim=1)
    return recibida / mask.sum(dim=1, keepdim=True).clamp(min=1e-9)


class Codificador:
    """Codifica consultas y pasajes a embeddings normalizados."""

    def __init__(
        self,
        modelo: str,
        dispositivo: torch.device,
        pooling: str = "media",
        max_length: int = 256,
        con_atenciones: bool = False,
        prefijo_consulta: str = "",
        prefijo_pasaje: str = "",
    ):
        """Carga el modelo y el tokenizador.

        Args:
            modelo: Nombre o ruta del modelo de Hugging Face.
            dispositivo: Dispositivo de computo.
            pooling: `media` (oficial de Contriever) o `cls` (el de CERA).
            max_length: Longitud maxima de secuencia.
            con_atenciones: Si el modelo debe poder devolver atenciones, lo
                que obliga a usar el backend `eager`.
            prefijo_consulta: Prefijo que el modelo espera en las consultas.
                La familia E5 se entreno con "query: " y degrada sin el.
            prefijo_pasaje: Prefijo que el modelo espera en los pasajes,
                p. ej. "passage: ".

        Raises:
            ValueError: Si el pooling solicitado no existe.
        """
        if pooling not in POOLINGS:
            raise ValueError(
                f"pooling {pooling!r} desconocido; usa {sorted(POOLINGS)}"
            )

        self.pooling = pooling
        self.max_length = max_length
        self.dispositivo = dispositivo
        self.con_atenciones = con_atenciones
        self.prefijo_consulta = prefijo_consulta
        self.prefijo_pasaje = prefijo_pasaje

        self.tokenizer = AutoTokenizer.from_pretrained(modelo)
        self.modelo = AutoModel.from_pretrained(
            modelo,
            attn_implementation="eager" if con_atenciones else "sdpa",
        ).to(dispositivo)
        self.modelo.eval()

    def tokenizar(self, textos: list[str]) -> dict:
        """Tokeniza un lote y lo mueve al dispositivo.

        Args:
            textos: Cadenas a tokenizar.

        Returns:
            dict: Tensores de entrada listos para el modelo.
        """
        return self.tokenizer(
            textos,
            padding=True,
            truncation=True,
            max_length=self.max_length,
            return_tensors="pt",
        ).to(self.dispositivo)

    def adelante(self, entradas: dict) -> tuple[torch.Tensor, tuple | None]:
        """Ejecuta el modelo y aplica el pooling.

        Args:
            entradas: Salida de `tokenizar`.

        Returns:
            tuple: Embeddings normalizados de forma (batch, hidden) y las
                atenciones por capa, o None si no se pidieron.
        """
        salida = self.modelo(**entradas, output_attentions=self.con_atenciones)
        emb = POOLINGS[self.pooling](
            salida.last_hidden_state, entradas["attention_mask"]
        )
        emb = F.normalize(emb, p=2, dim=1)
        return emb, (salida.attentions if self.con_atenciones else None)

    @torch.no_grad()
    def codificar(
        self,
        textos: list[str],
        batch_size: int = 32,
        progreso: bool = False,
        es_consulta: bool | None = None,
    ) -> torch.Tensor:
        """Codifica una lista de textos por lotes.

        Args:
            textos: Cadenas a codificar.
            batch_size: Tamano de lote.
            progreso: Si se muestra una barra de progreso.
            es_consulta: True para anteponer el prefijo de consulta, False
                para el de pasaje. None no antepone nada.

        Returns:
            torch.Tensor: Embeddings normalizados en CPU, de forma
                (len(textos), hidden).
        """
        if es_consulta is True and self.prefijo_consulta:
            textos = [self.prefijo_consulta + t for t in textos]
        elif es_consulta is False and self.prefijo_pasaje:
            textos = [self.prefijo_pasaje + t for t in textos]

        iterador = range(0, len(textos), batch_size)
        if progreso:
            from tqdm import tqdm

            iterador = tqdm(iterador, desc=f"codificando ({self.pooling})")

        trozos = []
        for i in iterador:
            emb, _ = self.adelante(self.tokenizar(textos[i : i + batch_size]))
            trozos.append(emb.detach().cpu())

        return torch.cat(trozos, dim=0)
