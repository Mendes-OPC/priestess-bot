"""Regras puras do Guess Who (Documento Mestre, seção 6).

- Uma imagem obscurecida por Guild e por dia; às 22h, revelação com a imagem original.
- Uma tentativa por jogador, mesmo que erre. Acerto vale 10 pontos, sem distinção de ordem.
- Sem dicas. Um nome que não é operador do catálogo é recusado e não gasta a tentativa (mesma
  regra do Arkdle: um erro de digitação não deve custar a rodada).
- A sessão guarda um snapshot do operador e das imagens (chave, VersionId e SHA-256). Palpite,
  revelação e histórico usam o snapshot, nunca o catálogo atual.

As imagens ficam no S3 numa chave derivada do conteúdo (`guess-who/<sha256>.<ext>`): uma imagem
nunca é sobrescrita, e duas entradas com o mesmo arquivo são detectadas pelo hash.

Este módulo não conhece S3, DynamoDB nem Discord.
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum

from priestess.domain.arkdle import (
    MIN_AVAILABLE,
    InvalidCatalogError,
    InvalidTransitionError,
    RoundNotOpenError,
    UnknownOperatorError,
)
from priestess.domain.errors import DomainError, InfrastructureError
from priestess.domain.text import normalize_answer

POINTS = 10
IMAGE_PREFIX = "guess-who/"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class AlreadyGuessedError(DomainError):
    """O jogador já usou a tentativa da rodada."""


class MediaIntegrityError(InfrastructureError):
    """O arquivo lido não tem o SHA-256 esperado: não é publicado."""


# --- Catálogo ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class MediaRef:
    """Um arquivo no S3. `version_id` só é conhecido ao ler o objeto (snapshot da sessão)."""

    key: str
    sha256: str
    version_id: str | None = None

    def problems(self) -> list[str]:
        found = []
        if not _SHA256.fullmatch(self.sha256):
            found.append(f"SHA-256 inválido em {self.key!r}")
        if not self.key.startswith(IMAGE_PREFIX) or not self.key.lower().endswith(IMAGE_EXTENSIONS):
            found.append(f"chave fora de {IMAGE_PREFIX}*.png|jpg|jpeg: {self.key!r}")
        elif self.key[len(IMAGE_PREFIX) :].split(".")[0] != self.sha256:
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
class OperatorImage:
    """Par de imagens de uma rodada: a obscurecida (publicada) e a original (revelação)."""

    obscured: MediaRef
    original: MediaRef


@dataclass(frozen=True)
class GuessWhoOperator:
    id: str
    name: str
    images: tuple[OperatorImage, ...]
    aliases: tuple[str, ...] = ()
    enabled: bool = True
    """Se pode ser sorteado. Desativar não afeta rodadas em andamento."""

    @property
    def accepted_answers(self) -> frozenset[str]:
        return frozenset(normalize_answer(n) for n in (self.name, *self.aliases))


class GuessWhoCatalog:
    """Catálogo validado por inteiro: um problema recusa o arquivo todo (Q325)."""

    def __init__(self, operators: Iterable[GuessWhoOperator]) -> None:
        self._by_id: dict[str, GuessWhoOperator] = {}
        self._by_answer: dict[str, GuessWhoOperator] = {}
        seen_files: dict[str, str] = {}
        problems: list[str] = []

        for op in operators:
            if not op.id.strip():
                problems.append(f"operador sem ID: {op.name!r}")
                continue
            if op.id in self._by_id:
                problems.append(f"ID repetido: {op.id!r}")
                continue
            if op.enabled and not op.images:
                problems.append(f"operador ativo sem imagem: {op.id!r}")
            self._by_id[op.id] = op
            for answer in op.accepted_answers:
                other = self._by_answer.setdefault(answer, op)
                if other.id != op.id:
                    problems.append(f"nome ou alias {answer!r} em {other.id!r} e {op.id!r}")
            for image in op.images:
                for ref in (image.obscured, image.original):
                    problems.extend(ref.problems())
                    if ref.sha256 in seen_files:
                        owner = seen_files[ref.sha256]
                        problems.append(f"arquivo repetido em {op.id!r}, já usado em {owner!r}")
                    seen_files[ref.sha256] = op.id

        if problems:
            raise InvalidCatalogError("Catálogo inválido: " + "; ".join(problems))

    def __len__(self) -> int:
        return len(self._by_id)

    def get(self, operator_id: str) -> GuessWhoOperator:
        return self._by_id[operator_id]

    def resolve(self, guess: str) -> GuessWhoOperator | None:
        return self._by_answer.get(normalize_answer(guess))

    def eligible_ids(self) -> list[str]:
        return [op.id for op in self._by_id.values() if op.enabled and op.images]

    def ids(self) -> set[str]:
        return set(self._by_id)

    def media_keys(self) -> set[str]:
        """Todas as chaves referenciadas, para conferir no S3 antes de publicar o catálogo."""
        return {
            ref.key
            for op in self._by_id.values()
            for image in op.images
            for ref in (image.obscured, image.original)
        }


def check_publishable(catalog: GuessWhoCatalog) -> None:
    available = len(catalog.eligible_ids())
    if available < MIN_AVAILABLE:
        raise InvalidCatalogError(
            f"O catálogo precisa de pelo menos {MIN_AVAILABLE} operadores com imagem "
            f"(tem {available})."
        )


def _media(raw: dict[str, object]) -> MediaRef:
    return MediaRef(key=str(raw["key"]), sha256=str(raw["sha256"]))


def parse_catalog(data: object) -> GuessWhoCatalog:
    """Lê `catalogs/guess-who/operators.json` (versão 1) e valida por inteiro."""
    try:
        if not isinstance(data, dict) or data.get("version") != 1:
            raise InvalidCatalogError("Catálogo sem 'version: 1'.")
        operators = [
            GuessWhoOperator(
                id=str(item["id"]),
                name=str(item["name"]),
                aliases=tuple(str(a) for a in item.get("aliases", [])),
                enabled=bool(item.get("enabled", True)),
                images=tuple(
                    OperatorImage(_media(img["obscured"]), _media(img["original"]))
                    for img in item["images"]
                ),
            )
            for item in data["operators"]
        ]
    except InvalidCatalogError:
        raise
    except (KeyError, TypeError, AttributeError) as exc:
        raise InvalidCatalogError(f"Catálogo com formato inválido: {exc!r}") from exc
    return GuessWhoCatalog(operators)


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
    """Operador sorteado, congelado na criação da sessão."""

    id: str
    name: str
    aliases: tuple[str, ...]

    @property
    def accepted_answers(self) -> frozenset[str]:
        return frozenset(normalize_answer(n) for n in (self.name, *self.aliases))


@dataclass(frozen=True)
class GuessWhoSession:
    guild_id: str
    round_date: date
    answer: AnswerSnapshot
    image: OperatorImage
    """Snapshot das imagens. Na abertura, com o VersionId e o SHA-256 conferidos."""
    closes_at: datetime
    season_id: str
    status: SessionStatus = SessionStatus.SCHEDULED

    @classmethod
    def draw(
        cls,
        guild_id: str,
        round_date: date,
        operator: GuessWhoOperator,
        image: OperatorImage,
        closes_at: datetime,
        season_id: str,
    ) -> "GuessWhoSession":
        if image not in operator.images:
            raise ValueError("A imagem não pertence ao operador sorteado.")
        answer = AnswerSnapshot(operator.id, operator.name, operator.aliases)
        return cls(guild_id, round_date, answer, image, closes_at, season_id)

    def is_open(self, now: datetime) -> bool:
        return self.status is SessionStatus.ACTIVE and now < self.closes_at

    def activate(self) -> "GuessWhoSession":
        """Só depois que a mensagem pública com a imagem foi publicada; antes, sem palpites."""
        return self._move({SessionStatus.SCHEDULED}, SessionStatus.ACTIVE)

    def complete(self) -> "GuessWhoSession":
        return self._move({SessionStatus.ACTIVE}, SessionStatus.COMPLETED)

    def cancel(self) -> "GuessWhoSession":
        """Encerramento sem revelar. Pontos de quem já acertou são mantidos."""
        return self._move({SessionStatus.SCHEDULED, SessionStatus.ACTIVE}, SessionStatus.CANCELLED)

    def fail_to_start(self) -> "GuessWhoSession":
        """Não sorteia outro operador nem abre outra rodada nesse dia (seção 6 do Mestre)."""
        return self._move({SessionStatus.SCHEDULED}, SessionStatus.FAILED_TO_START)

    def _move(self, allowed: set[SessionStatus], to: SessionStatus) -> "GuessWhoSession":
        if self.status not in allowed:
            raise InvalidTransitionError(f"Sessão {self.status} não pode ir para {to}.")
        return replace(self, status=to)


@dataclass(frozen=True)
class GuessWhoParticipation:
    """A única tentativa de um jogador numa rodada."""

    user_id: str
    guess_id: str
    correct: bool
    points: int


def submit_guess(
    session: GuessWhoSession,
    user_id: str,
    previous: GuessWhoParticipation | None,
    guess: str,
    catalog: GuessWhoCatalog,
    now: datetime,
) -> GuessWhoParticipation:
    """Aplica a tentativa e devolve a participação a gravar. Não grava nada.

    A gravação é condicional (só se ainda não existe), então duas tentativas simultâneas do
    mesmo jogador resultam em uma só.
    """
    if not session.is_open(now):
        raise RoundNotOpenError("A rodada do Guess Who não está aberta.")
    if previous is not None:
        raise AlreadyGuessedError("Você já usou sua tentativa de hoje.")

    if normalize_answer(guess) in session.answer.accepted_answers:
        return GuessWhoParticipation(user_id, session.answer.id, True, POINTS)
    guessed = catalog.resolve(guess)
    if guessed is None:
        raise UnknownOperatorError(f"Operador desconhecido: {guess.strip()!r}.")
    correct = guessed.id == session.answer.id
    return GuessWhoParticipation(user_id, guessed.id, correct, POINTS if correct else 0)
