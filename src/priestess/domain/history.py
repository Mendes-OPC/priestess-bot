"""Histórico do jogador (/perfil): uma linha por rodada jogada, igual para os três jogos.

O histórico lê as participações já gravadas; nada aqui é escrito à parte. O resultado de cada jogo
é traduzido para três estados comuns, para que as estatísticas não precisem conhecer as regras de
cada jogo.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

GAMES = ("ARKDLE", "GUESS_WHO", "MUSIQUIZ")
"""Escopos dos jogos, os mesmos do ranking."""


class RoundResult(StrEnum):
    WON = "WON"
    MISSED = "MISSED"
    """Errou (Arkdle sem tentativas, palpite errado nos jogos de mídia)."""
    PLAYING = "PLAYING"
    """Arkdle ainda com tentativas. Depois do encerramento da rodada, conta como erro."""


@dataclass(frozen=True)
class HistoryEntry:
    game: str
    round_date: date
    season_id: str
    result: RoundResult
    points: int
    guesses: tuple[str, ...]
    """IDs palpitados, na ordem (um só nos jogos de mídia)."""
