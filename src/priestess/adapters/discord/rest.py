"""Cliente mínimo da API REST do Discord (urllib, sem dependências extras no pacote)."""

import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from priestess.domain.errors import InfrastructureError
from priestess.ports.discord import DiscordForbiddenError, DiscordNotFoundError

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (priestess-bot, 0.1)"
MAX_RATE_LIMIT_WAIT = 5.0
NO_MENTIONS = {"parse": []}

logger = logging.getLogger("priestess.discord")

Opener = Callable[[urllib.request.Request, float], Any]


def _default_open(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)


class DiscordRest:
    def __init__(
        self,
        token: str,
        opener: Opener = _default_open,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = token
        self._open = opener
        self._sleep = sleep

    # Porta DiscordGateway -----------------------------------------------------------------------

    def channel_exists(self, channel_id: str) -> bool:
        try:
            self._call("GET", f"/channels/{channel_id}")
        except DiscordNotFoundError:
            return False
        return True

    def create_channel(
        self, guild_id: str, name: str, kind: int, parent_id: str | None = None
    ) -> str:
        body: dict[str, Any] = {"name": name, "type": kind}
        if parent_id:
            body["parent_id"] = parent_id
        return self._call("POST", f"/guilds/{guild_id}/channels", body)["id"]

    def post_message(self, channel_id: str, content: str) -> str:
        body = {"content": content, "allowed_mentions": NO_MENTIONS}
        return self._call("POST", f"/channels/{channel_id}/messages", body)["id"]

    def is_member(self, guild_id: str, user_id: str) -> bool:
        try:
            self._call("GET", f"/guilds/{guild_id}/members/{user_id}")
        except DiscordNotFoundError:
            return False
        return True

    def bot_in_guild(self, guild_id: str) -> bool:
        # Ler o próprio servidor dá certo para qualquer membro, com ou sem permissões; falha
        # só quando o bot não está mais lá. É o que separa "sem permissão" de "removido".
        try:
            self._call("GET", f"/guilds/{guild_id}")
        except (DiscordNotFoundError, DiscordForbiddenError):
            return False
        return True

    def direct_message(self, user_id: str, content: str) -> str:
        channel = self._call("POST", "/users/@me/channels", {"recipient_id": user_id})["id"]
        return self.post_message(channel, content)

    def edit_original(self, application_id: str, token: str, payload: dict[str, Any]) -> None:
        # O webhook da interação se autentica pelo próprio token da interação, não pelo do bot.
        path = f"/webhooks/{application_id}/{token}/messages/@original"
        self._call("PATCH", path, {**payload, "allowed_mentions": NO_MENTIONS}, auth=False)

    # Internos -----------------------------------------------------------------------------------

    def _call(self, method: str, path: str, body: Any = None, auth: bool = True) -> Any:
        for attempt in range(2):
            headers = {"User-Agent": USER_AGENT, "Content-Type": "application/json"}
            if auth:
                headers["Authorization"] = f"Bot {self._token}"
            request = urllib.request.Request(
                API + path,
                data=json.dumps(body).encode() if body is not None else None,
                method=method,
                headers=headers,
            )
            try:
                with self._open(request, 10.0) as resp:
                    raw = resp.read()
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt == 0:
                    wait = float(json.loads(exc.read() or b"{}").get("retry_after", 1.0))
                    if wait <= MAX_RATE_LIMIT_WAIT:
                        self._sleep(wait)
                        continue
                # O caminho vai para o log sem o token da interação.
                where = f"{method} {path.split('/webhooks/')[0] or '/webhooks/…'}"
                if exc.code == 404:
                    raise DiscordNotFoundError(f"Discord 404 em {where}") from exc
                if exc.code == 403:
                    raise DiscordForbiddenError(f"Discord 403 em {where}") from exc
                raise InfrastructureError(f"Discord {exc.code} em {where}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                raise InfrastructureError(f"Discord indisponível: {exc}") from exc
        raise InfrastructureError("Discord limitou as requisições (429).")
