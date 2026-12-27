"""Setup da Guild, abertura/encerramento das rodadas e ranking, com fakes em memória."""

import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from priestess.application.arkdle_round import ArkdleRound
from priestess.application.owner import OwnerAlerts
from priestess.application.ranking import NoSeasonError, RankingService
from priestess.application.rounds import RoundService
from priestess.application.setup import NO_PERMISSION, GuildSetupService
from priestess.domain.arkdle import (
    ArkdleSession,
    Operator,
    OperatorCatalog,
    Participation,
    PlayerStatus,
    SessionStatus,
)
from priestess.domain.errors import ConflictError
from priestess.domain.guild import GuildConfig
from priestess.domain.season import Season
from priestess.handlers.texts import ArkdleTexts
from priestess.ports.discord import DiscordForbiddenError, DiscordNotFoundError
from priestess.ports.ranking_repository import RankingRow

OPEN_AT = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)  # 12h em São Paulo
CLOSE_AT = datetime(2026, 12, 23, 1, 0, tzinfo=UTC)  # 22h em São Paulo
DAY = date(2026, 12, 22)
ATTRS = {"gender": "Mulher", "class": "Guard"}
CATALOG = OperatorCatalog([Operator("chen", "Ch'en", ATTRS), Operator("amiya", "Amiya", ATTRS)])
SEASON = Season("T1", OPEN_AT - timedelta(days=1), OPEN_AT + timedelta(days=30))


class Clock:
    def __init__(self, now):
        self.value = now

    def now(self):
        return self.value


class Guilds:
    def __init__(self, *configs):
        self.items = {c.guild_id: c for c in configs}

    def get(self, gid):
        return self.items.get(gid)

    def ensure(self, gid, now):
        return self.items.setdefault(gid, GuildConfig(gid))

    def save_channel(self, gid, key, cid):
        c = self.items[gid]
        self.items[gid] = replace(c, channels={**c.channels, key: cid})

    def finish_setup(self, gid, complete, error):
        self.items[gid] = replace(self.items[gid], setup_complete=complete, setup_error=error)

    def list_active(self):
        return [g for g, c in self.items.items() if c.active]

    def deactivate(self, gid, reason):
        self.items[gid] = replace(self.items[gid], active=False)


class Discord:
    def __init__(self, forbidden=(), missing=()):
        self.channels: dict[str, str] = {}
        self.posts: list[tuple[str, str]] = []
        self.forbidden, self.missing = set(forbidden), set(missing)
        self.non_members: set[str] = set()
        self.removed: set[str] = set()

    def channel_exists(self, cid):
        return cid in self.channels

    def create_channel(self, gid, name, kind, parent_id=None):
        if gid in self.forbidden:
            raise DiscordForbiddenError("403")
        cid = f"{gid}-{name}"
        self.channels[cid] = name
        return cid

    def post_message(self, cid, content):
        if cid in self.missing or cid not in self.channels:
            raise DiscordNotFoundError("404")
        self.posts.append((cid, content))
        return f"msg-{len(self.posts)}"

    def is_member(self, gid, uid):
        return uid not in self.non_members

    def bot_in_guild(self, gid):
        return gid not in self.removed


class Arkdle:
    def __init__(self):
        self.sessions: dict[tuple[str, date], ArkdleSession] = {}
        self.picks: dict[str, dict] = {}
        self.players: dict[tuple[str, date], list[Participation]] = {}
        self.revealed: set[tuple[str, date]] = set()

    def get_session(self, gid, day):
        return self.sessions.get((gid, day))

    def create_session(self, session, selection, now):
        key = (session.guild_id, session.round_date)
        if key in self.sessions:
            return False
        self.sessions[key] = session
        self.picks.setdefault(session.guild_id, {})[session.answer.id] = now
        return True

    def save_transition(self, before, after, public_message_id=None):
        key = (before.guild_id, before.round_date)
        if self.sessions[key].status is not before.status:
            raise ConflictError("mudou")
        self.sessions[key] = after

    def last_used(self, gid):
        return self.picks.get(gid, {})

    def list_participations(self, gid, day):
        return self.players.get((gid, day), [])

    def reveal_pending(self, gid, day):
        s = self.sessions.get((gid, day))
        return bool(s) and s.status is SessionStatus.COMPLETED and (gid, day) not in self.revealed

    def mark_revealed(self, gid, day, message_id):
        self.revealed.add((gid, day))


class Seasons:
    def __init__(self, *seasons):
        self.items = list(seasons)

    def list_all(self):
        return self.items


class Catalog:
    def get(self):
        return CATALOG


def build(guilds, discord, now=OPEN_AT, seasons=(SEASON,)):
    clock = Clock(now)
    arkdle = Arkdle()
    setup = GuildSetupService(guilds, discord, clock)
    game = ArkdleRound(arkdle, Catalog(), setup, ArkdleTexts(), random.Random(1))
    service = RoundService(guilds, Seasons(*seasons), setup, clock, [game], ArkdleTexts())
    return service, arkdle


# --- Setup -------------------------------------------------------------------------------------


