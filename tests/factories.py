"""Reusable test data builders and in-memory media factories for unit & integration suites."""

from __future__ import annotations

import uuid
from io import BytesIO
from typing import Any

from httpx import AsyncClient
from PIL import Image

from tests.conftest import auth_header, create_test_user, login_user


def unique_suffix(length: int = 8) -> str:
    return uuid.uuid4().hex[:length]


def make_image_bytes(
    *,
    fmt: str = "JPEG",
    size: tuple[int, int] = (400, 300),
    mode: str = "RGB",
    color: Any = (70, 130, 180),
    exif_orientation: int | None = None,
) -> bytes:
    """Create a valid in-memory image payload for Pillow/S3 upload testing."""
    img = Image.new(mode, size, color=color)
    buf = BytesIO()
    save_kwargs: dict[str, Any] = {}
    if exif_orientation is not None and fmt.upper() == "JPEG":
        exif = img.getexif()
        exif[274] = exif_orientation  # Orientation tag
        save_kwargs["exif"] = exif.tobytes()
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


async def create_authenticated_user(
    client: AsyncClient,
    *,
    username: str | None = None,
    email: str | None = None,
    password: str = "StrongPass123!",
) -> tuple[dict[str, Any], str, dict[str, str]]:
    """Register a user, log in, and return (user_json, access_token, auth_headers)."""
    suffix = unique_suffix()
    uname = username or f"user_{suffix}"
    uemail = email or f"user_{suffix}@example.com"
    user = await create_test_user(
        client,
        username=uname,
        email=uemail,
        password=password,
    )
    token = await login_user(client, email=uemail, password=password)
    return user, token, auth_header(token)


async def create_sample_post(
    client: AsyncClient,
    headers: dict[str, str],
    *,
    title: str | None = None,
    content: str | None = None,
) -> dict[str, Any]:
    """Create a post via the API and return its JSON representation."""
    suffix = unique_suffix()
    resp = await client.post(
        "/api/posts",
        json={
            "title": title or f"Sample Post {suffix}",
            "content": content or f"Body content for sample post {suffix}.",
        },
        headers=headers,
    )
    assert resp.status_code == 201, f"Failed to create post: {resp.text}"
    return resp.json()
