from pathlib import Path
import re
from typing import Annotated
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROVIDERS_PATH = PROJECT_ROOT / "config" / "providers.yaml"
DEFAULT_ROUTING_PATH = PROJECT_ROOT / "config" / "routing.yaml"
NonEmptyString = Annotated[str, Field(min_length=1)]


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: NonEmptyString
    api_key_env: NonEmptyString

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url must be a valid HTTP or HTTPS URL")
        return value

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
            targets = [route.primary]
            if route.fallback is not None:
                targets.append(route.fallback)
            for target in targets:
                if target.provider not in configured:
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
