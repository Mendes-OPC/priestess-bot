"""Leitura do payload de interação do Discord e montagem das respostas."""

from dataclasses import dataclass
from typing import Any

PING = 1
APPLICATION_COMMAND = 2

PONG = 1
CHANNEL_MESSAGE = 4
EPHEMERAL = 1 << 6

SUB_COMMAND = 1


@dataclass(frozen=True)
class Interaction:
    type: int
    guild_id: str | None
    user_id: str
    display_name: str
    command: str
    subcommand: str | None
    options: dict[str, Any]


def parse(payload: dict[str, Any]) -> Interaction:
    member = payload.get("member") or {}
    user = member.get("user") or payload.get("user") or {}
    data = payload.get("data") or {}
    subcommand = None
    options: dict[str, Any] = {}
    for opt in data.get("options", []):
        if opt.get("type") == SUB_COMMAND:
            subcommand = opt["name"]
            options = {o["name"]: o.get("value") for o in opt.get("options", [])}
            break
        options[opt["name"]] = opt.get("value")
    return Interaction(
        type=payload["type"],
        guild_id=payload.get("guild_id"),
        user_id=str(user.get("id", "")),
        display_name=member.get("nick") or user.get("global_name") or user.get("username") or "",
        command=data.get("name", ""),
        subcommand=subcommand,
        options=options,
    )


def private_message(content: str) -> dict[str, Any]:
    """Resposta visível só para quem usou o comando, sem mencionar ninguém.

    allowed_mentions vazio impede que texto digitado pelo jogador vire @everyone.
    """
    return {
        "type": CHANNEL_MESSAGE,
        "data": {"content": content, "flags": EPHEMERAL, "allowed_mentions": {"parse": []}},
    }
