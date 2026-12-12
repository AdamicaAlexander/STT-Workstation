import base64
import hashlib
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(DATA_DIR / "db" / "workstation.sqlite3")))
MEDIA_CACHE_DIR = Path(os.getenv("MEDIA_CACHE_DIR", str(DATA_DIR / "media")))
GOOGLE_OAUTH_LOOPBACK_PORT = int(os.getenv("GOOGLE_OAUTH_LOOPBACK_PORT", "8085"))
GOOGLE_OAUTH_REDIRECT_URI = os.getenv(
    "GOOGLE_OAUTH_REDIRECT_URI", f"http://localhost:{GOOGLE_OAUTH_LOOPBACK_PORT}/"
)

CORS_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if origin.strip()
]

RAW_KEY_SEED = os.getenv("TOKEN_ENCRYPTION_KEY", "dev-local-fernet-key-seed-32bytes!")
DERIVED_FERNET_KEY = base64.urlsafe_b64encode(hashlib.sha256(RAW_KEY_SEED.encode("utf-8")).digest())

DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
MEDIA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
