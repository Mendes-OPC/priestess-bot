"""Acervo do Guess Who: gera as silhuetas, envia as imagens ao S3 e monta o catálogo.

Uso (na raiz do repositório, com o perfil `priestess`):
    python tools/sync_guess_who.py --source "C:/.../Priestess-Bot-Dev/original"
    python tools/sync_guess_who.py --source ... --dry-run   # só gera o catálogo, sem enviar

Depois, publique o catálogo gerado com `/catalogo enviar jogo:Guess Who`.

- Usa só a arte base de cada operador (`<pasta>/<nome>.png`, sem `_E2`/`_Skin`): as artes de
  E2 e skins têm cenário e efeitos, e a silhueta vira um borrão (o legado também as pulava).
- A silhueta é preta sobre branco: o que não é transparente nem branco vira personagem, e os
  buracos internos são preenchidos (flood fill a partir da borda), para não vazar detalhes.
- Cada arquivo vai para `guess-who/<sha256>.png`. A chave vem do conteúdo, então nada é
  sobrescrito, arquivos já enviados são pulados e uma duplicata aparece como chave repetida.
  A geração é determinística: rodar de novo não cria arquivos novos.
- ID e aliases vêm do catálogo do Arkdle quando o nome bate; senão, seguem a mesma regra.
- Algumas artes base também têm efeitos e viram borrão. Os nomes em `disabled.txt` (ao lado do
  catálogo) entram com `enabled: false`: não são sorteados, mas o nome continua valendo como
  palpite. `--sheet` gera uma folha com todas as silhuetas para a revisão visual.
- O resultado passa pela mesma validação da Lambda antes de ser gravado.
"""

import argparse
import hashlib
import io
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from convert_legacy_catalog import make_id, simple_alias  # noqa: E402

from priestess.domain.guess_who import IMAGE_PREFIX, check_publishable, parse_catalog  # noqa: E402
from priestess.domain.text import normalize_answer  # noqa: E402

ARKDLE_CATALOG = ROOT / "catalogs" / "arkdle" / "operators.json"
OUTPUT = ROOT / "catalogs" / "guess-who" / "operators.json"
DISABLED = ROOT / "catalogs" / "guess-who" / "disabled.txt"
OBSCURED_MAX_SIDE = 1024
"""A silhueta não precisa da resolução da arte (2048 px): menor, sobe e baixa mais rápido."""


def obscure(data: bytes, max_side: int = OBSCURED_MAX_SIDE) -> bytes:
    """Silhueta preta sobre fundo branco, em PNG."""
    from PIL import Image, ImageChops, ImageDraw, ImageOps

    image = Image.open(io.BytesIO(data)).convert("RGBA")
    image.thumbnail((max_side, max_side))
    r, g, b, a = image.split()
    white = ImageChops.darker(ImageChops.darker(r, g), b).point(lambda v: 255 if v >= 245 else 0)
    opaque = a.point(lambda v: 255 if v > 16 else 0)
    figure = ImageChops.subtract(opaque, white)

    width, height = figure.size
    padded = ImageOps.expand(figure, border=1, fill=0)
    ImageDraw.floodfill(padded, (0, 0), 128)  # tudo que a borda alcança é fundo
    background = padded.point(lambda v: 255 if v == 128 else 0).crop((1, 1, width + 1, height + 1))

    out = Image.new("RGB", (width, height), (255, 255, 255))
    out.paste((0, 0, 0), mask=ImageOps.invert(background))
    buffer = io.BytesIO()
    out.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


@dataclass(frozen=True)
class Media:
    key: str
    sha256: str
    body: bytes

    @classmethod
    def of(cls, body: bytes) -> "Media":
        digest = hashlib.sha256(body).hexdigest()
        return cls(f"{IMAGE_PREFIX}{digest}.png", digest, body)

    def ref(self) -> dict[str, str]:
        return {"key": self.key, "sha256": self.sha256}


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    aliases: tuple[str, ...]
    obscured: Media
    original: Media
    enabled: bool = True

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "aliases": list(self.aliases),
            "enabled": self.enabled,
            "images": [{"obscured": self.obscured.ref(), "original": self.original.ref()}],
        }


def base_art(folder: Path) -> Path | None:
    """A arte base é o único PNG sem sufixo (`Aak.png`, não `Aak_E2.png`)."""
    found = [p for p in folder.glob("*.png") if "_" not in p.stem]
    return found[0] if len(found) == 1 else None


