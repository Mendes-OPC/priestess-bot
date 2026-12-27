"""Cliente mínimo da API REST do Discord (urllib, sem dependências extras no pacote)."""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

from priestess.domain.errors import InfrastructureError
from priestess.ports.discord import (
    Attachment,
    AttachmentRejectedError,
    DiscordForbiddenError,
    DiscordNotFoundError,
)

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (priestess-bot, 0.1)"
MAX_RATE_LIMIT_WAIT = 5.0
NO_MENTIONS = {"parse": []}
CDN_HOSTS = frozenset({"cdn.discordapp.com", "media.discordapp.net"})
"""Só se baixa anexo daqui: a URL vem do payload e não pode apontar para outro lugar (SSRF)."""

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

    def post_message(
        self, channel_id: str, content: str, attachment: Attachment | None = None
    ) -> str:
        body: dict[str, Any] = {"content": content, "allowed_mentions": NO_MENTIONS}
        path = f"/channels/{channel_id}/messages"
        if attachment is None:
            return self._call("POST", path, body)["id"]
        body["attachments"] = [{"id": 0, "filename": attachment.filename}]
        return self._call("POST", path, body, attachment=attachment)["id"]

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

    def direct_message(
        self, user_id: str, content: str, attachment: Attachment | None = None
    ) -> str:
        channel = self._call("POST", "/users/@me/channels", {"recipient_id": user_id})["id"]
        return self.post_message(channel, content, attachment)

    def fetch_attachment(self, url: str, max_bytes: int) -> bytes:
        _check_cdn(url)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with self._open(request, 10.0) as resp:
                final = resp.geturl() if hasattr(resp, "geturl") else url
                _check_cdn(final)  # um redirecionamento também precisa ficar no CDN
                body = resp.read(max_bytes + 1)
        except urllib.error.HTTPError as exc:
            raise InfrastructureError(f"CDN do Discord respondeu {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise InfrastructureError(f"CDN do Discord indisponível: {exc}") from exc
        if len(body) > max_bytes:
            raise AttachmentRejectedError(f"O arquivo passa de {max_bytes // 1024} KB.")
        return body

    def edit_original(self, application_id: str, token: str, payload: dict[str, Any]) -> None:
        # O webhook da interação se autentica pelo próprio token da interação, não pelo do bot.
        path = f"/webhooks/{application_id}/{token}/messages/@original"
        self._call("PATCH", path, {**payload, "allowed_mentions": NO_MENTIONS}, auth=False)

    # Internos -----------------------------------------------------------------------------------

    def _call(
        self,
        method: str,
        path: str,
        body: Any = None,
        auth: bool = True,
        attachment: Attachment | None = None,
    ) -> Any:
        for attempt in range(2):
            if attachment is None:
                data = json.dumps(body).encode() if body is not None else None
                content_type = "application/json"
            else:
                data, content_type = _multipart(body, attachment)
            headers = {"User-Agent": USER_AGENT, "Content-Type": content_type}
            if auth:
                headers["Authorization"] = f"Bot {self._token}"
            request = urllib.request.Request(API + path, data=data, method=method, headers=headers)
            # Um anexo de alguns MB pode levar mais que os 10 s de uma chamada comum.
            timeout = 10.0 if attachment is None else 30.0
            try:
                with self._open(request, timeout) as resp:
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


def _multipart(payload: Any, attachment: Attachment) -> tuple[bytes, str]:
    """Corpo multipart/form-data: o JSON em `payload_json` e o arquivo em `files[0]`."""
    boundary = uuid.uuid4().hex
    filename = attachment.filename.replace('"', "")
    parts = [
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="payload_json"\r\n',
        b"Content-Type: application/json\r\n\r\n",
        json.dumps(payload).encode(),
        f"\r\n--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="files[0]"; filename="{filename}"\r\n'.encode(),
        f"Content-Type: {attachment.content_type}\r\n\r\n".encode(),
        attachment.data,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _check_cdn(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in CDN_HOSTS:
        raise AttachmentRejectedError("O anexo precisa vir do próprio Discord.")
