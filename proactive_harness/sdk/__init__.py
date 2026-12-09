"""Watcher SDK: declare watchers, describe what you found, and let the harness decide who hears about it and how.

    from proactive_harness.sdk import watcher, Finding, money, short, day, why, T, unconfirmed, stamp, as_of_text

See runtime.py for the watcher contract (Python or any executable) and findings.py for what a Finding carries.
"""
from .findings import (Finding, OPEN, Stale, anchor, as_dt, as_of_text, day, emit, fresh_start, load_state, money,  # noqa: F401
                       open_entities, recent, rupees, save_state, short, skip, stamp, T, type_prefix, typed,
                       unconfirmed, watch_from, why, with_type)
from .judge import judge  # noqa: F401
from .runtime import Context, run_spec, run_watchers, specs, watcher  # noqa: F401
