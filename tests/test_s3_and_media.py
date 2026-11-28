"""Production S3 object storage, Pillow processing, and media cleanup tests."""

from io import BytesIO
from pathlib import Path

import allure
import pytest
from httpx import AsyncClient
from PIL import Image

from tests.conftest import auth_header, create_test_user, login_user


@allure.feature("S3 Media & Uploads")
@pytest.mark.anyio
async def test_upload_png_converts_to_300x300_jpeg_in_s3(client: AsyncClient, mocked_aws):
    user = await create_test_user(client)
    token = await login_user(client)

    png_bytes = (Path(__file__).parent / "test_image.png").read_bytes()
    resp = await client.patch(
        f"/api/users/{user['id']}/picture",
        files={"file": ("avatar.png", BytesIO(png_bytes), "image/png")},
        headers=auth_header(token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["image_file"].endswith(".jpg")

    obj = mocked_aws.get_object(Bucket="test-bucket", Key=f"profile_pics/{data['image_file']}")
    stored_img = Image.open(BytesIO(obj["Body"].read()))
    assert stored_img.format == "JPEG"
    assert stored_img.size == (300, 300)


@allure.feature("S3 Media & Uploads")
@pytest.mark.anyio
async def test_replacing_and_deleting_profile_picture_cleans_up_s3(client: AsyncClient, mocked_aws):
    user = await create_test_user(client)
    token = await login_user(client)
    jpg_bytes = (Path(__file__).parent / "test_image.jpg").read_bytes()

    # First upload
    r1 = await client.patch(
        f"/api/users/{user['id']}/picture",
        files={"file": ("first.jpg", BytesIO(jpg_bytes), "image/jpeg")},
        headers=auth_header(token),
    )
    assert r1.status_code == 200
    first_key = f"profile_pics/{r1.json()['image_file']}"

    # Second upload should replace and delete the first S3 object
    r2 = await client.patch(
        f"/api/users/{user['id']}/picture",
        files={"file": ("second.jpg", BytesIO(jpg_bytes), "image/jpeg")},
        headers=auth_header(token),
    )
    assert r2.status_code == 200
    second_key = f"profile_pics/{r2.json()['image_file']}"
    assert first_key != second_key

    keys = [
        obj["Key"] for obj in mocked_aws.list_objects_v2(Bucket="test-bucket").get("Contents", [])
    ]
    assert keys == [second_key]

    # Delete picture removes S3 object & clears DB field
    del_resp = await client.delete(
        f"/api/users/{user['id']}/picture",
        headers=auth_header(token),
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["image_file"] is None
    assert mocked_aws.list_objects_v2(Bucket="test-bucket").get("Contents") is None

    # Deleting when no picture exists returns 400
    del_again = await client.delete(
        f"/api/users/{user['id']}/picture",
        headers=auth_header(token),
    )
    assert del_again.status_code == 400


@allure.feature("S3 Media & Uploads")
@pytest.mark.anyio
async def test_upload_rejects_corrupt_file_oversized_file_and_wrong_user(client: AsyncClient):
    user1 = await create_test_user(client, username="picowner", email="picowner@example.com")
    token1 = await login_user(client, email="picowner@example.com")
    await create_test_user(client, username="picother", email="picother@example.com")
    token2 = await login_user(client, email="picother@example.com")

    # Corrupt non-image bytes rejected
    corrupt = await client.patch(
        f"/api/users/{user1['id']}/picture",
        files={"file": ("not_an_image.jpg", BytesIO(b"this is not an image"), "image/jpeg")},
        headers=auth_header(token1),
    )
    assert corrupt.status_code == 400
    assert "Invalid image file" in corrupt.json()["detail"]

    # Oversized payload (> 5MB) rejected
    oversized = await client.patch(
        f"/api/users/{user1['id']}/picture",
        files={"file": ("huge.jpg", BytesIO(b"x" * (5 * 1024 * 1024 + 10)), "image/jpeg")},
        headers=auth_header(token1),
    )
    assert oversized.status_code == 400
    assert "File too large" in oversized.json()["detail"]

    # Wrong user cannot upload or delete another user's avatar
    jpg_bytes = (Path(__file__).parent / "test_image.jpg").read_bytes()
    unauth = await client.patch(
        f"/api/users/{user1['id']}/picture",
        files={"file": ("steal.jpg", BytesIO(jpg_bytes), "image/jpeg")},
        headers=auth_header(token2),
    )
    assert unauth.status_code == 403
