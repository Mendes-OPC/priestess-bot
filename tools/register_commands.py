"""Registra os comandos do catálogo único no Discord.

Uso:
    python tools/register_commands.py            # global
    python tools/register_commands.py --guild ID # só em um servidor (bom para testar)

O ID da aplicação e o token do bot vêm do SSM Parameter Store (o token é SecureString);
nada é lido de arquivo nem precisa ser digitado no terminal.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from priestess.handlers.commands import registration_payload  # noqa: E402

API = "https://discord.com/api/v10"
APP_ID_PARAM = "/priestess/discord/application-id"
TOKEN_PARAM = "/priestess/discord/bot-token"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--guild", help="registrar só neste servidor")
    args = parser.parse_args()

    ssm = boto3.client("ssm")
    app_id = ssm.get_parameter(Name=APP_ID_PARAM)["Parameter"]["Value"]
    token = ssm.get_parameter(Name=TOKEN_PARAM, WithDecryption=True)["Parameter"]["Value"]

    path = f"/applications/{app_id}"
    path += f"/guilds/{args.guild}/commands" if args.guild else "/commands"
    request = urllib.request.Request(
        API + path,
        data=json.dumps(registration_payload()).encode(),
        method="PUT",
        headers={
            "Authorization": f"Bot {token}",
            "Content-Type": "application/json",
            "User-Agent": "DiscordBot (priestess-bot, 0.1)",
        },
    )
    try:
        with urllib.request.urlopen(request) as resp:
            names = [c["name"] for c in json.load(resp)]
    except urllib.error.HTTPError as exc:
        sys.exit(f"Discord recusou ({exc.code}): {exc.read().decode()[:500]}")
    print(f"Comandos registrados: {', '.join('/' + n for n in names)}")


if __name__ == "__main__":
    main()
