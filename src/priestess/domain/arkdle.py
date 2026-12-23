"""Regras puras do Arkdle (Documento Mestre, seção 5).

- A primeira dica fica visível desde o início da rodada; cada palpite errado libera a próxima.
- O limite de tentativas é o total de dicas válidas do operador sorteado. Ao esgotar, FAILED.
- Pontuação: P = ceil(30 / D), em que D é o número de dicas vistas até acertar.
- Um nome que não é operador do catálogo é recusado e não gasta tentativa.
- A resposta certa vem do snapshot da sessão, nunca do catálogo atual.

Este módulo não conhece DynamoDB nem Discord: recebe estado e devolve o novo estado.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import StrEnum

from priestess.domain.errors import DomainError
from priestess.domain.text import normalize_answer

HINT_FIELDS: tuple[str, ...] = (
    "gender",
    "faction",
    "rarity",
    "class",
    "subclass",
    "nationality",
    "infection_status",
)
"""Ordem das dicas, herdada do legado."""

REPEAT_WINDOW = timedelta(days=7)
"""Janela sem repetição de operador por Guild. Proposta: igual à do Guess Who e do Musiquiz."""

MAX_POINTS = 30


# --- Erros -------------------------------------------------------------------------------------


class InvalidCatalogError(DomainError):
    """Catálogo rejeitado por inteiro (Q325): nenhuma parte dele é usada."""


class UnknownOperatorError(DomainError):
    """O palpite não corresponde a nenhum operador. Não gasta tentativa."""


class RoundNotOpenError(DomainError):
    """A rodada não está ativa ou já passou do prazo."""


class PlayerFinishedError(DomainError):
    """O jogador já acertou ou esgotou as tentativas nesta rodada."""


class InvalidTransitionError(DomainError):
    """Mudança de estado da sessão não permitida."""


# --- Catálogo ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hint:
    field: str
    value: str


@dataclass(frozen=True)
class Operator:
    """Operador do catálogo. Na sessão, é guardado como snapshot imutável."""

    id: str
    name: str
    attributes: Mapping[str, str]
    aliases: tuple[str, ...] = ()
    available: bool = True
    """Se pode ser sorteado. Desativar não afeta rodadas em andamento."""

    @property
    def hints(self) -> tuple[Hint, ...]:
        """Dicas válidas (com valor preenchido), na ordem de HINT_FIELDS."""
        return tuple(
            Hint(f, value) for f in HINT_FIELDS if (value := self.attributes.get(f, "").strip())
        )

    @property
    def accepted_answers(self) -> frozenset[str]:
        return frozenset(normalize_answer(n) for n in (self.name, *self.aliases))


class OperatorCatalog:
    """Catálogo validado. Um catálogo inválido nunca é carregado pela metade."""

    def __init__(self, operators: Iterable[Operator]) -> None:
        self._by_id: dict[str, Operator] = {}
        self._by_answer: dict[str, Operator] = {}
        problems: list[str] = []

        for op in operators:
            if not op.id.strip():
                problems.append(f"operador sem ID: {op.name!r}")
                continue
            if op.id in self._by_id:
                problems.append(f"ID repetido: {op.id!r}")
                continue
            if not op.hints:
                problems.append(f"operador sem dicas: {op.id!r}")
            self._by_id[op.id] = op
            for answer in op.accepted_answers:
                other = self._by_answer.setdefault(answer, op)
                if other.id != op.id:
                    problems.append(f"nome ou alias {answer!r} em {other.id!r} e {op.id!r}")

        if problems:
            raise InvalidCatalogError("Catálogo inválido: " + "; ".join(problems))

    def __len__(self) -> int:
        return len(self._by_id)

    def get(self, operator_id: str) -> Operator:
        return self._by_id[operator_id]

    def resolve(self, guess: str) -> Operator | None:
        """Operador cujo nome ou alias corresponde ao palpite, sem fuzzy matching."""
        return self._by_answer.get(normalize_answer(guess))

    def eligible_ids(self) -> list[str]:
        """IDs que podem ser sorteados em uma nova rodada."""
        return [op.id for op in self._by_id.values() if op.available]

    def ids(self) -> set[str]:
        return set(self._by_id)


MIN_AVAILABLE = REPEAT_WINDOW.days + 1
"""Com menos que isso, a janela sem repetição não tem como ser respeitada."""


def check_publishable(catalog: OperatorCatalog) -> None:
    """Regra extra para um catálogo novo enviado pelo proprietário."""
    available = len(catalog.eligible_ids())
    if available < MIN_AVAILABLE:
        raise InvalidCatalogError(
            f"O catálogo precisa de pelo menos {MIN_AVAILABLE} operadores disponíveis "
            f"(tem {available})."
        )


def parse_catalog(data: object) -> OperatorCatalog:
    """Lê o JSON do catálogo (seção 8.2 da arquitetura) e valida por inteiro.

    Qualquer campo faltando ou com tipo errado rejeita o catálogo todo (Q325).
    """
    try:
        if not isinstance(data, dict) or data.get("version") != 1:
            raise InvalidCatalogError("Catálogo sem 'version: 1'.")
        raw = data["operators"]
        operators = [
            Operator(
                id=str(item["id"]),
                name=str(item["name"]),
                aliases=tuple(str(a) for a in item.get("aliases", [])),
                available=bool(item.get("available", True)),
                attributes={str(k): str(v) for k, v in item["attributes"].items()},
            )
            for item in raw
        ]
    except InvalidCatalogError:
        raise
    except (KeyError, TypeError, AttributeError) as exc:
        raise InvalidCatalogError(f"Catálogo com formato inválido: {exc!r}") from exc
    return OperatorCatalog(operators)


# --- Pontuação ---------------------------------------------------------------------------------


def points_for(hints_used: int) -> int:
    """P = ceil(30 / D). Tabela: 1→30, 2→15, 3→10, 4→8, 5→6, 6→5, 7→5."""
    if hints_used < 1:
        raise ValueError("hints_used deve ser pelo menos 1")
    return -(-MAX_POINTS // hints_used)


# --- Sessão e participação ---------------------------------------------------------------------


class SessionStatus(StrEnum):
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class PlayerStatus(StrEnum):
    PLAYING = "PLAYING"
    WON = "WON"
    FAILED = "FAILED"


@dataclass(frozen=True)
class ArkdleSession:
    """Rodada do Arkdle de uma Guild em um dia."""

    guild_id: str
    round_date: date
    answer: Operator
    closes_at: datetime
    season_id: str
    """Temporada vigente na criação: os pontos da rodada vão sempre para ela."""
    status: SessionStatus = SessionStatus.SCHEDULED

    @property
    def max_attempts(self) -> int:
        return len(self.answer.hints)

    def is_open(self, now: datetime) -> bool:
        """Aceita palpites? O handler também confere o prazo (não depende do agendador)."""
        return self.status is SessionStatus.ACTIVE and now < self.closes_at

    def activate(self) -> "ArkdleSession":
        """A rodada só fica ativa depois que a mensagem pública foi publicada."""
        return self._move({SessionStatus.SCHEDULED}, SessionStatus.ACTIVE)

    def complete(self) -> "ArkdleSession":
        """Encerramento normal ou antecipado com revelação."""
        return self._move({SessionStatus.ACTIVE}, SessionStatus.COMPLETED)

    def cancel(self) -> "ArkdleSession":
        """Encerramento sem revelar. Pontos já concedidos são mantidos."""
        return self._move({SessionStatus.SCHEDULED, SessionStatus.ACTIVE}, SessionStatus.CANCELLED)

    def _move(self, allowed: set[SessionStatus], to: SessionStatus) -> "ArkdleSession":
        if self.status not in allowed:
            raise InvalidTransitionError(f"Sessão {self.status} não pode ir para {to}.")
        return replace(self, status=to)


@dataclass(frozen=True)
class Participation:
    """Participação de um jogador em uma rodada."""

    user_id: str
    status: PlayerStatus = PlayerStatus.PLAYING
    guesses: tuple[str, ...] = field(default=())
    """IDs dos operadores palpitados, em ordem."""
    points: int = 0

    @property
    def attempts(self) -> int:
        return len(self.guesses)


def unlocked_hints(session: ArkdleSession, participation: Participation) -> tuple[Hint, ...]:
    """Dicas que o jogador pode consultar. Consultar não gasta tentativa."""
    hints = session.answer.hints
    playing = participation.status is PlayerStatus.PLAYING
    seen = participation.attempts + (1 if playing else 0)
    return hints[: min(seen, len(hints))]


class GuessResult(StrEnum):
    CORRECT = "CORRECT"
    WRONG = "WRONG"
    FAILED = "FAILED"


@dataclass(frozen=True)
class GuessOutcome:
    participation: Participation
    result: GuessResult
    points: int = 0
    next_hint: Hint | None = None


def submit_guess(
    session: ArkdleSession,
    participation: Participation,
    guess: str,
    catalog: OperatorCatalog,
    now: datetime,
) -> GuessOutcome:
    """Aplica um palpite e devolve o novo estado do jogador. Não grava nada."""
    if not session.is_open(now):
        raise RoundNotOpenError("A rodada do Arkdle não está aberta.")
    if participation.status is not PlayerStatus.PLAYING:
        raise PlayerFinishedError("Você já terminou a rodada de hoje.")

    if normalize_answer(guess) in session.answer.accepted_answers:
        guessed_id = session.answer.id
    else:
        guessed = catalog.resolve(guess)
        if guessed is None:
            raise UnknownOperatorError(f"Operador desconhecido: {guess.strip()!r}.")
        guessed_id = guessed.id

    guesses = (*participation.guesses, guessed_id)

    if guessed_id == session.answer.id:
        points = points_for(len(guesses))
        won = replace(participation, status=PlayerStatus.WON, guesses=guesses, points=points)
        return GuessOutcome(won, GuessResult.CORRECT, points=points)

    if len(guesses) >= session.max_attempts:
        failed = replace(participation, status=PlayerStatus.FAILED, guesses=guesses)
        return GuessOutcome(failed, GuessResult.FAILED)

    wrong = replace(participation, guesses=guesses)
    return GuessOutcome(wrong, GuessResult.WRONG, next_hint=session.answer.hints[len(guesses)])
