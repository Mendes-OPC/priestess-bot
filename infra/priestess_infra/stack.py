from aws_cdk import Stack, Tags
from constructs import Construct


class PriestessStack(Stack):
    """Stack única do MVP.

    Recursos previstos (entram conforme o plano, um bloco por vez):
      - DynamoDB (após a seção 7 do documento de arquitetura)
      - S3 de catálogos e mídia
      - Lambda HTTP + API Gateway
      - Lambda agendada + EventBridge Scheduler
      - Duas filas SQS de falha + alarmes CloudWatch (ADR-007)
      - Parâmetros no SSM (segredos do Discord)
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        Tags.of(self).add("projeto", "priestess-bot")