def arkdle_index(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {normalize_answer(op["name"]): op for op in data["operators"]}


def identity(name: str, arkdle: dict[str, dict[str, Any]]) -> tuple[str, tuple[str, ...]]:
    known = arkdle.get(normalize_answer(name))
    if known:
        return known["id"], tuple(known.get("aliases", []))
    alias = simple_alias(name)
    return make_id(name), (alias,) if alias else ()


def read_disabled(path: Path) -> set[str]:
    if not path.exists():
        return set()
    lines = (line.split("#")[0].strip() for line in path.read_text(encoding="utf-8").splitlines())
    return {normalize_answer(line) for line in lines if line}


def collect(
    source: Path, arkdle: dict[str, dict[str, Any]], disabled: set[str] = frozenset()
) -> tuple[list[Entry], list[str]]:
    entries, warnings = [], []
    unused = set(disabled)
    for folder in sorted(p for p in source.iterdir() if p.is_dir()):
        art = base_art(folder)
        if art is None:
            warnings.append(f"{folder.name}: sem arte base única, ignorado")
            continue
        original = art.read_bytes()
        op_id, aliases = identity(folder.name, arkdle)
        key = normalize_answer(folder.name)
        unused.discard(key)
        entries.append(
            Entry(
                op_id,
                folder.name,
                aliases,
                Media.of(obscure(original)),
                Media.of(original),
                enabled=key not in disabled,
            )
        )
    warnings.extend(f"{name}: está em disabled.txt, mas não há pasta" for name in sorted(unused))
    return entries, warnings


def contact_sheet(entries: list[Entry], path: Path, cell: int = 160, columns: int = 12) -> None:
    """Todas as silhuetas numa imagem só, com o nome embaixo (desativadas em vermelho)."""
    from PIL import Image, ImageDraw

    rows = -(-len(entries) // columns)
    sheet = Image.new("RGB", (columns * cell, rows * (cell + 20)), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for i, entry in enumerate(sorted(entries, key=lambda e: e.name.casefold())):
        x, y = (i % columns) * cell, (i // columns) * (cell + 20)
        thumb = Image.open(io.BytesIO(entry.obscured.body)).convert("RGB")
        thumb.thumbnail((cell - 8, cell - 8))
        sheet.paste(thumb, (x + 4, y + 4))
        color = (0, 0, 0) if entry.enabled else (200, 0, 0)
        draw.text((x + 4, y + cell), entry.name[:24], fill=color)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def catalog_json(entries: list[Entry]) -> dict[str, Any]:
    return {"version": 1, "operators": [e.to_json() for e in sorted(entries, key=lambda e: e.id)]}


def existing_keys(s3: Any, bucket: str) -> set[str]:
    keys: set[str] = set()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=IMAGE_PREFIX):
        keys.update(obj["Key"] for obj in page.get("Contents", []))
    return keys


def stack_bucket() -> str:
    import boto3

    stack = boto3.client("cloudformation").describe_stacks(StackName="PriestessBot")["Stacks"][0]
    return next(o["OutputValue"] for o in stack["Outputs"] if o["OutputKey"] == "AssetsBucket")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--source", type=Path, required=True, help="pasta original/ do acervo")
    parser.add_argument("--out", type=Path, default=OUTPUT, help="onde gravar o catálogo")
    parser.add_argument("--bucket", help="bucket de destino (padrão: saída AssetsBucket da stack)")
    parser.add_argument("--dry-run", action="store_true", help="não envia nada ao S3")
    parser.add_argument("--sheet", type=Path, help="grava uma folha com todas as silhuetas")
    args = parser.parse_args()

    entries, warnings = collect(args.source, arkdle_index(ARKDLE_CATALOG), read_disabled(DISABLED))
    for warning in warnings:
        print(f"aviso: {warning}")
    if args.sheet:
        contact_sheet(entries, args.sheet)
        print(f"Folha de silhuetas gravada em {args.sheet}.")
    data = catalog_json(entries)
    check_publishable(parse_catalog(data))  # mesma validação da Lambda; falha antes de enviar

    if not args.dry_run:
        import boto3

        s3 = boto3.client("s3")
        bucket = args.bucket or stack_bucket()
        present = existing_keys(s3, bucket)
        sent = 0
        for media in (m for e in entries for m in (e.obscured, e.original)):
            if media.key in present:
                continue
            s3.put_object(Bucket=bucket, Key=media.key, Body=media.body, ContentType="image/png")
            present.add(media.key)
            sent += 1
        print(f"{sent} imagens enviadas, {2 * len(entries) - sent} já estavam em {bucket}.")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Catálogo com {len(entries)} operadores gravado em {args.out}.")


if __name__ == "__main__":
    main()
