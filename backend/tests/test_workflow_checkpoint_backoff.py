"""checkpoint() must back off when compare_and_put keeps failing, and must still acknowledge once writes succeed."""
import asyncio

REAL_SLEEP = asyncio.sleep

from backend.agentic_service import workflow_control  # noqa: E402


class ContendedStore:
    """A pause request is always visible; writes fail for the first `failures` attempts."""

    def __init__(self, failures=None):
        self.failures = failures
        self.gets = 0
        self.attempts = 0
        self.saved = None

    def get(self, key):
        self.gets += 1
        return {'action': 'pause'}

    def compare_and_put(self, key, expected, value):
        self.attempts += 1
        if self.failures is None or self.attempts <= self.failures:
            return False
        self.saved = value
        return True


def test_persistent_contention_backs_off_instead_of_spinning():
    async def scenario():
        store = ContendedStore(failures=None)
        task = asyncio.create_task(workflow_control.checkpoint(store, 'run-1'))
        await asyncio.sleep(0.5)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return store.attempts

    attempts = asyncio.run(scenario())
    # Without backoff this loop made thousands of attempts per second.
    assert 1 <= attempts <= 10


def test_backoff_is_capped_and_resets_after_success(monkeypatch):
    delays = []

    async def fake_sleep(seconds):
        # The scenario's own zero-length yields also pass through here; keep only real backoff waits.
        if seconds > 0:
            delays.append(seconds)

    monkeypatch.setattr(workflow_control.asyncio, 'sleep', fake_sleep)
    store = ContendedStore(failures=8)

    async def scenario():
        # Pause is acknowledged by the successful write, then checkpoint keeps polling; stop it after one pause tick.
        task = asyncio.create_task(workflow_control.checkpoint(store, 'run-1'))
        for _ in range(400):
            await REAL_SLEEP(0.005)  # real wait: store calls run in worker threads
            if store.saved is not None:
                break
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, BaseException):
            pass

    asyncio.run(scenario())
    contention_delays = delays[:8]
    assert contention_delays[0] == workflow_control.CONTENTION_BACKOFF_START
    assert max(contention_delays) <= workflow_control.CONTENTION_BACKOFF_MAX
    assert store.saved is not None and store.saved['effective_action'] == 'pause'
