"""Acervo do Musiquiz: valida os trechos, envia ao S3 e monta o catálogo.

Uso (na raiz do repositório, com o perfil `priestess`):
    python tools/sync_musiquiz.py --source "C:/.../trechos"
    python tools/sync_musiquiz.py --source ... --dry-run   # só valida e gera o catálogo

Depois, publique o catálogo gerado com `/catalogo enviar jogo:Musiquiz`.

A pasta tem os trechos já recortados (o bot não edita áudio, Q311) e uma planilha `musicas.csv`
(UTF-8, separada por ponto e vírgula, como o Excel em português grava):

    arquivo;titulo;artista;aliases;ativo;id
    alive.mp3;Alive;Monster Siren Records;Alive (Instrumental);sim;
    speed.ogg;Speed of Light;DJ Okawari;;sim;speed-of-light

- `aliases` separados por `|`; `ativo` é `sim` ou `não` (vazio = sim); `id` vazio = gerado a
  partir do nome do arquivo. O ID não muda quando o título muda: ele é a chave do histórico e da
  regra dos 7 dias.
- O formato é conferido pelo conteúdo, não só pela extensão (Q349): `.mp3` precisa começar com
  ID3 ou um quadro MPEG, e `.ogg` com `OggS`. Arquivo corrompido ou disfarçado é recusado.
- A duração é medida no próprio áudio (Q306) e arredondada para segundos; passar de 60 s ou do
  limite de anexo do Discord recusa o trecho (Q348).
- Cada trecho vai para `musiquiz/<sha256>.<ext>`: nada é sobrescrito, o que já subiu é pulado e
  o mesmo arquivo em duas linhas aparece como duplicata.
- Qualquer problema interrompe antes de enviar. O resultado passa pela mesma validação da Lambda.
"""

import argparse
import csv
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

from convert_legacy_catalog import make_id  # noqa: E402

from priestess.adapters.s3.media_store import MAX_MEDIA_BYTES  # noqa: E402
from priestess.domain.musiquiz import (  # noqa: E402
    AUDIO_PREFIX,
    MAX_CLIP_SECONDS,
    check_publishable,
    parse_catalog,
)

OUTPUT = ROOT / "catalogs" / "musiquiz" / "tracks.json"
SHEET = "musicas.csv"
CONTENT_TYPES = {".mp3": "audio/mpeg", ".ogg": "audio/ogg"}
YES = {"", "sim", "s", "yes", "y", "1", "true"}
NO = {"não", "nao", "n", "no", "0", "false"}


class ClipError(ValueError):
    """Um trecho que não pode entrar no catálogo."""


def detect_format(body: bytes) -> str | None:
    """Extensão pelo conteúdo: ".mp3" (ID3 ou sincronismo de quadro MPEG), ".ogg" ou None."""
    if body.startswith(b"OggS"):
        return ".ogg"
    if body.startswith(b"ID3") or (len(body) > 1 and body[0] == 0xFF and body[1] & 0xE0 == 0xE0):
        return ".mp3"
    return None


def measure_seconds(body: bytes, ext: str) -> float:
    """Duração do áudio pelo mutagen (só na ferramenta: a Lambda não precisa dele)."""
    from mutagen.mp3 import MP3
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    readers = (MP3,) if ext == ".mp3" else (OggVorbis, OggOpus)
    for reader in readers:
        try:
            length = reader(io.BytesIO(body)).info.length
        except Exception:  # noqa: BLE001 - arquivo quebrado gera erros variados no mutagen
            continue
        if length > 0:
            return float(length)
    raise ClipError("não foi possível ler a duração (arquivo corrompido?)")


@dataclass(frozen=True)
class Clip:
    key: str
    sha256: str
    body: bytes
    content_type: str
    seconds: int

    @classmethod
    def of(cls, body: bytes, ext: str) -> "Clip":
        if len(body) > MAX_MEDIA_BYTES:
            raise ClipError(f"{len(body) / 2**20:.1f} MB passa do limite de anexo do Discord")
        found = detect_format(body)
        if found is None:
            raise ClipError("o conteúdo não é MP3 nem OGG")
        if found != ext:
            raise ClipError(f"a extensão é {ext}, mas o conteúdo é {found}")
        seconds = max(1, round(measure_seconds(body, ext)))
        if seconds > MAX_CLIP_SECONDS:
            raise ClipError(f"{seconds} s passa do limite de {MAX_CLIP_SECONDS} s")
        digest = hashlib.sha256(body).hexdigest()
        return cls(f"{AUDIO_PREFIX}{digest}{ext}", digest, body, CONTENT_TYPES[ext], seconds)


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    artist: str
    aliases: tuple[str, ...]
    enabled: bool
    clip: Clip

    def as_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "artist": self.artist,
            "aliases": list(self.aliases),
            "duration_seconds": self.clip.seconds,
            "enabled": self.enabled,
            "clip": {"key": self.clip.key, "sha256": self.clip.sha256},
        }


