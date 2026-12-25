"""Ferramenta do acervo do Musiquiz: planilha, formato pelo conteúdo, duração e envio."""

import json

import boto3
import pytest
from moto import mock_aws

pytest.importorskip("mutagen")
from tools.sync_musiquiz import (  # noqa: E402
    Clip,
    ClipError,
    catalog_json,
    collect,
    detect_format,
    upload,
)

from priestess.domain.arkdle import InvalidCatalogError  # noqa: E402
from priestess.domain.musiquiz import parse_catalog  # noqa: E402

FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413
"""Quadro MPEG-1 Layer III, 128 kbps, 44,1 kHz: 417 bytes e 1152 amostras (26,1 ms)."""


def mp3(seconds: float) -> bytes:
    return FRAME * round(seconds * 44100 / 1152)


def write(folder, rows, files):
    for name, body in files.items():
        (folder / name).write_bytes(body)
    lines = ["arquivo;titulo;artista;aliases;ativo;id", *rows]
    # Como o Excel grava: com BOM.
    (folder / "musicas.csv").write_text("\n".join(lines), encoding="utf-8-sig")


def eight(folder, extra_rows=(), extra_files=None):
    files = {f"t{i}.mp3": mp3(10 + i) for i in range(8)}
    rows = [f"t{i}.mp3;Faixa {i};Monster Siren Records;;;" for i in range(8)]
    write(folder, [*rows, *extra_rows], {**files, **(extra_files or {})})


# --- Formato e duração -------------------------------------------------------------------------


def test_formato_vem_do_conteudo():
    assert detect_format(mp3(1)) == ".mp3"
    assert detect_format(b"ID3\x04" + mp3(1)) == ".mp3"
    assert detect_format(b"OggS\x00") == ".ogg"
    assert detect_format(b"RIFF....WAVE") is None


def test_duracao_e_medida_no_audio():
    clip = Clip.of(mp3(12), ".mp3")
    assert clip.seconds == 12 and clip.content_type == "audio/mpeg"
    assert clip.key == f"musiquiz/{clip.sha256}.mp3"


def test_extensao_que_nao_bate_com_o_conteudo_e_recusada():
    with pytest.raises(ClipError, match="a extensão é .ogg, mas o conteúdo é .mp3"):
        Clip.of(mp3(5), ".ogg")
    with pytest.raises(ClipError, match="não é MP3 nem OGG"):
        Clip.of(b"RIFF....WAVEfmt ", ".mp3")


def test_ogg_corrompido_e_recusado():
    with pytest.raises(ClipError, match="duração"):
        Clip.of(b"OggS" + b"\x00" * 200, ".ogg")


def test_trecho_longo_demais_e_recusado():
    with pytest.raises(ClipError, match="61 s passa do limite de 60 s"):
        Clip.of(mp3(61), ".mp3")


# --- Planilha ----------------------------------------------------------------------------------


def test_planilha_vira_catalogo_valido(tmp_path):
    eight(tmp_path, ["alive.mp3;Alive;Monster Siren Records;Alive (Instrumental)|Alive inst;não;"])
    (tmp_path / "alive.mp3").write_bytes(mp3(12.4))  # 12 s, mas outro arquivo que o t2
    entries, problems, warnings = collect(tmp_path)
    assert problems == [] and warnings == []
    catalog = parse_catalog(catalog_json(entries))
    alive = catalog.get("alive")
    assert alive.aliases == ("Alive (Instrumental)", "Alive inst") and not alive.enabled
    assert alive.duration_seconds == 12 and catalog.get("t3").duration_seconds == 13


def test_id_explicito_prevalece_sobre_o_nome_do_arquivo(tmp_path):
    (tmp_path / "Speed Of Light.mp3").write_bytes(mp3(9))
    write(tmp_path, ["Speed Of Light.mp3;Speed of Light;DJ Okawari;;;"], {})
    entries, _, _ = collect(tmp_path)
    assert entries[0].id == "speed-of-light"
    write(tmp_path, ["Speed Of Light.mp3;Speed of Light;DJ Okawari;;;sol"], {})
    assert collect(tmp_path)[0][0].id == "sol"


def test_mesmo_arquivo_em_duas_linhas_e_duplicata(tmp_path):
    eight(tmp_path, ["copia.mp3;Cópia;X;;;"], {"copia.mp3": mp3(12)})  # igual ao t2
    entries, problems, _ = collect(tmp_path)
    assert problems == []
    with pytest.raises(InvalidCatalogError, match="arquivo repetido em 'copia', já usado em 't2'"):
        parse_catalog(catalog_json(entries))


def test_problemas_sao_todos_listados(tmp_path):
    write(
        tmp_path,
        [
            "falta.mp3;Falta;X;;;",
            "falso.mp3;Falso;X;;;",
            "ok.mp3;Ok;X;;talvez;",
        ],
        {"falso.mp3": b"RIFF....WAVE", "ok.mp3": mp3(5), "sobra.ogg": b"OggS"},
    )
    entries, problems, warnings = collect(tmp_path)
    assert entries == []
    assert any("falta.mp3 não está na pasta" in p for p in problems)
    assert any("falso.mp3: o conteúdo não é MP3 nem OGG" in p for p in problems)
    assert any("'ativo' deve ser sim ou não" in p for p in problems)
    assert warnings == ["sobra.ogg está na pasta, mas não na planilha"]


def test_sem_planilha(tmp_path):
    assert collect(tmp_path)[1] == [f"falta a planilha {tmp_path / 'musicas.csv'}"]


# --- Envio -------------------------------------------------------------------------------------


@mock_aws
def test_envio_pula_o_que_ja_esta_no_bucket(tmp_path):
    s3 = boto3.client("s3", region_name="sa-east-1")
    s3.create_bucket(Bucket="acervo", CreateBucketConfiguration={"LocationConstraint": "sa-east-1"})
    eight(tmp_path)
    entries, _, _ = collect(tmp_path)
    assert upload(s3, "acervo", entries) == 8
    assert upload(s3, "acervo", entries) == 0
    head = s3.head_object(Bucket="acervo", Key=entries[0].clip.key)
    assert head["ContentType"] == "audio/mpeg"
    assert json.dumps(catalog_json(entries))  # serializável como o arquivo gravado
