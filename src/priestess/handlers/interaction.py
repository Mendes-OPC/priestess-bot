"""Leitura do payload de interação do Discord e montagem das respostas."""

from dataclasses import dataclass, field
from typing import Any

PING = 1
APPLICATION_COMMAND = 2
MESSAGE_COMPONENT = 3

PONG = 1
CHANNEL_MESSAGE = 4
DEFERRED_CHANNEL_MESSAGE = 5
DEFERRED_UPDATE_MESSAGE = 6
UPDATE_MESSAGE = 7
EPHEMERAL = 1 << 6

SUB_COMMAND = 1

ADMINISTRATOR = 1 << 3
MANAGE_GUILD = 1 << 5


@dataclass(frozen=True)
class Interaction:
    type: int
    guild_id: str | None
    user_id: str
    display_name: str
    command: str = ""
    subcommand: str | None = None
    options: dict[str, Any] = field(default_factory=dict)
    custom_id: str = ""
    application_id: str = ""
    token: str = ""
    """Token da interação: autentica o follow-up por 15 min. Nunca vai para o log."""
    attachments: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Anexos enviados em opções do tipo arquivo, por ID (data.resolved.attachments)."""
    permissions: int = 0
    """Permissões do membro no canal, calculadas pelo Discord (member.permissions)."""
    values: tuple[str, ...] = ()
    """Opções escolhidas num menu de seleção (data.values)."""

    def can_manage_guild(self) -> bool:
        return bool(self.permissions & (MANAGE_GUILD | ADMINISTRATOR))

    def attachment(self, option: str) -> dict[str, Any] | None:
        return self.attachments.get(str(self.options.get(option, "")))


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
        custom_id=data.get("custom_id", ""),
        application_id=str(payload.get("application_id", "")),
        token=payload.get("token", ""),
        attachments=(data.get("resolved") or {}).get("attachments") or {},
        permissions=int(member.get("permissions") or 0),
        values=tuple(data.get("values") or ()),
    )


def private_message(content: str) -> dict[str, Any]:
    """Resposta visível só para quem usou o comando, sem mencionar ninguém.

    allowed_mentions vazio impede que texto digitado pelo jogador vire @everyone.
    """
    return {
        "type": CHANNEL_MESSAGE,
        "data": {"content": content, "flags": EPHEMERAL, "allowed_mentions": {"parse": []}},
    }


def private_with_components(content: str, components: list[dict[str, Any]]) -> dict[str, Any]:
    reply = private_message(content)
    reply["data"]["components"] = components
    return reply


def update_message(content: str, components: list[dict[str, Any]]) -> dict[str, Any]:
    """Clique respondido na hora: a própria mensagem (efêmera) é trocada."""
    return {
        "type": UPDATE_MESSAGE,
        "data": {
            "content": content,
            "components": components,
            "allowed_mentions": {"parse": []},
        },
    }


def deferred_private() -> dict[str, Any]:
    """ "Pensando..." privado: o trabalho assíncrono edita a resposta depois."""
    return {"type": DEFERRED_CHANNEL_MESSAGE, "data": {"flags": EPHEMERAL}}


def deferred_update() -> dict[str, Any]:
    """Clique em botão: a mensagem atual será editada pelo trabalho assíncrono."""
    return {"type": DEFERRED_UPDATE_MESSAGE}
