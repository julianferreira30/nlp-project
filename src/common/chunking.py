"""Troceado de texto conservando offsets de caracter.

Port de `chunk_text_with_offsets` / `overlaps` de CERA
(`generate_triplets_train.py`). Los offsets son esenciales: son los que
permiten saber que chunk solapa con el span de evidencia anotado y, mas
adelante, proyectar ese span sobre los tokens para la mascara de racionales.
"""


def chunk_text_with_offsets(
    text: str,
    chunk_size: int = 100,
    chunk_overlap: int = 25,
) -> list[dict]:
    """Trocea un texto en ventanas solapadas de palabras.

    Args:
        text: Texto a trocear.
        chunk_size: Numero de palabras por chunk.
        chunk_overlap: Palabras compartidas entre chunks consecutivos.
            Debe ser menor que `chunk_size`.

    Returns:
        list[dict]: Chunks con las claves `text`, `char_start` y `char_end`,
            donde los offsets delimitan el chunk dentro del texto original.
            Lista vacia si `text` no tiene palabras.

    Raises:
        ValueError: Si `chunk_overlap` es mayor o igual que `chunk_size`
            (produciria un bucle infinito).
    """
    if chunk_overlap >= chunk_size:
        raise ValueError(
            f"chunk_overlap ({chunk_overlap}) debe ser menor que "
            f"chunk_size ({chunk_size})"
        )

    words = text.split()
    if not words:
        return []

    # Posicion de cada palabra en el texto original. Avanzar `pos` evita que
    # una palabra repetida se localice en una aparicion anterior.
    char_positions = []
    pos = 0
    for w in words:
        start = text.find(w, pos)
        end = start + len(w)
        char_positions.append((start, end))
        pos = end

    chunks = []
    stride = chunk_size - chunk_overlap
    i = 0
    while i < len(words):
        end_word = min(i + chunk_size, len(words))

        chunks.append(
            {
                "text": " ".join(words[i:end_word]),
                "char_start": char_positions[i][0],
                "char_end": char_positions[end_word - 1][1],
            }
        )

        # La ultima ventana ya llego al final: no generar un chunk redundante.
        if end_word == len(words):
            break

        i += stride

    return chunks


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    """Indica si dos spans de caracteres se solapan.

    Args:
        a_start: Inicio del primer span.
        a_end: Fin del primer span.
        b_start: Inicio del segundo span.
        b_end: Fin del segundo span.

    Returns:
        bool: True si los spans [a_start, a_end] y [b_start, b_end] se cruzan.
    """
    return not (b_end < a_start or b_start > a_end)
