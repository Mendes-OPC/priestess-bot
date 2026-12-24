"""Rodada diária do Guess Who no ciclo de `rounds.py` (Documento Mestre, seção 6).

Abertura:
1. Sem sessão: sorteia o operador (regra dos 7 dias) e uma imagem dele, lê a silhueta no S3,
   confere o SHA-256 e cria a sessão com o snapshot (chave, VersionId e hash). Se a leitura ou a
   conferência falhar, não há sessão: a retentativa da Lambda recomeça do sorteio.
2. Sessão agendada: lê de novo a mesma versão da silhueta, confere e publica como anexo em
   #guess-who. Só depois disso a sessão fica ativa (antes, palpites são recusados).
3. Falha na publicação: conta a falha na sessão e devolve o erro, para a Lambda retentar com a
   mesma sessão, operador e imagem. Na MAX_START_ATTEMPTS-ésima, a sessão vira FAILED_TO_START:
   sem outro sorteio e sem rodada nessa Guild nesse dia; as outras Guilds seguem.

Encerramento (22h): conclui e revela com a imagem original e o número de acertos. Se a original
não puder ser lida (ou não bater com o hash), a revelação sai só com o nome e avisa.

Encerramento manual (/guess-who encerrar): a Lambda HTTP muda o estado (com o autor) e esta
classe só publica o anúncio, pelo mesmo `close_guild`: revelação, ou aviso de cancelamento sem
revelar. O anúncio é marcado depois de publicado; se falhar, as 22h publicam.
"""

import logging
import random
from dataclasses import replace
from datetime import date, datetime
from typing import Protocol

from priestess.application.setup import GuildSetupService
from priestess.domain.arkdle import REPEAT_WINDOW
from priestess.domain.calendar import closes_at
from priestess.domain.errors import ConflictError, InfrastructureError, PriestessError
from priestess.domain.guess_who import (
    GuessWhoSession,
    MediaRef,
    SessionStatus,
    check_integrity,
)
from priestess.domain.guild import GuildConfig
from priestess.domain.season import Season
from priestess.domain.selection import choose
from priestess.ports.catalog import GuessWhoCatalogProvider, MediaReader
from priestess.ports.discord import Attachment
from priestess.ports.guess_who_repository import GuessWhoRepository

GUESS_WHO_CHANNEL = "guess_who"
MAX_START_ATTEMPTS = 3
"""A primeira execução e as duas retentativas assíncronas da Lambda."""

logger = logging.getLogger("priestess.guess_who")


class GuessWhoTextsPort(Protocol):
    def opened(self, session: GuessWhoSession) -> str: ...

    def revealed(
        self, session: GuessWhoSession, winners: int, players: int, image_ok: bool
    ) -> str: ...

    def cancelled(self) -> str: ...


class GuessWhoRound:
    name = "guess_who"

    def __init__(
        self,
        repo: GuessWhoRepository,
        catalog: GuessWhoCatalogProvider,
        media: MediaReader,
        setup: GuildSetupService,
        texts: GuessWhoTextsPort,
        rng: random.Random | None = None,
    ) -> None:
        self._repo = repo
        self._catalog = catalog
        self._media = media
        self._setup = setup
        self._texts = texts
        self._rng = rng or random.Random()

    # Abertura ----------------------------------------------------------------------------------

    def open_guild(self, config: GuildConfig, day: date, season: Season, now: datetime) -> None:
        guild_id = config.guild_id
        session = self._repo.get_session(guild_id, day) or self._draw(guild_id, day, season, now)
        if session.status is not SessionStatus.SCHEDULED:
            return  # já publicada, encerrada ou abandonada (FAILED_TO_START)

        try:
            image = self._load(session.image.obscured)
            message_id = self._setup.post(
                config, GUESS_WHO_CHANNEL, self._texts.opened(session), image
            )
        except PriestessError as exc:
            self._start_failed(session, exc)
            raise
        self._repo.save_transition(session, session.activate(), public_message_id=message_id)

    def _draw(self, guild_id: str, day: date, season: Season, now: datetime) -> GuessWhoSession:
        catalog = self._catalog.get()
        selection = choose(
            catalog.eligible_ids(), self._repo.last_used(guild_id), now, REPEAT_WINDOW, self._rng
        )
        operator = catalog.get(selection.item_id)
        image = self._rng.choice(operator.images)
        stored = self._media.read(image.obscured.key)
        check_integrity(image.obscured, stored.body)
        session = GuessWhoSession.draw(
            guild_id, day, operator, image, closes_at(day), season.season_id
        )
        # O snapshot guarda a versão exata que foi conferida; a publicação relê essa versão.
        obscured = replace(image.obscured, version_id=stored.version_id)
        session = replace(session, image=replace(image, obscured=obscured))
        if not self._repo.create_session(session, selection, now):
            # Outra execução criou primeiro: segue com a dela.
            return self._repo.get_session(guild_id, day) or session
        return session

    def _start_failed(self, session: GuessWhoSession, error: PriestessError) -> None:
        failures = self._repo.record_start_failure(
            session.guild_id, session.round_date, f"{type(error).__name__}: {error}"
        )
        if failures < MAX_START_ATTEMPTS:
            return
        logger.error(
            "Guess Who não abriu na Guild %s em %s depois de %d tentativas: FAILED_TO_START",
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
            message_id = self._setup.post(config, GUESS_WHO_CHANNEL, self._texts.cancelled())
        else:
            players = self._repo.list_participations(guild_id, day)
            winners = sum(1 for p in players if p.correct)
            image = self._original(session)
            content = self._texts.revealed(session, winners, len(players), image is not None)
            message_id = self._setup.post(config, GUESS_WHO_CHANNEL, content, image)
        self._repo.mark_revealed(guild_id, day, message_id)
        return True

    def _original(self, session: GuessWhoSession) -> Attachment | None:
        try:
            return self._load(session.image.original)
        except InfrastructureError:
            # A revelação não depende da imagem: sai com o nome e o problema fica no log.
            logger.exception("Imagem original indisponível em %s", session.image.original.key)
            return None

    def _move(self, before: GuessWhoSession, after: GuessWhoSession) -> GuessWhoSession:
        try:
            self._repo.save_transition(before, after)
        except ConflictError:
            return self._repo.get_session(before.guild_id, before.round_date) or after
        return after

    # Mídia -------------------------------------------------------------------------------------

    def _load(self, ref: MediaRef) -> Attachment:
        stored = self._media.read(ref.key, ref.version_id)
        check_integrity(ref, stored.body)
        # O nome do arquivo aparece no Discord: nunca o nome do operador.
        return Attachment("guess-who.png", stored.body)
