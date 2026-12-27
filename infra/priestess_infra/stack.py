import json
from pathlib import Path

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    Tags,
)
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_cloudwatch_actions as cw_actions
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_lambda_destinations as destinations
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_scheduler as scheduler
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subscriptions
from aws_cdk import aws_sqs as sqs
from aws_cdk import aws_ssm as ssm
from aws_cdk.aws_apigatewayv2_integrations import HttpLambdaIntegration
from constructs import Construct

LAMBDA_BUILD = Path(__file__).resolve().parents[2] / "build" / "lambda"
PUBLIC_KEY_PARAM = "/priestess/discord/public-key"
BOT_TOKEN_PARAM = "/priestess/discord/bot-token"
OWNER_ID_PARAM = "/priestess/discord/owner-id"
SEASON_SCHEDULE_GROUP = "priestess-seasons"
OPEN_SCHEDULE = "priestess-open-rounds"
CLOSE_SCHEDULE = "priestess-close-rounds"
RECONCILE_SCHEDULE = "priestess-reconcile"
TIMEZONE = "America/Sao_Paulo"

# Ações do DynamoDB usadas pelo código (seção 9): sem Scan, Delete nem BatchWrite.
# TransactWriteItems é autorizado item a item por Put/Update/ConditionCheck.
TABLE_ACTIONS = [
    "dynamodb:GetItem",
    "dynamodb:BatchGetItem",
    "dynamodb:Query",
    "dynamodb:PutItem",
    "dynamodb:UpdateItem",
    "dynamodb:ConditionCheckItem",
]