def _flag(value: str, line: int) -> bool:
    folded = value.strip().lower()
    if folded in YES:
        return True
    if folded in NO:
        return False
    raise ClipError(f"linha {line}: 'ativo' deve ser sim ou não, não {value!r}")


def collect(folder: Path) -> tuple[list[Entry], list[str], list[str]]:
    """Lê a planilha e os trechos. Devolve (entradas, problemas, avisos)."""
    sheet = folder / SHEET
    if not sheet.is_file():
        return [], [f"falta a planilha {sheet}"], []
    entries: list[Entry] = []
    problems: list[str] = []
    listed: set[str] = set()
    # utf-8-sig: o Excel grava o BOM no começo do arquivo.
    with sheet.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter=";"))
    for line, row in enumerate(rows, start=2):
        row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        name = row.get("arquivo", "")
        try:
            if not name:
                raise ClipError(f"linha {line}: sem arquivo")
            path = folder / name
            if not path.is_file():
                raise ClipError(f"linha {line}: {name} não está na pasta")
            ext = path.suffix.lower()
            if ext not in CONTENT_TYPES:
                raise ClipError(f"linha {line}: {name} não é .mp3 nem .ogg")
            listed.add(path.name.lower())
            try:
                clip = Clip.of(path.read_bytes(), ext)
            except ClipError as exc:
                raise ClipError(f"linha {line}: {name}: {exc}") from exc
            aliases = tuple(a.strip() for a in row.get("aliases", "").split("|") if a.strip())
            entries.append(
                Entry(
                    id=row.get("id") or make_id(path.stem),
                    title=row.get("titulo", ""),
                    artist=row.get("artista", ""),
                    aliases=aliases,
                    enabled=_flag(row.get("ativo", ""), line),
                    clip=clip,
                )
            )
        except ClipError as exc:
            problems.append(str(exc))
    unlisted = sorted(
        p.name
        for p in folder.iterdir()
        if p.suffix.lower() in CONTENT_TYPES and p.name.lower() not in listed
    )
    warnings = [f"{name} está na pasta, mas não na planilha" for name in unlisted]
    return entries, problems, warnings


def catalog_json(entries: list[Entry]) -> dict[str, Any]:
    return {"version": 1, "tracks": [e.as_json() for e in entries]}


def existing_keys(s3: Any, bucket: str) -> set[str]:
    keys: set[str] = set()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=AUDIO_PREFIX):
        keys.update(obj["Key"] for obj in page.get("Contents", []))
    return keys


def upload(s3: Any, bucket: str, entries: list[Entry]) -> int:
    """Envia só o que ainda não está no bucket. Devolve quantos foram enviados."""
    present = existing_keys(s3, bucket)
    sent = 0
    for clip in (e.clip for e in entries):
        if clip.key in present:
            continue
        s3.put_object(Bucket=bucket, Key=clip.key, Body=clip.body, ContentType=clip.content_type)
        present.add(clip.key)
        sent += 1
    return sent


def stack_bucket() -> str:
    import boto3

    stack = boto3.client("cloudformation").describe_stacks(StackName="PriestessBot")["Stacks"][0]
    return next(o["OutputValue"] for o in stack["Outputs"] if o["OutputKey"] == "AssetsBucket")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--source", type=Path, required=True, help="pasta dos trechos")
    parser.add_argument("--out", type=Path, default=OUTPUT, help="onde gravar o catálogo")
    parser.add_argument("--bucket", help="bucket de destino (padrão: saída AssetsBucket da stack)")
    parser.add_argument("--dry-run", action="store_true", help="não envia nada ao S3")
    args = parser.parse_args()

    entries, problems, warnings = collect(args.source)
    for warning in warnings:
        print(f"aviso: {warning}")
    if problems:
        for problem in problems:
            print(f"erro: {problem}")
        sys.exit(f"{len(problems)} problema(s): nada foi enviado.")
    data = catalog_json(entries)
    check_publishable(parse_catalog(data))  # mesma validação da Lambda; falha antes de enviar

    if not args.dry_run:
        import boto3

        bucket = args.bucket or stack_bucket()
        sent = upload(boto3.client("s3"), bucket, entries)
        print(f"{sent} trechos enviados, {len(entries) - sent} já estavam em {bucket}.")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Catálogo com {len(entries)} músicas gravado em {args.out}.")


if __name__ == "__main__":
    main()
