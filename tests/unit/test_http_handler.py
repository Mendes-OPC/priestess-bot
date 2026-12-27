"""Handler HTTP: assinatura, PING, roteamento e tradução de erros (chave gerada no teste)."""

import base64
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from nacl.signing import SigningKey

from priestess.adapters.discord.signature import SignatureVerifier
from priestess.application.arkdle import ArkdleService
from priestess.application.catalog_admin import CatalogStatus
from priestess.application.installs import GuildInstallService
from priestess.application.seasons import SeasonQueries
from priestess.domain.arkdle import ArkdleSession, Operator, OperatorCatalog, Participation
from priestess.domain.calendar import closes_at
from priestess.domain.errors import InfrastructureError
from priestess.domain.season import season_from_days
from priestess.handlers.commands import ROUTES, registration_payload
from priestess.handlers.http import OWNER_ONLY, TRY_AGAIN, InteractionApp
from priestess.handlers.interaction import EPHEMERAL
from priestess.handlers.services import Services

NOW = datetime(2026, 12, 22, 16, 0, tzinfo=UTC)
DAY = date(2026, 12, 22)
ATTRS = {"gender": "Mulher", "faction": "Lungmen", "class": "Guard"}
CHEN = Operator("chen", "Ch'en", ATTRS, aliases=("Chen",))
CATALOG = OperatorCatalog([CHEN, Operator("amiya", "Amiya", ATTRS)])
KEY = SigningKey.generate()


class Clock:
    def now(self):
        return NOW


class Catalog:
    def get(self):
        return CATALOG


class Repo:
    def __init__(self, fail=False):
        self.fail = fail
        self.players: dict[str, Participation] = {}
        self.session = ArkdleSession("g", DAY, CHEN, closes_at(DAY), "s1").activate()

    def get_session(self, guild_id, day):
        if self.fail:
            raise InfrastructureError("DynamoDB fora")
        return self.session

    def get_participation(self, guild_id, day, user_id):
        return self.players.get(user_id)

    def save_guess(self, session, before, outcome, display_name, now):
        self.players[outcome.participation.user_id] = outcome.participation


class Jobs:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def submit(self, job):
        if self.fail:
            raise InfrastructureError("Lambda fora")
        self.sent.append(job)


class SeasonRepo:
    def __init__(self, seasons=()):
        self.seasons = list(seasons)

    def list_all(self):
        return self.seasons


class CatalogQuery:
    def status(self):
        return [
            CatalogStatus("Arkdle", 178, 170, "v3", NOW),
            CatalogStatus("Guess Who", 0, 0, None, None, present=False),
        ]


class GuildRepo:
    def __init__(self, fail=False):
        self.ensured, self.fail = [], fail

    def ensure(self, guild_id, now):
        if self.fail:
            raise InfrastructureError("DynamoDB fora")
        self.ensured.append(guild_id)


def app(
    repo=None,
    jobs=None,
    seasons=None,
    owner_id="owner",
    guilds=None,
    media_games=None,
    profiles=None,
):
    jobs = jobs or Jobs()
    services = Services(
        ArkdleService(repo or Repo(), Catalog(), Clock()),
        jobs,
        SeasonQueries(seasons or SeasonRepo(), Clock()),
        GuildInstallService(guilds or GuildRepo(), jobs, Clock()),
        CatalogQuery(),
        media_games or {},
        profiles,
    )
    verifier = SignatureVerifier(KEY.verify_key.encode().hex())
    return InteractionApp(verifier, services, Clock(), owner_id)


def event(payload, *, key=KEY, ts=None, b64=False, path="/interactions"):
    body = json.dumps(payload).encode()
    ts = str(int((ts or NOW).timestamp()))
    sig = key.sign(ts.encode() + body).signature.hex()
    return {
        "headers": {"X-Signature-Ed25519": sig, "X-Signature-Timestamp": ts},
        "body": base64.b64encode(body).decode() if b64 else body.decode(),
        "isBase64Encoded": b64,
        "rawPath": path,
    }


