"""Erros do sistema.

Separar erro de domínio (regra de negócio violada) de erro de infraestrutura
(dependência externa falhou) evita o problema do legado, em que uma falha do
DynamoDB era tratada como "não existe sessão ativa".
"""


class PriestessError(Exception):
    """Base de todos os erros do projeto."""


class DomainError(PriestessError):
    """Regra de negócio violada. Pode ser mostrada ao jogador."""


class ConflictError(PriestessError):
    """Escrita recusada porque o estado mudou desde a leitura. Releia antes de decidir."""


class InfrastructureError(PriestessError):
    """Dependência externa falhou (DynamoDB, S3, Discord). Nunca vira 'não encontrado'."""


class CatalogNotPublishedError(DomainError):
    """O catálogo do jogo nunca foi publicado: o jogo fica parado, sem falha nem alarme.

    Diferente de um catálogo publicado que não pôde ser lido (InfrastructureError): aqui o S3
    respondeu, e a resposta é que o arquivo não existe.
    """
