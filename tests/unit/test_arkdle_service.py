"""Caso de uso do palpite com repositório em memória (o DynamoDB real é coberto em integration)."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import pytest

from priestess.application.arkdle import ArkdleService, NoRoundTodayError
from priestess.domain.arkdle import (
    ArkdleSession,
    GuessResult,
    Operator,
    OperatorCatalog,
    Participation,
    PlayerFinishedError,
    PlayerStatus,
    RoundNotOpenError,
    UnknownOperatorError,
)
from priestess.domain.calendar import closes_at, round_date
from priestess.domain.errors import ConflictError

ATTRS = {
    "gender": "Mulher",
    "faction": "Lungmen",
    "rarity": "6 estrelas",
    "class": "Guard",
    "subclass": "Swordmaster",
    "nationality": "Lungmen",
    "infection_status": "Infectado",
}
CHEN = Operator("chen", "Ch'en", ATTRS, aliases=("Chen",))
AMIYA = Operator("amiya", "Amiya", ATTRS)
CATALOG = OperatorCatalog([CHEN, AMIYA])
DAY = date(2026, 12, 22)
NOON_BRT = datetime(2026, 12, 22, 16, 0, tzinfo=UTC)  # 13h em São Paulo


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self.value = now

    def now(self) -> datetime:
        return self.value


class StaticCatalog:
    def get(self) -> OperatorCatalog:
        return CATALOG


@dataclass
class FakeRepo:
    session: ArkdleSession | None
    players: dict[str, Participation] = field(default_factory=dict)
    conflicts: int = 0
    on_conflict: Participation | None = None

    def get_session(self, guild_id, day):
        return self.session if self.session and self.session.round_date == day else None

    def get_participation(self, guild_id, day, user_id):
        return self.players.get(user_id)

    def save_guess(self, session, before, outcome, display_name, now):
        if self.conflicts:
            self.conflicts -= 1
            if self.on_conflict:
                self.players[self.on_conflict.user_id] = self.on_conflict
            raise ConflictError("outra requisição gravou antes")
        self.players[outcome.participation.user_id] = outcome.participation


def service(session, now=NOON_BRT, **repo_kwargs):
    repo = FakeRepo(session, **repo_kwargs)
    return ArkdleService(repo, StaticCatalog(), FixedClock(now)), repo


def active():
    return ArkdleSession("g", DAY, CHEN, closes_at(DAY), "s1").activate()


def test_dia_da_rodada_segue_sao_paulo():
    assert round_date(datetime(2026, 12, 23, 2, 0, tzinfo=UTC)) == DAY  # 23h do dia 22 em SP
    assert closes_at(DAY) == datetime(2026, 12, 23, 1, 0, tzinfo=UTC)


def test_acerto_grava_e_devolve_o_resultado():
    svc, repo = service(active())
    outcome = svc.submit_guess("g", "u", "Jogador", "chen")
    assert outcome.result is GuessResult.CORRECT and outcome.points == 30
    assert repo.players["u"].status is PlayerStatus.WON


def test_nome_desconhecido_nao_grava():
    svc, repo = service(active())
    with pytest.raises(UnknownOperatorError):
        svc.submit_guess("g", "u", "Jogador", "Ninguém")
    assert repo.players == {}


def test_sem_sessao_ou_sessao_agendada_e_sem_rodada():
    svc, _ = service(None)
    with pytest.raises(NoRoundTodayError):
        svc.submit_guess("g", "u", "Jogador", "chen")
    svc, _ = service(ArkdleSession("g", DAY, CHEN, closes_at(DAY), "s1"))
    with pytest.raises(NoRoundTodayError):
        svc.hints("g", "u")


def test_depois_das_22h_a_rodada_esta_fechada():
    late = datetime(2026, 12, 23, 1, 30, tzinfo=UTC)  # 22h30 em SP
    svc, _ = service(active(), now=late)
    with pytest.raises(RoundNotOpenError):
        svc.submit_guess("g", "u", "Jogador", "chen")


def test_conflito_com_jogador_que_ja_terminou_vira_erro_de_regra():
    won = Participation("u", PlayerStatus.WON, ("chen",), 30)
    svc, _ = service(active(), conflicts=1, on_conflict=won)
    with pytest.raises(PlayerFinishedError):
        svc.submit_guess("g", "u", "Jogador", "chen")


def test_conflito_com_jogador_ainda_jogando_reavalia_o_palpite():
    playing = Participation("u", PlayerStatus.PLAYING, ("amiya",), 0)
    svc, repo = service(active(), conflicts=1, on_conflict=playing)
    outcome = svc.submit_guess("g", "u", "Jogador", "chen")
    assert outcome.points == 15  # segundo palpite sobre o estado relido
    assert repo.players["u"].guesses == ("amiya", "chen")


def test_dicas_nao_gastam_tentativa():
    svc, repo = service(active())
    view = svc.hints("g", "u")
    assert len(view.hints) == 1 and view.attempts == 0 and view.max_attempts == 7
    assert repo.players == {}