def command(sub, guild="g", **options):
    return {
        "type": 2,
        "guild_id": guild,
        "member": {"user": {"id": "u1", "username": "doutor"}, "nick": None},
        "data": {
            "name": "arkdle",
            "options": [
                {
                    "type": 1,
                    "name": sub,
                    "options": [{"type": 3, "name": k, "value": v} for k, v in options.items()],
                }
            ],
        },
    }


def reply(resp):
    assert resp["statusCode"] == 200
    data = json.loads(resp["body"])["data"]
    assert data["flags"] == EPHEMERAL and data["allowed_mentions"] == {"parse": []}
    return data["content"]


def test_ping_responde_pong():
    resp = app().handle(event({"type": 1}))
    assert resp["statusCode"] == 200 and json.loads(resp["body"]) == {"type": 1}


@pytest.mark.parametrize(
    "bad",
    [
        lambda e: e | {"body": e["body"].replace("1", "2")},  # corpo alterado
        lambda e: e | {"headers": {}},  # sem assinatura
    ],
)
def test_assinatura_invalida_e_401(bad):
    assert app().handle(bad(event({"type": 1})))["statusCode"] == 401


def test_chave_errada_e_401():
    assert app().handle(event({"type": 1}, key=SigningKey.generate()))["statusCode"] == 401


def test_timestamp_antigo_e_401():
    old = NOW - timedelta(minutes=10)
    assert app().handle(event({"type": 1}, ts=old))["statusCode"] == 401


def test_corpo_em_base64_e_aceito():
    assert app().handle(event({"type": 1}, b64=True))["statusCode"] == 200


def test_palpite_certo_responde_em_privado():
    assert "Acertou" in reply(app().handle(event(command("palpite", operador="chen"))))


def test_palpite_errado_mostra_a_proxima_dica():
    content = reply(app().handle(event(command("palpite", operador="Amiya"))))
    assert "Errou" in content and "**Facção:** Lungmen" in content


def test_erro_de_regra_vira_mensagem_para_o_jogador():
    content = reply(app().handle(event(command("palpite", operador="Ninguém"))))
    assert content == "Operador desconhecido: 'Ninguém'."


def test_falha_de_infraestrutura_vira_mensagem_generica_com_correlation_id():
    resp = app(Repo(fail=True)).handle(event(command("dicas")), request_id="abcd1234-5678")
    assert reply(resp) == f"{TRY_AGAIN} Código: `abcd1234`."


def test_comando_fora_de_servidor():
    assert "servidor" in reply(app().handle(event(command("dicas", guild=None))))


def test_catalogo_de_comandos_gera_registro_e_rotas_coerentes():
    registered = set()
    for c in registration_payload(include_owner=True):
        subs = [o["name"] for o in c["options"] if o["type"] == 1]
        registered |= {(c["name"], sub) for sub in subs} or {(c["name"], "")}
    assert registered == set(ROUTES)
    assert registered == {
        ("arkdle", "palpite"),
        ("arkdle", "dicas"),
        ("guess-who", "palpite"),
        ("guess-who", "encerrar"),
        ("musiquiz", "palpite"),
        ("musiquiz", "encerrar"),
        ("perfil", "ver"),
        ("perfil", "historico"),
        ("ranking", ""),
        ("temporada", "criar"),
        ("temporada", "listar"),
        ("catalogo", "enviar"),
        ("catalogo", "status"),
        ("exportacao", "criar"),
        ("exportacao", "status"),
        ("exportacao", "reenviar"),
    }


def test_acerto_dispara_anuncio_sem_revelar_o_operador():
    jobs = Jobs()
    app(jobs=jobs).handle(event(command("palpite", operador="chen")))
    assert jobs.sent == [
        {"action": "announce_win", "guild_id": "g", "display_name": "doutor", "attempts": 1}
    ]


def test_falha_no_anuncio_nao_tira_o_acerto():
    content = reply(app(jobs=Jobs(fail=True)).handle(event(command("palpite", operador="chen"))))
    assert "Acertou" in content


def ranking_command(**options):
    payload = command("x", **options)
    payload["data"] = {
        "name": "ranking",
        "options": [{"type": 3, "name": k, "value": v} for k, v in options.items()],
    }
    return payload | {"application_id": "app", "token": "tok"}


