"""Abertura e encerramento do Guess Who no ciclo diário, com fakes em memória."""

import random

import pytest

from priestess.application.guess_who import GUESS_WHO
from priestess.application.media_round import MAX_START_ATTEMPTS, MediaGameRound
from priestess.application.rounds import RoundService
from priestess.application.setup import GuildSetupService
from priestess.domain.errors import InfrastructureError
from priestess.domain.guess_who import GuessWhoCatalog
from priestess.domain.guild import GuildConfig
from priestess.domain.media_game import MediaIntegrityError, MediaParticipation, SessionStatus
from priestess.handlers.texts import ArkdleTexts, GuessWhoTexts
from priestess.ports.catalog import StoredMedia
from tests.unit.test_guess_who import AMIYA, CHEN
from tests.unit.test_scheduler import (
    CLOSE_AT,
    DAY,
    OPEN_AT,
    SEASON,
    Arkdle,
    Clock,
    Discord,
    Guilds,
    Seasons,
)

CATALOG = GuessWhoCatalog([CHEN, AMIYA])


class Repo(Arkdle):
    def __init__(self):
        super().__init__()
        self.failures: dict[tuple, int] = {}
        self.published: set[tuple] = set()

    def save_transition(self, before, after, public_message_id=None, closed_by=None):
        super().save_transition(before, after, public_message_id)
        if public_message_id:
            self.published.add((before.guild_id, before.round_date))

    def reveal_pending(self, gid, day):
        s = self.sessions.get((gid, day))
        if not s or (gid, day) in self.revealed:
            return False
        cancelled = s.status is SessionStatus.CANCELLED and (gid, day) in self.published
        return s.status is SessionStatus.COMPLETED or cancelled

    def record_start_failure(self, gid, day, error):
        self.failures[(gid, day)] = self.failures.get((gid, day), 0) + 1
        return self.failures[(gid, day)]


class Catalog:
    def get(self):
        return CATALOG


class Media:
    """Conteúdo de cada chave = bytes cujo SHA-256 é o do catálogo (fixtures de test_guess_who)."""

    def __init__(self, corrupt=(), down=False):
        self.corrupt, self.down, self.reads = set(corrupt), down, []

    def read(self, key, version_id=None):
        self.reads.append((key, version_id))
        if self.down:
            raise InfrastructureError("S3 fora")
        body = b"corrompido" if key in self.corrupt else SEEDS[key].encode()
        return StoredMedia(body, "v1")


def _seeds():
    from tests.unit.test_guess_who import ref

    names = {"chen": ("chen-e0", "chen-e2"), "amiya": ("amiya",)}
    found = {}
    for bases in names.values():
        for base in bases:
            for suffix in ("obscured", "original"):
                seed = f"{base}-{suffix}"
                found[ref(seed).key] = seed
    return found


SEEDS = _seeds()


class FileDiscord(Discord):
    def __init__(self, fail_posts=0, **kw):
        super().__init__(**kw)
        self.files, self.fail_posts = [], fail_posts

    def post_message(self, cid, content, attachment=None):
        if self.fail_posts:
            self.fail_posts -= 1
            raise InfrastructureError("Discord 500")
        message_id = super().post_message(cid, content)
        self.files.append(attachment)
        return message_id


def build(discord=None, media=None):
    guilds = Guilds(GuildConfig("g"))
    discord = discord or FileDiscord()
    clock = Clock(OPEN_AT)
    setup = GuildSetupService(guilds, discord, clock)
    repo, media = Repo(), media or Media()
    game = MediaGameRound(
        GUESS_WHO, repo, Catalog(), media, setup, GuessWhoTexts(), random.Random(1)
    )
    service = RoundService(guilds, Seasons(SEASON), setup, clock, [game], ArkdleTexts())
    return service, repo, discord, media


# --- Abertura ----------------------------------------------------------------------------------


def test_abre_com_a_silhueta_como_anexo_sem_revelar_o_nome():
    service, repo, discord, _ = build()
    assert service.open_rounds(OPEN_AT).done == ["g"]
    session = repo.get_session("g", DAY)
    assert session.status is SessionStatus.ACTIVE
    channel, content = discord.posts[-1]
    assert channel == "g-guess-who" and "Guess Who" in content
    assert session.answer.name not in content
    attachment = discord.files[-1]
    assert attachment.filename == "guess-who.png"  # nunca o nome do operador
    assert attachment.data == SEEDS[session.media.published.key].encode()


def test_snapshot_guarda_a_versao_conferida_e_a_publicacao_rele_essa_versao():
    service, repo, _, media = build()
    service.open_rounds(OPEN_AT)
    session = repo.get_session("g", DAY)
    assert session.media.published.version_id == "v1"
    assert media.reads == [(session.media.published.key, None), (session.media.published.key, "v1")]


def test_abertura_repetida_nao_publica_de_novo():
    service, _, discord, _ = build()
    service.open_rounds(OPEN_AT)
    service.open_rounds(OPEN_AT)
    assert len(discord.files) == 1


def test_imagem_corrompida_nao_cria_sessao_nem_publica():
    from tests.unit.test_guess_who import ref

    corrupt = {ref(s).key for s in ("chen-e0-obscured", "chen-e2-obscured", "amiya-obscured")}
    service, repo, discord, _ = build(media=Media(corrupt=corrupt))
    report = service.open_rounds(OPEN_AT)
    assert "MediaIntegrityError" in report.failed["g"]
    assert repo.get_session("g", DAY) is None and discord.files == []


