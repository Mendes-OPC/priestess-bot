from pathlib import Path

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    Tags,
)
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_ssm as ssm
from aws_cdk.aws_apigatewayv2_integrations import HttpLambdaIntegration
from constructs import Construct

LAMBDA_BUILD = Path(__file__).resolve().parents[2] / "build" / "lambda"
PUBLIC_KEY_PARAM = "/priestess/discord/public-key"


class PriestessStack(Stack):
    """Stack única do MVP.

    Dia 5: DynamoDB, S3 de catálogos, Lambda HTTP e API Gateway.
    Dia 6: Lambda agendada, EventBridge Scheduler, filas de falha e alarmes (ADR-007).
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        Tags.of(self).add("projeto", "priestess-bot")

        if not (LAMBDA_BUILD / "priestess").is_dir():
            raise SystemExit("Pacote da Lambda ausente: rode 'python tools/build_lambda.py'.")

        # Tabela única (seção 7.2). Os nomes batem com adapters/dynamodb/table.py.
        table = dynamodb.Table(
            self,
            "Table",
            partition_key=dynamodb.Attribute(name="PK", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            deletion_protection=True,
            removal_policy=RemovalPolicy.RETAIN,
        )
        table.add_global_secondary_index(
            index_name="GSI1",
            partition_key=dynamodb.Attribute(name="GSI1PK", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="GSI1SK", type=dynamodb.AttributeType.STRING),
        )

        # Catálogos e mídia (seção 8): privado, versionado, criptografado, só HTTPS.
        bucket = s3.Bucket(
            self,
            "Assets",
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # A chave pública do Discord não é segredo: parâmetro String resolvido no deploy.
        # O token do bot (SecureString) não entra nesta função: ela só responde interações.
        public_key = ssm.StringParameter.value_for_string_parameter(self, PUBLIC_KEY_PARAM)

        http_fn = lambda_.Function(
            self,
            "HttpFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="priestess.handlers.http.lambda_handler",
            code=lambda_.Code.from_asset(str(LAMBDA_BUILD)),
            memory_size=512,
            timeout=Duration.seconds(5),  # o Discord desiste em 3 s
            environment={
                "TABLE_NAME": table.table_name,
                "CATALOG_BUCKET": bucket.bucket_name,
                "DISCORD_PUBLIC_KEY": public_key,
            },
            log_group=logs.LogGroup(
                self,
                "HttpLogs",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        # Só o que o palpite usa (seção 9): sem Scan, Delete nem BatchWrite.
        # TransactWriteItems é autorizado item a item por Put/Update/ConditionCheck.
        http_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "dynamodb:GetItem",
                    "dynamodb:Query",
                    "dynamodb:PutItem",
                    "dynamodb:UpdateItem",
                    "dynamodb:ConditionCheckItem",
                ],
                resources=[table.table_arn, f"{table.table_arn}/index/*"],
            )
        )
        bucket.grant_read(http_fn, "catalogs/*")

        api = apigw.HttpApi(self, "Api", create_default_stage=False)
        api.add_stage(
            "DefaultStage",
            stage_name="$default",
            auto_deploy=True,
            throttle=apigw.ThrottleSettings(rate_limit=20, burst_limit=40),
        )
        api.add_routes(
            path="/interactions",
            methods=[apigw.HttpMethod.POST],
            integration=HttpLambdaIntegration("Interactions", http_fn),
        )

        CfnOutput(self, "InteractionsUrl", value=f"{api.api_endpoint}/interactions")
        CfnOutput(self, "TableName", value=table.table_name)
        CfnOutput(self, "AssetsBucket", value=bucket.bucket_name)