def test_ranking_responde_deferido_e_envia_o_trabalho():
    jobs = Jobs()
    resp = app(jobs=jobs).handle(event(ranking_command(escopo="arkdle")))
    assert json.loads(resp["body"]) == {"type": 5, "data": {"flags": EPHEMERAL}}
    assert jobs.sent[0] | {} == {
        "action": "ranking",
        "guild_id": "g",
        "user_id": "u1",
        "scope": "ARKDLE",
        "cursor": None,
        "application_id": "app",
        "token": "tok",
    }


def test_botao_de_proxima_pagina_leva_o_cursor():
    jobs = Jobs()
    payload = {
        "type": 3,
        "guild_id": "g",
        "member": {"user": {"id": "u1", "username": "doutor"}},
        "data": {"custom_id": "rank:ALL:9999999969#2026#0001"},
        "application_id": "app",
        "token": "tok",
    }
    resp = app(jobs=jobs).handle(event(payload))
    assert json.loads(resp["body"]) == {"type": 6}
    assert jobs.sent[0]["scope"] == "ALL"
    assert jobs.sent[0]["cursor"] == "9999999969#2026#0001"


def season_command(sub, user="owner", **options):
    payload = command(sub, **options)
    payload["data"]["name"] = "temporada"
    payload["member"]["user"]["id"] = user
    payload |= {"application_id": "app", "token": "tok"}
    return payload


@pytest.mark.parametrize("owner_id", ["owner", ""])
def test_comando_do_proprietario_recusa_outro_usuario(owner_id):
    jobs = Jobs()
    resp = app(jobs=jobs, owner_id=owner_id).handle(event(season_command("listar", user="u1")))
    assert reply(resp) == OWNER_ONLY and not jobs.sent


def test_proprietario_lista_as_temporadas():
    beta = season_from_days("beta", date(2026, 12, 20), date(2026, 12, 31))
    content = reply(app(seasons=SeasonRepo([beta])).handle(event(season_command("listar"))))
    assert "**beta**: 20/12/2026 a 31/12/2026" in content and "vigente" in content


def test_criar_temporada_valida_na_hora_e_envia_o_trabalho():
    jobs = Jobs()
    opts = {"id": "2027-t1", "inicio": "01/01/2027", "fim": "31/03/2027"}
    resp = app(jobs=jobs).handle(event(season_command("criar", **opts)))
    assert json.loads(resp["body"]) == {"type": 5, "data": {"flags": EPHEMERAL}}
    assert jobs.sent == [
        {
            "action": "create_season",
            "season_id": "2027-t1",
            "starts_at": "2027-01-01T00:00:00-03:00",
            "ends_at": "2027-04-01T00:00:00-03:00",
            "application_id": "app",
            "token": "tok",
        }
    ]


@pytest.mark.parametrize(
    ("opts", "expected"),
    [
        ({"id": "t1", "inicio": "32/01/2027", "fim": "01/02/2027"}, "Data inválida"),
        ({"id": "t1", "inicio": "01/12/2026", "fim": "01/02/2027"}, "já passou"),
        ({"id": "t 1", "inicio": "01/01/2027", "fim": "01/02/2027"}, "ID da temporada"),
        ({"id": "t1", "inicio": "01/02/2027", "fim": "01/01/2027"}, "terminar depois"),
    ],
)
def test_criar_temporada_invalida_responde_sem_enviar_trabalho(opts, expected):
    jobs = Jobs()
    content = reply(app(jobs=jobs).handle(event(season_command("criar", **opts))))
    assert expected in content and not jobs.sent


def test_comandos_do_proprietario_so_entram_no_registro_quando_pedidos():
    assert "temporada" not in {c["name"] for c in registration_payload()}
    owner = {c["name"]: c for c in registration_payload(include_owner=True)}
    assert owner["temporada"]["default_member_permissions"] == "0"
    assert "default_member_permissions" not in owner["arkdle"]


