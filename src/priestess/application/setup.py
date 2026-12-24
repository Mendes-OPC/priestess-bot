"""Setup idempotente da Guild (seção 6.3): só cria o que falta, gravando cada canal na hora."""

import logging

from priestess.domain.errors import InfrastructureError, PriestessError
from priestess.domain.guild import CATEGORY, CATEGORY_NAME, CHANNELS, GuildConfig
from priestess.ports.clock import Clock
from priestess.ports.discord import (
    CATEGORY_CHANNEL,
    TEXT_CHANNEL,
    Attachment,
    DiscordForbiddenError,
    DiscordGateway,
    DiscordNotFoundError,
)
from priestess.ports.guild_repository import GuildRepository

logger = logging.getLogger("priestess.setup")

NO_PERMISSION = "sem permissão para gerenciar canais"
BOT_REMOVED = "bot removido do servidor"


class SetupIncompleteError(PriestessError):
    """A Guild ainda não tem os canais; a próxima execução tenta de novo."""


class GuildSetupService:
    def __init__(self, guilds: GuildRepository, discord: DiscordGateway, clock: Clock) -> None:
        self._guilds = guilds
        self._discord = discord
        self._clock = clock

    def ensure(self, guild_id: str) -> GuildConfig:
        config = self._guilds.ensure(guild_id, self._clock.now())
        try:
            category = self._existing(config.channel(CATEGORY))
            if category is None:
                category = self._discord.create_channel(guild_id, CATEGORY_NAME, CATEGORY_CHANNEL)
                self._guilds.save_channel(guild_id, CATEGORY, category)
            for key, name in CHANNELS:
                if self._existing(config.channel(key)) is None:
                    channel = self._discord.create_channel(guild_id, name, TEXT_CHANNEL, category)
                    self._guilds.save_channel(guild_id, key, channel)
        except DiscordForbiddenError:
            logger.warning("Setup incompleto na Guild %s: %s", guild_id, NO_PERMISSION)
            self._guilds.finish_setup(guild_id, False, NO_PERMISSION)
            return self._guilds.get(guild_id) or config
        self._guilds.finish_setup(guild_id, True, None)
        return self._guilds.get(guild_id) or config

    def _existing(self, channel_id: str | None) -> str | None:
        """O ID salvo, se o canal ainda existe. Renomear não quebra: a busca é pelo ID."""
        if channel_id and self._discord.channel_exists(channel_id):
            return channel_id
        return None

    def post(
        self, config: GuildConfig, key: str, content: str, attachment: Attachment | None = None
    ) -> str:
        """Publica no canal do bot. Canal apagado: refaz o setup e publica no canal novo."""
        channel = config.channel(key)
        try:
            if channel:
                return self._send(channel, content, attachment)
        except DiscordNotFoundError:
            logger.warning("Canal %s sumiu na Guild %s; refazendo o setup", key, config.guild_id)
        self._guilds.finish_setup(config.guild_id, False, f"canal {key} não encontrado")
        config = self.ensure(config.guild_id)
        channel = config.channel(key)
        if not config.setup_complete or not channel:
            raise SetupIncompleteError(config.setup_error or "setup incompleto")
        return self._send(channel, content, attachment)

    def _send(self, channel: str, content: str, attachment: Attachment | None) -> str:
        if attachment is None:
            return self._discord.post_message(channel, content)
        return self._discord.post_message(channel, content, attachment)

    def deactivate_if_removed(self, guild_id: str, error: Exception) -> bool:
        """Depois de uma falha de acesso, confere se o bot saiu e, se saiu, desativa a Guild.

        A Guild sai do índice de ativas (o histórico fica) e para de gerar falhas e alarmes
        todos os dias. A reinstalação a reativa pelo setup. Devolve se desativou.
        """
        access = (DiscordForbiddenError, DiscordNotFoundError, SetupIncompleteError)
        if not isinstance(error, access):
            return False
        try:
            if self._discord.bot_in_guild(guild_id):
                return False
        except InfrastructureError:
            logger.exception("Não consegui conferir se o bot ainda está em %s", guild_id)
            return False
        logger.warning("Bot removido da Guild %s: desativando", guild_id)
        self._guilds.deactivate(guild_id, BOT_REMOVED)
        return True
