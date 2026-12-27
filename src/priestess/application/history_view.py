"""/perfil historico: páginas do histórico e o detalhe de uma rodada (Q322 e o Mestre, perfil).

A resposta de uma rodada só aparece depois da revelação (sessão COMPLETED): antes das 22h ela está
em jogo, e uma rodada cancelada nunca é revelada. Pelo mesmo motivo, os palpites de outro jogador
numa rodada não revelada ficam ocultos, porque um palpite certo é a própria resposta.
"""

from dataclasses import dataclass
from datetime import date

from priestess.application.profile import resolve_season
from priestess.domain.errors import DomainError, PriestessError
from priestess.domain.history import HistoryEntry, RoundResult
from priestess.domain.profile import settled
from priestess.domain.season import Season
from priestess.ports.clock import Clock
from priestess.ports.history_repository import HistoryRepository
from priestess.ports.round_lookup import NameLookup, RoundLookup, RoundSummary
from priestess.ports.season_repository import SeasonRepository

PAGE_SIZE = 10


class RoundNotInHistoryError(DomainError):
    """O jogador não jogou essa rodada."""


@dataclass(frozen=True)
class HistoryRow:
    entry: HistoryEntry
    summary: RoundSummary | None
    result: RoundResult
    """Como nas estatísticas: Arkdle sem tentativas restantes depois das 22h conta como erro."""

    @property
    def answer(self) -> str | None:
        """Nome da resposta, só se a rodada já foi revelada."""
        return self.summary.answer_name if self.summary and self.summary.revealed else None


@dataclass(frozen=True)
class HistoryPage:
    user_id: str
    season: Season
    rows: tuple[HistoryRow, ...]
    page: int
    """Começa em 0."""
    pages: int
    total: int


@dataclass(frozen=True)
class RoundDetail:
    user_id: str
    row: HistoryRow
    guesses: tuple[str, ...] | None
    """Nomes dos palpites, ou None quando ocultos (outro jogador, rodada não revelada)."""


class HistoryService:
    def __init__(
        self,
        history: HistoryRepository,
        seasons: SeasonRepository,
        rounds: RoundLookup,
        names: NameLookup,
        clock: Clock,
    ) -> None:
        self._history = history
        self._seasons = seasons
        self._rounds = rounds
        self._names = names
        self._clock = clock

    def page(
        self, guild_id: str, user_id: str, season_id: str | None = None, page: int = 0
    ) -> HistoryPage:
        season, entries = self._entries(guild_id, user_id, season_id)
        pages = max(1, -(-len(entries) // PAGE_SIZE))
        page = min(max(page, 0), pages - 1)
        chosen = entries[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        summaries = self._rounds.get_many(guild_id, [(e.round_date, e.game) for e in chosen])
        now = self._clock.now()
        rows = tuple(
            HistoryRow(e, summaries.get((e.round_date, e.game)), settled(e, now) or e.result)
            for e in chosen
        )
        return HistoryPage(user_id, season, rows, page, pages, len(entries))

    def detail(
        self,
        guild_id: str,
        viewer_id: str,
        user_id: str,
        season_id: str,
        day: date,
        game: str,
    ) -> RoundDetail:
        _, entries = self._entries(guild_id, user_id, season_id)
        entry = next((e for e in entries if e.round_date == day and e.game == game), None)
        if entry is None:
            raise RoundNotInHistoryError("Essa rodada não está no histórico.")
        summary = self._rounds.get_many(guild_id, [(day, game)]).get((day, game))
        row = HistoryRow(entry, summary, settled(entry, self._clock.now()) or entry.result)
        hidden = viewer_id != user_id and row.answer is None
        guesses = None if hidden else tuple(self._name(game, g) for g in entry.guesses)
        return RoundDetail(user_id, row, guesses)

    def _entries(
        self, guild_id: str, user_id: str, season_id: str | None
    ) -> tuple[Season, list[HistoryEntry]]:
        season = resolve_season(self._seasons.list_all(), season_id, self._clock.now())
        entries = self._history.list_entries(guild_id, user_id, season.first_day, season.last_day)
        return season, [e for e in entries if e.season_id == season.season_id]

    def _name(self, game: str, item_id: str) -> str:
        return self._names.name_of(game, item_id) or item_id


class CatalogNames:
    """NameLookup pelos catálogos já carregados na função HTTP (item ausente: None)."""

    def __init__(self, catalogs: dict[str, object]) -> None:
        self._catalogs = catalogs

    def name_of(self, game: str, item_id: str) -> str | None:
        provider = self._catalogs.get(game)
        if provider is None:
            return None
        try:
            item = provider.get().get(item_id)  # type: ignore[attr-defined]
        except (KeyError, PriestessError):
            return None  # catálogo indisponível: mostra o ID, o histórico segue acessível
        return getattr(item, "name", None) or getattr(item, "title", None)
