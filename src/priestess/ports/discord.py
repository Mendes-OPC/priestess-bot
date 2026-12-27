"""Porta da API REST do Discord, usada pelo trabalho assíncrono e pelo agendador."""

from dataclasses import dataclass
from typing import Any, Protocol

from priestess.domain.errors import DomainError, InfrastructureError

TEXT_CHANNEL = 0
CATEGORY_CHANNEL = 4


class DiscordNotFoundError(InfrastructureError):
    """Recurso não existe mais (canal apagado, membro que saiu)."""


class DiscordForbiddenError(InfrastructureError):
    """Sem permissão, ou o bot foi removido da Guild."""


class AttachmentRejectedError(DomainError):
    """Anexo grande demais ou de origem que não é o CDN do Discord."""


@dataclass(frozen=True)
class Attachment:
    """Arquivo enviado junto com uma mensagem (mídia dos jogos, exportação na DM)."""

    filename: str
    data: bytes
    content_type: str = "image/png"


class AttachmentFetcher(Protocol):
    def fetch_attachment(self, url: str, max_bytes: int) -> bytes: ...


class DiscordGateway(Protocol):
    def channel_exists(self, channel_id: str) -> bool: ...

    def create_channel(
        self, guild_id: str, name: str, kind: int, parent_id: str | None = None
    ) -> str: ...

    def post_message(
        self, channel_id: str, content: str, attachment: Attachment | None = None
    ) -> str:
        """Publica sem menções (com um anexo, se houver) e devolve o ID da mensagem."""
        ...

    def is_member(self, guild_id: str, user_id: str) -> bool: ...

    def bot_in_guild(self, guild_id: str) -> bool:
        """O bot ainda está no servidor? (403 ou 404 ao ler o servidor = removido.)"""
        ...

    def direct_message(
        self, user_id: str, content: str, attachment: Attachment | None = None
    ) -> str:
        """Mensagem direta (abre o canal de DM se preciso) e devolve o ID da mensagem."""
        ...

    def edit_original(self, application_id: str, token: str, payload: dict[str, Any]) -> None:
        """Edita a resposta deferida de uma interação (webhook válido por 15 min)."""
        ...


class AsyncWork(Protocol):
    def submit(self, job: dict[str, Any]) -> None:
        """Entrega um trabalho à função agendada, de forma assíncrona (seção 6)."""
        ...
