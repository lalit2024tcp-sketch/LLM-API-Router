from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.yaml_config import (
    load_app_config,
    load_provider_config,
    load_routing_config,
)


def write_yaml(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_valid_provider_configuration_loads(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "providers.yaml",
        "providers:\n  groq:\n    base_url: https://api.groq.com/openai/v1\n    api_key_env: GROQ_API_KEY\n",
    )
    assert "groq" in load_provider_config(path).providers


def test_valid_routing_configuration_loads(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: groq\n      model: model-id\n",
    )
    assert "fast" in load_routing_config(path).models


def test_missing_file_raises_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="configuration file not found"):
        load_provider_config(tmp_path / "missing.yaml")


@pytest.mark.parametrize("content", ["", "providers: [unterminated"])
def test_empty_or_invalid_yaml_raises_clear_error(tmp_path: Path, content: str) -> None:
    path = write_yaml(tmp_path / "bad.yaml", content)
    with pytest.raises(ValueError, match="configuration"):
        load_provider_config(path)


def test_missing_provider_fields_rejected(tmp_path: Path) -> None:
    path = write_yaml(tmp_path / "providers.yaml", "providers:\n  groq:\n    base_url: https://example.com\n")
    with pytest.raises(ValidationError):
        load_provider_config(path)


def test_invalid_base_url_rejected(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "providers.yaml",
        "providers:\n  groq:\n    base_url: ftp://example.com\n    api_key_env: GROQ_KEY\n",
    )
    with pytest.raises(ValidationError, match="HTTP or HTTPS"):
        load_provider_config(path)


def test_undefined_provider_reference_rejected(tmp_path: Path) -> None:
    providers = write_yaml(
        tmp_path / "providers.yaml",
        "providers:\n  groq:\n    base_url: https://example.com\n    api_key_env: GROQ_KEY\n",
    )
    routing = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: missing\n      model: model-id\n",
    )
    with pytest.raises(ValidationError, match="undefined provider"):
        load_app_config(providers, routing)


def test_missing_primary_route_rejected(tmp_path: Path) -> None:
    path = write_yaml(tmp_path / "routing.yaml", "models:\n  fast:\n    fallback: null\n")
    with pytest.raises(ValidationError):
        load_routing_config(path)


@pytest.mark.parametrize("fallback", ["", "    fallback: null\n"])
def test_missing_or_null_fallback_is_accepted(tmp_path: Path, fallback: str) -> None:
    path = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: groq\n      model: model-id\n" + fallback,
    )
    assert load_routing_config(path).models["fast"].fallback is None


def test_default_paths_are_project_root_relative_after_cwd_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    config = load_app_config()
    assert set(config.providers.providers) == {"gemini", "groq", "mistral", "huggingface"}
    assert set(config.routing.models) == {"fast", "balanced", "reasoning"}
