"""/perfil (Dia 27): estatísticas a partir do histórico, temporada e partida em andamento."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from priestess.application.profile import ProfileService, SeasonNotFoundError
from priestess.domain.history import HistoryEntry, RoundResult
from priestess.domain.profile import compute_stats
from priestess.domain.season import season_from_days
from priestess.handlers.texts import profile_text

BETA = season_from_days("beta-2026-12", date(2026, 12, 23), date(2026, 12, 31))
T1 = season_from_days("2027-t1", date(2027, 1, 1), date(2027, 3, 31))
BEFORE_22H = datetime(2026, 12, 28, 20, 0, tzinfo=UTC)  # 17h em São Paulo
AFTER_22H = datetime(2026, 12, 29, 2, 0, tzinfo=UTC)  # 23h do dia 28


def entry(game, day, result, points=0, season="beta-2026-12"):
    return HistoryEntry(game, date(2026, 12, day), season, result, points, ("x",))


ENTRIES = [
    entry("ARKDLE", 28, RoundResult.PLAYING),
    entry("MUSIQUIZ", 26, RoundResult.WON, 15),
    entry("GUESS_WHO", 26, RoundResult.MISSED),
    entry("ARKDLE", 25, RoundResult.WON, 7),
    entry("ARKDLE", 24, RoundResult.MISSED),
]


def test_estatisticas_por_jogo_e_no_geral():
    stats = compute_stats(ENTRIES, BEFORE_22H)
    ark = stats["ARKDLE"]
    assert (ark.plays, ark.wins, ark.misses, ark.points, ark.in_progress) == (2, 1, 1, 7, 1)
    assert stats["ALL"].plays == 4 and stats["ALL"].points == 22
    assert stats["ALL"].win_rate == 0.5
    assert stats["GUESS_WHO"].win_rate == 0.0


def test_arkdle_em_andamento_vira_erro_depois_das_22h():
    stats = compute_stats(ENTRIES, AFTER_22H)
    assert stats["ARKDLE"].plays == 3 and stats["ARKDLE"].in_progress == 0
    assert stats["ARKDLE"].misses == 2


def test_sem_partidas_a_taxa_nao_existe():
    stats = compute_stats([], BEFORE_22H)
    assert stats["MUSIQUIZ"].plays == 0 and stats["MUSIQUIZ"].win_rate is None


class History:
    def __init__(self, entries=ENTRIES):
        self.entries, self.asked = entries, None

    def list_entries(self, guild_id, user_id, first_day, last_day):
        self.asked = (guild_id, user_id, first_day, last_day)
        return self.entries


class Seasons:
    def __init__(self, *seasons):
        self.seasons = list(seasons)

    def list_all(self):
        return self.seasons


class Clock:
    def __init__(self, now=BEFORE_22H):
        self._now = now

    def now(self):
        return self._now


def test_perfil_usa_a_temporada_vigente_e_seus_dias():
    history = History()
    profile = ProfileService(history, Seasons(BETA, T1), Clock()).profile("g", "u")
    assert profile.season == BETA and profile.total.plays == 4
    assert history.asked == ("g", "u", date(2026, 12, 23), date(2026, 12, 31))


def test_temporada_anterior_pelo_id_e_linhas_de_outra_temporada_ignoradas():
    other = [*ENTRIES, entry("MUSIQUIZ", 31, RoundResult.WON, 15, season="outra")]
    now = datetime(2027, 1, 10, 15, 0, tzinfo=UTC)
    service = ProfileService(History(other), Seasons(BETA, T1), Clock(now))
    profile = service.profile("g", "u", " beta-2026-12 ")
    assert profile.season == BETA and profile.stats["MUSIQUIZ"].plays == 1
    with pytest.raises(SeasonNotFoundError, match="'2026-t9'"):
        service.profile("g", "u", "2026-t9")


def test_sem_temporada_vigente_orienta_a_opcao():
    now = datetime(2027, 5, 1, tzinfo=UTC)
    with pytest.raises(SeasonNotFoundError, match="opção temporada"):
        ProfileService(History(), Seasons(BETA, T1), Clock(now)).profile("g", "u")


def test_texto_do_perfil():
    profile = ProfileService(History(), Seasons(BETA), Clock()).profile("g", "u")
    own = profile_text(profile, own=True)
    assert own.startswith("📊 **Seu perfil** · temporada beta-2026-12")
    assert "**Geral: 4 partidas · 2 acertos · 2 erros · 50% · 22 pts**" in own
    assert "Arkdle: 2 partidas · 1 acertos · 1 erros · 50% · 7 pts" in own
    assert "1 partida do Arkdle em andamento" in own
    other = profile_text(replace(profile, user_id="42"), own=False)
    assert "Perfil de <@42>" in other
    empty = ProfileService(History([]), Seasons(BETA), Clock()).profile("g", "u")
    assert "Nenhuma partida nesta temporada." in profile_text(empty, own=True)
