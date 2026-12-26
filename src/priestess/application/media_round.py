"""Rodada diária de um jogo de mídia (Guess Who, Musiquiz) no ciclo de `rounds.py`.

Abertura:
1. Sem sessão: sorteia o item (regra dos 7 dias) e uma mídia dele, lê o arquivo a publicar no
   S3, confere o SHA-256 e cria a sessão com o snapshot (chave, VersionId e hash). Se a leitura
   ou a conferência falhar, não há sessão: a retentativa da Lambda recomeça do sorteio.
2. Sessão agendada: lê de novo a mesma versão, confere e publica como anexo no canal do jogo.
   Só depois disso a sessão fica ativa (antes, palpites são recusados).
3. Falha na publicação: conta a falha na sessão e devolve o erro, para a Lambda retentar com a
   mesma sessão, item e mídia. Na MAX_START_ATTEMPTS-ésima, a sessão vira FAILED_TO_START:
   sem outro sorteio e sem rodada nessa Guild nesse dia; as outras Guilds seguem.

Encerramento (22h): conclui e revela a resposta e o número de acertos, com a mídia de revelação
quando o jogo tem uma (no Guess Who, a arte original). Se ela não puder ser lida (ou não bater
com o hash), a revelação sai só com o texto e avisa.

Sem catálogo publicado (CatalogNotPublishedError), o jogo fica parado: nenhuma sessão é criada,
o jogador recebe "não há rodada hoje" e o ciclo não registra falha (nem dispara alarme). Assim um
jogo novo pode ir ao ar antes do seu acervo.

Encerramento manual (/guess-who encerrar): a Lambda HTTP muda o estado (com o autor) e esta
classe só publica o anúncio, pelo mesmo `close_guild`: revelação, ou aviso de cancelamento sem
revelar. O anúncio é marcado depois de publicado; se falhar, as 22h publicam.
"""

import logging
import random
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime
from pathlib import PurePosixPath
from typing import Protocol

from priestess.application.media_game import MediaCatalogProvider, MediaGameSpec
from priestess.application.setup import GuildSetupService
from priestess.domain.arkdle import REPEAT_WINDOW
from priestess.domain.calendar import closes_at
from priestess.domain.errors import (
    CatalogNotPublishedError,
    ConflictError,
    InfrastructureError,
    PriestessError,
)
from priestess.domain.guild import GuildConfig
from priestess.domain.media_game import (
    MediaParticipation,
    MediaRef,
    MediaSession,
    SessionStatus,
    check_integrity,
)
from priestess.domain.season import Season
from priestess.domain.selection import choose
from priestess.ports.catalog import MediaReader
from priestess.ports.discord import Attachment
from priestess.ports.media_game_repository import MediaGameRepository

MAX_START_ATTEMPTS = 3
"""A primeira execução e as duas retentativas assíncronas da Lambda."""

CONTENT_TYPES = {".png": "image/png", ".mp3": "audio/mpeg", ".ogg": "audio/ogg"}
"""Tipo do anexo pela extensão da chave (que a validação do catálogo já restringe)."""

logger = logging.getLogger("priestess.media_round")


class MediaTextsPort(Protocol):
    def opened(self, session: MediaSession) -> str: ...

    def revealed(
        self,
        session: MediaSession,
        winners: Sequence[MediaParticipation],
        players: int,
        media_ok: bool,
    ) -> str: ...

    def cancelled(self) -> str: ...


