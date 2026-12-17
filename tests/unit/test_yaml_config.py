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
        "providers:\n  groq:\n    kind: groq\n    api_key_env: GROQ_API_KEY\n",
    )
    assert "groq" in load_provider_config(path).providers


def test_valid_routing_configuration_loads(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: groq\n      model: model-id\n",
    )
    assert "fast" in load_routing_config(path).models


@pytest.mark.parametrize(
    "content",
    [
        "models: {}\n",
        "models:\n  fast:\n    primary:\n      provider: groq\n",
        "models:\n  fast:\n    primary:\n      provider: ''\n      model: model-id\n",
        "models:\n  fast:\n    primary:\n      provider: groq\n      model: model-id\n    fallback: {}\n",
    ],
    ids=["empty-models", "missing-model-id", "empty-provider", "malformed-fallback"],
)
def test_incomplete_or_empty_routing_entries_are_rejected(tmp_path: Path, content: str) -> None:
    path = write_yaml(tmp_path / "routing.yaml", content)
    with pytest.raises(ValidationError):
        load_routing_config(path)


def test_missing_file_raises_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="configuration file not found"):
        load_provider_config(tmp_path / "missing.yaml")


@pytest.mark.parametrize("content", ["", "providers: [unterminated"])
def test_empty_or_invalid_yaml_raises_clear_error(tmp_path: Path, content: str) -> None:
    path = write_yaml(tmp_path / "bad.yaml", content)
    with pytest.raises(ValueError, match="configuration"):
        load_provider_config(path)


def test_missing_provider_fields_rejected(tmp_path: Path) -> None:
    path = write_yaml(tmp_path / "providers.yaml", "providers:\n  groq:\n    kind: groq\n")
    with pytest.raises(ValidationError):
        load_provider_config(path)


def test_invalid_base_url_rejected(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "providers.yaml",
        "providers:\n  groq:\n    kind: openai_compatible\n    base_url: ftp://example.com\n    api_key_env: GROQ_KEY\n",
    )
    with pytest.raises(ValidationError, match="HTTP or HTTPS"):
        load_provider_config(path)


def test_undefined_provider_reference_rejected(tmp_path: Path) -> None:
    providers = write_yaml(
        tmp_path / "providers.yaml",
        "providers:\n  groq:\n    kind: groq\n    api_key_env: GROQ_KEY\n",
    )
    routing = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: missing\n      model: model-id\n",
    )
    with pytest.raises(ValidationError, match="undefined provider"):
        load_app_config(providers, routing)


def test_missing_primary_route_rejected(tmp_path: Path) -> None:
    path = write_yaml(tmp_path / "routing.yaml", "models:\n  fast: {}\n")
    with pytest.raises(ValidationError):
        load_routing_config(path)


def test_primary_only_route_is_accepted(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: groq\n      model: model-id\n",
    )
    assert load_routing_config(path).models["fast"].primary.model == "model-id"


def test_primary_and_fallback_route_is_accepted(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: groq\n      model: g-model\n"
        "    fallback:\n      provider: nvidia\n      model: n-model\n",
    )
    route = load_routing_config(path).models["fast"]
    assert route.primary.model == "g-model"
    assert route.fallback is not None and route.fallback.model == "n-model"


def test_same_provider_fallback_is_rejected(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "routing.yaml",
        "models:\n  fast:\n    primary:\n      provider: groq\n      model: first\n"
        "    fallback:\n      provider: groq\n      model: second\n",
    )
    with pytest.raises(ValidationError, match="different provider"):
        load_routing_config(path)


def test_default_paths_are_project_root_relative_after_cwd_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    config = load_app_config()
    assert set(config.providers.providers) == {"gemini", "groq", "nvidia"}
    assert set(config.routing.models) == {"fast", "balanced", "reasoning"}
    assert {
        alias: (
            route.primary.provider,
            route.primary.model,
            (route.fallback.provider, route.fallback.model) if route.fallback else None,
        )
        for alias, route in config.routing.models.items()
    } == {
        "fast": ("groq", "openai/gpt-oss-120b", ("nvidia", "minimaxai/minimax-m3.1-flash")),
        "balanced": ("gemini", "gemini-3.8-flash", ("nvidia", "qwen/qwen4-35b-a3b")),
        "reasoning": ("nvidia", "qwen/qwen4-35b-a3b", ("groq", "openai/gpt-oss-120b")),
    }
