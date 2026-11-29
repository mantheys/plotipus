"""State of a Python API call (:mod:`plotipus.api`) shared with the drawing code.

The command line never sets it: :func:`current` is then None and every kind
loads, draws, saves and closes exactly as before.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Mapping, Optional

if TYPE_CHECKING:
    import pandas as pd
    from matplotlib.figure import Figure


@dataclass
class TableText:
    """One table of the table kind: the frame and its LaTeX, HTML and Markdown."""

    frame: "pd.DataFrame"
    latex: str
    html: str
    markdown: str


@dataclass
class Capture:
    """``frames`` replaces the file lookup of --datafile entries; every figure
    reaching :func:`plotipus.io.save_figure_to_paths` is appended to
    ``figures`` (laid out, as when saved), every table to ``tables``, and
    files are written only when ``save``."""

    save: bool = False
    frames: Optional[Mapping[str, "pd.DataFrame"]] = None
    figures: list["Figure"] = field(default_factory=list)
    tables: list[TableText] = field(default_factory=list)
    paths: list[Path] = field(default_factory=list)


_current: ContextVar[Optional[Capture]] = ContextVar("plotipus_capture", default=None)


def current() -> Optional[Capture]:
    return _current.get()