class PriestessStack(Stack):
    """Stack única do MVP: dados, as duas Lambdas (ADR-002), agendador e falhas (ADR-007)."""

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        Tags.of(self).add("projeto", "priestess-bot")

        if not (LAMBDA_BUILD / "priestess").is_dir():
            raise SystemExit("Pacote da Lambda ausente: rode 'python tools/build_lambda.py'.")
        code = lambda_.Code.from_asset(str(LAMBDA_BUILD))

        # --- Dados --------------------------------------------------------------------------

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
        # Histórico por jogador (/perfil): esparso, só nos itens de participação.
        table.add_global_secondary_index(
            index_name="GSI2",
            partition_key=dynamodb.Attribute(name="GSI2PK", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="GSI2SK", type=dynamodb.AttributeType.STRING),
        )
        table_access = iam.PolicyStatement(
            actions=TABLE_ACTIONS,
            resources=[table.table_arn, f"{table.table_arn}/index/*"],
        )

        # O ID do proprietário não é segredo: autoriza os comandos de administração (HTTP) e
        # recebe os avisos por mensagem direta (agendada). Resolvido no deploy.
        owner_id = ssm.StringParameter.value_for_string_parameter(self, OWNER_ID_PARAM)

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
        # Exportações: cópia para reenvio por 24 h (o prazo exato é conferido no código; a regra
        # apaga com até um dia de atraso). Bucket versionado: a versão antiga e o marcador de
        # exclusão também saem, senão a cópia continuaria guardada.
        bucket.add_lifecycle_rule(
            id="exports-24h",
            prefix="exports/",
            expiration=Duration.days(1),
            noncurrent_version_expiration=Duration.days(1),
        )
        bucket.add_lifecycle_rule(
            id="exports-delete-markers", prefix="exports/", expired_object_delete_marker=True
        )

        # --- Alarmes ------------------------------------------------------------------------

        # E-mail opcional: cdk deploy -c alarm_email=voce@exemplo.com (a AWS pede confirmação).
        alarm_topic = sns.Topic(self, "Alarms")
        alarm_email = self.node.try_get_context("alarm_email")
        if alarm_email:
            alarm_topic.add_subscription(subscriptions.EmailSubscription(alarm_email))

        def alarm(name: str, metric: cloudwatch.IMetric, description: str) -> None:
            created = cloudwatch.Alarm(
                self,
                name,
                metric=metric,
                threshold=0,
                comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
                evaluation_periods=1,
                treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
                alarm_description=description,
            )
            created.add_alarm_action(cw_actions.SnsAction(alarm_topic))

        # --- Função agendada (rodadas e trabalho assíncrono) ---------------------------------

        # Camada de execução (ADR-007): a Lambda aceitou o evento e o código falhou.
        execution_failures = sqs.Queue(
            self,
            "ScheduledExecutionFailures",
            retention_period=Duration.days(14),
            enforce_ssl=True,
        )
        scheduled_fn = lambda_.Function(
            self,
            "ScheduledFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="priestess.handlers.scheduled.lambda_handler",
            code=code,
            memory_size=512,
            timeout=Duration.minutes(5),  # laço sequencial pelas Guilds (seção 6.2)
            environment={
                "TABLE_NAME": table.table_name,
                "CATALOG_BUCKET": bucket.bucket_name,
                # Só o nome do parâmetro: o token é lido do SSM na inicialização (seção 9).
                "BOT_TOKEN_PARAM": BOT_TOKEN_PARAM,
                "OWNER_ID": owner_id,
            },
            retry_attempts=2,
            # O token do follow-up de /ranking vale 15 min, e a abertura tardia é descartada
            # pelo próprio código depois de 1 h: 30 min cobre as retentativas sem passar disso.
            max_event_age=Duration.minutes(30),
            on_failure=destinations.SqsDestination(execution_failures),
            log_group=logs.LogGroup(
                self,
                "ScheduledLogs",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        scheduled_fn.add_to_role_policy(table_access)
        bucket.grant_read(scheduled_fn, "catalogs/*")
        # Jogos de mídia: conferir os arquivos citados no catálogo e, na abertura, ler o sorteado.
        bucket.grant_read(scheduled_fn, "guess-who/*")
        bucket.grant_read(scheduled_fn, "musiquiz/*")
        # /catalogo enviar grava uma versão nova; o bucket versionado guarda as anteriores.
        # Só PutObject (grant_put também daria tags, retenção e legal hold).
        scheduled_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["s3:PutObject"],
                resources=[
                    bucket.arn_for_objects("catalogs/*"),
                    bucket.arn_for_objects("exports/*"),
                ],
            )
        )
        # /exportacao reenviar lê a cópia guardada.
        bucket.grant_read(scheduled_fn, "exports/*")
        scheduled_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["ssm:GetParameter"],
                resources=[
                    self.format_arn(
                        service="ssm",
                        resource="parameter",
                        resource_name=BOT_TOKEN_PARAM.lstrip("/"),
                    )
                ],
            )
        )

        # --- Agendamentos (seção 6.2, ADR-004) -----------------------------------------------

        # Camada de entrega (ADR-007): o Scheduler não conseguiu invocar a Lambda.
        delivery_failures = sqs.Queue(
            self,
            "SchedulerDeliveryFailures",
            retention_period=Duration.days(14),
            enforce_ssl=True,
        )
        scheduler_role = iam.Role(
            self,
            "SchedulerRole",
            assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com"),
        )
        scheduled_fn.grant_invoke(scheduler_role)
        delivery_failures.grant_send_messages(scheduler_role)

        def schedule(
            name: str, schedule_name: str, cron: str, action: str, max_age: Duration
        ) -> None:
            scheduler.CfnSchedule(
                self,
                name,
                # Nome fixo: a reconciliação confere se o agendamento existe e está ativo.
                name=schedule_name,
                schedule_expression=f"cron({cron})",
                schedule_expression_timezone=TIMEZONE,
                flexible_time_window=scheduler.CfnSchedule.FlexibleTimeWindowProperty(mode="OFF"),
                target=scheduler.CfnSchedule.TargetProperty(
                    arn=scheduled_fn.function_arn,
                    role_arn=scheduler_role.role_arn,
                    # A data da rodada sai do horário programado, não do relógio da execução.
                    input=json.dumps(
                        {"action": action, "scheduled_time": "<aws.scheduler.scheduled-time>"}
                    ),
                    retry_policy=scheduler.CfnSchedule.RetryPolicyProperty(
                        maximum_event_age_in_seconds=int(max_age.to_seconds()),
                        maximum_retry_attempts=5,
                    ),
                    dead_letter_config=scheduler.CfnSchedule.DeadLetterConfigProperty(
                        arn=delivery_failures.queue_arn
                    ),
                ),
            )

        # Abertura com idade máxima curta: melhor não abrir do que abrir fora de hora.
        schedule("OpenRounds", OPEN_SCHEDULE, "0 12 * * ? *", "open_rounds", Duration.minutes(15))
        schedule("CloseRounds", CLOSE_SCHEDULE, "0 22 * * ? *", "close_rounds", Duration.hours(1))
        # Reconciliação (seção 10.1): aos 20 min de cada hora, depois da idade máxima da
        # abertura (15 min), para não correr junto com uma retentativa do disparo das 12h.
        schedule("Reconcile", RECONCILE_SCHEDULE, "20 * * * ? *", "reconcile", Duration.minutes(30))
        scheduled_fn.add_environment("OPEN_SCHEDULE", OPEN_SCHEDULE)
        scheduled_fn.add_environment("CLOSE_SCHEDULE", CLOSE_SCHEDULE)
        scheduled_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["scheduler:GetSchedule"],
                resources=[
                    self.format_arn(
                        service="scheduler", resource="schedule", resource_name=f"default/{n}"
                    )
                    for n in (OPEN_SCHEDULE, CLOSE_SCHEDULE)
                ]
                + [
                    self.format_arn(
                        service="scheduler",
                        resource="schedule",
                        resource_name=f"{SEASON_SCHEDULE_GROUP}/*",
                    )
                ],
            )
        )

        # Fim de temporada (seção 6.4): um agendamento único por temporada, criado pela função
        # agendada no /temporada criar. Grupo próprio para limitar a permissão a ele.
        scheduler.CfnScheduleGroup(self, "SeasonSchedules", name=SEASON_SCHEDULE_GROUP)
        scheduled_fn.add_environment("SEASON_SCHEDULE_GROUP", SEASON_SCHEDULE_GROUP)
        scheduled_fn.add_environment("SCHEDULER_ROLE_ARN", scheduler_role.role_arn)
        scheduled_fn.add_environment("SCHEDULER_DLQ_ARN", delivery_failures.queue_arn)
        scheduled_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["scheduler:CreateSchedule"],
                resources=[
                    self.format_arn(
                        service="scheduler",
                        resource="schedule",
                        resource_name=f"{SEASON_SCHEDULE_GROUP}/*",
                    )
                ],
            )
        )
        # Criar um agendamento entrega o papel do Scheduler a ele: só esse papel, só para ele.
        scheduled_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["iam:PassRole"],
                resources=[scheduler_role.role_arn],
                conditions={"StringEquals": {"iam:PassedToService": "scheduler.amazonaws.com"}},
            )
        )

        # --- Função HTTP ---------------------------------------------------------------------

        # A chave pública do Discord não é segredo: parâmetro String resolvido no deploy.
        # O token do bot não entra nesta função: o que depende do Discord vai para a agendada.
        public_key = ssm.StringParameter.value_for_string_parameter(self, PUBLIC_KEY_PARAM)
        http_fn = lambda_.Function(
            self,
            "HttpFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="priestess.handlers.http.lambda_handler",
            code=code,
            memory_size=512,
            timeout=Duration.seconds(5),  # o Discord desiste em 3 s
            environment={
                "TABLE_NAME": table.table_name,
                "CATALOG_BUCKET": bucket.bucket_name,
                "DISCORD_PUBLIC_KEY": public_key,
                "SCHEDULED_FUNCTION": scheduled_fn.function_name,
                "OWNER_ID": owner_id,
            },
            log_group=logs.LogGroup(
                self,
                "HttpLogs",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        http_fn.add_to_role_policy(table_access)
        bucket.grant_read(http_fn, "catalogs/*")
        scheduled_fn.grant_invoke(http_fn)  # trabalho assíncrono (seção 6)

        api = apigw.HttpApi(self, "Api", create_default_stage=False)
        api.add_stage(
            "DefaultStage",
            stage_name="$default",
            auto_deploy=True,
            throttle=apigw.ThrottleSettings(rate_limit=20, burst_limit=40),
        )
        integration = HttpLambdaIntegration("Interactions", http_fn)
        api.add_routes(
            path="/interactions", methods=[apigw.HttpMethod.POST], integration=integration
        )
        # Webhook events (instalação em servidor, seção 6.3): mesma função e mesma assinatura.
        api.add_routes(path="/events", methods=[apigw.HttpMethod.POST], integration=integration)

        # --- Alarmes do MVP (seção 11) -------------------------------------------------------

        period = Duration.minutes(5)
        alarm(
            "DeliveryFailuresAlarm",
            delivery_failures.metric_approximate_number_of_messages_visible(period=period),
            "O Scheduler não entregou um evento à função agendada.",
        )
        alarm(
            "ExecutionFailuresAlarm",
            execution_failures.metric_approximate_number_of_messages_visible(period=period),
            "A função agendada falhou depois de todas as retentativas.",
        )
        alarm(
            "ScheduledErrorsAlarm",
            scheduled_fn.metric_errors(period=period),
            "Erro na função agendada.",
        )
        alarm("HttpErrorsAlarm", http_fn.metric_errors(period=period), "Erro na função HTTP.")

        # --- Operação (seção 12) ---------------------------------------------------------------

        # Quem opera o bot entra num grupo com o mínimo para o dia a dia, nunca com a conta root.
        # O deploy não precisa de permissões diretas: o CDK assume os papéis do bootstrap, que já
        # confiam na conta. Os usuários e as chaves de acesso são criados fora do código.
        bootstrap_roles = self.format_arn(
            service="iam",
            region="",
            resource="role",
            resource_name=f"cdk-hnb659fds-*-{self.account}-{self.region}",
        )
        operators = iam.Group(self, "Operators")
        operators.add_managed_policy(
            iam.ManagedPolicy(
                self,
                "OperatorPolicy",
                description="Deploy pelo CDK e operação do Priestess Bot, sem acesso amplo.",
                statements=[
                    iam.PolicyStatement(actions=["sts:AssumeRole"], resources=[bootstrap_roles]),
                    # Parâmetros do bot: ler o token nas ferramentas e cadastrar parâmetros.
                    iam.PolicyStatement(
                        actions=["ssm:GetParameter", "ssm:PutParameter"],
                        resources=[
                            self.format_arn(
                                service="ssm", resource="parameter", resource_name="priestess/*"
                            )
                        ],
                    ),
                    # Reprocessar um evento da fila de falhas reinvocando a função agendada.
                    iam.PolicyStatement(
                        actions=["lambda:InvokeFunction"], resources=[scheduled_fn.function_arn]
                    ),
                    iam.PolicyStatement(
                        actions=[
                            "sqs:ReceiveMessage",
                            "sqs:DeleteMessage",
                            "sqs:GetQueueAttributes",
                        ],
                        resources=[delivery_failures.queue_arn, execution_failures.queue_arn],
                    ),
                    iam.PolicyStatement(
                        actions=[
                            "logs:FilterLogEvents",
                            "logs:GetLogEvents",
                            "logs:DescribeLogStreams",
                            "logs:StartQuery",
                        ],
                        resources=[
                            scheduled_fn.log_group.log_group_arn,
                            http_fn.log_group.log_group_arn,
                        ],
                    ),
                    iam.PolicyStatement(
                        actions=["logs:GetQueryResults", "logs:StopQuery"], resources=["*"]
                    ),
                    # Inspeção somente leitura: tabela, agendamentos e saídas da stack.
                    iam.PolicyStatement(
                        actions=["dynamodb:GetItem", "dynamodb:Query"],
                        resources=[table.table_arn, f"{table.table_arn}/index/*"],
                    ),
                    iam.PolicyStatement(
                        actions=["scheduler:GetSchedule", "scheduler:ListSchedules"],
                        resources=["*"],
                    ),
                    iam.PolicyStatement(
                        actions=["cloudformation:DescribeStacks"], resources=[self.stack_id]
                    ),
                    # tools/sync_guess_who.py e sync_musiquiz.py: listam o que já subiu e
                    # enviam só o que falta. Sem DeleteObject: a chave vem do conteúdo e nada é
                    # sobrescrito (trechos com histórico nunca são removidos, Q323).
                    iam.PolicyStatement(
                        actions=["s3:ListBucket"],
                        resources=[bucket.bucket_arn],
                        conditions={"StringLike": {"s3:prefix": ["guess-who/*", "musiquiz/*"]}},
                    ),
                    iam.PolicyStatement(
                        actions=["s3:PutObject"],
                        resources=[
                            bucket.arn_for_objects("guess-who/*"),
                            bucket.arn_for_objects("musiquiz/*"),
                        ],
                    ),
                ],
            )
        )

        CfnOutput(self, "OperatorsGroup", value=operators.group_name)
        # Nomes dos logs para a operação (o grupo lê os logs, mas não lista os grupos de log).
        CfnOutput(self, "ScheduledLogGroup", value=scheduled_fn.log_group.log_group_name)
        CfnOutput(self, "HttpLogGroup", value=http_fn.log_group.log_group_name)
        CfnOutput(self, "InteractionsUrl", value=f"{api.api_endpoint}/interactions")
        CfnOutput(self, "EventsUrl", value=f"{api.api_endpoint}/events")
        CfnOutput(self, "TableName", value=table.table_name)
        CfnOutput(self, "AssetsBucket", value=bucket.bucket_name)
        CfnOutput(self, "ScheduledFunctionName", value=scheduled_fn.function_name)
