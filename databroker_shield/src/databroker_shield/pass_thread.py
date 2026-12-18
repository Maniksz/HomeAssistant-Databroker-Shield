"""One daemon thread that runs passes: one now, then at each wake or when the pass is due.

The publisher and the sender share it, so both stop the same way: ``stop`` sets the
flag, wakes the thread and waits at most ``join_seconds`` for the current pass.
"""

import threading
from collections.abc import Callable


class PassThread:  # pragma: no mutate block
    """Calls ``run_pass`` in a loop; its result is how many seconds to sleep unless woken."""

    def __init__(self, name: str, run_pass: Callable[[], float], *, join_seconds: float) -> None:
        self._run_pass = run_pass
        self._join_seconds = join_seconds
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        """End the thread after its current pass; a pass stuck longer than that is left behind."""
        self._stopping.set()
        self._wake.set()
        self._thread.join(self._join_seconds)

    def _run(self) -> None:
        while not self._stopping.is_set():
            wait = self._run_pass()
            self._wake.wait(wait)
            self._wake.clear()
