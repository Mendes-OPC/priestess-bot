"""Abre a rodada do Arkdle de hoje em um servidor, sem esperar o agendador (só para testes).

Uso:
    python tools/open_round.py --table NOME_DA_TABELA --guild ID_DO_SERVIDOR

Sorteia o operador com a mesma regra de não repetição da produção, usando o catálogo
versionado em catalogs/arkdle/operators.json. No Dia 6 isso passa a ser feito pela Lambda
agendada às 12h.
"""

import argparse
import json
import random
import sys
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from priestess.adapters.dynamodb.arkdle_repository import DynamoArkdleRepository  # noqa: E402
from priestess.adapters.system_clock import SystemClock  # noqa: E402
from priestess.domain.arkdle import (  # noqa: E402
    REPEAT_WINDOW,
    ArkdleSession,
    SessionStatus,
    parse_catalog,
)
from priestess.domain.calendar import closes_at, round_date  # noqa: E402
from priestess.domain.selection import choose  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--table", required=True)
    parser.add_argument("--guild", required=True)
    parser.add_argument("--season", default="pre-temporada")
    args = parser.parse_args()

    path = ROOT / "catalogs" / "arkdle" / "operators.json"
    catalog = parse_catalog(json.loads(path.read_text(encoding="utf-8")))
    repo = DynamoArkdleRepository(boto3.client("dynamodb"), args.table)
    now = SystemClock().now()
    day = round_date(now)

    selection = choose(
        catalog.eligible_ids(), repo.last_used(args.guild), now, REPEAT_WINDOW, random.Random()
    )
    session = ArkdleSession(
        args.guild, day, catalog.get(selection.item_id), closes_at(day), args.season
    )
    if not repo.create_session(session, selection, now):
        session = repo.get_session(args.guild, day)
        print(f"A rodada de {day} já existia ({session.status.value}).")
    if session.status is SessionStatus.SCHEDULED:
        repo.save_transition(session, session.activate())
    print(f"Rodada de {day} aberta até {closes_at(day):%H:%M} (horário de São Paulo).")


if __name__ == "__main__":
    main()
