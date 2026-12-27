"""Exportações do proprietário (Mestre, seção 8; recorte da v2): pedido, tabela e formatos.

Cada pedido fica registrado (quem pediu, o quê, quando, como terminou). O arquivo é gerado pela
função agendada, entregue como anexo na DM e guardado por 24 h para reenvio.
"""

import csv
import io
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from priestess.domain.errors import DomainError

KINDS = ("ranking", "participacoes", "sorteios")
FORMATS = ("csv", "json")
CONTENT_TYPES = {"csv": "text/csv", "json": "application/json"}
KEEP_FOR = timedelta(hours=24)
MAX_EXPORT_BYTES = 8 * 1024 * 1024
"""Abaixo do limite de anexo do Discord (10 MB). Uma temporada inteira cabe com folga."""

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class InvalidExportError(DomainError):
    """Pedido de exportação inválido, ou que não dá para cumprir (arquivo grande demais)."""


class ExportStatus(StrEnum):
    PENDING = "PENDING"
    DONE = "DONE"
    FAILED = "FAILED"


@dataclass(frozen=True)
class ExportRequest:
    export_id: str
    guild_id: str
    season_id: str
    kind: str
    fmt: str
    requested_by: str
    requested_at: datetime
    status: ExportStatus = ExportStatus.PENDING
    rows: int = 0
    size: int = 0
    finished_at: datetime | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise InvalidExportError(f"Tipo de exportação desconhecido: {self.kind!r}.")
        if self.fmt not in FORMATS:
            raise InvalidExportError(f"Formato desconhecido: {self.fmt!r}.")

    @property
    def key(self) -> str:
        """Cópia no bucket, apagada pela regra de ciclo de vida de `exports/`."""
        return f"exports/{self.export_id}.{self.fmt}"

    @property
    def filename(self) -> str:
        return f"priestess-{self.kind}-{self.season_id}-{self.guild_id}.{self.fmt}"

    def copy_available(self, now: datetime) -> bool:
        """A cópia vale por 24 h a partir da entrega. A regra do bucket apaga depois disso
        (com atraso de até um dia), então o prazo é conferido aqui, não pela existência."""
        return (
            self.status is ExportStatus.DONE
            and self.finished_at is not None
            and now < self.finished_at + KEEP_FOR
        )

    def done(self, rows: int, size: int, now: datetime) -> "ExportRequest":
        return replace(self, status=ExportStatus.DONE, rows=rows, size=size, finished_at=now)

    def failed(self, error: str, now: datetime) -> "ExportRequest":
        return replace(self, status=ExportStatus.FAILED, error=error, finished_at=now)


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]


def _cell(value: Any) -> Any:
    """Neutraliza fórmulas em texto livre (nomes de jogadores): uma planilha executaria
    "=HYPERLINK(...)" ao abrir o CSV (injeção de CSV). Números passam como estão."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def render(table: Table, fmt: str) -> bytes:
    """CSV com `;` e BOM (abre direto no Excel em português) ou JSON com uma lista de objetos."""
    if fmt == "json":
        records = [dict(zip(table.columns, row, strict=True)) for row in table.rows]
        return json.dumps(records, ensure_ascii=False, indent=1).encode()
    if fmt != "csv":
        raise InvalidExportError(f"Formato desconhecido: {fmt!r}.")
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(table.columns)
    writer.writerows([_cell(v) for v in row] for row in table.rows)
    return out.getvalue().encode("utf-8-sig")
