"""Rodada do Musiquiz: anexo de áudio, revelação em texto com os vencedores e catálogo ausente."""

import random
from dataclasses import replace

from priestess.application.media_round import MediaGameRound
from priestess.application.musiquiz import MUSIQUIZ
from priestess.application.rounds import RoundService
from priestess.application.setup import GuildSetupService
from priestess.domain.errors import CatalogNotPublishedError
from priestess.domain.guild import GuildConfig
from priestess.domain.media_game import MediaParticipation, SessionStatus
from priestess.domain.musiquiz import MusiquizCatalog
from priestess.handlers.texts import ArkdleTexts, MusiquizTexts
from priestess.ports.catalog import StoredMedia
from tests.unit.test_guess_who_round import FileDiscord, Repo
from tests.unit.test_musiquiz import clip, track
from tests.unit.test_scheduler import CLOSE_AT, DAY, OPEN_AT, SEASON, Clock, Guilds, Seasons

OGG = replace(track("alive", "Alive"), clip=clip("alive", "ogg"))


class Catalog:
    def __init__(self, catalog=None, published=True):
        self.catalog, self.published = catalog, published

    def get(self):
        if not self.published:
            raise CatalogNotPublishedError("O catálogo do Musiquiz ainda não foi publicado.")
        return self.catalog


class Media:
    """Corpo de cada trecho = semente cujo SHA-256 é o do catálogo (o id da faixa)."""

    def __init__(self, tracks):
        self.bodies = {t.clip.key: t.id.encode() for t in tracks}

    def read(self, key, version_id=None):
        return StoredMedia(self.bodies[key], "v1")


def build(tracks=(OGG,), published=True):
    guilds = Guilds(GuildConfig("g"))
    discord = FileDiscord()
    clock = Clock(OPEN_AT)
    setup = GuildSetupService(guilds, discord, clock)
    repo = Repo()
    catalog = Catalog(MusiquizCatalog(list(tracks)), published)
    game = MediaGameRound(
        MUSIQUIZ, repo, catalog, Media(tracks), setup, MusiquizTexts(), random.Random(1)
    )
    service = RoundService(guilds, Seasons(SEASON), setup, clock, [game], ArkdleTexts())
    return service, repo, discord


def test_abre_com_o_trecho_como_anexo_de_audio_sem_revelar_o_titulo():
    service, repo, discord = build()
    assert service.open_rounds(OPEN_AT).done == ["g"]
    channel, content = discord.posts[-1]
    assert channel == "g-musiquiz" and "Musiquiz" in content and "Alive" not in content
    attachment = discord.files[-1]
    assert attachment.filename == "musiquiz.ogg" and attachment.content_type == "audio/ogg"
    assert repo.get_session("g", DAY).status is SessionStatus.ACTIVE


def test_mp3_sai_como_audio_mpeg():
    service, _, discord = build(tracks=(track("speed", "Speed of Light"),))
    service.open_rounds(OPEN_AT)
    assert (discord.files[-1].filename, discord.files[-1].content_type) == (
        "musiquiz.mp3",
        "audio/mpeg",
    )


def test_sem_catalogo_publicado_o_jogo_fica_parado_sem_falha():
    service, repo, discord = build(published=False)
    report = service.open_rounds(OPEN_AT)
    assert report.done == ["g"] and report.failed == {}
    assert repo.get_session("g", DAY) is None and discord.posts == []
    assert service.close_rounds(CLOSE_AT).failed == {}


def test_revelacao_em_texto_com_titulo_artista_duracao_e_vencedores():
    service, repo, discord = build()
    service.open_rounds(OPEN_AT)
    repo.players[("g", DAY)] = [
        MediaParticipation("u1", "alive", True, 15, "Ama*ya"),
        MediaParticipation("u2", "speed", False, 0, "Kal'tsit"),
        MediaParticipation("u3", "alive", True, 15, "Doutor"),
    ]
    service.close_rounds(CLOSE_AT)
    content = discord.posts[-1][1]
    assert "**Alive**, de Monster Siren Records (trecho de 12 s)" in content
    assert "Acertaram (2 de 3): Ama\\*ya, Doutor." in content
    assert discord.files[-1] is None  # sem mídia de revelação: o trecho já foi ouvido
    assert repo.get_session("g", DAY).status is SessionStatus.COMPLETED


def test_textos_sem_jogadores_e_com_muitos_vencedores():
    texts = MusiquizTexts()
    service, repo, _ = build()
    service.open_rounds(OPEN_AT)
    session = repo.get_session("g", DAY)
    assert "Ninguém arriscou hoje." in texts.revealed(session, [], 0, True)
    assert "Ninguém acertou." in texts.revealed(session, [], 4, True)
    many = [MediaParticipation(f"u{i}", "alive", True, 15, f"P{i}") for i in range(13)]
    line = texts.revealed(session, many, 20, True).splitlines()[1]
    assert line.startswith("Acertaram (13 de 20): P0, P1") and line.endswith("P9 e mais 3.")
    assert "Alive" not in texts.opened(session) and "Alive" not in texts.cancelled()
