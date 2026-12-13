"""The navigation contract shared by every dashboard tab.

This module exists so the dashboard's screens can be built independently
without colliding. It defines three things and nothing else:

* ``TABS`` -- the tab registry. Order here is the order on the menu bar and
  the order of the number keys, so adding a screen never means editing the
  dashboard's bindings by hand.
* ``Selection`` -- the only way a screen may refer to a process the user
  picked.
* ``AskRequest`` -- the only shape an AI question may take.

``Selection`` is deliberately a closed dataclass with no PID, no path, no
command line and no username field. notes/ui.md forbids those in any screen,
log, prompt or AI context, and a structural ban is worth more than a review
comment: a screen that wanted to send a PID to a provider would have to change
this file to do it, which is a visible change to a shared contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from whyslowpc.ui.safe import process_label, safe_name


@dataclass(frozen=True)
class TabSpec:
    """One screen in the dashboard."""

    id: str
    label: str
    key: str


#: The menu bar, left to right. Keys 1..5 jump straight to a tab.
#:
#: ``diagnostics`` replaces the old ``limits`` tab rather than sitting beside
#: it. The limits information did not go away -- a rule that could not run is
#: exactly the "coverage" the Diagnostics screen reports -- but a screen named
#: LIMITS invited being read as a footnote, when an unrunnable rule is a
#: first-class diagnostic result. See notes/ui-redesign, section 3.3.
TABS: Final[tuple[TabSpec, ...]] = (
    TabSpec("overview", "OVERVIEW", "1"),
    TabSpec("processes", "PROCESSES", "2"),
    TabSpec("diagnostics", "DIAGNOSTICS", "3"),
    TabSpec("history", "HISTORY", "4"),
    TabSpec("ask", "ASK AI", "5"),
)

TAB_IDS: Final[tuple[str, ...]] = tuple(tab.id for tab in TABS)


@dataclass(frozen=True)
class Selection:
    """A process the user clicked, in already-sanitised display form.

    Constructed only from a view-model row, which has itself already been
    through ``safe.safe_name``. ``name`` is re-sanitised here anyway: this type
    is the boundary an AI prompt is built from, and a boundary that trusts its
    caller is not a boundary.
    """

    rank: int
    name: str
    cpu_pct: float | None = None
    ram_gb: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", safe_name(self.name))

    @property
    def label(self) -> str:
        """``process #3``. The only permitted identifier. Never a PID."""
        return process_label(self.rank - 1)

    def evidence(self) -> str:
        """The measured facts about this process, as one printable line.

        Anchored to the moment of selection. A Selection is a frozen copy,
        while the dashboard behind it refreshes every two seconds, so these
        numbers go stale the instant they are taken. Without the anchor a
        reader -- or a provider answering "why is this busy?" -- would take a
        figure from a minute ago as the current one.
        """
        cpu = f"{self.cpu_pct:.1f}% CPU" if isinstance(self.cpu_pct, (int, float)) else "CPU not measured"
        ram = f"{self.ram_gb:.1f} GB RAM" if isinstance(self.ram_gb, (int, float)) else "RAM not measured"
        return f"{self.name} ({self.label}) — {cpu}, {ram}, when it was selected"


@dataclass(frozen=True)
class AskRequest:
    """A question about one process, or about the machine when ``about`` is None.

    ``question`` is the user's own words and is passed through untouched;
    ``about`` carries the only process data a provider may ever see.
    """

    question: str
    about: Selection | None = None
    # A fixed period is the only retained-history selector an ASK request can
    # carry. The handler reopens the local store itself; no raw row, path, PID
    # or process field can be smuggled through this UI contract.
    history_range: Literal["last_24_hours"] | None = None


def tab_for_key(key: str) -> str | None:
    """The tab id a number key selects, or None if the key is not bound."""
    for tab in TABS:
        if tab.key == key:
            return tab.id
    return None
