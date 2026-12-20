"""Standard settings every component receives through environment variables."""

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigurationError(RuntimeError):
    """Raised at startup when the configuration is incomplete or inconsistent."""


class ComponentSettings(BaseSettings):
    """Standard variables defined by the Necsora conventions.

    Components subclass this and add their own fields; a field named
    ``notifications_default_sender`` is read from ``NOTIFICATIONS_DEFAULT_SENDER``.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    port: int = 8080
    log_level: Literal["debug", "info", "warn", "warning", "error"] = "info"

    auth_mode: Literal["oidc", "none"] = "oidc"
    oidc_issuer_url: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None

    usage_call_retention_days: int = 90  # how long the call log (usage_calls) is kept

    otel_exporter_otlp_endpoint: str | None = None
    git_commit: str = "unknown"

    def check_auth(self) -> None:
        if self.auth_mode == "oidc" and not (self.oidc_issuer_url and self.oidc_audience):
            raise ConfigurationError(
                "AUTH_MODE=oidc requires OIDC_ISSUER_URL and OIDC_AUDIENCE "
                "(use AUTH_MODE=none only for local development)"
            )
