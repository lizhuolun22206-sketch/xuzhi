import sys
"""Choose pending parse tasks using the current shared library order."""
from concurrent.futures import Future
import threading


class LibraryPriorityPool:
    def __init__(self, max_workers, priorities, group):
        self._priorities = priorities
        self._group = group
        self._condition = threading.Condition()
        self._pending = []
        self._sequence = 0
        for _ in range(max_workers):
            threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, function, job):
        future = Future()
        with self._condition:
            self._sequence += 1
            self._pending.append((future, function, job, self._group(job), self._sequence))
            self._condition.notify()
        return future

    def _worker(self):
        while True:
            with self._condition:
                self._condition.wait_for(lambda: bool(self._pending))
                self._pending = [entry for entry in self._pending if not entry[0].cancelled()]
                if not self._pending:
                    continue
                order = self._priorities()
                at = min(range(len(self._pending)), key=lambda i: (
                    order.get(self._pending[i][3], len(order)), self._pending[i][4]))
                future, function, job, _, _ = self._pending.pop(at)
                if not future.set_running_or_notify_cancel():
                    continue
            try:
                future.set_result(function(job))
            except BaseException as exc:
                future.set_exception(exc)
