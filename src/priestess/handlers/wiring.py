"""Raiz de composição: o único lugar que conhece boto3, variáveis de ambiente e adapters.

Os segredos são lidos do SSM na inicialização do contêiner e ficam só na memória (seção 9).
"""

import os

import boto3

from priestess.adapters.aws_lambda.async_work import LambdaAsyncWork
from priestess.adapters.discord.rest import DiscordRest
from priestess.adapters.discord.signature import SignatureVerifier
from priestess.adapters.dynamodb.arkdle_repository import DynamoArkdleRepository
from priestess.adapters.dynamodb.guild_repository import DynamoGuildRepository
from priestess.adapters.dynamodb.ranking_repository import DynamoRankingRepository
from priestess.adapters.dynamodb.season_repository import DynamoSeasonRepository
from priestess.adapters.s3.catalog import S3ArkdleCatalog
from priestess.adapters.system_clock import SystemClock
from priestess.application.arkdle import ArkdleService
from priestess.application.ranking import RankingService
from priestess.application.rounds import RoundService
from priestess.application.setup import GuildSetupService
from priestess.handlers.http import InteractionApp
from priestess.handlers.scheduled import ScheduledApp
from priestess.handlers.services import Services
from priestess.handlers.texts import ArkdleTexts


def build_interaction_app() -> InteractionApp:
    clock = SystemClock()
    table = os.environ["TABLE_NAME"]
    repo = DynamoArkdleRepository(boto3.client("dynamodb"), table)
    catalog = S3ArkdleCatalog(boto3.client("s3"), os.environ["CATALOG_BUCKET"], clock)
    services = Services(
        arkdle=ArkdleService(repo, catalog, clock),
        async_work=LambdaAsyncWork(boto3.client("lambda"), os.environ["SCHEDULED_FUNCTION"]),
    )
    verifier = SignatureVerifier(os.environ["DISCORD_PUBLIC_KEY"])
    return InteractionApp(verifier, services, clock)


def build_scheduled_app() -> ScheduledApp:
    clock = SystemClock()
    dynamodb = boto3.client("dynamodb")
    table = os.environ["TABLE_NAME"]
    token = boto3.client("ssm").get_parameter(
        Name=os.environ["BOT_TOKEN_PARAM"], WithDecryption=True
    )["Parameter"]["Value"]
    discord = DiscordRest(token)

    guilds = DynamoGuildRepository(dynamodb, table)
    seasons = DynamoSeasonRepository(dynamodb, table)
    setup = GuildSetupService(guilds, discord, clock)
    rounds = RoundService(
        guilds=guilds,
        seasons=seasons,
        arkdle=DynamoArkdleRepository(dynamodb, table),
        catalog=S3ArkdleCatalog(boto3.client("s3"), os.environ["CATALOG_BUCKET"], clock),
        discord=discord,
        setup=setup,
        clock=clock,
        texts=ArkdleTexts(),
    )
    ranking = RankingService(seasons, DynamoRankingRepository(dynamodb, table), discord, clock)
    return ScheduledApp(rounds, setup, ranking, guilds, discord)
