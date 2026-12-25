"""O Guess Who como jogo de mídia: silhueta publicada às 12h, arte original na revelação."""

from priestess.application.media_game import MediaGameSpec
from priestess.domain import guess_who

GUESS_WHO = MediaGameSpec(
    name="guess_who",
    rules=guess_who.RULES,
    snapshot=guess_who.snapshot,
    media_options=guess_who.media_options,
    attachment_name="guess-who.png",
    content_type="image/png",
)