def test_setup_cria_categoria_e_canais_uma_vez():
    guilds, discord = Guilds(), Discord()
    setup = GuildSetupService(guilds, discord, Clock(OPEN_AT))
    config = setup.ensure("g")
    assert config.setup_complete
    assert set(config.channels) == {"category", "arkdle", "guess_who", "musiquiz", "ranking"}
    created = len(discord.channels)
    setup.ensure("g")
    assert len(discord.channels) == created  # idempotente


def test_setup_recria_so_o_canal_apagado():
    guilds, discord = Guilds(), Discord()
    setup = GuildSetupService(guilds, discord, Clock(OPEN_AT))
    first = setup.ensure("g")
    del discord.channels[first.channel("ranking")]
    second = setup.ensure("g")
    assert second.channel("arkdle") == first.channel("arkdle")
    assert second.channel("ranking") in discord.channels


def test_setup_sem_permissao_fica_incompleto():
    guilds, discord = Guilds(), Discord(forbidden={"g"})
    config = GuildSetupService(guilds, discord, Clock(OPEN_AT)).ensure("g")
    assert not config.setup_complete and config.setup_error == NO_PERMISSION


# --- Abertura ----------------------------------------------------------------------------------


def test_abertura_faz_setup_sorteia_publica_e_ativa():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord)
    report = service.open_rounds(OPEN_AT)
    assert report.done == ["g"] and not report.failed
    session = arkdle.sessions[("g", DAY)]
    assert session.status is SessionStatus.ACTIVE and session.season_id == "T1"
    assert "Arkdle de hoje começou" in discord.posts[0][1]
    assert session.answer.name not in discord.posts[0][1]


def test_abertura_repetida_nao_publica_de_novo():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, _ = build(guilds, discord)
    service.open_rounds(OPEN_AT)
    service.open_rounds(OPEN_AT)
    assert len(discord.posts) == 1


def test_data_vem_do_horario_programado_nao_do_relogio():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord, now=OPEN_AT + timedelta(minutes=50))
    service.open_rounds(OPEN_AT)
    assert ("g", DAY) in arkdle.sessions


def test_abertura_tardia_e_descartada():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord, now=OPEN_AT + timedelta(hours=2))
    report = service.open_rounds(OPEN_AT)
    assert report.skipped == {"*": "abertura tardia"} and arkdle.sessions == {}


def test_reconciliacao_aceita_atraso_maior_na_abertura():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord, now=OPEN_AT + timedelta(hours=3))
    report = service.open_rounds(OPEN_AT, late_limit=timedelta(hours=4))
    assert report.done == ["g"] and ("g", DAY) in arkdle.sessions


def test_sem_temporada_nao_abre():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord, seasons=())
    assert service.open_rounds(OPEN_AT).skipped == {"*": "sem temporada"}
    assert arkdle.sessions == {}


def test_sem_temporada_avisa_o_proprietario():
    class OwnerDiscord(Discord):
        dms: list[str] = []

        def direct_message(self, uid, content):
            self.dms.append((uid, content))
            return "dm"

    discord = OwnerDiscord()
    clock = Clock(OPEN_AT)
    guilds = Guilds(GuildConfig("g"))
    setup = GuildSetupService(guilds, discord, clock)
    service = RoundService(
        guilds,
        Seasons(),
        setup,
        clock,
        [ArkdleRound(Arkdle(), Catalog(), setup, ArkdleTexts())],
        ArkdleTexts(),
        owner=OwnerAlerts(discord, "dono"),
    )
    service.open_rounds(OPEN_AT)
    ((uid, content),) = discord.dms
    assert uid == "dono" and "22/12/2026" in content and "/temporada criar" in content


def test_uma_guild_com_erro_nao_para_as_outras():
    guilds = Guilds(GuildConfig("ruim"), GuildConfig("boa"))
    service, arkdle = build(guilds, Discord(forbidden={"ruim"}))
    report = service.open_rounds(OPEN_AT)
    assert report.done == ["boa"] and "ruim" in report.failed
    assert ("ruim", DAY) not in arkdle.sessions


def test_canal_apagado_e_recriado_antes_de_publicar():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord)
    GuildSetupService(guilds, discord, Clock(OPEN_AT)).ensure("g")
    del discord.channels[guilds.get("g").channel("arkdle")]
    assert service.open_rounds(OPEN_AT).done == ["g"]
    assert arkdle.sessions[("g", DAY)].status is SessionStatus.ACTIVE


# --- Encerramento ------------------------------------------------------------------------------


def test_encerramento_revela_uma_vez():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord)
    service.open_rounds(OPEN_AT)
    arkdle.players[("g", DAY)] = [
        Participation("u1", PlayerStatus.WON, ("chen",), 30),
        Participation("u2", PlayerStatus.PLAYING, ("amiya",)),
    ]
    service.close_rounds(CLOSE_AT)
    service.close_rounds(CLOSE_AT)  # retentativa
    reveals = [c for _, c in discord.posts if "encerrado" in c]
    assert len(reveals) == 1 and "1 de 2 acertaram" in reveals[0]
    assert arkdle.sessions[("g", DAY)].status is SessionStatus.COMPLETED


