from io import BytesIO
from unittest.mock import MagicMock

from PIL import Image

from src.core.config import settings
from src.event import media


def test_upload_validates_content_and_ownership(make_sale, client, auth, monkeypatch):
    s3 = MagicMock()
    s3.generate_presigned_url.return_value = "https://signed.example/x"
    monkeypatch.setattr(media, "s3_client", lambda: s3)
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "bucket")
    sale, other = make_sale(stock=1), make_sale(stock=1)
    url = f"/api/v1/events/{sale.event_id}/image"
    png = BytesIO()
    Image.new("RGB", (2, 2)).save(png, "PNG")

    def put(data, user):
        return client.put(url, files={"file": ("a.png", data, "image/png")},
                          headers=auth(user.id))

    assert put(png.getvalue(), other.user).status_code == 404
    assert put(b"<script>", sale.user).status_code == 400
    s3.put_object.assert_not_called()
    assert put(png.getvalue(), sale.user).status_code == 200
    # Stored re-encoded as JPEG, whatever was uploaded.
    assert s3.put_object.call_args.kwargs["ContentType"] == "image/jpeg"
    assert s3.put_object.call_args.kwargs["Body"][:2] == b"\xff\xd8"


def _jpeg_with_gps(size=(3000, 2000)) -> bytes:
    image = Image.new("RGB", size, "gray")
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"          # camera make
    exif[0x8825] = {2: (12.0, 58.0, 0.0)}  # GPS IFD: latitude
    out = BytesIO()
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


def test_uploads_are_resized_and_stripped_of_metadata(
    make_sale, client, auth, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    sale = make_sale(stock=1)
    original = _jpeg_with_gps()
    assert Image.open(BytesIO(original)).getexif()  # the upload has GPS data

    response = client.put(f"/api/v1/events/{sale.event_id}/image",
                          files={"file": ("p.jpg", original, "image/jpeg")},
                          headers=auth(sale.user.id))
    assert response.status_code == 200, response.text
    image_url = response.json()["image_url"]
    assert image_url.startswith("/api/v1/media/events/")

    stored = next(tmp_path.rglob("*.jpg")).read_bytes()
    image = Image.open(BytesIO(stored))
    assert max(image.size) == 1600
    assert not image.getexif()  # location and camera data gone

    # The photo shows up in listings at once (the upload invalidates the cache).
    listed = {e["id"]: e for e in client.get("/api/v1/events/").json()}
    assert listed[str(sale.event_id)]["image_url"] == image_url
    assert client.get(f"/api/v1/events/{sale.event_id}").json()["image_url"] == image_url


def test_local_media_is_served_and_cannot_escape_its_directory(client, tmp_path):
    from src.event.media import media_root
    root = media_root()
    root.mkdir(parents=True, exist_ok=True)
    (root / "probe.txt").write_text("ok")
    assert client.get("/api/v1/media/probe.txt").text == "ok"
    assert client.get("/api/v1/media/../src/core/config.py").status_code == 404
    assert client.get("/api/v1/media/%2e%2e/.env").status_code == 404
    (root / "probe.txt").unlink()
