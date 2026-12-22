import os

import aws_cdk as cdk

from priestess_infra.stack import PriestessStack

app = cdk.App()

PriestessStack(
    app,
    "PriestessBot",
    # Conta e região vêm das credenciais/perfil AWS em uso (variáveis definidas pelo CLI do CDK).
    env=cdk.Environment(
        account=os.getenv("CDK_DEFAULT_ACCOUNT"),
        region=os.getenv("CDK_DEFAULT_REGION"),
    ),
)

app.synth()
