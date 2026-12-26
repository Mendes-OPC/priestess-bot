"""O Musiquiz como jogo de mídia: trecho de áudio publicado às 12h, título e artista às 22h.

Não há mídia de revelação: o próprio trecho já foi ouvido, e a resposta sai em texto.
"""

from priestess.application.media_game import MediaGameSpec
from priestess.domain import musiquiz

MUSIQUIZ = MediaGameSpec(
    name="musiquiz",
    rules=musiquiz.RULES,
    snapshot=musiquiz.snapshot,
    media_options=musiquiz.media_options,
    attachment_stem="musiquiz",
)
