"""Regras próprias do Guess Who (Documento Mestre, seção 6): o catálogo de operadores com imagens.

A rodada (uma silhueta por Guild e por dia, uma tentativa, revelação com a arte original) segue
as regras comuns de `media_game.py`. Aqui ficam só o que é do Guess Who:

- Acerto vale 10 pontos.
- Cada operador tem uma ou mais artes; cada arte é um par silhueta (publicada) + original
  (revelação), em `guess-who/<sha256>.<ext>`.
- Nome e aliases de operadores não podem se repetir, e um arquivo não pode aparecer duas vezes.

Este módulo não conhece S3, DynamoDB nem Discord.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from priestess.domain.arkdle import MIN_AVAILABLE, InvalidCatalogError
from priestess.domain.media_game import AnswerSnapshot, MediaRef, MediaRules, RoundMedia
from priestess.domain.text import normalize_answer

POINTS = 10
IMAGE_PREFIX = "guess-who/"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")
RULES = MediaRules(title="Guess Who", points=POINTS, unknown_label="Operador desconhecido")


# --- Catálogo ----------------------------------------------------------------------------------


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
                    problems.extend(ref.problems(IMAGE_PREFIX, IMAGE_EXTENSIONS))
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


# --- Da escolha do sorteio para a rodada --------------------------------------------------------


def snapshot(operator: GuessWhoOperator) -> AnswerSnapshot:
    return AnswerSnapshot(operator.id, operator.name, operator.aliases)


def round_media(image: OperatorImage) -> RoundMedia:
    """A silhueta é publicada às 12h; a original, na revelação."""
    return RoundMedia(published=image.obscured, revealed=image.original)


def media_options(operator: GuessWhoOperator) -> tuple[RoundMedia, ...]:
    return tuple(round_media(image) for image in operator.images)
