"""Lambda HTTP: recebe as interações do Discord pelo API Gateway (seção 6.1 da arquitetura).

Ordem: assinatura -> PING -> roteamento pelo catálogo de comandos -> resposta privada.
Erros de regra viram mensagem para o jogador; falha de dependência vira mensagem genérica e log.
"""

import base64
import json
import logging
from typing import Any, Protocol

from priestess.domain.errors import DomainError, InfrastructureError
from priestess.handlers.commands import COMPONENTS, OWNER_COMMANDS, ROUTES
from priestess.handlers.interaction import (
    APPLICATION_COMMAND,
    MESSAGE_COMPONENT,
    PING,
    PONG,
    parse,
    private_message,
)
from priestess.handlers.services import Services
from priestess.ports.clock import Clock

logger = logging.getLogger("priestess.http")
logger.setLevel(logging.INFO)

TRY_AGAIN = "⚠️ Não consegui registrar agora. Tente de novo em alguns segundos."
OWNER_ONLY = "Só o proprietário do bot pode usar este comando."


class Verifier(Protocol):
    def verify(self, signature_hex: str, timestamp: str, body: bytes, now: Any) -> bool: ...


class InteractionApp:
    def __init__(self, verifier: Verifier, services: Services, clock: Clock, owner_id: str) -> None:
        self._verifier = verifier
        self._services = services
        self._clock = clock
        self._owner_id = owner_id

    def handle(self, event: dict[str, Any], request_id: str = "") -> dict[str, Any]:
        """request_id (o da Lambda) é o correlation id: vai no log e na mensagem de erro."""
        headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
        body = event.get("body") or ""
        raw = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode()

        if not self._verifier.verify(
            headers.get("x-signature-ed25519", ""),
            headers.get("x-signature-timestamp", ""),
            raw,
            self._clock.now(),
        ):
            return _http(401, {"error": "assinatura inválida"})

        payload = json.loads(raw)
        if payload.get("type") == PING:
            return _http(200, {"type": PONG})
        if payload.get("type") not in (APPLICATION_COMMAND, MESSAGE_COMPONENT):
            return _http(400, {"error": "tipo de interação não suportado"})
        return _http(200, self._dispatch(payload, request_id))

    def _dispatch(self, payload: dict[str, Any], request_id: str) -> dict[str, Any]:
        interaction = parse(payload)
        if interaction.type == MESSAGE_COMPONENT:
            name = interaction.custom_id.split(":", 1)[0]
            handler = COMPONENTS.get(name)
        else:
            name = "/".join(filter(None, (interaction.command, interaction.subcommand)))
            handler = ROUTES.get((interaction.command, interaction.subcommand or ""))
        log = {"command": name, "guild_id": interaction.guild_id, "request_id": request_id}
        if handler is None:
            logger.warning(json.dumps({**log, "result": "unknown_command"}))
            return private_message("Comando desconhecido. Ele pode ter sido removido.")
        if not interaction.guild_id:
            return private_message("Os jogos só funcionam dentro de um servidor.")
        if interaction.command in OWNER_COMMANDS and (
            not self._owner_id or interaction.user_id != self._owner_id
        ):
            logger.warning(json.dumps({**log, "result": "not_owner"}))
            return private_message(OWNER_ONLY)
        try:
            response = handler(interaction, self._services)
        except DomainError as exc:
            logger.info(json.dumps({**log, "result": type(exc).__name__}))
            return private_message(str(exc))
        except InfrastructureError:
            logger.exception(json.dumps({**log, "result": "infrastructure_error"}))
            return private_message(f"{TRY_AGAIN} Código: `{request_id[:8] or '-'}`.")
        logger.info(json.dumps({**log, "result": "ok"}))
        return response


def _http(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, ensure_ascii=False),
    }


_app: InteractionApp | None = None


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Ponto de entrada da Lambda. As dependências são montadas uma vez por contêiner."""
    global _app
    if _app is None:
        from priestess.handlers.wiring import build_interaction_app

        _app = build_interaction_app()
    return _app.handle(event, getattr(context, "aws_request_id", ""))
