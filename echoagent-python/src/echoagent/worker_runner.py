"""Standalone consumers. Run with python -m echoagent.worker_runner."""

import asyncio
import signal
from contextlib import suppress

from .config import Settings
from .service import Service


async def serve(settings, stop):
    if settings.process_role != "worker":
        raise ValueError("Set ECHO_PROCESS_ROLE=worker for the independent worker")
    svc = Service(settings)
    try:
        await svc.start()
        await stop.wait()
    finally:
        await svc.close()


async def run():
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    await serve(Settings.env(), stop)


def main():
    with suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
