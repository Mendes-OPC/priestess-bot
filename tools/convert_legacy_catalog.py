"""Converte o catálogo do bot antigo para o formato da seção 8.2 da arquitetura.

Uso:
    python tools/convert_legacy_catalog.py legacy/data/operators_structured.json \
        catalogs/arkdle/operators.json

- Gera um ID estável a partir do nome (minúsculas, sem acento, hífens).
- Quando o nome tem acento ou pontuação, adiciona a forma simplificada como alias
  ("Ch'en" aceita "Chen").
- Valida o resultado com as mesmas regras da Lambda antes de gravar.
"""

import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from priestess.domain.arkdle import HINT_FIELDS, parse_catalog  # noqa: E402
from priestess.domain.text import normalize_answer  # noqa: E402


def ascii_fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def make_id(name: str) -> str:
    folded = ascii_fold(name).lower().replace("'", "")
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")


def simple_alias(name: str) -> str | None:
    simple = re.sub(r"[^\w\s-]", "", ascii_fold(name))
    simple = " ".join(simple.split())
    return simple if simple and normalize_answer(simple) != normalize_answer(name) else None


def convert(legacy: dict) -> dict:
    operators = []
    for row in legacy["operators"]:
        name = row["name"].strip()
        alias = simple_alias(name)
        operators.append(
            {
                "id": make_id(name),
                "name": name,
                "aliases": [alias] if alias else [],
                "available": True,
                "attributes": {f: row[f].strip() for f in HINT_FIELDS if row.get(f)},
            }
        )
    return {"version": 1, "operators": operators}


def main(src: str, dst: str) -> None:
    data = convert(json.loads(Path(src).read_text(encoding="utf-8")))
    catalog = parse_catalog(data)  # recusa o arquivo inteiro se algo estiver errado
    out = Path(dst)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(catalog)} operadores gravados em {out}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
