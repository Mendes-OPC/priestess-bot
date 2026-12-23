"""Catálogo único de comandos: gera o registro no Discord e o roteamento do handler HTTP.

Adicionar um subcomando aqui é a única mudança necessária para ele existir nos dois lados.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from priestess.application.arkdle import ArkdleService
from priestess.handlers import arkdle
from priestess.handlers.interaction import SUB_COMMAND, Interaction

STRING = 3

Handler = Callable[[Interaction, ArkdleService], dict[str, Any]]


@dataclass(frozen=True)
class Option:
    name: str
    description: str
    required: bool = True
    max_length: int = 100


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
    subcommands: tuple[Subcommand, ...]


COMMANDS: tuple[Command, ...] = (
    Command(
        "arkdle",
        "Adivinhe o operador do dia",
        (
            Subcommand(
                "palpite",
                "Envie um palpite para a rodada de hoje",
                arkdle.guess,
                (Option("operador", "Nome do operador"),),
            ),
            Subcommand("dicas", "Veja as dicas que você já desbloqueou", arkdle.hints),
        ),
    ),
)


def registration_payload() -> list[dict[str, Any]]:
    """Corpo do PUT /applications/{id}/commands (substitui todos os comandos de uma vez)."""
    return [
        {
            "name": cmd.name,
            "description": cmd.description,
            "type": 1,
            "contexts": [0],  # só em servidores
            "options": [
                {
                    "type": SUB_COMMAND,
                    "name": sub.name,
                    "description": sub.description,
                    "options": [
                        {
                            "type": STRING,
                            "name": opt.name,
                            "description": opt.description,
                            "required": opt.required,
                            "max_length": opt.max_length,
                        }
                        for opt in sub.options
                    ],
                }
                for sub in cmd.subcommands
            ],
        }
        for cmd in COMMANDS
    ]


ROUTES: dict[tuple[str, str], Handler] = {
    (cmd.name, sub.name): sub.handler for cmd in COMMANDS for sub in cmd.subcommands
}
