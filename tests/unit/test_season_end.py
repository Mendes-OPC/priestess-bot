"""Fim de temporada (seção 6.4): anúncio com pódio, recuperação em ordem e idempotência."""

import random
from datetime import UTC, date, datetime, timedelta

from priestess.application.arkdle_round import ArkdleRound
from priestess.application.owner import OwnerAlerts
from priestess.application.ranking import RankingService
from priestess.application.rounds import RoundService
from priestess.application.season_end import SeasonEndService
from priestess.application.setup import GuildSetupService
from priestess.domain.arkdle import ArkdleSession, SessionStatus
from priestess.domain.calendar import closes_at
from priestess.domain.errors import InfrastructureError
from priestess.domain.guild import GuildConfig
from priestess.domain.season import season_from_days
from priestess.handlers.texts import ArkdleTexts, SeasonTexts
from tests.unit.test_scheduler import CATALOG, Arkdle, Catalog, Clock, Discord, Guilds, Ranking

T1 = season_from_days("t1", date(2026, 12, 1), date(2026, 12, 31))
T2 = season_from_days("t2", date(2027, 1, 1), date(2027, 1, 31))
T3 = season_from_days("t3", date(2027, 3, 1), date(2027, 3, 31))
END_T1 = T1.ends_at  # 01/01/2027 à 0h em São Paulo
LAST_DAY = date(2026, 12, 31)


class Seasons:
    def __init__(self, *seasons):
        self.items = list(seasons)
        self.announced_at: dict[tuple[str, str], str] = {}
        self.ended: list[str] = []

    def list_all(self):
        from dataclasses import replace

        return [replace(s, ended_at=END_T1) if s.season_id in self.ended else s for s in self.items]

    def mark_ended(self, season, now):
        if season.season_id in self.ended:
            return False
        self.ended.append(season.season_id)
        return True

    def announced(self, sid, gid):
        return (sid, gid) in self.announced_at

    def mark_announced(self, sid, gid, message_id, now):
        self.announced_at[(sid, gid)] = message_id


class OwnerDiscord(Discord):
    def __init__(self, dm_fails=False, **kw):
        super().__init__(**kw)
        self.dms: list[str] = []
        self.dm_fails = dm_fails

    def direct_message(self, uid, content):
        if self.dm_fails:
            raise InfrastructureError("DM fechada")
        self.dms.append(content)
        return "dm"


def ready(gid):
    channels = {"category": f"{gid}-cat", "arkdle": f"{gid}-arkdle", "ranking": f"{gid}-ranking"}
    return GuildConfig(gid, channels, setup_complete=True)


def build(*seasons, guilds=None, discord=None, rows=3):
    guilds = guilds or Guilds(ready("g"))
    discord = discord or OwnerDiscord()
    for config in guilds.items.values():
        for cid in config.channels.values():
            discord.channels[cid] = cid
    clock = Clock(END_T1)
    arkdle = Arkdle()
    repo = Seasons(*seasons)
    setup = GuildSetupService(guilds, discord, clock)
    game = ArkdleRound(arkdle, Catalog(), setup, ArkdleTexts(), random.Random(1))
    rounds = RoundService(guilds, repo, setup, clock, [game], ArkdleTexts())
    ranking = RankingService(repo, Ranking(rows), discord, clock)
    service = SeasonEndService(
        repo, guilds, rounds, ranking, setup, OwnerAlerts(discord, "owner"), clock, SeasonTexts()
    )
    return service, repo, discord, arkdle


def test_anuncia_o_podio_e_a_proxima_temporada_no_ranking():
    service, repo, discord, _ = build(T1, T2)
    report = service.end_due(END_T1)
    assert report.done == ["g"] and not report.failed
    channel, content = discord.posts[0]
    assert channel == "g-ranking"
    assert "temporada t1 terminou" in content and "🥇 jogador 0: 100 pts" in content
    assert "🥉 jogador 2" in content and "**t2** começa agora" in content
    assert repo.ended == ["t1"] and discord.dms == []  # há temporada vigente: sem aviso


def test_podio_pula_quem_saiu_do_servidor():
    discord = OwnerDiscord()
    discord.non_members = {"u00"}
    service, _, discord, _ = build(T1, T2, discord=discord)
    service.end_due(END_T1)
    assert "🥇 jogador 1" in discord.posts[0][1]


def test_sem_proxima_temporada_avisa_o_proprietario_uma_vez():
    service, repo, discord, _ = build(T1, T3)
    service.end_due(END_T1)
    service.end_due(END_T1)
    assert "**t3** começa em 01/03/2027" in discord.posts[0][1]
    assert len(discord.dms) == 1 and "não há temporada vigente" in discord.dms[0]


def test_aviso_que_falha_nao_impede_a_transicao():
    service, repo, _, _ = build(T1, discord=OwnerDiscord(dm_fails=True))
    assert not service.end_due(END_T1).failed and repo.ended == ["t1"]


def test_retentativa_nao_repete_o_anuncio():
    service, repo, discord, _ = build(T1, T2)
    service.end_due(END_T1)
    repo.ended.clear()  # simula falha logo antes de marcar a temporada como encerrada
    assert service.end_due(END_T1).done == [] and len(discord.posts) == 1
    assert repo.ended == ["t1"]


def test_falha_numa_guild_segura_a_transicao_e_preserva_as_outras():
    guilds = Guilds(ready("ruim"), ready("boa"))
    discord = OwnerDiscord(missing={"ruim-ranking"}, forbidden={"ruim"})
    service, repo, discord, _ = build(T1, T2, guilds=guilds, discord=discord)
    report = service.end_due(END_T1)
    assert report.done == ["boa"] and "ruim" in report.failed and repo.ended == []
    discord.missing.clear()
    discord.forbidden.clear()
    assert service.end_due(END_T1).done == ["ruim"] and repo.ended == ["t1"]


def test_transicoes_perdidas_sao_processadas_em_ordem():
    service, repo, discord, _ = build(T2, T1, T3)
    service.end_due(datetime(2027, 4, 2, 12, tzinfo=UTC))
    assert repo.ended == ["t1", "t2", "t3"]
    assert [c.split("**")[1] for _, c in discord.posts] == [
        "A temporada t1 terminou!",
        "A temporada t2 terminou!",
        "A temporada t3 terminou!",
    ]


def test_temporada_ainda_em_andamento_nao_e_encerrada():
    service, repo, discord, _ = build(T1)
    assert service.end_due(END_T1 - timedelta(hours=2)).done == [] and repo.ended == []


def test_encerra_a_rodada_do_ultimo_dia_que_ficou_aberta():
    service, _, discord, arkdle = build(T1, T2)
    session = ArkdleSession("g", LAST_DAY, CATALOG.get("chen"), closes_at(LAST_DAY), "t1")
    arkdle.sessions[("g", LAST_DAY)] = session.activate()
    service.end_due(END_T1)
    assert arkdle.sessions[("g", LAST_DAY)].status is SessionStatus.COMPLETED
    assert discord.posts[0][0] == "g-arkdle" and "Ch'en" in discord.posts[0][1]
    assert discord.posts[1][0] == "g-ranking"
