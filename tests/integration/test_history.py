"""Histórico pelo GSI2 (Dia 26): gravado com cada palpite, lido por jogador e preenchido depois."""

from datetime import date

from priestess.adapters.dynamodb.history_backfill import backfill_history
from priestess.adapters.dynamodb.history_repository import DynamoHistoryRepository
from priestess.adapters.dynamodb.media_game_repository import DynamoMediaGameRepository
from priestess.adapters.dynamodb.table import GSI2PK
from priestess.domain.history import RoundResult
from tests.integration import test_arkdle_repository as ark
from tests.integration import test_media_game_repository as gw

from .conftest import TABLE


def history(dynamodb, user, first=date(2026, 12, 1), last=date(2026, 12, 31), guild=ark.GUILD):
    return DynamoHistoryRepository(dynamodb, TABLE).list_entries(guild, user, first, last)


def play_both(dynamodb):
    """Arkdle em 22/12 (erra e acerta) e Guess Who em 24/12 (erra), mesmo jogador e Guild."""
    arkdle = ark.DynamoArkdleRepository(dynamodb, TABLE)
    session = ark.open_round(arkdle)
    ark.guess(arkdle, session, ark.USER, "Amiya")
    ark.guess(arkdle, session, ark.USER, "Chen")
    media = DynamoMediaGameRepository(dynamodb, TABLE, "GUESS_WHO", "Guess Who")
    gw.guess(media, gw.open_round(media), gw.USER, "Amiya")


def test_cada_palpite_entra_no_historico_do_jogador(dynamodb):
    assert ark.USER == gw.USER and ark.GUILD == gw.GUILD
    play_both(dynamodb)
    entries = history(dynamodb, ark.USER)
    assert [(e.game, e.round_date) for e in entries] == [
        ("GUESS_WHO", date(2026, 12, 24)),  # mais recente primeiro
        ("ARKDLE", date(2026, 12, 22)),
    ]
    gw_entry, ark_entry = entries
    assert ark_entry.result is RoundResult.WON and ark_entry.guesses == ("amiya", "chen")
    assert ark_entry.points > 0 and ark_entry.season_id == "season-1"
    assert gw_entry.result is RoundResult.MISSED and gw_entry.guesses == ("amiya",)
    assert gw_entry.points == 0


def test_intervalo_de_dias_e_isolamento_por_jogador_e_guild(dynamodb):
    play_both(dynamodb)
    only_24 = history(dynamodb, ark.USER, date(2026, 12, 24), date(2026, 12, 24))
    assert [e.game for e in only_24] == ["GUESS_WHO"]
    assert history(dynamodb, "outro-jogador") == []
    assert history(dynamodb, ark.USER, guild="outra-guild") == []


def test_arkdle_em_andamento_aparece_como_jogando(dynamodb):
    arkdle = ark.DynamoArkdleRepository(dynamodb, TABLE)
    ark.guess(arkdle, ark.open_round(arkdle), ark.USER, "Amiya")
    (entry,) = history(dynamodb, ark.USER)
    assert entry.result is RoundResult.PLAYING


def test_preenchimento_das_participacoes_antigas_e_idempotente(dynamodb):
    play_both(dynamodb)
    # Simula as participações gravadas antes do Dia 26: sem as chaves do histórico.
    for pk in (
        f"SESSION#{ark.GUILD}#ARKDLE#2026-12-22",
        f"SESSION#{gw.GUILD}#GUESS_WHO#2026-12-24",
    ):
        dynamodb.update_item(
            TableName=TABLE,
            Key={"PK": {"S": pk}, "SK": {"S": f"PLAYER#{ark.USER}"}},
            UpdateExpression="REMOVE GSI2PK, GSI2SK, game",
        )
    assert history(dynamodb, ark.USER) == []

    days = [date(2026, 12, d) for d in range(21, 26)]
    assert backfill_history(dynamodb, TABLE, [ark.GUILD], days) == 2
    assert [e.game for e in history(dynamodb, ark.USER)] == ["GUESS_WHO", "ARKDLE"]
    assert backfill_history(dynamodb, TABLE, [ark.GUILD], days) == 0


def test_so_participacoes_entram_no_indice(dynamodb):
    play_both(dynamodb)
    items = dynamodb.scan(TableName=TABLE)["Items"]  # só no teste, contra o moto
    indexed = [i["SK"]["S"] for i in items if GSI2PK in i]
    assert indexed and all(sk.startswith("PLAYER#") for sk in indexed)


def test_sessoes_da_pagina_numa_leitura_so(dynamodb):
    from priestess.adapters.dynamodb.round_summaries import DynamoRoundSummaries

    play_both(dynamodb)
    found = DynamoRoundSummaries(dynamodb, TABLE).get_many(
        ark.GUILD,
        [
            (date(2026, 12, 22), "ARKDLE"),
            (date(2026, 12, 24), "GUESS_WHO"),
            (date(2026, 12, 23), "MUSIQUIZ"),  # sem sessão: fica de fora
        ],
    )
    assert set(found) == {(date(2026, 12, 22), "ARKDLE"), (date(2026, 12, 24), "GUESS_WHO")}
    arkdle = found[(date(2026, 12, 22), "ARKDLE")]
    assert arkdle.answer_name and arkdle.status == "ACTIVE" and not arkdle.revealed
    assert DynamoRoundSummaries(dynamodb, TABLE).get_many("outra-guild", list(found)) == {}
