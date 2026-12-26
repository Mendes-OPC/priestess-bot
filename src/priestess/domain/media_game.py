"""Regras comuns aos jogos de mídia com resposta única: Guess Who (imagem) e Musiquiz (áudio).

- Uma mídia por Guild e por dia, publicada às 12h como anexo; às 22h, revelação da resposta.
- Uma tentativa por jogador, mesmo que erre. Todos os acertos valem os mesmos pontos.
- Sem dicas. Um nome fora do catálogo é recusado e não gasta a tentativa (como no Arkdle).
- A sessão guarda um snapshot da resposta e da mídia (chave, VersionId e SHA-256). Palpite,
  revelação e histórico usam o snapshot, nunca o catálogo atual.

A mídia fica no S3 numa chave derivada do conteúdo (`<prefixo><sha256>.<ext>`): nunca é
sobrescrita, e duas entradas com o mesmo arquivo são detectadas pelo hash.

Cada jogo informa só o que muda: o catálogo, as regras (`MediaRules`) e como um item vira
snapshot e mídias da rodada. Este módulo não conhece S3, DynamoDB nem Discord.
"""

import hashlib
import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol

from priestess.domain.arkdle import InvalidTransitionError, RoundNotOpenError
from priestess.domain.errors import DomainError, InfrastructureError
from priestess.domain.text import normalize_answer

_SHA256 = re.compile(r"[0-9a-f]{64}")


class AlreadyGuessedError(DomainError):
    """O jogador já usou a tentativa da rodada."""


class UnknownAnswerError(DomainError):
    """O palpite não corresponde a nenhum item do catálogo: não gasta a tentativa."""


class MediaIntegrityError(InfrastructureError):
    """O arquivo lido não tem o SHA-256 esperado: não é publicado."""


@dataclass(frozen=True)
class MediaRules:
    """O que muda de um jogo para outro nas regras da rodada."""

    title: str
    """Nome do jogo nas mensagens ("Guess Who")."""
    points: int
    unknown_label: str
    """Início da recusa de um nome fora do catálogo ("Operador desconhecido")."""


# --- Mídia -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MediaRef:
    """Um arquivo no S3. `version_id` só é conhecido ao ler o objeto (snapshot da sessão)."""

    key: str
    sha256: str
    version_id: str | None = None

    def problems(self, prefix: str, extensions: tuple[str, ...]) -> list[str]:
        found = []
        if not _SHA256.fullmatch(self.sha256):
            found.append(f"SHA-256 inválido em {self.key!r}")
        if not self.key.startswith(prefix) or not self.key.lower().endswith(extensions):
            allowed = "|".join(e.lstrip(".") for e in extensions)
            found.append(f"chave fora de {prefix}*.{allowed}: {self.key!r}")
        elif self.key[len(prefix) :].split(".")[0] != self.sha256:
            found.append(f"chave não corresponde ao SHA-256: {self.key!r}")
        return found


def check_integrity(ref: MediaRef, body: bytes) -> None:
    """Confere o conteúdo pelo SHA-256 do catálogo (o ETag do S3 não serve para isso)."""
    digest = hashlib.sha256(body).hexdigest()
    if digest != ref.sha256:
        raise MediaIntegrityError(
            f"{ref.key}: SHA-256 {digest[:12]}… diferente do esperado {ref.sha256[:12]}…"
        )


@dataclass(frozen=True)
class RoundMedia:
    """O que a rodada publica às 12h e, se houver, o que mostra na revelação.

    Guess Who: a silhueta e a arte original. Musiquiz: o trecho, sem mídia na revelação.
    """

    published: MediaRef
    revealed: MediaRef | None = None


# --- Sessão e participação ---------------------------------------------------------------------


class SessionStatus(StrEnum):
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED_TO_START = "FAILED_TO_START"
    """A publicação falhou em todas as tentativas: sem rodada nessa Guild nesse dia."""


@dataclass(frozen=True)
class AnswerSnapshot:
    """Resposta sorteada, congelada na criação da sessão."""

    id: str
    name: str
    aliases: tuple[str, ...]
    details: tuple[tuple[str, str], ...] = ()
    """Dados extras para a revelação (no Musiquiz: artista e duração)."""

    @property
    def accepted_answers(self) -> frozenset[str]:
        return frozenset(normalize_answer(n) for n in (self.name, *self.aliases))

    def detail(self, key: str) -> str | None:
        return dict(self.details).get(key)


@dataclass(frozen=True)
class MediaSession:
    guild_id: str
    round_date: date
    answer: AnswerSnapshot
    media: RoundMedia
    """Snapshot da mídia. Na abertura, com o VersionId e o SHA-256 conferidos."""
    closes_at: datetime
    season_id: str
    status: SessionStatus = SessionStatus.SCHEDULED

    def is_open(self, now: datetime) -> bool:
        return self.status is SessionStatus.ACTIVE and now < self.closes_at

    def activate(self) -> "MediaSession":
        """Só depois que a mensagem pública com a mídia foi publicada; antes, sem palpites."""
        return self._move({SessionStatus.SCHEDULED}, SessionStatus.ACTIVE)

    def complete(self) -> "MediaSession":
        return self._move({SessionStatus.ACTIVE}, SessionStatus.COMPLETED)

    def cancel(self) -> "MediaSession":
        """Encerramento sem revelar. Pontos de quem já acertou são mantidos."""
        return self._move({SessionStatus.SCHEDULED, SessionStatus.ACTIVE}, SessionStatus.CANCELLED)

    def fail_to_start(self) -> "MediaSession":
        """Não sorteia outro item nem abre outra rodada nesse dia."""
        return self._move({SessionStatus.SCHEDULED}, SessionStatus.FAILED_TO_START)

    def _move(self, allowed: set[SessionStatus], to: SessionStatus) -> "MediaSession":
        if self.status not in allowed:
            raise InvalidTransitionError(f"Sessão {self.status} não pode ir para {to}.")
        return replace(self, status=to)


@dataclass(frozen=True)
class MediaParticipation:
    """A única tentativa de um jogador numa rodada."""

    user_id: str
    guess_id: str
    correct: bool
    points: int
    display_name: str = ""
    """Nome no servidor quando jogou (para a revelação listar quem acertou)."""


class _Identified(Protocol):
    @property
    def id(self) -> str: ...


class AnswerResolver(Protocol):
    def resolve(self, guess: str) -> _Identified | None: ...


def submit_guess(
    session: MediaSession,
    user_id: str,
    previous: MediaParticipation | None,
    guess: str,
    catalog: AnswerResolver,
    rules: MediaRules,
    now: datetime,
) -> MediaParticipation:
    """Aplica a tentativa e devolve a participação a gravar. Não grava nada.

    A gravação é condicional (só se ainda não existe), então duas tentativas simultâneas do
    mesmo jogador resultam em uma só.
    """
    if not session.is_open(now):
        raise RoundNotOpenError(f"A rodada do {rules.title} não está aberta.")
    if previous is not None:
        raise AlreadyGuessedError("Você já usou sua tentativa de hoje.")

    if normalize_answer(guess) in session.answer.accepted_answers:
        return MediaParticipation(user_id, session.answer.id, True, rules.points)
    guessed = catalog.resolve(guess)
    if guessed is None:
        raise UnknownAnswerError(f"{rules.unknown_label}: {guess.strip()!r}.")
    correct = guessed.id == session.answer.id
    return MediaParticipation(user_id, guessed.id, correct, rules.points if correct else 0)
