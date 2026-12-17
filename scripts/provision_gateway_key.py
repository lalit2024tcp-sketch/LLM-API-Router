"""Provision a local ModelSwitch gateway key and reveal it once."""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.database import async_session_factory, close_db, init_db
from app.services.api_keys import provision_gateway_api_key


async def provision(name: str, aliases: list[str]) -> None:
    try:
        await init_db()
        async with async_session_factory() as session:
            result = await provision_gateway_api_key(
                session,
                name=name,
                permitted_model_aliases=aliases,
            )
        print(f"Name: {result.name}")
        print(f"Prefix: {result.prefix}")
        print(f"Permitted model aliases: {', '.join(result.permitted_model_aliases)}")
        print("Gateway API key (shown once; store it securely):")
        print(result.api_key)
    finally:
        await close_db()


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision a ModelSwitch gateway API key")
    parser.add_argument("--name", required=True, help="Human-readable key label")
    parser.add_argument(
        "--models",
        nargs="+",
        required=True,
        help="Permitted model aliases from config/routing.yaml",
    )
    arguments = parser.parse_args()
    asyncio.run(provision(arguments.name, arguments.models))


if __name__ == "__main__":
    main()
