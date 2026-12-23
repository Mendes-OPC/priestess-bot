"""Monta o pacote das Lambdas em build/lambda, sem Docker.

Uso: python tools/build_lambda.py

Baixa as dependências já compiladas para Linux ARM64 (a arquitetura da Lambda) e copia o
código de src/priestess. O CDK publica a pasta resultante como asset.
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "lambda"


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-r",
            str(ROOT / "requirements-lambda.txt"),
            "--target",
            str(OUT),
            "--platform",
            "manylinux2014_aarch64",
            "--implementation",
            "cp",
            "--python-version",
            "3.12",
            "--only-binary=:all:",
            "--quiet",
        ],
        check=True,
    )
    shutil.copytree(
        ROOT / "src" / "priestess",
        OUT / "priestess",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    print(f"Pacote pronto em {OUT}")


if __name__ == "__main__":
    main()
