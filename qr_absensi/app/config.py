import os
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
INSTANCE_DIR = BASE_DIR / "instance"
UPLOAD_DIR = INSTANCE_DIR / "uploads"
INSTANCE_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)


def _secret_key() -> str:
    """Pakai SECRET_KEY dari env; kalau tidak ada, buat sekali dan simpan di instance/."""
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    f = INSTANCE_DIR / "secret.key"
    if f.exists():
        return f.read_text().strip()
    key = secrets.token_hex(32)
    f.write_text(key)
    return key


def _flag(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default).lower() in ("1", "true", "yes", "on")


class Config:
    APP_NAME = "AbsenQR"
    SECRET_KEY = _secret_key()
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or f"sqlite:///{INSTANCE_DIR / 'absenqr.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    UPLOAD_FOLDER = str(UPLOAD_DIR)
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB
    ALLOWED_EXTENSIONS = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx",
                          "txt", "zip", "rar", "png", "jpg", "jpeg", "py", "csv"}

    TZ_OFFSET_HOURS = int(os.environ.get("TZ_OFFSET_HOURS", "7"))  # WIB
    ALLOW_REGISTRATION = _flag("ALLOW_REGISTRATION", "1")
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")

    QR_DEFAULT_ROTATE_SECONDS = 30
    QR_DEFAULT_LATE_MINUTES = 15

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    WTF_CSRF_TIME_LIMIT = None

    MAX_LOGIN_ATTEMPTS = 5
    LOGIN_LOCK_SECONDS = 300


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
    UPLOAD_FOLDER = tempfile.mkdtemp(prefix="absenqr_test_")
    MAX_LOGIN_ATTEMPTS = 3
