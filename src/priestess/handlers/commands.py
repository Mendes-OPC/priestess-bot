"""Catálogo único de comandos: gera o registro no Discord e o roteamento do handler HTTP.

Adicionar um comando ou subcomando aqui é a única mudança necessária para ele existir nos
dois lados. Botões (componentes) são roteados pelo prefixo do custom_id.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from priestess.handlers import arkdle, ranking
from priestess.handlers.interaction import SUB_COMMAND, Interaction
from priestess.handlers.services import Services

STRING = 3

Handler = Callable[[Interaction, Services], dict[str, Any]]


@dataclass(frozen=True)
class Option:
    name: str
    description: str
    required: bool = True
    max_length: int = 100
    choices: tuple[tuple[str, str], ...] = ()
    """(nome exibido, valor)."""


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
        "ranking",
        "Ranking da temporada neste servidor",
        handler=ranking.show,
        options=(
            Option(
                "escopo",
                "Qual ranking mostrar",
                required=False,
                choices=(("Geral", "geral"), ("Arkdle", "arkdle")),
            ),
        ),
    ),
)

COMPONENTS: dict[str, Handler] = {ranking.BUTTON_PREFIX: ranking.next_page}


def _option(opt: Option) -> dict[str, Any]:
    data: dict[str, Any] = {
        "type": STRING,
        "name": opt.name,
        "description": opt.description,
        "required": opt.required,
    }
    if opt.choices:
        data["choices"] = [{"name": n, "value": v} for n, v in opt.choices]
    else:
        data["max_length"] = opt.max_length
    return data


def registration_payload() -> list[dict[str, Any]]:
    """Corpo do PUT /applications/{id}/commands (substitui todos os comandos de uma vez)."""
    payload = []
    for cmd in COMMANDS:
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
        payload.append(
            {
                "name": cmd.name,
                "description": cmd.description,
                "type": 1,
                "contexts": [0],  # só em servidores
                "options": options,
            }
        )
    return payload


ROUTES: dict[tuple[str, str], Handler] = {}
for _cmd in COMMANDS:
    if _cmd.handler:
        ROUTES[(_cmd.name, "")] = _cmd.handler
    for _sub in _cmd.subcommands:
        ROUTES[(_cmd.name, _sub.name)] = _sub.handler
