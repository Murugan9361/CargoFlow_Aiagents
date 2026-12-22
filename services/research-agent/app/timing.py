"""Timing logs: one line for every slow-able call, so a slow run can be explained from its log alone.

    timing step=searxng.query ms=5120 n=18 ok=True query='colleges Chennai contact'

`step` names the call, `ms` is how long it took, `n` how many things it returned, `ok` whether it worked and
`error` why not. Nothing secret is ever logged here: only step names, durations, counts, domains and queries.
"""

import logging
import time
from types import TracebackType

log = logging.getLogger("timing")


class timed:  # noqa: N801 - used like a function: `with timed("x", k=v) as t:`
    def __init__(self, step: str, **fields: object) -> None:
        self.step, self.fields = step, fields
        self.n: int | None = None
        self.error: str | None = None
        self.started = 0.0

    def __enter__(self) -> "timed":
        self.started = time.monotonic()
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, _tb: TracebackType | None) -> None:
        ms = round((time.monotonic() - self.started) * 1000)
        error = self.error or (f"{kind.__name__}: {str(exc)[:120]}" if kind else None)
        extra = " ".join(f"{k}={v!r}" for k, v in self.fields.items())
        log.info("timing step=%s ms=%d n=%s ok=%s %s%s", self.step, ms, self.n, error is None, extra,
                 f" error={error!r}" if error else "")
