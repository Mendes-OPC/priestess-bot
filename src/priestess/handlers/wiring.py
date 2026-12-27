"""Raiz de composição: o único lugar que conhece boto3, variáveis de ambiente e adapters.

Os segredos são lidos do SSM na inicialização do contêiner e ficam só na memória (seção 9).
"""

import os
from datetime import timedelta

import boto3

from priestess.adapters.aws_lambda.async_work import LambdaAsyncWork
from priestess.adapters.aws_scheduler.inspector import SchedulerInspector
from priestess.adapters.aws_scheduler.season_schedules import SchedulerSeasonEnd
from priestess.adapters.discord.rest import DiscordRest
from priestess.adapters.discord.signature import SignatureVerifier
from priestess.adapters.dynamodb.arkdle_repository import DynamoArkdleRepository
from priestess.adapters.dynamodb.export_repository import (
    DynamoExportRepository,
    DynamoParticipationSource,
)
from priestess.adapters.dynamodb.guild_repository import DynamoGuildRepository
from priestess.adapters.dynamodb.history_backfill import backfill_history
from priestess.adapters.dynamodb.history_repository import DynamoHistoryRepository
from priestess.adapters.dynamodb.media_game_repository import DynamoMediaGameRepository
from priestess.adapters.dynamodb.ranking_repository import DynamoRankingRepository
from priestess.adapters.dynamodb.round_summaries import DynamoRoundSummaries
from priestess.adapters.dynamodb.run_log import DynamoRunLog
from priestess.adapters.dynamodb.season_repository import DynamoSeasonRepository
from priestess.adapters.s3.catalog import S3ArkdleCatalog, S3GuessWhoCatalog, S3MusiquizCatalog
from priestess.adapters.s3.catalog_store import S3CatalogStore
from priestess.adapters.s3.export_store import S3ExportStore
from priestess.adapters.s3.media_store import S3MediaStore
from priestess.adapters.system_clock import SystemClock
from priestess.application.arkdle import ArkdleService
from priestess.application.arkdle_round import ArkdleRound
from priestess.application.catalog_admin import (
    CatalogPublisher,
    CatalogStatusQuery,
    arkdle_catalog,
    guess_who_catalog,
    musiquiz_catalog,
)
from priestess.application.exports import ExportJob, ExportRequests
from priestess.application.guess_who import GUESS_WHO
from priestess.application.history_view import CatalogNames, HistoryService
from priestess.application.installs import GuildInstallService
from priestess.application.media_game import MediaGameService, MediaGameSpec
from priestess.application.media_round import MediaGameRound
from priestess.application.musiquiz import MUSIQUIZ
from priestess.application.owner import OwnerAlerts
from priestess.application.profile import ProfileService
from priestess.application.ranking import RankingService
from priestess.application.reconcile import Reconciler
from priestess.application.rounds import RoundService
from priestess.application.season_end import SeasonEndService
from priestess.application.seasons import SeasonCreator, SeasonQueries
from priestess.application.setup import GuildSetupService
from priestess.domain.calendar import round_date
from priestess.handlers.http import InteractionApp
from priestess.handlers.scheduled import ScheduledApp
from priestess.handlers.services import Services
from priestess.handlers.texts import (
    ArkdleTexts,
    ExportMessages,
    GuessWhoTexts,
    MusiquizTexts,
    ReconcileMessages,
    SeasonTexts,
)


def build_interaction_app() -> InteractionApp:
    clock = SystemClock()
    table = os.environ["TABLE_NAME"]
    dynamodb = boto3.client("dynamodb")
    repo = DynamoArkdleRepository(dynamodb, table)
    s3 = boto3.client("s3")
    catalog = S3ArkdleCatalog(s3, os.environ["CATALOG_BUCKET"], clock)
    guess_who_catalog_s3 = S3GuessWhoCatalog(s3, os.environ["CATALOG_BUCKET"], clock)
    musiquiz_catalog_s3 = S3MusiquizCatalog(s3, os.environ["CATALOG_BUCKET"], clock)
    async_work = LambdaAsyncWork(boto3.client("lambda"), os.environ["SCHEDULED_FUNCTION"])
    services = Services(
        arkdle=ArkdleService(repo, catalog, clock),
        async_work=async_work,
        seasons=SeasonQueries(DynamoSeasonRepository(dynamodb, table), clock),
        installs=GuildInstallService(DynamoGuildRepository(dynamodb, table), async_work, clock),
        catalog=CatalogStatusQuery(
            [
                arkdle_catalog(catalog),
                guess_who_catalog(guess_who_catalog_s3),
                musiquiz_catalog(musiquiz_catalog_s3),
            ],
            S3CatalogStore(s3, os.environ["CATALOG_BUCKET"]),
        ),
        profiles=ProfileService(
            DynamoHistoryRepository(dynamodb, table), DynamoSeasonRepository(dynamodb, table), clock
        ),
        exports=ExportRequests(
            DynamoExportRepository(dynamodb, table), DynamoSeasonRepository(dynamodb, table), clock
        ),
        histories=HistoryService(
            DynamoHistoryRepository(dynamodb, table),
            DynamoSeasonRepository(dynamodb, table),
            DynamoRoundSummaries(dynamodb, table),
            CatalogNames(
                {
                    "ARKDLE": catalog,
                    "GUESS_WHO": guess_who_catalog_s3,
                    "MUSIQUIZ": musiquiz_catalog_s3,
                }
            ),
            clock,
        ),
        media_games={
            GUESS_WHO.name: MediaGameService(
                GUESS_WHO, _media_repo(dynamodb, table, GUESS_WHO), guess_who_catalog_s3, clock
            ),
            MUSIQUIZ.name: MediaGameService(
                MUSIQUIZ, _media_repo(dynamodb, table, MUSIQUIZ), musiquiz_catalog_s3, clock
            ),
        },
    )
    verifier = SignatureVerifier(os.environ["DISCORD_PUBLIC_KEY"])
    return InteractionApp(verifier, services, clock, os.environ["OWNER_ID"])


