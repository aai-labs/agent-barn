import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from injector import singleton

from api.infrastructure.public_http import preferred_address, public_addresses

LOOKUP_THREADS = 64
LOOKUPS_PER_AGENT = 8
LOOKUP_SECONDS = 10


@singleton
class AddressLookups:
    """Finds the address to connect to, so that one Agent's slow names do not hold up the others."""

    def __init__(self) -> None:
        self._threads = ThreadPoolExecutor(LOOKUP_THREADS, thread_name_prefix="egress-lookup")
        self._places: dict[UUID, asyncio.Semaphore] = {}

    async def find(self, agent_id: UUID, host: str, port: int) -> str:
        """The checked public address of `host`, or an error when it is private, unknown or takes too long.

        A lookup cannot be cancelled, so one that takes too long keeps the Agent's place until it ends.
        """
        places = self._places.setdefault(agent_id, asyncio.Semaphore(LOOKUPS_PER_AGENT))
        await places.acquire()
        lookup = asyncio.get_running_loop().run_in_executor(self._threads, _public_address, host, port)

        def ended(done: asyncio.Future[str]) -> None:
            places.release()
            if not done.cancelled():
                done.exception()

        lookup.add_done_callback(ended)
        await asyncio.wait({lookup}, timeout=LOOKUP_SECONDS)
        if not lookup.done():
            raise TimeoutError
        return lookup.result()

    def close(self) -> None:
        self._threads.shutdown(wait=False, cancel_futures=True)


def _public_address(host: str, port: int) -> str:
    return preferred_address(public_addresses(host, port))