def install_event(integration_type=0, guild="g9", event_type="APPLICATION_AUTHORIZED"):
    data = {"integration_type": integration_type, "user": {"id": "u1"}, "scopes": ["bot"]}
    if guild:
        data["guild"] = {"id": guild, "name": "Servidor"}
    payload = {"version": 1, "type": 1, "event": {"type": event_type, "data": data}}
    return event(payload, path="/events")


def test_webhook_ping_responde_204_sem_corpo():
    resp = app().handle(event({"version": 1, "type": 0}, path="/events"))
    assert resp == {"statusCode": 204, "body": ""}


def test_instalacao_em_servidor_grava_a_guild_e_agenda_o_setup():
    guilds, jobs = GuildRepo(), Jobs()
    resp = app(jobs=jobs, guilds=guilds).handle(install_event())
    assert resp["statusCode"] == 204
    assert guilds.ensured == ["g9"] and jobs.sent == [{"action": "setup", "guild_id": "g9"}]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"integration_type": 1, "guild": None},  # instalação de usuário
        {"event_type": "ENTITLEMENT_CREATE"},
    ],
)
def test_outros_eventos_sao_aceitos_e_ignorados(kwargs):
    guilds, jobs = GuildRepo(), Jobs()
    assert app(jobs=jobs, guilds=guilds).handle(install_event(**kwargs))["statusCode"] == 204
    assert guilds.ensured == [] and jobs.sent == []


def test_setup_que_nao_foi_entregue_fica_para_a_abertura():
    guilds = GuildRepo()
    resp = app(jobs=Jobs(fail=True), guilds=guilds).handle(install_event())
    assert resp["statusCode"] == 204 and guilds.ensured == ["g9"]


def test_guild_nao_gravada_responde_erro_ao_discord():
    resp = app(guilds=GuildRepo(fail=True)).handle(install_event())
    assert resp["statusCode"] == 500


def test_evento_sem_assinatura_valida_e_401():
    bad = install_event()
    bad["headers"] = {}
    assert app().handle(bad)["statusCode"] == 401


def catalog_command(sub, filename="operators.json", size=1000, user="owner"):
    payload = season_command(sub, user=user)
    payload["data"]["name"] = "catalogo"
    if sub == "enviar":
        payload["data"]["options"][0]["options"] = [{"type": 11, "name": "arquivo", "value": "a1"}]
        url = "https://cdn.discordapp.com/attachments/1/2/operators.json?ex=1"
        payload["data"]["resolved"] = {
            "attachments": {"a1": {"id": "a1", "filename": filename, "size": size, "url": url}}
        }
    return payload


def test_enviar_catalogo_defere_e_entrega_a_url_do_anexo():
    jobs = Jobs()
    resp = app(jobs=jobs).handle(event(catalog_command("enviar")))
    assert json.loads(resp["body"])["type"] == 5
    assert jobs.sent[0]["action"] == "upload_catalog"
    assert jobs.sent[0]["url"].startswith("https://cdn.discordapp.com/")


@pytest.mark.parametrize(
    ("filename", "size", "expected"),
    [("operators.txt", 10, ".json"), ("operators.json", 2 * 1024 * 1024, "1024 KB")],
)
def test_enviar_catalogo_recusa_antes_de_baixar(filename, size, expected):
    jobs = Jobs()
    content = reply(app(jobs=jobs).handle(event(catalog_command("enviar", filename, size))))
    assert expected in content and not jobs.sent


def test_status_do_catalogo():
    content = reply(app().handle(event(catalog_command("status"))))
    assert "178 (170 disponíveis" in content and "`v3`" in content
    assert "**Catálogo do Guess Who**\nNenhum catálogo publicado" in content


def test_catalogo_e_so_do_proprietario():
    assert reply(app().handle(event(catalog_command("status", user="u1")))) == OWNER_ONLY


