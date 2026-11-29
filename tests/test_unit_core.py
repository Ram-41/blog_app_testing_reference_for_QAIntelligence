"""Fast, isolated unit tests for auth, image processing, email rendering, schemas, and models.

Zero database or network connections required — serves as the fail-fast gate in CI.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import jwt
import pytest
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError

import auth
import email_utils
import image_utils
import models
import schemas
from config import settings
from tests.factories import make_image_bytes


@allure.feature("Unit Tests — Auth & Crypto")
@pytest.mark.unit
class TestAuthCryptoUnit:
    def test_argon2_hash_is_salted_and_verifies_correctly(self):
        plain = "SuperSecretP@ssw0rd!2026"
        h1 = auth.hash_password(plain)
        h2 = auth.hash_password(plain)

        assert h1 != plain
        assert h1 != h2  # unique cryptographic salt per hash
        assert h1.startswith("$argon2")
        assert auth.verify_password(plain, h1) is True
        assert auth.verify_password("WrongPassword123!", h1) is False

    def test_argon2_supports_unicode_and_long_passwords(self):
        plain = "pässwörd-🔐-" + ("x" * 100)
        hashed = auth.hash_password(plain)
        assert auth.verify_password(plain, hashed) is True
        assert auth.verify_password(plain + "!", hashed) is False

    def test_generate_and_hash_reset_token_properties(self):
        t1 = auth.generate_reset_token()
        t2 = auth.generate_reset_token()
        assert t1 != t2
        assert len(t1) >= 40  # 32 bytes urlsafe base64

        digest1 = auth.hash_reset_token(t1)
        digest1_repeat = auth.hash_reset_token(t1)
        digest2 = auth.hash_reset_token(t2)

        assert digest1 == digest1_repeat
        assert digest1 != digest2
        assert len(digest1) == 64  # SHA-256 hex digest

    def test_create_and_verify_access_token_default_and_custom_expiry(self):
        token_default = auth.create_access_token({"sub": "42"})
        assert auth.verify_access_token(token_default) == "42"

        token_custom = auth.create_access_token(
            {"sub": "99"},
            expires_delta=timedelta(minutes=5),
        )
        assert auth.verify_access_token(token_custom) == "99"

    def test_verify_access_token_rejects_expired_token(self):
        expired = auth.create_access_token(
            {"sub": "42"},
            expires_delta=timedelta(seconds=-10),
        )
        assert auth.verify_access_token(expired) is None

    def test_verify_access_token_rejects_wrong_secret_and_missing_claims(self):
        wrong_secret = jwt.encode(
            {"sub": "42", "exp": datetime.now(UTC) + timedelta(minutes=10)},
            "completely-different-secret-key-at-least-32-bytes",
            algorithm=settings.algorithm,
        )
        assert auth.verify_access_token(wrong_secret) is None

        missing_sub = jwt.encode(
            {"exp": datetime.now(UTC) + timedelta(minutes=10)},
            settings.secret_key.get_secret_value(),
            algorithm=settings.algorithm,
        )
        assert auth.verify_access_token(missing_sub) is None

        missing_exp = jwt.encode(
            {"sub": "42"},
            settings.secret_key.get_secret_value(),
            algorithm=settings.algorithm,
        )
        assert auth.verify_access_token(missing_exp) is None

        alg_none = jwt.encode(
            {"sub": "42", "exp": datetime.now(UTC) + timedelta(minutes=10)},
            key="",
            algorithm="none",
        )
        assert auth.verify_access_token(alg_none) is None


@allure.feature("Unit Tests — Image Processing & S3 Helpers")
@pytest.mark.unit
class TestImageUtilsUnit:
    @pytest.mark.parametrize(
        ("fmt", "mode", "color"),
        [
            ("JPEG", "RGB", (20, 80, 160)),
            ("PNG", "RGBA", (20, 80, 160, 128)),
            ("PNG", "LA", (120, 200)),
            ("PNG", "P", 42),
            ("GIF", "P", 7),
            ("WEBP", "RGBA", (255, 100, 50, 200)),
        ],
    )
    def test_process_profile_image_normalizes_all_supported_formats(self, fmt, mode, color):
        raw = make_image_bytes(fmt=fmt, size=(640, 320), mode=mode, color=color)
        processed, filename = image_utils.process_profile_image(raw)

        assert filename.endswith(".jpg")
        assert len(filename) == 36  # 32 hex chars + ".jpg"

        with Image.open(BytesIO(processed)) as result:
            assert result.format == "JPEG"
            assert result.mode == "RGB"
            assert result.size == (300, 300)

    def test_process_profile_image_handles_exif_orientation(self):
        raw = make_image_bytes(fmt="JPEG", size=(600, 400), exif_orientation=6)
        processed, filename = image_utils.process_profile_image(raw)
        assert filename.endswith(".jpg")
        with Image.open(BytesIO(processed)) as result:
            assert result.size == (300, 300)

    def test_process_profile_image_rejects_corrupt_and_empty_bytes(self):
        with pytest.raises(UnidentifiedImageError):
            image_utils.process_profile_image(b"not-an-image-at-all")
        with pytest.raises(UnidentifiedImageError):
            image_utils.process_profile_image(b"")

    @pytest.mark.anyio
    async def test_delete_profile_image_none_is_noop(self):
        with patch("image_utils._delete_from_s3") as mock_del:
            await image_utils.delete_profile_image(None)
            mock_del.assert_not_called()

    def test_get_s3_client_passes_configured_settings(self):
        with patch("image_utils.boto3.client") as mock_boto:
            image_utils._get_s3_client()
            mock_boto.assert_called_once()
            args, kwargs = mock_boto.call_args
            assert args == ("s3",)
            assert kwargs["region_name"] == settings.s3_region
            assert kwargs["endpoint_url"] == settings.s3_endpoint_url


@allure.feature("Unit Tests — Email Utilities")
@pytest.mark.unit
class TestEmailUtilsUnit:
    @pytest.mark.anyio
    async def test_send_email_plain_and_html_multipart(self):
        with patch("email_utils.aiosmtplib.send", new_callable=AsyncMock) as mock_send:
            await email_utils.send_email(
                to_email="reader@example.com",
                subject="Hello",
                plain_text="Plain body",
                html_content="<p>HTML body</p>",
            )
            mock_send.assert_awaited_once()
            msg = mock_send.call_args.args[0]
            assert msg["To"] == "reader@example.com"
            assert msg["Subject"] == "Hello"
            assert msg["From"] == settings.mail_from
            assert msg.is_multipart()

    @pytest.mark.anyio
    async def test_send_email_plain_only(self):
        with patch("email_utils.aiosmtplib.send", new_callable=AsyncMock) as mock_send:
            await email_utils.send_email(
                to_email="plain@example.com",
                subject="Plain Only",
                plain_text="Text only",
            )
            mock_send.assert_awaited_once()
            msg = mock_send.call_args.args[0]
            assert not msg.is_multipart()
            assert "Text only" in msg.get_content()

    @pytest.mark.anyio
    async def test_send_password_reset_email_renders_template_with_token_url(self):
        with patch("email_utils.send_email", new_callable=AsyncMock) as mock_send:
            await email_utils.send_password_reset_email(
                to_email="alice@example.com",
                username="alice",
                token="tok_abc123",
            )
            mock_send.assert_awaited_once()
            kwargs = mock_send.call_args.kwargs
            expected_url = f"{settings.frontend_url}/reset-password?token=tok_abc123"
            assert kwargs["to_email"] == "alice@example.com"
            assert "Reset Your Password" in kwargs["subject"]
            assert expected_url in kwargs["plain_text"]
            assert "Hi alice," in kwargs["plain_text"]
            assert expected_url in kwargs["html_content"]
            assert "Hi alice," in kwargs["html_content"]


@allure.feature("Unit Tests — Pydantic Schemas & ORM Models")
@pytest.mark.unit
class TestSchemasAndModelsUnit:
    def test_user_create_validation_boundaries(self):
        valid = schemas.UserCreate(
            username="a" * 50,
            email="valid@example.com",
            password="1" * 8,
        )
        assert len(valid.username) == 50

        with pytest.raises(ValidationError):
            schemas.UserCreate(username="", email="a@example.com", password="password123")
        with pytest.raises(ValidationError):
            schemas.UserCreate(username="a" * 51, email="a@example.com", password="password123")
        with pytest.raises(ValidationError):
            schemas.UserCreate(username="ok", email="not-an-email", password="password123")
        with pytest.raises(ValidationError):
            schemas.UserCreate(username="ok", email="a@example.com", password="short7!")

    def test_post_create_and_update_validation_boundaries(self):
        valid = schemas.PostCreate(title="T" * 100, content="C")
        assert len(valid.title) == 100

        with pytest.raises(ValidationError):
            schemas.PostCreate(title="", content="Valid")
        with pytest.raises(ValidationError):
            schemas.PostCreate(title="T" * 101, content="Valid")
        with pytest.raises(ValidationError):
            schemas.PostCreate(title="Valid", content="")

        partial = schemas.PostUpdate()
        assert partial.model_dump(exclude_unset=True) == {}

    def test_password_reset_and_change_schemas_enforce_min_length(self):
        with pytest.raises(ValidationError):
            schemas.ResetPasswordRequest(token="abc", new_password="1234567")
        with pytest.raises(ValidationError):
            schemas.ChangePasswordRequest(current_password="old", new_password="1234567")

    def test_user_model_image_path_property(self):
        user_default = models.User(
            username="u1",
            email="u1@example.com",
            password_hash="h",
            image_file=None,
        )
        assert user_default.image_path == "/static/profile_pics/default.jpg"

        user_s3 = models.User(
            username="u2",
            email="u2@example.com",
            password_hash="h",
            image_file="abc123.jpg",
        )
        assert user_s3.image_path == (
            f"https://{settings.s3_bucket_name}.s3.{settings.s3_region}"
            ".amazonaws.com/profile_pics/abc123.jpg"
        )

    def test_user_public_excludes_email_and_password_hash(self):
        user = MagicMock(
            id=1,
            username="pubuser",
            email="secret@example.com",
            password_hash="$argon2id$secret",
            image_file=None,
            image_path="/static/profile_pics/default.jpg",
        )
        pub = schemas.UserPublic.model_validate(user).model_dump()
        assert set(pub.keys()) == {"id", "username", "image_file", "image_path"}