def build_scheduled_app(function_arn: str) -> ScheduledApp:
    clock = SystemClock()
    dynamodb = boto3.client("dynamodb")
    table = os.environ["TABLE_NAME"]
    token = boto3.client("ssm").get_parameter(
        Name=os.environ["BOT_TOKEN_PARAM"], WithDecryption=True
    )["Parameter"]["Value"]
    discord = DiscordRest(token)
    owner = OwnerAlerts(discord, os.environ["OWNER_ID"])

    s3 = boto3.client("s3")
    bucket = os.environ["CATALOG_BUCKET"]
    catalog = S3ArkdleCatalog(s3, bucket, clock)
    guilds = DynamoGuildRepository(dynamodb, table)
    seasons = DynamoSeasonRepository(dynamodb, table)
    setup = GuildSetupService(guilds, discord, clock)
    media = S3MediaStore(s3, bucket)
    guess_who_s3 = S3GuessWhoCatalog(s3, bucket, clock)
    arkdle = ArkdleRound(DynamoArkdleRepository(dynamodb, table), catalog, setup, ArkdleTexts())
    musiquiz_s3 = S3MusiquizCatalog(s3, bucket, clock)
    guess_who = MediaGameRound(
        GUESS_WHO,
        _media_repo(dynamodb, table, GUESS_WHO),
        guess_who_s3,
        media,
        setup,
        GuessWhoTexts(),
    )
    musiquiz = MediaGameRound(
        MUSIQUIZ, _media_repo(dynamodb, table, MUSIQUIZ), musiquiz_s3, media, setup, MusiquizTexts()
    )
    rounds = RoundService(
        guilds=guilds,
        seasons=seasons,
        setup=setup,
        clock=clock,
        games=[arkdle, guess_who, musiquiz],
        texts=ArkdleTexts(),
        owner=owner,
    )
    ranking = RankingService(seasons, DynamoRankingRepository(dynamodb, table), discord, clock)
    scheduler_client = boto3.client("scheduler")
    season_end = SchedulerSeasonEnd(
        scheduler_client,
        group=os.environ["SEASON_SCHEDULE_GROUP"],
        function_arn=function_arn,
        role_arn=os.environ["SCHEDULER_ROLE_ARN"],
        dlq_arn=os.environ["SCHEDULER_DLQ_ARN"],
    )
    creator = SeasonCreator(seasons, season_end, clock)
    ending = SeasonEndService(seasons, guilds, rounds, ranking, setup, owner, clock, SeasonTexts())
    runs = DynamoRunLog(dynamodb, table)
    reconciler = Reconciler(
        rounds,
        ending,
        runs,
        SchedulerInspector(
            scheduler_client,
            {
                os.environ["OPEN_SCHEDULE"]: "abertura das 12h",
                os.environ["CLOSE_SCHEDULE"]: "encerramento das 22h",
            },
            os.environ["SEASON_SCHEDULE_GROUP"],
        ),
        season_end,
        seasons,
        owner,
        ReconcileMessages(),
        clock,
    )
    games = [
        arkdle_catalog(catalog),
        guess_who_catalog(guess_who_s3),
        musiquiz_catalog(musiquiz_s3),
    ]
    publisher = CatalogPublisher(discord, S3CatalogStore(s3, bucket), games, media)
    return ScheduledApp(
        rounds,
        setup,
        ranking,
        guilds,
        discord,
        creator,
        ending,
        publisher,
        media_games={GUESS_WHO.name: guess_who, MUSIQUIZ.name: musiquiz},
        backfill_history=lambda: _backfill(dynamodb, table, guilds, seasons, clock),
        runs=runs,
        reconciler=reconciler,
        exports=ExportJob(
            DynamoExportRepository(dynamodb, table),
            S3ExportStore(s3, bucket),
            discord,
            DynamoRankingRepository(dynamodb, table),
            DynamoParticipationSource(dynamodb, table),
            DynamoRoundSummaries(dynamodb, table),
            seasons,
            guilds,
            ExportMessages(),
            clock,
        ),
    )


def _backfill(
    dynamodb: object,
    table: str,
    guilds: DynamoGuildRepository,
    seasons: DynamoSeasonRepository,
    clock: SystemClock,
) -> int:
    """Do início da primeira temporada até hoje, nas Guilds ativas."""
    starts = [s.first_day for s in seasons.list_all()]
    if not starts:
        return 0
    first, today = min(starts), round_date(clock.now())
    days = [first + timedelta(days=n) for n in range((today - first).days + 1)]
    return backfill_history(dynamodb, table, guilds.list_active(), days)


def _media_repo(dynamodb: object, table: str, spec: MediaGameSpec) -> DynamoMediaGameRepository:
    """A chave da sessão usa o escopo do jogo no ranking ("GUESS_WHO", "MUSIQUIZ")."""
    return DynamoMediaGameRepository(dynamodb, table, spec.name.upper(), spec.rules.title)
