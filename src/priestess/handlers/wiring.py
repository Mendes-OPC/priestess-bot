"""Raiz de composição: o único lugar que conhece boto3, variáveis de ambiente e adapters."""

import os

import boto3

from priestess.adapters.discord.signature import SignatureVerifier
from priestess.adapters.dynamodb.arkdle_repository import DynamoArkdleRepository
from priestess.adapters.s3.catalog import S3ArkdleCatalog
from priestess.adapters.system_clock import SystemClock
from priestess.application.arkdle import ArkdleService
from priestess.handlers.http import InteractionApp


def build_interaction_app() -> InteractionApp:
    clock = SystemClock()
    repo = DynamoArkdleRepository(boto3.client("dynamodb"), os.environ["TABLE_NAME"])
    catalog = S3ArkdleCatalog(boto3.client("s3"), os.environ["CATALOG_BUCKET"], clock)
    verifier = SignatureVerifier(os.environ["DISCORD_PUBLIC_KEY"])
    return InteractionApp(verifier, ArkdleService(repo, catalog, clock), clock)
