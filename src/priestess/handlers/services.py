"""Dependências que os handlers de comando recebem, montadas na raiz de composição."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from priestess.application.arkdle import ArkdleService
from priestess.application.catalog_admin import CatalogStatusQuery
from priestess.application.exports import ExportRequests
from priestess.application.history_view import HistoryService
from priestess.application.installs import GuildInstallService
from priestess.application.media_game import MediaGameService
from priestess.application.profile import ProfileService
from priestess.application.seasons import SeasonQueries
from priestess.ports.discord import AsyncWork


@dataclass(frozen=True)
class Services:
    arkdle: ArkdleService
    async_work: AsyncWork
    seasons: SeasonQueries
    installs: GuildInstallService
    catalog: CatalogStatusQuery
    media_games: Mapping[str, MediaGameService] = field(default_factory=dict)
    """Serviço de cada jogo de mídia, pelo nome da especificação ("guess_who")."""
    profiles: ProfileService | None = None
    histories: HistoryService | None = None
    exports: ExportRequests | None = None
