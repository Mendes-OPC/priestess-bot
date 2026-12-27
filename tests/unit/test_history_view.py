"""/perfil historico (Dia 28): páginas, resposta só depois da revelação e detalhe da rodada."""

from datetime import date

import pytest

from priestess.application.history_view import (
    CatalogNames,
    HistoryService,
    RoundNotInHistoryError,
)
from priestess.domain.errors import InfrastructureError
from priestess.domain.history import HistoryEntry, RoundResult
from priestess.handlers.texts import history_option, history_text, round_detail_text
from priestess.ports.round_lookup import RoundSummary
from tests.unit.test_profile import AFTER_22H, BEFORE_22H, BETA, Clock, History, Seasons


def entry(game, day, result=RoundResult.WON, points=10, guesses=("chen",)):
    return HistoryEntry(game, date(2026, 12, day), "beta-2026-12", result, points, guesses)


class Rounds:
    def __init__(self, summaries):
        self.summaries, self.asked = summaries, []

    def get_many(self, guild_id, keys):
        keys = list(keys)
        self.asked.append(keys)
        return {k: self.summaries[k] for k in keys if k in self.summaries}


class Names:
    def name_of(self, game, item_id):
        return {"chen": "Ch'en", "amiya": "Amiya"}.get(item_id)


def summary(name, status="COMPLETED", **details):
    return RoundSummary("x", name, status, tuple(details.items()))


TODAY = entry("ARKDLE", 28, RoundResult.PLAYING, 0, ("amiya",))
MUSIQUIZ = entry("MUSIQUIZ", 26, points=15, guesses=("alive",))
CANCELLED = entry("GUESS_WHO", 25, RoundResult.MISSED, 0, ("amiya",))
SUMMARIES = {
    (date(2026, 12, 28), "ARKDLE"): summary("Ch'en", "ACTIVE"),
    (date(2026, 12, 26), "MUSIQUIZ"): summary("Alive", artist="MSR", duration_seconds="12"),
    (date(2026, 12, 25), "GUESS_WHO"): summary("Texas", "CANCELLED"),
}


def service(entries=(TODAY, MUSIQUIZ, CANCELLED), now=BEFORE_22H):
    rounds = Rounds(SUMMARIES)
    svc = HistoryService(History(list(entries)), Seasons(BETA), rounds, Names(), Clock(now))
    return svc, rounds


def test_resposta_so_aparece_depois_da_revelacao():
    page = service()[0].page("g", "u")
    today, musiquiz, cancelled = page.rows
    assert today.answer is None and today.result is RoundResult.PLAYING
    assert musiquiz.answer == "Alive"
    assert cancelled.answer is None  # cancelada nunca revela
    text = history_text(page, own=True)
    assert "Ch'en" not in text and "Texas" not in text
    assert "28/12 · Arkdle · resposta às 22h · ⏳ em andamento · 0 pts" in text
    assert "26/12 · Musiquiz · Alive · ✅ acertou · 15 pts" in text
    assert "25/12 · Guess Who · rodada cancelada · ❌ errou" in text


def test_arkdle_sem_tentativas_restantes_vira_erro_depois_das_22h():
    page = service(now=AFTER_22H)[0].page("g", "u")
    assert page.rows[0].result is RoundResult.MISSED


def test_paginas_de_dez_e_uma_leitura_de_sessoes_por_pagina():
    many = [entry("ARKDLE", d) for d in range(31, 19, -1)]  # 12 rodadas
    svc, rounds = service(many)
    first = svc.page("g", "u")
    assert (len(first.rows), first.page, first.pages, first.total) == (10, 0, 2, 12)
    second = svc.page("g", "u", page=5)  # além do fim: última página
    assert (len(second.rows), second.page) == (2, 1)
    assert [len(k) for k in rounds.asked] == [10, 2]
    assert "Página 2 de 2 (12 rodadas)" in history_text(second, own=True)


def test_menu_nao_mostra_a_resposta():
    page = service()[0].page("g", "u")
    option = history_option(page.rows[0])
    assert option == {
        "label": "28/12 · Arkdle",
        "description": "em andamento",
        "value": "2026-12-28#ARKDLE",
    }


def test_detalhe_com_nomes_dos_palpites_e_dados_do_musiquiz():
    svc, _ = service()
    detail = svc.detail("g", "u", "u", "beta-2026-12", date(2026, 12, 26), "MUSIQUIZ")
    text = round_detail_text(detail)
    assert "Resposta: Alive, de MSR (trecho de 12 s)" in text
    assert "Resultado: ✅ acertou · 15 pts" in text and "Palpite: alive" in text


def test_palpites_de_outro_jogador_ficam_ocultos_ate_a_revelacao():
    svc, _ = service()
    own = svc.detail("g", "u", "u", "beta-2026-12", date(2026, 12, 28), "ARKDLE")
    assert own.guesses == ("Amiya",)
    other = svc.detail("g", "outro", "u", "beta-2026-12", date(2026, 12, 28), "ARKDLE")
    assert other.guesses is None
    assert "Palpites: ocultos até a revelação." in round_detail_text(other)
    revealed = svc.detail("g", "outro", "u", "beta-2026-12", date(2026, 12, 26), "MUSIQUIZ")
    assert revealed.guesses == ("alive",)


def test_rodada_fora_do_historico():
    with pytest.raises(RoundNotInHistoryError):
        service()[0].detail("g", "u", "u", "beta-2026-12", date(2026, 12, 1), "ARKDLE")


def test_nomes_pelo_catalogo_e_catalogo_fora_nao_quebra():
    class Item:
        name = "Ch'en"

    class Catalog:
        def get(self, item_id):
            if item_id != "chen":
                raise KeyError(item_id)
            return Item()

    class Provider:
        def __init__(self, fail=False):
            self.fail = fail

        def get(self):
            if self.fail:
                raise InfrastructureError("S3 fora")
            return Catalog()

    names = CatalogNames({"ARKDLE": Provider(), "GUESS_WHO": Provider(fail=True)})
    assert names.name_of("ARKDLE", "chen") == "Ch'en"
    assert names.name_of("ARKDLE", "sumiu") is None
    assert names.name_of("GUESS_WHO", "chen") is None
    assert names.name_of("MUSIQUIZ", "chen") is None
