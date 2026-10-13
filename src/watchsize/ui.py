"""Live per-brand progress bars for interactive runs (rich). Falls back to plain log lines
when output isn't a terminal (e.g. the launchd job writing to a log file)."""
from __future__ import annotations

import sys

from .pipeline import Progress


def use_live(force_plain: bool = False) -> bool:
    if force_plain or not sys.stdout.isatty():
        return False
    try:
        import rich  # noqa: F401
    except ImportError:
        return False
    return True


class LiveProgress(Progress):
    """One bar per brand: name, spinner, bar, done/total, status, time left. Redraws 4x a second."""

    live = True

    def __init__(self, brands):
        super().__init__()
        from rich.console import Console
        from rich.progress import (BarColumn, MofNCompleteColumn, Progress as RichProgress,
                                   SpinnerColumn, TextColumn, TimeRemainingColumn)

        self.console = Console()
        self._rp = RichProgress(
            TextColumn("[bold]{task.fields[brand]:<17}"),
            SpinnerColumn(finished_text="[green]✓"),
            BarColumn(bar_width=32),
            MofNCompleteColumn(),
            TimeRemainingColumn(compact=True),
            TextColumn("{task.fields[status]}"),
            console=self.console,
            refresh_per_second=4,
            transient=False,
        )
        self._names = {b.slug: b.name for b in brands}
        self._tasks = {b.slug: self._rp.add_task("", total=None, brand=b.name, status="[dim]waiting")
                       for b in brands}

    # context manager: start/stop the live display
    def __enter__(self):
        self._rp.start()
        return self

    def __exit__(self, *exc):
        self._rp.stop()

    def print(self, line: str) -> None:
        """Print a log line above the bars."""
        self.console.print(line, markup=False, highlight=False, soft_wrap=True)

    # Progress hooks
    def set(self, slug, phase, done=0, total=None):
        super().set(slug, phase, done, total)
        t = self._tasks.get(slug)
        if t is None:
            return
        status = {"starting": "[dim]starting", "discovery": "[cyan]discovering",
                  "fetching": "[blue]fetching"}.get(phase, phase)
        # reset() replaces the custom fields, so pass the brand name along again
        self._rp.reset(t, total=total, completed=done, brand=self._names[slug], status=status)

    def step(self, slug, n=1):
        super().step(slug, n)
        t = self._tasks.get(slug)
        if t is None:
            return
        with self._lock:
            st = self._s.get(slug, {})
            phase, done = st.get("phase"), st.get("done", 0)
        if phase == "discovery":
            self._rp.update(t, completed=done, status=f"[cyan]discovering · {done} listing page{'s' if done != 1 else ''}")
        else:
            self._rp.advance(t, n)

    def finish(self, slug, outcome, summary, processed=0):
        super().finish(slug, outcome, summary, processed)
        t = self._tasks.get(slug)
        if t is None:
            return
        n = max(processed, 1)
        colour = "green" if outcome == "done" else "red" if outcome.startswith("error") or outcome == "blocked" else "yellow"
        label = "done" if outcome == "done" else outcome.split(":")[0]
        self._rp.update(t, total=n, completed=n if outcome == "done" else processed,
                        status=f"[{colour}]{label}[/] · {summary}")
