"""Independent background reads. Only the main thread updates the snapshots."""
from queue import Empty, Queue
from threading import Thread

from providers.model import Reading

INTERVAL = 60
SLOW_AFTER = 5


def read_source(name, reader):
    try:
        return reader()
    except Exception:
        # A provider error may contain a local path or sensitive data.
        return Reading(note='Source unavailable. Refresh its official app.', provider=name)


class Refresh:
    def __init__(self, sources, *, interval=INTERVAL):
        self.interval = interval
        self.sources = sources
        self.readings = {name: Reading(note='Reading local usage…', provider=name)
                         for name in sources}
        self.pending = {}
        self.results = Queue()
        self.next_due = 0
        self.last_tick = None

    def request(self, now):
        """Skip active readers, including a stalled reader, until they finish."""
        self.next_due = now + self.interval
        for name, reader in self.sources.items():
            self.request_one(name, reader, now)

    def request_one(self, name, reader, now):
        if name in self.pending:
            return False
        self.pending[name] = now
        Thread(target=self._read, args=(name, reader), daemon=True).start()
        return True

    def _read(self, name, reader):
        self.results.put((name, read_source(name, reader)))

    def advance(self, now):
        # A long gap or a backwards clock jump warrants one immediate reread.
        resumed = self.last_tick is not None and not 0 <= now - self.last_tick <= SLOW_AFTER
        self.last_tick = now
        completed = []
        while True:
            try:
                name, reading = self.results.get_nowait()
            except Empty:
                break
            self.readings[name] = reading
            del self.pending[name]
            completed.append(reading)
        if now >= self.next_due or resumed:
            self.request(now)
        return completed

    def slow_sources(self, now):
        return {name for name, start in self.pending.items() if now - start >= SLOW_AFTER}