class MediaGameRound:
    def __init__(
        self,
        spec: MediaGameSpec,
        repo: MediaGameRepository,
        catalog: MediaCatalogProvider,
        media: MediaReader,
        setup: GuildSetupService,
        texts: MediaTextsPort,
        rng: random.Random | None = None,
    ) -> None:
        self._spec = spec
        self.name = spec.name
        """Nome do jogo no relatório do ciclo (DailyGame)."""
        self._repo = repo
        self._catalog = catalog
        self._media = media
        self._setup = setup
        self._texts = texts
        self._rng = rng or random.Random()

    # Abertura ----------------------------------------------------------------------------------

    def open_guild(self, config: GuildConfig, day: date, season: Season, now: datetime) -> None:
        guild_id = config.guild_id
        session = self._repo.get_session(guild_id, day)
        if session is None:
            try:
                session = self._draw(guild_id, day, season, now)
            except CatalogNotPublishedError:
                logger.info("%s sem catálogo publicado: sem rodada", self._spec.rules.title)
                return
        if session.status is not SessionStatus.SCHEDULED:
            return  # já publicada, encerrada ou abandonada (FAILED_TO_START)

        try:
            attachment = self._load(session.media.published)
            message_id = self._setup.post(
                config, self._spec.channel, self._texts.opened(session), attachment
            )
        except PriestessError as exc:
            self._start_failed(session, exc)
            raise
        self._repo.save_transition(session, session.activate(), public_message_id=message_id)

    def _draw(self, guild_id: str, day: date, season: Season, now: datetime) -> MediaSession:
        catalog = self._catalog.get()
        selection = choose(
            catalog.eligible_ids(), self._repo.last_used(guild_id), now, REPEAT_WINDOW, self._rng
        )
        item = catalog.get(selection.item_id)
        media = self._rng.choice(self._spec.media_options(item))
        stored = self._media.read(media.published.key)
        check_integrity(media.published, stored.body)
        # O snapshot guarda a versão exata que foi conferida; a publicação relê essa versão.
        published = replace(media.published, version_id=stored.version_id)
        session = MediaSession(
            guild_id,
            day,
            self._spec.snapshot(item),
            replace(media, published=published),
            closes_at(day),
            season.season_id,
        )
        if not self._repo.create_session(session, selection, now):
            # Outra execução criou primeiro: segue com a dela.
            return self._repo.get_session(guild_id, day) or session
        return session

    def _start_failed(self, session: MediaSession, error: PriestessError) -> None:
        failures = self._repo.record_start_failure(
            session.guild_id, session.round_date, f"{type(error).__name__}: {error}"
        )
        if failures < MAX_START_ATTEMPTS:
            return
        logger.error(
            "%s não abriu na Guild %s em %s depois de %d tentativas: FAILED_TO_START",
            self._spec.rules.title,
            session.guild_id,
            session.round_date,
            failures,
        )
        try:
            self._repo.save_transition(session, session.fail_to_start())
        except ConflictError:
            pass  # outra execução já mudou o estado

    # Encerramento ------------------------------------------------------------------------------

    def close_guild(self, config: GuildConfig | None, guild_id: str, day: date) -> bool:
        session = self._repo.get_session(guild_id, day)
        if session is None or session.status is SessionStatus.FAILED_TO_START:
            return False
        if session.status is SessionStatus.SCHEDULED:
            self._move(session, session.cancel())  # nunca foi publicada: cancela sem revelar
            return True
        if session.status is SessionStatus.ACTIVE:
            session = self._move(session, session.complete())
        if config is None or not self._repo.reveal_pending(guild_id, day):
            return True
        if session.status is SessionStatus.CANCELLED:
            message_id = self._setup.post(config, self._spec.channel, self._texts.cancelled())
        else:
            players = self._repo.list_participations(guild_id, day)
            winners = [p for p in players if p.correct]
            attachment, media_ok = self._revealed(session)
            content = self._texts.revealed(session, winners, len(players), media_ok)
            message_id = self._setup.post(config, self._spec.channel, content, attachment)
        self._repo.mark_revealed(guild_id, day, message_id)
        return True

    def _revealed(self, session: MediaSession) -> tuple[Attachment | None, bool]:
        """Mídia da revelação, se o jogo tem uma, e se ela pôde ser carregada."""
        ref = session.media.revealed
        if ref is None:
            return None, True
        try:
            return self._load(ref), True
        except InfrastructureError:
            # A revelação não depende da mídia: sai com o texto e o problema fica no log.
            logger.exception("Mídia de revelação indisponível em %s", ref.key)
            return None, False

    def _move(self, before: MediaSession, after: MediaSession) -> MediaSession:
        try:
            self._repo.save_transition(before, after)
        except ConflictError:
            return self._repo.get_session(before.guild_id, before.round_date) or after
        return after

    # Mídia -------------------------------------------------------------------------------------

    def _load(self, ref: MediaRef) -> Attachment:
        stored = self._media.read(ref.key, ref.version_id)
        check_integrity(ref, stored.body)
        # O nome do arquivo aparece no Discord: nunca o da resposta.
        ext = PurePosixPath(ref.key).suffix.lower()
        content_type = CONTENT_TYPES.get(ext, "application/octet-stream")
        return Attachment(f"{self._spec.attachment_stem}{ext}", stored.body, content_type)
