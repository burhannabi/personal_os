"""Standalone CLI worker for draining transactional outbox indexing events."""

import argparse
import asyncio

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory
from app.core.logging import configure_logging
from app.ingestion.indexer import drain_outbox


async def _run(*, once: bool, poll_interval: float) -> None:
    settings = get_settings()
    configure_logging(
        log_level=settings.log_level,
        json_logs=settings.environment in {"staging", "production"},
    )
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    try:
        while True:
            await drain_outbox(session_factory=session_factory, settings=settings)
            if once:
                break
            await asyncio.sleep(poll_interval)
    finally:
        await engine.dispose()


def main() -> None:
    """CLI entrypoint for out-of-process ingestion workers."""
    parser = argparse.ArgumentParser(description="Personal AI OS outbox indexing worker")
    parser.add_argument("--once", action="store_true", help="Drain due events and exit")
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=2.0,
        help="Polling interval in seconds when running continuously",
    )
    args = parser.parse_args()
    asyncio.run(_run(once=args.once, poll_interval=args.poll_interval))


if __name__ == "__main__":
    main()
