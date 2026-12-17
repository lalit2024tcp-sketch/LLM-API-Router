"""Shared manual smoke-test runner for integrated provider adapters."""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.providers.factory import create_adapter


async def run(provider: str, model: str, *, max_tokens: int = 512, temperature: float | None = 0.7) -> None:
    started = time.perf_counter()
    adapter = None
    print(f"Provider: {provider}\nModel: {model}")
    try:
        adapter = create_adapter(provider, model)
        result = await adapter.complete(
            [{"role": "user", "content": "Reply with exactly: ModelSwitch provider check successful."}],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        elapsed = time.perf_counter() - started
        if not result.content.strip():
            print(f"Elapsed: {elapsed:.2f}s\nFailure: empty assistant content", file=sys.stderr)
            raise SystemExit(1)
        print(f"Elapsed: {elapsed:.2f}s\nResponse: {result.content}")
    except Exception as exc:
        print(f"Elapsed: {time.perf_counter() - started:.2f}s\nProvider smoke test failed ({type(exc).__name__}): {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        if adapter is not None:
            await adapter.aclose()


def main(provider: str, model: str, *, max_tokens: int = 512, temperature: float | None = 0.7) -> None:
    asyncio.run(run(provider, model, max_tokens=max_tokens, temperature=temperature))
