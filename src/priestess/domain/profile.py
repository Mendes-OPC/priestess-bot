"""Estatísticas do /perfil, calculadas a partir do histórico (Q341).

Nada aqui é gravado: as estatísticas saem das linhas do histórico de uma temporada. Assim não há
contador que possa divergir das participações.

Um Arkdle ainda com tentativas só conta depois que a rodada fecha (22h); até lá, a partida está em
andamento e fica fora da conta. Depois do fechamento, conta como erro.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from priestess.domain.calendar import closes_at
from priestess.domain.history import GAMES, HistoryEntry, RoundResult


@dataclass(frozen=True)
class GameStats:
    game: str
    """Escopo do jogo ("ARKDLE"...) ou "ALL" para o geral."""
    plays: int = 0
    wins: int = 0
    points: int = 0
    in_progress: int = 0

    @property
    def misses(self) -> int:
        return self.plays - self.wins

    @property
    def win_rate(self) -> float | None:
        """Entre 0 e 1; None sem partidas concluídas."""
        return self.wins / self.plays if self.plays else None


def settled(entry: HistoryEntry, now: datetime) -> RoundResult | None:
    """Resultado que conta nas estatísticas, ou None se a partida ainda está em andamento."""
    if entry.result is not RoundResult.PLAYING:
        return entry.result
    return RoundResult.MISSED if now >= closes_at(entry.round_date) else None


def compute_stats(entries: Iterable[HistoryEntry], now: datetime) -> dict[str, GameStats]:
    """Estatísticas por jogo e no geral ("ALL"), sempre com os três jogos presentes."""
    totals = {game: [0, 0, 0, 0] for game in (*GAMES, "ALL")}
    for entry in entries:
        result = settled(entry, now)
        for key in (entry.game, "ALL"):
            row = totals[key]
            row[2] += entry.points
            if result is None:
                row[3] += 1
                continue
            row[0] += 1
            row[1] += result is RoundResult.WON
    return {k: GameStats(k, *v) for k, v in totals.items()}
