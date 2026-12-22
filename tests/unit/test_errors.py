import pytest

from priestess.domain.errors import DomainError, InfrastructureError, PriestessError


def test_hierarquia_de_erros():
    assert issubclass(DomainError, PriestessError)
    assert issubclass(InfrastructureError, PriestessError)


def test_erro_de_infraestrutura_nao_e_erro_de_dominio():
    with pytest.raises(InfrastructureError):
        try:
            raise InfrastructureError("DynamoDB indisponível")
        except DomainError:  # não pode capturar
            pytest.fail("Erro de infraestrutura tratado como erro de domínio")