def test_sessao_nunca_publicada_e_cancelada_sem_revelar():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    service, arkdle = build(guilds, discord)
    s = ArkdleSession("g", DAY, CATALOG.get("chen"), CLOSE_AT, "T1")
    arkdle.sessions[("g", DAY)] = s
    service.close_rounds(CLOSE_AT)
    assert arkdle.sessions[("g", DAY)].status is SessionStatus.CANCELLED
    assert discord.posts == []


# --- Ranking -----------------------------------------------------------------------------------


class Ranking:
    def __init__(self, n):
        self.rows = [
            RankingRow(f"u{i:02d}", f"jogador {i}", 100 - i, 1, 1, f"{i:04d}") for i in range(n)
        ]
        self.hidden: set[str] = set()

    def _visible(self):
        return [r for r in self.rows if r.user_id not in self.hidden]

    def page(self, g, s, scope, after, limit):
        return [r for r in self._visible() if after is None or r.sort_key > after][:limit]

    def get_row(self, g, s, scope, uid):
        return next((r for r in self._visible() if r.user_id == uid), None)

    def count_ahead(self, g, s, scope, key):
        return sum(1 for r in self._visible() if r.sort_key < key)

    def hide(self, g, s, uid):
        self.hidden.add(uid)


def test_ranking_pula_quem_saiu_e_completa_a_pagina():
    ranking, discord = Ranking(15), Discord()
    discord.non_members = {"u02", "u05"}
    page = RankingService(Seasons(SEASON), ranking, discord, Clock(OPEN_AT)).page(
        "g", "u12", "ALL", None
    )
    assert [r.user_id for _, r in page.rows][:3] == ["u00", "u01", "u03"]
    assert len(page.rows) == 10 and ranking.hidden == {"u02", "u05"}
    assert page.next_cursor == page.rows[-1][1].sort_key
    assert page.own[0] == 11  # u12 com dois à frente escondidos


def test_ranking_ultima_pagina_sem_cursor():
    page = RankingService(Seasons(SEASON), Ranking(3), Discord(), Clock(OPEN_AT)).page(
        "g", "x", "ALL", None
    )
    assert page.next_cursor is None and page.own is None
    assert [p for p, _ in page.rows] == [1, 2, 3]


def test_ranking_sem_temporada():
    with pytest.raises(NoSeasonError):
        RankingService(Seasons(), Ranking(1), Discord(), Clock(OPEN_AT)).page("g", "u", "ALL", None)


def test_temporadas_nao_se_sobrepoem():
    from priestess.domain.season import InvalidSeasonError, check_no_overlap

    nova = Season("T2", SEASON.ends_at - timedelta(days=1), SEASON.ends_at + timedelta(days=30))
    with pytest.raises(InvalidSeasonError):
        check_no_overlap(nova, [SEASON])
    check_no_overlap(replace(nova, starts_at=SEASON.ends_at), [SEASON])


# --- Bot removido ------------------------------------------------------------------------------


def test_bot_removido_desativa_a_guild_sem_falhar():
    guilds = Guilds(GuildConfig("fora"), GuildConfig("boa"))
    discord = Discord(forbidden={"fora"})
    discord.removed = {"fora"}
    service, _ = build(guilds, discord)
    report = service.open_rounds(OPEN_AT)
    assert report.done == ["boa"] and report.failed == {}
    assert report.skipped == {"fora": "bot removido do servidor"}
    assert guilds.items["fora"].active is False and guilds.list_active() == ["boa"]


def test_sem_permissao_mas_ainda_no_servidor_continua_falha():
    guilds = Guilds(GuildConfig("g"))
    service, _ = build(guilds, Discord(forbidden={"g"}))
    report = service.open_rounds(OPEN_AT)
    assert "g" in report.failed and guilds.items["g"].active is True


# --- Ciclo com mais de um jogo -----------------------------------------------------------------


class BrokenGame:
    name = "quebrado"

    def __init__(self):
        self.calls = 0

    def open_guild(self, config, day, season, now):
        self.calls += 1
        raise ConflictError("falhou")

    def close_guild(self, config, guild_id, day):
        raise ConflictError("falhou")


def test_um_jogo_com_erro_nao_impede_o_outro_na_mesma_guild():
    guilds, discord = Guilds(GuildConfig("g")), Discord()
    clock = Clock(OPEN_AT)
    setup = GuildSetupService(guilds, discord, clock)
    arkdle, broken = Arkdle(), BrokenGame()
    arkdle_game = ArkdleRound(arkdle, Catalog(), setup, ArkdleTexts(), random.Random(1))
    service = RoundService(
        guilds, Seasons(SEASON), setup, clock, [broken, arkdle_game], ArkdleTexts()
    )

    report = service.open_rounds(OPEN_AT)

    assert broken.calls == 1
    assert arkdle.get_session("g", OPEN_AT.date()).status is SessionStatus.ACTIVE
    assert report.done == [] and report.failed["g"].startswith("quebrado: ConflictError")

    closing = service.close_rounds(CLOSE_AT)
    assert "quebrado" in closing.failed["g"]
    assert arkdle.get_session("g", OPEN_AT.date()).status is SessionStatus.COMPLETED
