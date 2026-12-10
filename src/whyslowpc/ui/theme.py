"""The shared terminal design system.

One definition of every semantic colour, so no screen invents its own and no
module writes a raw ANSI escape. See notes/ui.md, "Design system".

The names are semantic, not chromatic: callers ask for ``warning``, never for
"yellow". That is what lets NO_COLOR, a dumb terminal and a future palette
change all work without touching a single screen.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Final, Literal

from rich.console import Console
from rich.theme import Theme

#: The eight tokens of notes/ui-redesign, section 5. Every colour in the
#: application is one of these, and nothing outside this module writes a hex.
BACKGROUND: Final = "#0D1117"
BORDER: Final = "#30363D"
PRIMARY: Final = "#5EEAD4"
HEALTHY: Final = "#4ADE80"
WARNING: Final = "#EAB308"
CRITICAL: Final = "#F87171"
AI: Final = "#A78BFA"
MUTED: Final = "#8B949E"

PALETTE: Final[dict[str, str]] = {
    "background": BACKGROUND,
    "border": BORDER,
    "primary": PRIMARY,
    "healthy": HEALTHY,
    "warning": WARNING,
    "critical": CRITICAL,
    "ai": AI,
    "muted": MUTED,
}

#: The word shown beside a colour, so severity is never carried by colour
#: alone. Section 5.1 requires this, and it is also what makes the screen
#: readable under NO_COLOR, on a light terminal, and to anyone who cannot
#: distinguish the green from the yellow.
STATUS_LABEL: Final[dict[str, str]] = {
    "healthy": "OK",
    "warning": "WARNING",
    "critical": "CRITICAL",
    "not_checked": "NOT CHECKED",
    "failed": "FAILED",
    "ai": "AI HYPOTHESIS",
    "info": "INFO",
}

#: Every state a screen may report. ``not_checked`` and ``failed`` are distinct
#: on purpose: "we could not measure this here" and "the probe broke" call for
#: different user action, and neither of them is "healthy".
Status = Literal["healthy", "warning", "critical", "not_checked", "failed", "ai", "info"]

#: Concrete styles, not Rich theme names. Textual renders Rich renderables
#: with its own console, which has no knowledge of RICH_THEME, so a style of
#: "muted" raises MissingStyle at layout time and takes the dashboard down.
#: Every renderer therefore emits a real colour.
STYLE: Final[dict[str, str]] = {
    "heading": f"bold {PRIMARY}",
    "primary": f"bold {PRIMARY}",
    "muted": MUTED,
    "healthy": HEALTHY,
    "warning": WARNING,
    "critical": f"bold {CRITICAL}",
    "ai": AI,
}

_STATUS_STYLE: Final[dict[str, str]] = {
    "healthy": "healthy",
    "warning": "warning",
    "critical": "critical",
    "not_checked": "muted",
    "failed": "critical",
    "ai": "ai",
    "info": "muted",
}

RICH_THEME: Final = Theme({
    "primary": f"bold {PRIMARY}",
    "heading": f"bold {PRIMARY}",
    "command": PRIMARY,
    "healthy": HEALTHY,
    "warning": WARNING,
    "critical": f"bold {CRITICAL}",
    "ai": AI,
    "muted": MUTED,
    "bar.healthy": HEALTHY,
    "bar.warning": WARNING,
    "bar.critical": CRITICAL,
    "bar.unknown": MUTED,
})


def color_enabled() -> bool:
    """Honour NO_COLOR, per https://no-color.org: any non-empty value disables colour."""
    return not os.environ.get("NO_COLOR")


def build_console(**kwargs: object) -> Console:
    """The one way to make a Console. Never construct one directly in a screen."""
    return Console(theme=RICH_THEME, no_color=not color_enabled(), **kwargs)  # type: ignore[arg-type]


def label_for(status: Status) -> str:
    """The text label for a status, e.g. ``NOT CHECKED``.

    Pair this with ``style_for`` everywhere. A red bar with no word beside it
    is invisible to a colour-blind reader and vanishes entirely under
    NO_COLOR, which would turn a critical finding into an unremarkable line.
    """
    return STATUS_LABEL[status]


def style_for(status: Status) -> str:
    """Semantic status -> a concrete style string usable by Rich and Textual."""
    return STYLE[_STATUS_STYLE[status]]


@dataclass(frozen=True)
class Gauge:
    """One metric bar. ``value`` is None when the metric was not measured.

    A gauge with value None renders "not checked", never 0%. Turning absent
    data into a zero is how a diagnostic tool reports a broken probe as a
    healthy computer, which is the defect this whole project exists to fix.
    """

    label: str
    value: float | None
    reason: str | None = None
    warning_at: float = 75.0
    critical_at: float = 90.0
    #: A real measurement that is not a percentage, e.g. "5.6G used" for swap,
    #: where the total needed to form a percentage is not collected. Shown
    #: instead of a reading; never used to fake a bar.
    display: str | None = None

    @property
    def status(self) -> Status:
        if self.value is None:
            return "not_checked"
        if self.value >= self.critical_at:
            return "critical"
        if self.value >= self.warning_at:
            return "warning"
        return "healthy"

    def render_text(self, width: int = 24) -> tuple[str, str, str]:
        """Return (label, bar, reading) as plain strings, for Rich or plain output."""
        if self.value is None:
            return self.label, "─" * width, self.display or "not checked"
        filled = max(0, min(width, round(width * self.value / 100.0)))
        return self.label, "█" * filled + "░" * (width - filled), f"{self.value:.0f}%"


def textual_theme() -> object:
    """The same palette as a Textual theme.

    Textual colours its own chrome -- the tab underline, the footer keys, the
    table cursor -- from a theme, not from a widget's CSS. Without this the
    dashboard rendered its content in the project palette while Textual drew a
    blue underline and orange footer keys around it, which is two design
    systems on one screen. Built here so there is still exactly one definition
    of every colour.
    """
    from textual.theme import Theme as TextualTheme

    return TextualTheme(
        name="whyslowpc",
        primary=PRIMARY,
        secondary=AI,
        accent=PRIMARY,
        warning=WARNING,
        error=CRITICAL,
        success=HEALTHY,
        background=BACKGROUND,
        surface=BACKGROUND,
        panel=BACKGROUND,
        dark=True,
        variables={
            "footer-key-foreground": PRIMARY,
            "footer-description-foreground": MUTED,
            "block-cursor-background": PRIMARY,
            "block-cursor-foreground": BACKGROUND,
        },
    )
