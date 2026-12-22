"""Protege a regra de dependência da seção 5 do documento de arquitetura.

handlers -> application -> domain. O domínio e a camada de aplicação não podem
importar AWS, Discord nem HTTP. Se alguém violar a regra, este teste falha no CI.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "priestess"

PROIBIDOS = {"boto3", "botocore", "requests", "nacl", "priestess.adapters", "priestess.handlers"}
CAMADAS_PURAS = ["domain", "application", "ports"]


def _imports(arquivo: Path) -> set[str]:
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    encontrados: set[str] = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            encontrados.update(alias.name for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module:
            encontrados.add(no.module)
    return encontrados


def _viola(modulo: str) -> bool:
    return any(modulo == p or modulo.startswith(p + ".") for p in PROIBIDOS)


def test_camadas_puras_nao_importam_infraestrutura():
    violacoes = []
    for camada in CAMADAS_PURAS:
        for arquivo in (SRC / camada).rglob("*.py"):
            for modulo in _imports(arquivo):
                if _viola(modulo):
                    violacoes.append(f"{arquivo.relative_to(SRC)} importa {modulo}")
    assert not violacoes, "Regra de dependência violada:\n" + "\n".join(violacoes)
