"""Porta da configuração das Guilds (AP-01 e AP-02)."""

from datetime import datetime
from typing import Protocol

from priestess.domain.guild import GuildConfig


class GuildRepository(Protocol):
    def get(self, guild_id: str) -> GuildConfig | None: ...

    def ensure(self, guild_id: str, now: datetime) -> GuildConfig:
        """Cria a configuração se não existir (ativa, setup pendente) e devolve a atual."""
        ...

    def save_channel(self, guild_id: str, key: str, channel_id: str) -> None:
        """Grava um canal assim que ele é criado, para que o setup retome de onde parou."""
        ...

    def finish_setup(self, guild_id: str, complete: bool, error: str | None) -> None: ...

    def list_active(self) -> list[str]:
        """IDs das Guilds ativas, pelo índice esparso do GSI1."""
        ...

    def deactivate(self, guild_id: str, reason: str) -> None:
        """Bot removido: sai do índice, mas o histórico é preservado."""
        ...