def test_opcao_de_arquivo_e_registrada_como_anexo():
    cmds = {c["name"]: c for c in registration_payload(include_owner=True)}
    enviar = next(o for o in cmds["catalogo"]["options"] if o["name"] == "enviar")
    assert enviar["options"] == [
        {
            "type": 3,
            "name": "jogo",
            "description": "De qual jogo é o catálogo",
            "required": True,
            "choices": [
                {"name": "Arkdle", "value": "arkdle"},
                {"name": "Guess Who", "value": "guess_who"},
                {"name": "Musiquiz", "value": "musiquiz"},
            ],
        },
        {
            "type": 11,
            "name": "arquivo",
            "description": "O operators.json completo",
            "required": True,
        },
    ]


def test_servidor_de_administracao_pode_receber_so_os_comandos_do_proprietario():
    names = {c["name"] for c in registration_payload(include_owner=True, include_players=False)}
    assert names == {"temporada", "catalogo", "exportacao"}


# --- Guess Who ---------------------------------------------------------------------------------


class GuessWhoRepo:
    def __init__(self, status=None):
        from dataclasses import replace

        from priestess.domain.guess_who import round_media, snapshot
        from priestess.domain.media_game import MediaSession, SessionStatus
        from tests.unit.test_guess_who import CHEN as GW_CHEN

        media = round_media(GW_CHEN.images[0])
        session = MediaSession("g", DAY, snapshot(GW_CHEN), media, closes_at(DAY), "t")
        self.session = replace(session, status=status or SessionStatus.ACTIVE)
        self.players, self.saved = {}, []

    def get_session(self, guild_id, day):
        return self.session if day == DAY else None

    def get_participation(self, guild_id, day, user_id):
        return self.players.get(user_id)

    def save_guess(self, session, participation, display_name, now):
        self.saved.append(participation)
        self.players[participation.user_id] = participation

    def save_transition(self, before, after, public_message_id=None, closed_by=None):
        if self.session.status is not before.status:
            from priestess.domain.errors import ConflictError

            raise ConflictError("mudou")
        self.session, self.closed_by = after, closed_by


def guess_who_app(repo, jobs=None):
    from priestess.application.guess_who import GUESS_WHO
    from priestess.application.media_game import MediaGameService
    from priestess.domain.guess_who import GuessWhoCatalog
    from tests.unit.test_guess_who import AMIYA as GW_AMIYA
    from tests.unit.test_guess_who import CHEN as GW_CHEN

    class GwCatalog:
        def get(self):
            return GuessWhoCatalog([GW_CHEN, GW_AMIYA])

    service = MediaGameService(GUESS_WHO, repo, GwCatalog(), Clock())
    return app(jobs=jobs, media_games={"guess_who": service})


def guess_who_command(name):
    payload = command("palpite", operador=name)
    payload["data"]["name"] = "guess-who"
    return payload


def test_guess_who_acerto_responde_so_para_o_jogador():
    repo = GuessWhoRepo()
    resp = guess_who_app(repo).handle(event(guess_who_command("chen")))
    assert json.loads(resp["body"])["data"]["flags"] == EPHEMERAL
    assert "Acertou! +10 pontos" in reply(resp) and repo.saved[0].correct


def test_guess_who_erro_avisa_que_a_tentativa_foi_usada():
    content = reply(guess_who_app(GuessWhoRepo()).handle(event(guess_who_command("Amiya"))))
    assert "Incorreto" in content and "tentativa de hoje foi usada" in content


def test_guess_who_segunda_tentativa_e_recusada():
    a = guess_who_app(GuessWhoRepo())
    a.handle(event(guess_who_command("Amiya")))
    assert (
        reply(a.handle(event(guess_who_command("Chen")))) == "Você já usou sua tentativa de hoje."
    )


def test_guess_who_nome_desconhecido_nao_gasta():
    repo = GuessWhoRepo()
    content = reply(guess_who_app(repo).handle(event(guess_who_command("Chenn"))))
    assert content == "Operador desconhecido: 'Chenn'." and repo.saved == []


@pytest.mark.parametrize("status", ["SCHEDULED", "FAILED_TO_START"])
def test_guess_who_sem_imagem_publicada_nao_tem_rodada(status):
    from priestess.domain.media_game import SessionStatus

    content = reply(
        guess_who_app(GuessWhoRepo(SessionStatus(status))).handle(event(guess_who_command("x")))
    )
    assert content == "Não há rodada do Guess Who hoje neste servidor."


