"""Standalone worker process entrypoint for container deployments."""

import asyncio
import signal

from app.config import get_settings
from app.observability.logging import configure_logging
from app.workers.runner import build_worker


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signal_name, stop_event.set)
    await build_worker().run_forever(stop_event)


if __name__ == "__main__":
    asyncio.run(main())
