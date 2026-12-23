"""Ferramenta do acervo do Guess Who: silhueta, arte base, chaves pelo conteúdo e catálogo."""

import io

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402
from tools.sync_guess_who import Media, base_art, catalog_json, collect, identity, obscure  # noqa: E402

from priestess.domain.guess_who import parse_catalog  # noqa: E402


def png(draw=None, size=(64, 64), background=(0, 0, 0, 0)) -> bytes:
    image = Image.new("RGBA", size, background)
    if draw:
        draw(ImageDraw.Draw(image))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def figure_with_white_hole(d):
    d.rectangle((10, 10, 50, 50), fill=(200, 30, 30, 255))  # personagem
    d.rectangle((25, 25, 35, 35), fill=(255, 255, 255, 255))  # detalhe branco por dentro


def pixel(data: bytes, xy):
    return Image.open(io.BytesIO(data)).convert("RGB").getpixel(xy)


def test_silhueta_preta_com_buracos_preenchidos_e_fundo_branco():
    out = obscure(png(figure_with_white_hole))
    assert pixel(out, (15, 15)) == (0, 0, 0)
    assert pixel(out, (30, 30)) == (0, 0, 0)  # o branco interno não vaza
    assert pixel(out, (2, 2)) == (255, 255, 255)


def test_fundo_branco_opaco_tambem_vira_fundo():
    out = obscure(png(figure_with_white_hole, background=(255, 255, 255, 255)))
    assert pixel(out, (2, 2)) == (255, 255, 255) and pixel(out, (15, 15)) == (0, 0, 0)


def test_silhueta_e_reduzida_e_deterministica():
    data = png(figure_with_white_hole, size=(2048, 2048))
    out = obscure(data)
    assert Image.open(io.BytesIO(out)).size == (1024, 1024)
    assert obscure(data) == out  # mesma entrada, mesmo SHA-256: reenviar não duplica


def test_chave_vem_do_conteudo():
    media = Media.of(b"abc")
    assert media.key == f"guess-who/{media.sha256}.png" and len(media.sha256) == 64


def test_arte_base_ignora_e2_e_skins(tmp_path):
    folder = tmp_path / "Aak"
    folder.mkdir()
    for name in ("Aak.png", "Aak_E2.png", "Aak_Skin2.png"):
        (folder / name).write_bytes(b"x")
    assert base_art(folder).name == "Aak.png"
    (folder / "Aak.png").unlink()
    assert base_art(folder) is None


def test_identidade_vem_do_arkdle_ou_da_mesma_regra():
    arkdle = {"ch'en": {"id": "chen", "name": "Ch'en", "aliases": ["Chen"]}}
    assert identity("Ch'en", arkdle) == ("chen", ("Chen",))
    assert identity("Ch'en Alter", arkdle) == ("chen-alter", ("Chen Alter",))
    assert identity("Blue Poison", {}) == ("blue-poison", ())


def test_coleta_gera_um_catalogo_valido(tmp_path):
    for i, name in enumerate(["Aak", "Ch'en Alter", "Sem Base"]):
        folder = tmp_path / name
        folder.mkdir()
        if name != "Sem Base":
            draw = lambda d, i=i: d.rectangle((5, 5, 20 + i, 30), fill=(10, 10, 10, 255))  # noqa: E731
            (folder / f"{name}.png").write_bytes(png(draw))
    entries, warnings = collect(tmp_path, {})
    assert [e.id for e in entries] == ["aak", "chen-alter"]
    assert warnings == ["Sem Base: sem arte base única, ignorado"]
    catalog = parse_catalog(catalog_json(entries))
    assert catalog.resolve("Chen Alter").id == "chen-alter"
    assert len(catalog.media_keys()) == 4


def test_operador_desativado_entra_sem_sorteio(tmp_path):
    from tools.sync_guess_who import read_disabled

    for size, name in ((64, "Aak"), (80, "Borrao")):  # imagens diferentes: sem duplicata
        folder = tmp_path / "acervo" / name
        folder.mkdir(parents=True)
        (folder / f"{name}.png").write_bytes(png(figure_with_white_hole, size=(size, size)))
    lista = tmp_path / "disabled.txt"
    lista.write_text("# comentário\nborrao  # arte com efeitos\nNao Existe\n", encoding="utf-8")
    entries, warnings = collect(tmp_path / "acervo", {}, read_disabled(lista))
    catalog = parse_catalog(catalog_json(entries))
    assert catalog.eligible_ids() == ["aak"]
    assert catalog.resolve("Borrao").id == "borrao"  # o nome continua valendo como palpite
    assert warnings == ["nao existe: está em disabled.txt, mas não há pasta"]