def test_ranking_tem_escopo_de_cada_jogo():
    from priestess.adapters.dynamodb.scores import GAME_SCOPES
    from priestess.handlers.ranking import SCOPES
    from priestess.handlers.texts import SCOPE_LABELS

    cmds = {c["name"]: c for c in registration_payload()}
    choices = [c["value"] for c in cmds["ranking"]["options"][0]["choices"]]
    assert choices == ["geral", "arkdle", "guess-who", "musiquiz"]
    assert [SCOPES[c] for c in choices[1:]] == list(GAME_SCOPES)
    assert SCOPE_LABELS["MUSIQUIZ"] == "Musiquiz"


MANAGE_GUILD = str(1 << 5)


def close_command(acao, permissions=MANAGE_GUILD):
    payload = command("encerrar", acao=acao)
    payload["data"]["name"] = "guess-who"
    payload["member"]["permissions"] = permissions
    return payload


def test_encerrar_exige_gerenciar_servidor():
    repo, jobs = GuessWhoRepo(), Jobs()
    resp = guess_who_app(repo, jobs).handle(event(close_command("revelar", permissions="2048")))
    assert "Gerenciar Servidor" in reply(resp)
    assert repo.session.status.value == "ACTIVE" and jobs.sent == []


def test_administrador_tambem_pode_encerrar():
    repo = GuessWhoRepo()
    guess_who_app(repo).handle(event(close_command("cancelar", permissions=str(1 << 3))))
    assert repo.session.status.value == "CANCELLED"


def test_revelar_conclui_registra_o_autor_e_agenda_o_anuncio():
    repo, jobs = GuessWhoRepo(), Jobs()
    content = reply(guess_who_app(repo, jobs).handle(event(close_command("revelar"))))
    assert "revelação sai em #guess-who" in content
    assert repo.session.status.value == "COMPLETED" and repo.closed_by == "u1"
    assert jobs.sent == [
        {
            "action": "media_announce",
            "game": "guess_who",
            "guild_id": "g",
            "round_date": DAY.isoformat(),
        }
    ]


def test_cancelar_nao_revela():
    repo, jobs = GuessWhoRepo(), Jobs()
    content = reply(guess_who_app(repo, jobs).handle(event(close_command("cancelar"))))
    assert "cancelada sem revelar" in content and repo.session.answer.name not in content
    assert repo.session.status.value == "CANCELLED"


def test_encerramento_repetido_e_recusado_sem_novo_anuncio():
    repo, jobs = GuessWhoRepo(), Jobs()
    a = guess_who_app(repo, jobs)
    a.handle(event(close_command("revelar")))
    content = reply(a.handle(event(close_command("cancelar"))))
    assert content == "A rodada do Guess Who de hoje já foi encerrada."
    assert repo.session.status.value == "COMPLETED" and len(jobs.sent) == 1


def test_palpite_depois_do_encerramento_manual_e_recusado():
    repo = GuessWhoRepo()
    a = guess_who_app(repo)
    a.handle(event(close_command("revelar")))
    content = reply(a.handle(event(guess_who_command("Chen"))))
    assert content == "A rodada do Guess Who de hoje já foi encerrada." and repo.saved == []


def test_falha_ao_agendar_o_anuncio_nao_desfaz_o_encerramento():
    repo = GuessWhoRepo()
    content = reply(guess_who_app(repo, Jobs(fail=True)).handle(event(close_command("revelar"))))
    assert "Rodada encerrada" in content and repo.session.status.value == "COMPLETED"


