"""Exportações (Dia 29): formatos, pedido, geração na agendada, entrega por DM e reenvio."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from priestess.application.exports import (
    ExportJob,
    ExportNotFoundError,
    ExportRequests,
    new_export_id,
)
from priestess.domain.errors import InfrastructureError
from priestess.domain.exports import (
    ExportRequest,
    ExportStatus,
    InvalidExportError,
    Table,
    render,
)
from priestess.domain.history import HistoryEntry, RoundResult
from priestess.domain.season import season_from_days
from priestess.handlers.texts import ExportMessages, export_status
from priestess.ports.exports import RoundPlayer
from priestess.ports.ranking_repository import RankingRow
from priestess.ports.round_lookup import RoundSummary

SEASON = season_from_days("beta-2026-12", date(2026, 12, 23), date(2026, 12, 31))
NOW = datetime(2026, 12, 25, 18, 0, tzinfo=UTC)  # 15h do dia 25: rodada do dia aberta
GUILD = "712116469923840032"


def test_csv_com_bom_ponto_e_virgula_e_formula_neutralizada():
    table = Table(("nome", "pontos"), (("=HYPERLINK(1)", 15), ("Amiya; a líder", -3)))
    data = render(table, "csv")
    assert data.startswith("\ufeff".encode())
    text = data.decode("utf-8-sig")
    assert text.splitlines() == ["nome;pontos", "'=HYPERLINK(1);15", '"Amiya; a líder";-3']


def test_json_lista_de_objetos():
    data = render(Table(("a", "b"), ((1, "ç"),)), "json")
    assert json.loads(data) == [{"a": 1, "b": "ç"}]


def test_pedido_valida_tipo_e_formato():
    with pytest.raises(InvalidExportError):
        ExportRequest("x", GUILD, "s", "tudo", "csv", "o", NOW)
    with pytest.raises(InvalidExportError):
        ExportRequest("x", GUILD, "s", "ranking", "xlsx", "o", NOW)


def test_copia_vale_24h_depois_da_entrega():
    done = ExportRequest("x", GUILD, "s", "ranking", "csv", "o", NOW).done(3, 10, NOW)
    assert done.copy_available(NOW + timedelta(hours=23))
    assert not done.copy_available(NOW + timedelta(hours=24))
    assert done.key == "exports/x.csv"
    assert done.filename == f"priestess-ranking-s-{GUILD}.csv"


def test_id_ordenado_pelo_instante():
    assert new_export_id(NOW).startswith("20261225-180000-")


class Clock:
    def __init__(self, now=NOW):
        self.now_value = now

    def now(self):
        return self.now_value


class Exports:
    def __init__(self):
        self.items = {}

    def create(self, r):
        assert r.export_id not in self.items
        self.items[r.export_id] = r

    def get(self, export_id):
        return self.items.get(export_id)

    def save(self, r):
        self.items[r.export_id] = r

    def recent(self, limit):
        return sorted(self.items.values(), key=lambda r: r.export_id, reverse=True)[:limit]


class Seasons:
    def list_all(self):
        return [SEASON]


def requests(exports=None, clock=None):
    return ExportRequests(exports or Exports(), Seasons(), clock or Clock(), lambda now: "exp-1")


def test_pedido_registrado_com_a_temporada_vigente():
    exports = Exports()
    r = requests(exports).request(f" {GUILD} ", "ranking", "csv", "owner")
    assert (r.export_id, r.guild_id, r.season_id, r.status) == (
        "exp-1",
        GUILD,
        "beta-2026-12",
        ExportStatus.PENDING,
    )
    assert exports.items["exp-1"] == r
    with pytest.raises(InvalidExportError, match="ID numérico"):
        requests().request("abc", "ranking", "csv", "owner")


class Store:
    def __init__(self):
        self.objects, self.fail = {}, False

    def put(self, key, data, content_type):
        if self.fail:
            raise InfrastructureError("S3 fora")
        self.objects[key] = (data, content_type)

    def read(self, key):
        found = self.objects.get(key)
        return found[0] if found else None


class Discord:
    def __init__(self):
        self.dms = []

    def direct_message(self, user_id, content, attachment=None):
        self.dms.append((user_id, content, attachment))
        return "m"


def row(user, name, score, key):
    return RankingRow(user, name, score, 1, 2, key)


class Ranking:
    def page(self, guild_id, season_id, scope, after, limit):
        rows = {"ALL": [row("u1", "Doutor", 25, "a"), row("u2", "=cmd", 10, "b")]}.get(scope, [])
        return [r for r in rows if after is None or r.sort_key > after][:limit]


def entry(game, day, result, points, guesses):
    return HistoryEntry(game, day, "beta-2026-12", result, points, guesses)


class Players:
    def __init__(self):
        self.asked = []

    def players(self, guild_id, game, day):
        self.asked.append((game, day))
        if game == "ARKDLE" and day == date(2026, 12, 25):
            return [RoundPlayer("u1", "", entry(game, day, RoundResult.PLAYING, 0, ("amiya",)))]
        if game == "MUSIQUIZ" and day == date(2026, 12, 24):
            return [RoundPlayer("u2", "Kal", entry(game, day, RoundResult.WON, 15, ("alive",)))]
        return []


class Rounds:
    def get_many(self, guild_id, keys):
        known = {
            (date(2026, 12, 24), "GUESS_WHO"): RoundSummary("chen", "Ch'en", "COMPLETED"),
            (date(2026, 12, 25), "GUESS_WHO"): RoundSummary("amiya", "Amiya", "ACTIVE"),
        }
        return {k: known[k] for k in keys if k in known}


class Guilds:
    def get(self, guild_id):
        return object() if guild_id == GUILD else None


def job(kind="ranking", fmt="csv", guild=GUILD, clock=None):
    exports, store, discord = Exports(), Store(), Discord()
    clock = clock or Clock()
    request = requests(exports, clock).request(guild, kind, fmt, "owner")
    svc = ExportJob(
        exports,
        store,
        discord,
        Ranking(),
        Players(),
        Rounds(),
        Seasons(),
        Guilds(),
        ExportMessages(),
        clock,
    )
    return svc, request, exports, store, discord


def test_ranking_gerado_guardado_e_entregue_na_dm():
    svc, request, exports, store, discord = job()
    done = svc.run(request.export_id)
    assert done.status is ExportStatus.DONE and done.rows == 2
    data, content_type = store.objects["exports/exp-1.csv"]
    assert content_type == "text/csv"
    lines = data.decode("utf-8-sig").splitlines()
    assert lines[0] == "escopo;posicao;user_id;nome;pontos;acertos;partidas"
    assert lines[2] == "ALL;2;u2;'=cmd;10;1;2"
    ((user, content, attachment),) = discord.dms
    assert user == "owner" and "2 linhas" in content
    assert attachment.data == data and attachment.filename.endswith(".csv")
    assert exports.items["exp-1"].status is ExportStatus.DONE


def test_pedido_terminado_nao_e_refeito():
    svc, request, _, _, discord = job()
    svc.run(request.export_id)
    svc.run(request.export_id)
    assert len(discord.dms) == 1


def test_falha_de_infraestrutura_escapa_e_o_pedido_fica_pendente():
    svc, request, exports, store, discord = job()
    store.fail = True
    with pytest.raises(InfrastructureError):
        svc.run(request.export_id)
    assert exports.items["exp-1"].status is ExportStatus.PENDING and not discord.dms


def test_servidor_sem_o_bot_falha_com_aviso():
    svc, request, exports, _, discord = job(guild="123")
    failed = svc.run(request.export_id)
    assert failed.status is ExportStatus.FAILED and "não tem o bot" in failed.error
    assert "falhou" in discord.dms[0][1] and discord.dms[0][2] is None


def test_participacoes_ate_hoje_com_nome_do_placar():
    svc, request, _, store, _ = job("participacoes", "json")
    svc.run(request.export_id)
    records = json.loads(store.objects["exports/exp-1.json"][0])
    assert records == [
        {
            "data": "2026-12-24",
            "jogo": "MUSIQUIZ",
            "user_id": "u2",
            "nome": "Kal",
            "resultado": "WON",
            "pontos": 15,
            "palpites": "alive",
        },
        {
            "data": "2026-12-25",
            "jogo": "ARKDLE",
            "user_id": "u1",
            "nome": "Doutor",
            "resultado": "PLAYING",
            "pontos": 0,
            "palpites": "amiya",
        },
    ]
    assert max(day for _, day in svc._players.asked) == date(2026, 12, 25)


def test_sorteios_sem_a_resposta_da_rodada_aberta():
    svc, request, _, store, _ = job("sorteios")
    svc.run(request.export_id)
    lines = store.objects["exports/exp-1.csv"][0].decode("utf-8-sig").splitlines()
    assert lines[1:] == [
        "2026-12-24;GUESS_WHO;chen;Ch'en;COMPLETED",
        "2026-12-25;GUESS_WHO;;;ACTIVE",
    ]


def test_reenvio_so_com_copia_nas_24h():
    clock = Clock()
    svc, request, exports, store, discord = job(clock=clock)
    svc.run(request.export_id)
    reqs = requests(exports, clock)
    assert reqs.resend("exp-1").export_id == "exp-1"
    assert svc.resend("exp-1") and discord.dms[-1][2] is not None
    clock.now_value = NOW + timedelta(hours=25)
    with pytest.raises(InvalidExportError, match="24 h"):
        reqs.resend("exp-1")
    assert not svc.resend("exp-1") and "não está mais disponível" in discord.dms[-1][1]
    with pytest.raises(ExportNotFoundError):
        reqs.resend("nada")


def test_texto_do_status():
    svc, request, exports, _, _ = job()
    svc.run(request.export_id)
    text = export_status(requests(exports).recent())
    assert "`exp-1` · 25/12 15:00 · Ranking em CSV" in text
    assert "✅ entregue · 2 linhas · cópia disponível" in text
    assert export_status([]) == "Nenhuma exportação pedida ainda."
