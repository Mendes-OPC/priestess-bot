"""Catálogo único de comandos: gera o registro no Discord e o roteamento do handler HTTP.

Adicionar um comando ou subcomando aqui é a única mudança necessária para ele existir nos
dois lados. Botões (componentes) são roteados pelo prefixo do custom_id.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from priestess.handlers import arkdle, catalog, exports, profile, ranking, seasons
from priestess.handlers.interaction import SUB_COMMAND, Interaction
from priestess.handlers.media_game import close_handler, guess_handler
from priestess.handlers.services import Services

STRING = 3
USER = 6
ATTACHMENT = 11

Handler = Callable[[Interaction, Services], dict[str, Any]]


@dataclass(frozen=True)
class Option:
    name: str
    description: str
    required: bool = True
    max_length: int = 100
    choices: tuple[tuple[str, str], ...] = ()
    """(nome exibido, valor)."""
    type: int = STRING


@dataclass(frozen=True)
class Subcommand:
    name: str
    description: str
    handler: Handler
    options: tuple[Option, ...] = ()


@dataclass(frozen=True)
class Command:
    name: str
    description: str
    subcommands: tuple[Subcommand, ...] = ()
    handler: Handler | None = None
    """Para comando sem subcomandos (ex.: /ranking)."""
    options: tuple[Option, ...] = ()
    owner_only: bool = False
    """Só o proprietário do bot: registrado só no servidor de teste e conferido no backend."""


COMMANDS: tuple[Command, ...] = (
    Command(
        "arkdle",
        "Adivinhe o operador do dia",
        subcommands=(
            Subcommand(
                "palpite",
                "Envie um palpite para a rodada de hoje",
                arkdle.guess,
                (Option("operador", "Nome do operador"),),
            ),
            Subcommand("dicas", "Veja as dicas que você já desbloqueou", arkdle.hints),
        ),
    ),
    Command(
        "guess-who",
        "Guess Who: adivinhe o operador pela silhueta",
        subcommands=(
            Subcommand(
                "palpite",
                "Sua única tentativa de hoje (nome desconhecido não gasta a tentativa)",
                guess_handler("guess_who", "operador"),
                (Option("operador", "Nome do operador"),),
            ),
            Subcommand(
                "encerrar",
                "Encerra a rodada de hoje antes das 22h (Gerenciar Servidor)",
                close_handler("guess_who"),
                (
                    Option(
                        "acao",
                        "Revelar a resposta ou cancelar sem revelar",
                        choices=(("Revelar", "revelar"), ("Cancelar", "cancelar")),
                    ),
                ),
            ),
        ),
    ),
    Command(
        "musiquiz",
        "Musiquiz: adivinhe a música pelo trecho",
        subcommands=(
            Subcommand(
                "palpite",
                "Sua única tentativa de hoje (nome desconhecido não gasta a tentativa)",
                guess_handler("musiquiz", "musica"),
                (Option("musica", "Título da música"),),
            ),
            Subcommand(
                "encerrar",
                "Encerra a rodada de hoje antes das 22h (Gerenciar Servidor)",
                close_handler("musiquiz"),
                (
                    Option(
                        "acao",
                        "Revelar a resposta ou cancelar sem revelar",
                        choices=(("Revelar", "revelar"), ("Cancelar", "cancelar")),
                    ),
                ),
            ),
        ),
    ),
    Command(
        "perfil",
        "Suas estatísticas nos três jogos (só você vê)",
        subcommands=(
            Subcommand(
                "ver",
                "Partidas, acertos, erros, taxa e pontos por jogo na temporada",
                profile.show,
                (
                    Option("jogador", "Ver o perfil de outro membro", required=False, type=USER),
                    Option(
                        "temporada",
                        "ID de uma temporada anterior (ex.: beta-2026-12)",
                        required=False,
                        max_length=40,
                    ),
                ),
            ),
            Subcommand(
                "historico",
                "Suas rodadas na temporada, com o detalhe de cada uma",
                profile.history,
                (
                    Option("jogador", "Ver o histórico de outro membro", required=False, type=USER),
                    Option(
                        "temporada",
                        "ID de uma temporada anterior (ex.: beta-2026-12)",
                        required=False,
                        max_length=40,
                    ),
                ),
            ),
        ),
    ),
    Command(
        "ranking",
        "Ranking da temporada neste servidor",
        handler=ranking.show,
        options=(
            Option(
                "escopo",
                "Qual ranking mostrar",
                required=False,
                choices=(
                    ("Geral", "geral"),
                    ("Arkdle", "arkdle"),
                    ("Guess Who", "guess-who"),
                    ("Musiquiz", "musiquiz"),
                ),
            ),
        ),
    ),
    Command(
        "temporada",
        "Temporadas do ranking (proprietário)",
        subcommands=(
            Subcommand(
                "criar",
                "Cadastra uma temporada e agenda o fim",
                seasons.create,
                (
                    Option("id", "Identificador, ex.: 2027-t1", max_length=40),
                    Option("inicio", "Primeiro dia (DD/MM/AAAA)", max_length=10),
                    Option("fim", "Último dia (DD/MM/AAAA)", max_length=10),
                ),
            ),
            Subcommand("listar", "Mostra as temporadas cadastradas", seasons.list_all),
        ),
        owner_only=True,
    ),
    Command(
        "catalogo",
        "Catálogos de operadores dos jogos (proprietário)",
        subcommands=(
            Subcommand(
                "enviar",
                "Valida e publica um novo operators.json",
                catalog.upload,
                (
                    Option("jogo", "De qual jogo é o catálogo", choices=catalog.GAMES),
                    Option("arquivo", "O operators.json completo", type=ATTACHMENT),
                ),
            ),
            Subcommand("status", "Mostra as versões em uso", catalog.status),
        ),
        owner_only=True,
    ),
    Command(
        "exportacao",
        "Exporta dados de uma temporada para a sua DM (proprietário)",
        subcommands=(
            Subcommand(
                "criar",
                "Gera um CSV ou JSON e manda na sua DM",
                exports.create,
                (
                    Option(
                        "dados",
                        "O que exportar",
                        choices=(
                            ("Ranking", "ranking"),
                            ("Participações", "participacoes"),
                            ("Sorteios", "sorteios"),
                        ),
                    ),
                    Option(
                        "formato",
                        "Formato do arquivo",
                        required=False,
                        choices=(("CSV", "csv"), ("JSON", "json")),
                    ),
                    Option(
                        "servidor",
                        "ID do servidor (padrão: este)",
                        required=False,
                        max_length=20,
                    ),
                    Option(
                        "temporada",
                        "ID da temporada (padrão: a vigente)",
                        required=False,
                        max_length=40,
                    ),
                ),
            ),
            Subcommand("status", "Mostra os pedidos recentes", exports.status),
            Subcommand(
                "reenviar",
                "Manda de novo um arquivo das últimas 24 h",
                exports.resend,
                (Option("id", "ID da exportação (ver /exportacao status)", max_length=40),),
            ),
        ),
        owner_only=True,
    ),
)

COMPONENTS: dict[str, Handler] = {
    ranking.BUTTON_PREFIX: ranking.next_page,
    profile.PAGE_BUTTON: profile.history_page,
    profile.DETAIL_MENU: profile.history_detail,
}


def _option(opt: Option) -> dict[str, Any]:
    data: dict[str, Any] = {
        "type": opt.type,
        "name": opt.name,
        "description": opt.description,
        "required": opt.required,
    }
    if opt.choices:
        data["choices"] = [{"name": n, "value": v} for n, v in opt.choices]
    elif opt.type == STRING:
        data["max_length"] = opt.max_length
    return data


def registration_payload(
    include_owner: bool = False, include_players: bool = True
) -> list[dict[str, Any]]:
    """Corpo do PUT /applications/{id}/commands (substitui todos os comandos de uma vez).

    Os comandos do proprietário só entram quando pedidos, e só num servidor (nunca global).
    Em produção: comandos dos jogadores globais e os do proprietário só no servidor de
    administração (include_players=False), para não aparecerem duplicados ali.
    """
    payload = []
    for cmd in COMMANDS:
        if cmd.owner_only and not include_owner:
            continue
        if not cmd.owner_only and not include_players:
            continue
        if cmd.subcommands:
            options = [
                {
                    "type": SUB_COMMAND,
                    "name": sub.name,
                    "description": sub.description,
                    "options": [_option(o) for o in sub.options],
                }
                for sub in cmd.subcommands
            ]
        else:
            options = [_option(o) for o in cmd.options]
        entry: dict[str, Any] = {
            "name": cmd.name,
            "description": cmd.description,
            "type": 1,
            "contexts": [0],  # só em servidores
            "options": options,
        }
        if cmd.owner_only:
            # Esconde o comando de quem não é administrador. Não é a autorização: quem decide
            # é o backend, comparando com o ID do proprietário.
            entry["default_member_permissions"] = "0"
        payload.append(entry)
    return payload


ROUTES: dict[tuple[str, str], Handler] = {}
OWNER_COMMANDS = frozenset(c.name for c in COMMANDS if c.owner_only)
for _cmd in COMMANDS:
    if _cmd.handler:
        ROUTES[(_cmd.name, "")] = _cmd.handler
    for _sub in _cmd.subcommands:
        ROUTES[(_cmd.name, _sub.name)] = _sub.handler
