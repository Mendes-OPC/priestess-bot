"""Registra, lista ou remove os comandos do bot no Discord.

Uso:
    python tools/register_commands.py --guild ID          # registra só em um servidor (testes)
    python tools/register_commands.py --guild ID --owner  # idem, com os comandos do proprietário
    python tools/register_commands.py --guild ID --owner-only  # só os do proprietário
    python tools/register_commands.py                     # registra globalmente
    python tools/register_commands.py --list [--guild ID] # mostra o que está registrado
    python tools/register_commands.py --clear [--guild ID]# remove todos os comandos do escopo

Registrar usa PUT, que substitui todos os comandos do escopo pelos do catálogo único: comandos
antigos que não estão no catálogo somem. Comandos globais e de servidor são escopos separados.
Os comandos do proprietário (/temporada) só são registrados com --owner, e só num servidor.

O ID da aplicação e o token do bot vêm do SSM Parameter Store (o token é SecureString);
nada é lido de arquivo nem precisa ser digitado no terminal.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from priestess.handlers.commands import registration_payload  # noqa: E402

API = "https://discord.com/api/v10"
APP_ID_PARAM = "/priestess/discord/application-id"
TOKEN_PARAM = "/priestess/discord/bot-token"


def call(method: str, path: str, token: str, body: Any = None) -> Any:
    request = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Authorization": f"Bot {token}",
            "Content-Type": "application/json",
            "User-Agent": "DiscordBot (priestess-bot, 0.1)",
        },
    )
    try:
        with urllib.request.urlopen(request) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        sys.exit(f"Discord recusou ({exc.code}): {exc.read().decode()[:500]}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--guild", help="atuar só neste servidor (sem ele, escopo global)")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--list", action="store_true", help="só listar")
    action.add_argument("--clear", action="store_true", help="remover todos do escopo")
    parser.add_argument("--owner", action="store_true", help="incluir comandos do proprietário")
    parser.add_argument(
        "--owner-only",
        action="store_true",
        help="só os comandos do proprietário (quando os dos jogadores já são globais)",
    )
    args = parser.parse_args()
    if (args.owner or args.owner_only) and not args.guild:
        parser.error("--owner exige --guild: comandos do proprietário nunca são globais.")

    ssm = boto3.client("ssm")
    app_id = ssm.get_parameter(Name=APP_ID_PARAM)["Parameter"]["Value"]
    token = ssm.get_parameter(Name=TOKEN_PARAM, WithDecryption=True)["Parameter"]["Value"]

    path = f"/applications/{app_id}"
    path += f"/guilds/{args.guild}/commands" if args.guild else "/commands"
    scope = f"servidor {args.guild}" if args.guild else "global"

    if args.list:
        names = [c["name"] for c in call("GET", path, token)]
    else:
        body = (
            []
            if args.clear
            else registration_payload(
                include_owner=args.owner or args.owner_only, include_players=not args.owner_only
            )
        )
        names = [c["name"] for c in call("PUT", path, token, body)]
    shown = ", ".join("/" + n for n in sorted(names)) or "(nenhum)"
    print(f"Comandos ({scope}): {shown}")


if __name__ == "__main__":
    main()
