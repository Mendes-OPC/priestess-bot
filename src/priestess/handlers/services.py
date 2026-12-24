"""Dependências que os handlers de comando recebem, montadas na raiz de composição."""

from dataclasses import dataclass

from priestess.application.arkdle import ArkdleService
from priestess.application.catalog_admin import CatalogStatusQuery
from priestess.application.guess_who import GuessWhoService
from priestess.application.installs import GuildInstallService
from priestess.application.seasons import SeasonQueries
from priestess.ports.discord import AsyncWork


@dataclass(frozen=True)
class Services:
    arkdle: ArkdleService
    async_work: AsyncWork
    seasons: SeasonQueries
    installs: GuildInstallService
    catalog: CatalogStatusQuery
    guess_who: GuessWhoService | None = None
