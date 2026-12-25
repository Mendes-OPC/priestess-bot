"""/catalogo enviar|status: comandos do proprietário (seção 8.3).

Enviar responde deferido: baixar o anexo do CDN do Discord e gravar no S3 ficam com a função
agendada. Aqui só se confere o que dá para ver sem baixar (nome e tamanho do arquivo).
"""

from typing import Any

from priestess.application.catalog_admin import ARKDLE, GUESS_WHO, MAX_CATALOG_BYTES, MUSIQUIZ
from priestess.domain.arkdle import InvalidCatalogError
from priestess.handlers import texts
from priestess.handlers.interaction import Interaction, deferred_private, private_message
from priestess.handlers.services import Services

GAMES = (("Arkdle", ARKDLE), ("Guess Who", GUESS_WHO), ("Musiquiz", MUSIQUIZ))


def upload(interaction: Interaction, services: Services) -> dict[str, Any]:
    game = str(interaction.options.get("jogo", ARKDLE))
    if game not in dict(GAMES).values():
        raise InvalidCatalogError("Escolha o jogo do catálogo.")
    file = interaction.attachment("arquivo")
    if not file or not str(file.get("filename", "")).lower().endswith(".json"):
        raise InvalidCatalogError("Envie o catálogo como um arquivo .json.")
    if int(file.get("size", 0)) > MAX_CATALOG_BYTES:
        raise InvalidCatalogError(f"O arquivo passa de {MAX_CATALOG_BYTES // 1024} KB.")
    services.async_work.submit(
        {
            "action": "upload_catalog",
            "game": game,
            "url": file["url"],
            "application_id": interaction.application_id,
            "token": interaction.token,
        }
    )
    return deferred_private()


def status(interaction: Interaction, services: Services) -> dict[str, Any]:
    return private_message(texts.catalog_status(services.catalog.status()))
