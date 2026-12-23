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
