"""Suite-wide safety net: tests must never touch the user's real data folder.

`whyslowpc scan` now records into the history database, and `cli._remember`
resolves that database through `store.data_path()`. Any test exercising the
scan path therefore wrote fixture measurements -- a fabricated Tuesday with a
critical memory_pressure finding -- straight into the real
`~/Library/Application Support/whyslowpc/history.sqlite3`. It was caught by
running `whyslowpc history` by hand and seeing a slowdown that never happened.

An individual test remembering to redirect the path is not a fix: the next
test to call a scan would reintroduce it silently, and the damage lands
outside the repository where nothing would flag it. This is autouse so the
default is safe and opting out has to be deliberate.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_history(tmp_path, monkeypatch):
    """Point the history database somewhere disposable, for every test."""
    monkeypatch.setattr("whyslowpc.store.data_path",
                        lambda: tmp_path / "history.sqlite3")
