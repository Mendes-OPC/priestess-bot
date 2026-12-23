"""Cadastra uma temporada (até existir o comando /temporada criar, só do proprietário).

Uso:
    python tools/create_season.py --table NOME --id 2027-T1 --start 2026-12-24 --end 2027-03-01

As datas são dias em America/Sao_Paulo: a temporada começa à 0h do início e termina à 0h do
fim (exclusivo). Sem temporada vigente, as rodadas não abrem (seção 6.4).
"""

import argparse
import sys
from datetime import date, datetime, time
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from priestess.adapters.dynamodb.season_repository import DynamoSeasonRepository  # noqa: E402
from priestess.domain.calendar import GAME_TZ  # noqa: E402
from priestess.domain.season import Season, check_no_overlap  # noqa: E402


def midnight(day: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), time(0), tzinfo=GAME_TZ)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--table", required=True)
    parser.add_argument("--id", required=True)
    parser.add_argument("--start", required=True, help="AAAA-MM-DD")
    parser.add_argument("--end", required=True, help="AAAA-MM-DD (exclusivo)")
    args = parser.parse_args()

    repo = DynamoSeasonRepository(boto3.client("dynamodb"), args.table)
    season = Season(args.id, midnight(args.start), midnight(args.end))
    check_no_overlap(season, repo.list_all())
    repo.create(season)
    print(f"Temporada {season.season_id}: {args.start} até {args.end} (horário de São Paulo).")


if __name__ == "__main__":
    main()
