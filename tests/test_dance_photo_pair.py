from io import BytesIO

from PIL import Image, PngImagePlugin
import pytest

from silver_screen import dance_identity as identity


def photo(fmt="PNG", size=(80, 120), **kwargs):
    stream = BytesIO()
    Image.new("RGB", size, "#507020").save(stream, format=fmt, **kwargs)
    return stream.getvalue()


@pytest.mark.parametrize("move", ["Toprock", "Indian step"])
def test_opening_move_selects_the_pose(move):
    assert identity.photo_for_take({"moves": [move, "Windmill"]}, b"up", b"down") == b"up"
    assert identity.photo_for_take({"moves": ("Six-step", move)}, b"up", b"down") == b"down"
    with pytest.raises(ValueError, match="standing"):
        identity.photo_for_take({"moves": [move]}, None, b"down")
    with pytest.raises(ValueError, match="floor"):
        identity.photo_for_take({"moves": ["Baby freeze"]}, b"up", b"")


@pytest.mark.parametrize("moves", [None, [], [""], "Toprock"])
def test_no_default_pose_for_missing_move(moves):
    with pytest.raises(ValueError):
        identity.photo_for_take({"moves": moves}, b"up", b"down")


def test_signature_covers_order_boundaries_and_absence():
    pair = identity.pair_signature
    assert len(pair(b"a", b"bc")) == 64
    assert pair(b"a", b"bc") == pair(b"a", b"bc")
    assert len({pair(b"a", b"bc"), pair(b"ab", b"c"), pair(b"bc", b"a"),
                pair(b"a", b""), pair(b"a", None), pair(None, b"a")}) == 6


def test_exif_orientation_and_metadata_removed():
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "sensitive"
    raw = photo("JPEG", exif=exif, icc_profile=b"private")
    clean = identity.validated_photo(raw)
    with Image.open(BytesIO(clean)) as result:
        assert result.format == "PNG" and result.size == (120, 80)
        assert not result.info and not result.getexif()
    assert b"sensitive" not in clean and b"private" not in clean


def test_lossless_small_png_and_proportional_large_photo():
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Artist", "private")
    clean = identity.validated_photo(photo(pnginfo=meta))
    with Image.open(BytesIO(clean)) as image:
        assert not image.info and image.size == (80, 120)
        assert image.getpixel((0, 0)) == (80, 112, 32)
    with Image.open(BytesIO(identity.validated_photo(photo(size=(4096, 256))))) as image:
        assert image.size == (2048, 128)


def test_file_type_corruption_and_resource_limits(monkeypatch):
    animation = photo(save_all=True, append_images=[Image.new("RGB", (80, 120), "red")])
    for bad in (None, b"", b"not an image", photo("GIF"), animation, photo("JPEG")[:250], photo()[:50]):
        with pytest.raises(ValueError):
            identity.validated_photo(bad)
    monkeypatch.setattr(identity, "MAX_PIXELS", 9000)
    with pytest.raises(ValueError, match="megapixels"):
        identity.validated_photo(photo())
    monkeypatch.setattr(identity, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(ValueError, match="MiB"):
        identity.validated_photo(photo())
