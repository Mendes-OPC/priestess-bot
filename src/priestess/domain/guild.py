"""Configuração de uma Guild (seções 6.3 e 7.2 da arquitetura)."""

from collections.abc import Mapping
from dataclasses import dataclass, field

CATEGORY = "category"
CATEGORY_NAME = "PRIESTESS BOT"
CHANNELS: tuple[tuple[str, str], ...] = (
    ("arkdle", "arkdle"),
    ("guess_who", "guess-who"),
    ("musiquiz", "musiquiz"),
    ("ranking", "ranking"),
)
"""(chave na configuração, nome do canal criado). Os canais são achados pelo ID, nunca pelo nome."""


@dataclass(frozen=True)
class GuildConfig:
    guild_id: str
    channels: Mapping[str, str] = field(default_factory=dict)
    setup_complete: bool = False
    active: bool = True
    setup_error: str | None = None

    def channel(self, key: str) -> str | None:
        return self.channels.get(key)
