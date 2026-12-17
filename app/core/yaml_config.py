from pathlib import Path
import re
from typing import Annotated, Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROVIDERS_PATH = PROJECT_ROOT / "config" / "providers.yaml"
DEFAULT_ROUTING_PATH = PROJECT_ROOT / "config" / "routing.yaml"
NonEmptyString = Annotated[str, Field(min_length=1)]


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["gemini", "groq", "openai_compatible"]
    api_key_env: NonEmptyString
    base_url: NonEmptyString | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url must be a valid HTTP or HTTPS URL")
        return value

    @model_validator(mode="after")
    def require_base_url_for_http_adapter(self) -> "ProviderConfig":
        if self.kind == "openai_compatible" and self.base_url is None:
            raise ValueError("base_url is required for openai_compatible providers")
        if self.kind != "openai_compatible" and self.base_url is not None:
            raise ValueError("base_url is only valid for openai_compatible providers")
        return self

    @field_validator("api_key_env")
    @classmethod
    def validate_api_key_env(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            raise ValueError("api_key_env must be a valid environment variable name")
        return value


class ProvidersConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    providers: dict[NonEmptyString, ProviderConfig] = Field(min_length=1)


class RouteTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: NonEmptyString
    model: NonEmptyString


class ModelRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary: RouteTarget
    fallback: RouteTarget | None = None

    @model_validator(mode="after")
    def fallback_must_use_another_provider(self) -> "ModelRoute":
        if self.fallback is not None and self.fallback.provider == self.primary.provider:
            raise ValueError("fallback must use a different provider than primary")
        return self


class RoutingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: dict[NonEmptyString, ModelRoute] = Field(min_length=1)


class AppConfig(BaseModel):
    providers: ProvidersConfig
    routing: RoutingConfig

    @model_validator(mode="after")
    def validate_provider_references(self) -> "AppConfig":
        configured = self.providers.providers
        for alias, route in self.routing.models.items():
            for target in (route.primary, route.fallback):
                if target is not None and target.provider not in configured:
                    raise ValueError(
                        f"Model alias '{alias}' references undefined provider "
                        f"'{target.provider}'"
                    )
        return self


def _load_yaml(path: str | Path, label: str) -> object:
    config_path = Path(path)
    if not config_path.is_absolute():
        config_path = PROJECT_ROOT / config_path
    try:
        with config_path.open(encoding="utf-8") as file:
            data = yaml.safe_load(file)
    except FileNotFoundError as exc:
        raise ValueError(f"{label} configuration file not found: {config_path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {label} configuration '{config_path}': {exc}") from exc
    if not isinstance(data, dict) or not data:
        raise ValueError(f"{label} configuration '{config_path}' must contain a non-empty YAML mapping")
    return data


def load_provider_config(path: str | Path | None = None) -> ProvidersConfig:
    data = _load_yaml(path or DEFAULT_PROVIDERS_PATH, "Provider")
    return ProvidersConfig.model_validate(data)


def load_routing_config(path: str | Path | None = None) -> RoutingConfig:
    data = _load_yaml(path or DEFAULT_ROUTING_PATH, "Routing")
    return RoutingConfig.model_validate(data)


def load_app_config(
    providers_path: str | Path | None = None,
    routing_path: str | Path | None = None,
) -> AppConfig:
    return AppConfig(
        providers=load_provider_config(providers_path),
        routing=load_routing_config(routing_path),
    )
