from io import BytesIO
from unittest.mock import MagicMock

from PIL import Image

from src.core.config import settings
from src.event.services import image


def test_upload_validates_content_and_ownership(make_sale, client, auth, monkeypatch):
    s3 = MagicMock()
    s3.generate_presigned_url.return_value = "https://signed.example/x"
    monkeypatch.setattr(image, "s3_client", lambda: s3)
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
    assert s3.put_object.call_args.kwargs["ContentType"] == "image/png"
