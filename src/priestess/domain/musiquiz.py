"""Regras próprias do Musiquiz (Documento Mestre, seção 13): o catálogo de trechos de música.

A rodada (um trecho por Guild e por dia, uma tentativa, revelação às 22h) segue as regras comuns
de `media_game.py`. Aqui fica só o que é do Musiquiz:

- Acerto vale 15 pontos (Q318).
- Cada faixa tem título oficial, um artista principal (Q351), aliases e a duração do trecho em
  segundos (Q306). O trecho já vem recortado pelo proprietário (Q311): o bot não edita áudio.
- O trecho fica em `musiquiz/<sha256>.mp3|ogg`: nunca é sobrescrito (Q335, Q358), e o mesmo
  arquivo em duas faixas é detectado pelo hash (não pelo nome, como pedia a Q350).
- Título e aliases de faixas ativas não podem coincidir depois da normalização (Q353): cada
  resposta aceita aponta para uma só música. Títulos repetidos são permitidos (Q352) desde que
  só uma das faixas com aquele título esteja ativa.

Este módulo não conhece S3, DynamoDB nem Discord.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from priestess.domain.arkdle import MIN_AVAILABLE, InvalidCatalogError
from priestess.domain.media_game import AnswerSnapshot, MediaRef, MediaRules, RoundMedia
from priestess.domain.text import normalize_answer

POINTS = 15
AUDIO_PREFIX = "musiquiz/"
AUDIO_EXTENSIONS = (".mp3", ".ogg")
MAX_CLIP_SECONDS = 60
"""Limite técnico do proprietário (Q348). Os trechos do jogo têm poucos segundos."""
RULES = MediaRules(title="Musiquiz", points=POINTS, unknown_label="Música desconhecida")


@dataclass(frozen=True)
class Track:
    id: str
    title: str
    artist: str
    duration_seconds: int
    clip: MediaRef
    aliases: tuple[str, ...] = ()
    enabled: bool = True
    """Se pode ser sorteada (Q313). Desativar não afeta rodadas em andamento."""

    @property
    def accepted_answers(self) -> frozenset[str]:
        return frozenset(normalize_answer(n) for n in (self.title, *self.aliases))

    def problems(self) -> list[str]:
        found = []
        if not self.title.strip():
            found.append(f"faixa sem título: {self.id!r}")
        if not self.artist.strip():
            found.append(f"faixa sem artista: {self.id!r}")
        if not 1 <= self.duration_seconds <= MAX_CLIP_SECONDS:
            found.append(
                f"duração de {self.duration_seconds} s fora de 1–{MAX_CLIP_SECONDS} s: {self.id!r}"
            )
        found.extend(self.clip.problems(AUDIO_PREFIX, AUDIO_EXTENSIONS))
        return found


class MusiquizCatalog:
    """Catálogo validado por inteiro: um problema recusa o arquivo todo (Q325)."""

    def __init__(self, tracks: Iterable[Track]) -> None:
        self._by_id: dict[str, Track] = {}
        self._by_answer: dict[str, Track] = {}
        seen_files: dict[str, str] = {}
        problems: list[str] = []
        disabled: list[Track] = []

        for track in tracks:
            if not track.id.strip():
                problems.append(f"faixa sem ID: {track.title!r}")
                continue
            if track.id in self._by_id:
                problems.append(f"ID repetido: {track.id!r}")
                continue
            self._by_id[track.id] = track
            problems.extend(track.problems())
            if track.clip.sha256 in seen_files:
                owner = seen_files[track.clip.sha256]
                problems.append(f"arquivo repetido em {track.id!r}, já usado em {owner!r}")
            seen_files[track.clip.sha256] = track.id
            if not track.enabled:
                disabled.append(track)
                continue
            for answer in track.accepted_answers:
                other = self._by_answer.setdefault(answer, track)
                if other.id != track.id:
                    problems.append(f"título ou alias {answer!r} em {other.id!r} e {track.id!r}")

        if problems:
            raise InvalidCatalogError("Catálogo inválido: " + "; ".join(problems))
        # Faixas desativadas ainda são reconhecidas como palpite, sem disputar respostas com as
        # ativas: um palpite com o título repetido aponta para a ativa.
        for track in disabled:
            for answer in track.accepted_answers:
                self._by_answer.setdefault(answer, track)

    def __len__(self) -> int:
        return len(self._by_id)

    def get(self, track_id: str) -> Track:
        return self._by_id[track_id]

    def resolve(self, guess: str) -> Track | None:
        return self._by_answer.get(normalize_answer(guess))

    def eligible_ids(self) -> list[str]:
        return [t.id for t in self._by_id.values() if t.enabled]

    def ids(self) -> set[str]:
        return set(self._by_id)

    def media_keys(self) -> set[str]:
        """Todas as chaves referenciadas, para conferir no S3 antes de publicar o catálogo."""
        return {t.clip.key for t in self._by_id.values()}


def check_publishable(catalog: MusiquizCatalog) -> None:
    available = len(catalog.eligible_ids())
    if available < MIN_AVAILABLE:
        raise InvalidCatalogError(
            f"O catálogo precisa de pelo menos {MIN_AVAILABLE} músicas ativas (tem {available})."
        )


def parse_catalog(data: object) -> MusiquizCatalog:
    """Lê `catalogs/musiquiz/tracks.json` (versão 1) e valida por inteiro."""
    try:
        if not isinstance(data, dict) or data.get("version") != 1:
            raise InvalidCatalogError("Catálogo sem 'version: 1'.")
        tracks = []
        for item in data["tracks"]:
            duration = item["duration_seconds"]
            if not isinstance(duration, int) or isinstance(duration, bool):
                raise InvalidCatalogError(f"duration_seconds não é inteiro em {item.get('id')!r}.")
            tracks.append(
                Track(
                    id=str(item["id"]),
                    title=str(item["title"]),
                    artist=str(item["artist"]),
                    duration_seconds=duration,
                    clip=MediaRef(key=str(item["clip"]["key"]), sha256=str(item["clip"]["sha256"])),
                    aliases=tuple(str(a) for a in item.get("aliases", [])),
                    enabled=bool(item.get("enabled", True)),
                )
            )
    except InvalidCatalogError:
        raise
    except (KeyError, TypeError, AttributeError) as exc:
        raise InvalidCatalogError(f"Catálogo com formato inválido: {exc!r}") from exc
    return MusiquizCatalog(tracks)


# --- Da escolha do sorteio para a rodada --------------------------------------------------------


def snapshot(track: Track) -> AnswerSnapshot:
    """Título, aliases, artista e duração congelados na sessão (Q316)."""
    details = (("artist", track.artist), ("duration_seconds", str(track.duration_seconds)))
    return AnswerSnapshot(track.id, track.title, track.aliases, details)


def media_options(track: Track) -> tuple[RoundMedia, ...]:
    """Um trecho por faixa, sem mídia na revelação (título e artista saem em texto)."""
    return (RoundMedia(published=track.clip),)
