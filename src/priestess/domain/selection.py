"""Sorteio com prevenção de repetição recente, comum aos três jogos.

Regra do Documento Mestre (Q67, Q84, Q314): sorteio aleatório entre os itens não usados na Guild
dentro da janela. Se todos foram usados, escolhe o de uso mais antigo; empate é resolvido ao acaso.
O motivo e o último uso considerado são registrados no histórico de sorteios.
"""

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from priestess.domain.errors import DomainError


class SelectionReason(StrEnum):
    NORMAL = "NORMAL"
    FALLBACK = "FALLBACK"


class NoEligibleItemError(DomainError):
    """Não há nenhum item elegível: a rodada não pode começar."""


@dataclass(frozen=True)
class Selection:
    item_id: str
    reason: SelectionReason
    last_used_at: datetime | None
    """No fallback, o último uso do item escolhido; no sorteio normal, None."""


def choose(
    candidates: Sequence[str],
    last_used: Mapping[str, datetime],
    now: datetime,
    window: timedelta,
    rng: random.Random,
) -> Selection:
    """Escolhe um item entre os candidatos elegíveis.

    `last_used` traz o último uso de cada item nesta Guild; itens ausentes nunca foram usados.
    `rng` é injetado para que os testes sejam determinísticos.
    """
    if not candidates:
        raise NoEligibleItemError("Nenhum item elegível para sorteio.")

    cutoff = now - window
    fresh = [c for c in candidates if c not in last_used or last_used[c] <= cutoff]
    if fresh:
        return Selection(rng.choice(sorted(fresh)), SelectionReason.NORMAL, None)

    oldest = min(last_used[c] for c in candidates)
    tied = sorted(c for c in candidates if last_used[c] == oldest)
    return Selection(rng.choice(tied), SelectionReason.FALLBACK, oldest)
