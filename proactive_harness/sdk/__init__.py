"""Watcher SDK: declare watchers, describe what you found, and let the harness decide who hears about it and how.

    from proactive_harness.sdk import watcher, Finding, money, short, day, why, T, unconfirmed

See runtime.py for the watcher contract (Python or any executable) and findings.py for what a Finding carries.
"""
from .findings import (Finding, OPEN, Stale, as_dt, day, emit, fresh_start, load_state, money, open_entities, recent,  # noqa: F401
                       rupees, save_state, short, skip, T, unconfirmed, watch_from, why)
from .judge import judge  # noqa: F401
from .runtime import Context, run_spec, run_watchers, specs, watcher  # noqa: F401
