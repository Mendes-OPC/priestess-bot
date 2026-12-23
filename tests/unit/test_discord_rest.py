"""Cliente REST do Discord com um opener falso (nenhuma chamada real)."""

import io
import json
import urllib.error

import pytest

from priestess.adapters.discord.rest import DiscordRest
from priestess.domain.errors import InfrastructureError
from priestess.ports.discord import DiscordForbiddenError, DiscordNotFoundError


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code, body=b"{}"):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(body))


class Opener:
    def __init__(self, *results):
        self.results, self.requests = list(results), []

    def __call__(self, request, timeout):
        self.requests.append(request)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return Resp(json.dumps(result).encode())


def test_mensagem_sai_sem_mencoes_e_com_token_do_bot():
    opener = Opener({"id": "m1"})
    assert DiscordRest("TOKEN", opener).post_message("c1", "oi @everyone") == "m1"
    req = opener.requests[0]
    assert json.loads(req.data)["allowed_mentions"] == {"parse": []}
    assert req.get_header("Authorization") == "Bot TOKEN"


def test_follow_up_usa_o_token_da_interacao_e_nao_o_do_bot():
    opener = Opener({})
    DiscordRest("TOKEN", opener).edit_original("app", "itok", {"content": "x"})
    req = opener.requests[0]
    assert req.full_url.endswith("/webhooks/app/itok/messages/@original")
    assert req.get_header("Authorization") is None


def test_404_e_403_viram_erros_especificos():
    rest = DiscordRest("T", Opener(http_error(404), http_error(403)))
    assert rest.channel_exists("c") is False
    with pytest.raises(DiscordForbiddenError):
        rest.create_channel("g", "arkdle", 0)


def test_429_espera_e_tenta_uma_vez():
    waits = []
    opener = Opener(http_error(429, b'{"retry_after": 0.5}'), {"id": "m"})
    assert DiscordRest("T", opener, sleep=waits.append).post_message("c", "x") == "m"
    assert waits == [0.5]


def test_erro_do_webhook_nao_expoe_o_token_da_interacao():
    rest = DiscordRest("T", Opener(http_error(500)))
    with pytest.raises(InfrastructureError) as info:
        rest.edit_original("app", "segredo", {})
    assert "segredo" not in str(info.value)


def test_membro_que_saiu():
    assert DiscordRest("T", Opener(http_error(404))).is_member("g", "u") is False
    with pytest.raises(DiscordNotFoundError):
        DiscordRest("T", Opener(http_error(404))).post_message("c", "x")


def test_mensagem_direta_abre_o_canal_e_publica():
    opener = Opener({"id": "dm1"}, {"id": "m1"})
    assert DiscordRest("T", opener).direct_message("u1", "aviso") == "m1"
    first, second = opener.requests
    assert first.full_url.endswith("/users/@me/channels")
    assert json.loads(first.data) == {"recipient_id": "u1"}
    assert second.full_url.endswith("/channels/dm1/messages")


def test_bot_no_servidor_so_falha_quando_nao_e_mais_membro():
    rest = DiscordRest("T", Opener({"id": "g"}, http_error(403), http_error(404)))
    assert [rest.bot_in_guild("g") for _ in range(3)] == [True, False, False]