def test_musiquiz_palpite_vai_para_o_servico_do_musiquiz():
    from priestess.application.media_game import MediaGameService
    from priestess.application.musiquiz import MUSIQUIZ
    from tests.unit.test_musiquiz import CATALOG as MQ_CATALOG

    class MqCatalog:
        def get(self):
            return MQ_CATALOG

    repo = GuessWhoRepo()
    service = MediaGameService(MUSIQUIZ, repo, MqCatalog(), Clock())
    payload = command("palpite", musica="speed of light")
    payload["data"]["name"] = "musiquiz"
    resp = app(media_games={"musiquiz": service}).handle(event(payload))
    assert "Incorreto" in reply(resp)  # a sessão do fake é a do Guess Who (Chen)
    assert len(repo.saved) == 1
    fresh = GuessWhoRepo()
    service = MediaGameService(MUSIQUIZ, fresh, MqCatalog(), Clock())
    unknown = command("palpite", musica="Nada Disso")
    unknown["data"]["name"] = "musiquiz"
    resp = app(media_games={"musiquiz": service}).handle(event(unknown))
    assert reply(resp) == "Música desconhecida: 'Nada Disso'." and fresh.saved == []


def test_perfil_responde_so_ao_jogador_e_aceita_outro_membro():
    from priestess.application.profile import ProfileService
    from priestess.domain.season import season_from_days
    from tests.unit.test_profile import History, Seasons

    history = History()
    season = season_from_days("beta", DAY, date(2026, 12, 31))
    a = app(profiles=ProfileService(history, Seasons(season), Clock()))
    payload = command("ver")
    payload["data"]["name"] = "perfil"
    content = reply(a.handle(event(payload)))
    assert "Seu perfil" in content and history.asked[:2] == ("g", "u1")
    other = command("ver", jogador="42")
    other["data"]["name"] = "perfil"
    assert "Perfil de <@42>" in reply(a.handle(event(other)))


def test_historico_pagina_por_botao_e_detalhe_pelo_menu():
    from priestess.application.history_view import HistoryService
    from priestess.domain.season import season_from_days
    from tests.unit.test_history_view import SUMMARIES, Names, Rounds, entry
    from tests.unit.test_profile import History, Seasons

    season = season_from_days("beta-2026-12", DAY, date(2026, 12, 31))
    many = [entry("ARKDLE", d) for d in range(31, 19, -1)]
    histories = HistoryService(History(many), Seasons(season), Rounds(SUMMARIES), Names(), Clock())
    a = app()
    object.__setattr__(a._services, "histories", histories)

    payload = command("historico")
    payload["data"]["name"] = "perfil"
    data = json.loads(a.handle(event(payload))["body"])["data"]
    assert data["flags"] == EPHEMERAL and "Página 1 de 2" in data["content"]
    menu, buttons = data["components"]
    assert menu["components"][0]["custom_id"] == "histd:u1:beta-2026-12"
    nxt = buttons["components"][1]
    assert nxt["custom_id"] == "hist:u1:beta-2026-12:1" and not nxt["disabled"]

    click = {
        "type": 3,
        "guild_id": "g",
        "member": {"user": {"id": "u1"}},
        "data": {"custom_id": nxt["custom_id"]},
    }
    body = json.loads(a.handle(event(click))["body"])
    assert body["type"] == 7 and "Página 2 de 2" in body["data"]["content"]

    pick = {
        "type": 3,
        "guild_id": "g",
        "member": {"user": {"id": "u1"}},
        "data": {"custom_id": "histd:u1:beta-2026-12", "values": ["2026-12-20#ARKDLE"]},
    }
    assert "Arkdle · 20/12/2026" in reply(a.handle(event(pick)))


def test_exportacao_registra_e_entrega_o_trabalho_a_agendada():
    from priestess.application.exports import ExportRequests
    from priestess.domain.season import season_from_days
    from tests.unit.test_exports import Exports
    from tests.unit.test_profile import Seasons

    jobs = Jobs()
    season = season_from_days("beta", DAY, date(2026, 12, 31))
    a = app(jobs=jobs, owner_id="u1")
    object.__setattr__(
        a._services, "exports", ExportRequests(Exports(), Seasons(season), Clock(), lambda n: "e1")
    )
    payload = command("criar", guild="712116469923840032", dados="sorteios")
    payload["data"]["name"] = "exportacao"
    content = reply(a.handle(event(payload)))
    assert "`e1` registrada: Sorteios em CSV" in content
    assert jobs.sent[-1] == {"action": "export", "export_id": "e1"}

    other = app(owner_id="outro")
    assert "proprietário" in reply(other.handle(event(payload))).lower()
