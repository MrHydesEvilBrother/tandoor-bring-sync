"""A worker-only deadline and shared request budget for one connection visit."""
from bisect import bisect_right
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import time


class WorkLimit(RuntimeError):
    """A worker visit exhausted its time or request allowance."""


@dataclass
class VisitProgress:
    """Scheduling hints only. Every visit still reads fresh synchronization evidence."""
    next_phase: str = 'pending'
    cursors: dict[str, int] = field(default_factory=dict)

    def items(self, phase, keys):
        ordered = sorted(map(int, keys))
        start = bisect_right(ordered, self.cursors.get(phase, 0))
        for index, key in enumerate(ordered[start:] + ordered[:start]):
            if index == 0:
                # A single slow first item must not monopolize the next visit.
                self.cursors[phase] = key
            yield str(key)
            # Retry a later interrupted item with a fresh budget next visit.
            self.cursors[phase] = key


@dataclass
class WorkBudget:
    deadline: float
    requests_left: int
    progress: VisitProgress | None = None

    def check_time(self):
        if time.monotonic() >= self.deadline:
            raise WorkLimit('Worker deadline reached')


current_budget = ContextVar('worker_visit_budget', default=None)


@contextmanager
def visit_budget(deadline, requests, *, progress=None):
    token = current_budget.set(WorkBudget(deadline, requests, progress))
    try:
        yield
    finally:
        current_budget.reset(token)


def checkpoint(*, requests=1):
    budget = current_budget.get()
    if budget is not None:
        budget.check_time()
        if budget.requests_left < requests:
            raise WorkLimit('Worker request limit reached')


def charge_request():
    checkpoint()
    budget = current_budget.get()
    if budget is not None:
        budget.requests_left -= 1