def test_falha_na_publicacao_reaproveita_a_sessao():
    service, repo, discord, _ = build(discord=FileDiscord(fail_posts=1))
    assert "guess_who" in service.open_rounds(OPEN_AT).failed["g"]
    first = repo.get_session("g", DAY)
    assert first.status is SessionStatus.SCHEDULED and repo.failures[("g", DAY)] == 1

    assert service.open_rounds(OPEN_AT).done == ["g"]  # retentativa da Lambda
    second = repo.get_session("g", DAY)
    assert second.answer == first.answer and second.media == first.media
    assert second.status is SessionStatus.ACTIVE and len(discord.files) == 1


def test_esgotadas_as_tentativas_vira_failed_to_start_e_nao_sorteia_outro():
    service, repo, discord, _ = build(discord=FileDiscord(fail_posts=MAX_START_ATTEMPTS))
    for _ in range(MAX_START_ATTEMPTS):
        service.open_rounds(OPEN_AT)
    session = repo.get_session("g", DAY)
    assert session.status is SessionStatus.FAILED_TO_START

    report = service.open_rounds(OPEN_AT)  # nova execução no mesmo dia
    assert report.done == ["g"] and discord.files == []
    assert repo.get_session("g", DAY).answer == session.answer


def test_s3_fora_antes_do_sorteio_falha_sem_sessao():
    service, repo, _, _ = build(media=Media(down=True))
    assert "InfrastructureError" in service.open_rounds(OPEN_AT).failed["g"]
    assert repo.get_session("g", DAY) is None


# --- Encerramento ------------------------------------------------------------------------------


def opened():
    service, repo, discord, media = build()
    service.open_rounds(OPEN_AT)
    session = repo.get_session("g", DAY)
    repo.players[("g", DAY)] = [
        MediaParticipation("u1", session.answer.id, True, 10),
        MediaParticipation("u2", "outro", False, 0),
    ]
    return service, repo, discord, media, session


def test_revela_com_a_imagem_original_e_os_acertos():
    service, repo, discord, _, session = opened()
    assert service.close_rounds(CLOSE_AT).done == ["g"]
    assert repo.get_session("g", DAY).status is SessionStatus.COMPLETED
    _, content = discord.posts[-1]
    assert f"Era **{session.answer.name}**" in content and "1 de 2 acertaram" in content
    assert discord.files[-1].data == SEEDS[session.media.revealed.key].encode()


def test_revelacao_repetida_nao_publica_de_novo():
    service, _, discord, _, _ = opened()
    service.close_rounds(CLOSE_AT)
    service.close_rounds(CLOSE_AT)
    assert len(discord.posts) == 2  # abertura e uma revelação


def test_original_indisponivel_revela_so_com_o_nome():
    service, _, discord, media, session = opened()
    media.corrupt.add(session.media.revealed.key)
    service.close_rounds(CLOSE_AT)
    _, content = discord.posts[-1]
    assert session.answer.name in content and "indisponível" in content
    assert discord.files[-1] is None


def test_sessao_nunca_publicada_e_cancelada_sem_revelar():
    service, repo, discord, _ = build(discord=FileDiscord(fail_posts=1))
    service.open_rounds(OPEN_AT)
    service.close_rounds(CLOSE_AT)
    assert repo.get_session("g", DAY).status is SessionStatus.CANCELLED
    assert discord.posts == []


def test_dia_abandonado_nao_entra_no_encerramento():
    service, _, _, _ = build(discord=FileDiscord(fail_posts=MAX_START_ATTEMPTS))
    for _ in range(MAX_START_ATTEMPTS):
        service.open_rounds(OPEN_AT)
    assert service.close_rounds(CLOSE_AT).done == []


def test_integridade_e_conferida_pelo_sha256():
    from priestess.domain.media_game import check_integrity
    from tests.unit.test_guess_who import ref

    check_integrity(ref("x"), b"x")
    with pytest.raises(MediaIntegrityError):
        check_integrity(ref("x"), b"y")


# --- Encerramento manual (anúncio pela Lambda agendada) ----------------------------------------


def manual(reveal):
    service, repo, discord, media, session = opened()
    repo.save_transition(session, session.complete() if reveal else session.cancel(), None, "mod")
    game = service._games[0]
    return game, repo, discord, session


def test_cancelamento_manual_avisa_sem_revelar_o_nome():
    game, repo, discord, session = manual(reveal=False)
    game.close_guild(GuildConfig("g"), "g", DAY)
    _, content = discord.posts[-1]
    assert "cancelado" in content and session.answer.name not in content
    assert discord.files[-1] is None


def test_aviso_de_cancelamento_nao_se_repete_as_22h():
    game, _, discord, _ = manual(reveal=False)
    game.close_guild(GuildConfig("g"), "g", DAY)
    game.close_guild(GuildConfig("g"), "g", DAY)  # fechamento das 22h
    assert len(discord.posts) == 2  # abertura e um aviso


def test_revelacao_manual_usa_a_mesma_revelacao_das_22h():
    game, _, discord, session = manual(reveal=True)
    game.close_guild(GuildConfig("g"), "g", DAY)
    assert f"Era **{session.answer.name}**" in discord.posts[-1][1]
    assert discord.files[-1].data == SEEDS[session.media.revealed.key].encode()
