"""Normalização de respostas dos jogadores.

Regra do Documento Mestre (Arkdle e Guess Who): comparação sem diferenciar maiúsculas e com espaços
normalizados, sem fuzzy matching. Variações como "Chen" para "Ch'en" entram como aliases no
catálogo, não como tolerância automática.
"""

import unicodedata


def normalize_answer(text: str) -> str:
    """Forma canônica de um nome para comparação.

    NFKC unifica caracteres equivalentes (por exemplo, letras de largura total), casefold ignora
    maiúsculas de forma correta para Unicode, e os espaços repetidos viram um só.
    """
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())
