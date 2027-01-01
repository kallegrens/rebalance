"""Persistent monitor state (notification dedup, ATH, timing rules)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_ENV_STATE_FILE = "REBALANCE_STATE_FILE"
_ENV_NOTIFY_COOLDOWN_HOURS = "REBALANCE_NOTIFY_COOLDOWN_HOURS"
_DEFAULT_COOLDOWN_HOURS = 24.0


def state_path() -> Path:
    configured = (os.environ.get(_ENV_STATE_FILE) or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".cache" / "rebalance" / "state.json"


def load_state(path: Path | None = None) -> dict[str, Any]:
    target = path or state_path()
    try:
        with target.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(state: dict[str, Any], path: Path | None = None) -> None:
    target = path or state_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        tmp.replace(target)
    except OSError:
        # State persistence is best-effort; monitoring must still work read-only.
        pass


def trigger_signature(triggers: Iterable[Any]) -> str:
    parts = sorted(
        f"{getattr(t, 'ticker', '?')}:{getattr(t, 'direction', '?')}" for t in triggers
    )
    return "|".join(parts)


def cooldown_seconds() -> float:
    raw = (os.environ.get(_ENV_NOTIFY_COOLDOWN_HOURS) or "").strip()
    try:
        hours = float(raw) if raw else _DEFAULT_COOLDOWN_HOURS
    except ValueError:
        hours = _DEFAULT_COOLDOWN_HOURS
    return max(0.0, hours * 3600.0)


def should_notify_trigger(
    triggers: Iterable[Any],
    *,
    now: float | None = None,
    path: Path | None = None,
) -> bool:
    """Return True when a trigger notification should be sent.

    The same trigger signature is suppressed for the cooldown period.  A
    changed trigger set notifies immediately.
    """
    triggers = list(triggers)
    if not triggers:
        state = load_state(path)
        if state.get("trigger_notification"):
            state["trigger_notification"] = None
            save_state(state, path)
        return False

    signature = trigger_signature(triggers)
    current = time.time() if now is None else now
    state = load_state(path)
    last = state.get("trigger_notification") or {}
    if (
        last.get("signature") == signature
        and current - float(last.get("notified_at", 0.0)) < cooldown_seconds()
    ):
        return False

    state["trigger_notification"] = {
        "signature": signature,
        "notified_at": current,
    }
    save_state(state, path)
    return True
