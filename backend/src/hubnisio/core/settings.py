"""Application settings, read from environment variables prefixed with HUBNISIO_."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HUBNISIO_",
        env_file=("../.env", ".env"),
        extra="ignore",
    )

    environment: str = "development"
    # libpq form (postgresql://user:password@host:port/db); used as-is by the job queue.
    database_url: str
    # Given only to the migrations' service: the password `cli app-login` sets on the login the
    # API and worker use (database_url names it there).
    app_db_password: SecretStr | None = None
    # Likewise for the backup's login (backup/backup.sh).
    backup_db_password: SecretStr | None = None
    # Set where backups run (the production stack): alert when the last one is too old.
    backups_expected: bool = False

    # In development only: the user a request without a session acts as (see core/auth.py).
    dev_user_email: str | None = None

    # The address the hub is opened at: passkeys belong to its hostname, and requests that
    # change data must come from it (core/auth.py, core/security.py).
    public_origin: str = "https://localhost:5173"
    # A signed-in device is signed out after this long unused, and in any case after this long.
    session_idle_days: int = 7
    session_max_days: int = 30

    # Secret files. Compose mounts them under /run/secrets; the defaults suit running in backend/.
    # AES-GCM keys for provider secrets, one "v<n>:<base64 key>" per line (see core/crypto.py).
    encryption_keys_file: Path = Path("../secrets/encryption-keys")
    enable_banking_key_file: Path = Path("../secrets/enable-banking.pem")
    # Where `cli ai-login` writes each member's AI connection string (ADR-0006), one file per
    # login. Compose bind-mounts secrets/ai there, since the command writes it.
    ai_secrets_dir: Path = Path("../secrets/ai")
    # Trading 212 API keys (ADR-0008), one file per account; a connection names its file.
    trading212_keys_dir: Path = Path("../secrets/trading212")
    # Garmin personal API keys (ADR-0009), one file per member; a health connection names its file.
    garmin_keys_dir: Path = Path("../secrets/garmin")
    # Web Push (M9 P6): the VAPID key the hub signs its pushes with, written by `cli push-keys`
    # into this folder; the contact sent with them to the push service (Apple's, for an iPhone);
    # and the time zone whose daytime (08:00 to 22:00) alerts wait for.
    push_keys_dir: Path = Path("../secrets/push")
    push_subject: str = "mailto:hubnisio@localhost"
    alerts_time_zone: str = "Europe/Lisbon"
    # The MCP server (hubnisio.ai): the kill switch, and the member login it connects as (one of
    # the files above). It never uses database_url.
    ai_enabled: bool = False
    ai_dsn_file: Path | None = None

    # Enable Banking (ADR-0003): the application ID (the name of its .pem key file), and the URL the
    # bank sends the browser back to after authorization (https; allowed in the Control Panel).
    enable_banking_app_id: str | None = None
    enable_banking_redirect_url: str = "https://localhost:5173/finance/connections/callback"

    @property
    def sqlalchemy_url(self) -> str:
        """The database URL with the psycopg driver selected, as SQLAlchemy expects it."""
        return self.database_url.replace("postgresql://", "postgresql+psycopg://", 1)


class _Environment(BaseSettings):
    model_config = Settings.model_config

    environment: str = "development"


def is_development() -> bool:
    """Read on its own: the app is built at import, where no database may be configured."""
    return _Environment().environment == "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]  # filled from the environment
