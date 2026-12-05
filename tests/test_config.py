import pytest

from app.config import validate_production_settings

from .helpers import make_settings


def test_production_requires_durable_state_and_tls(tmp_path):
    settings = make_settings(tmp_path, env="production")
    with pytest.raises(RuntimeError) as error:
        validate_production_settings(settings)
    message = str(error.value)
    assert "TRIALLENS_DATABASE_URL" in message
    assert "TRIALLENS_STORAGE_DRIVER" in message
    assert "TRIALLENS_PUBLIC_BASE_URL" in message


def test_production_accepts_postgres_s3_and_https(tmp_path):
    settings = make_settings(
        tmp_path,
        env="production",
        database_url="postgresql://user:pass@db/triallens",
        storage_driver="s3",
        s3_bucket="triallens",
        public_base_url="https://trial.008ai.online",
        ip_hash_salt="unit-test-salt",
    )
    validate_production_settings(settings)


def test_development_is_not_validated(tmp_path):
    validate_production_settings(make_settings(tmp_path))
