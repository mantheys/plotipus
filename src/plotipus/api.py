"""Keyword-argument Python API: one function per plot kind.

``plotipus.line(df, x="E", y="N", hue="Sample", lower="ratio")`` draws what
``plotipus line --datafile ... -x E -y N --hue Sample --lower ratio`` draws,
from an in-memory DataFrame, and returns the figure instead of saving it.

The keywords are read from the kind's command-line parser, so every option of
``plotipus <kind> --help`` is a keyword: ``--lower_rangey 0.5 1.5`` is
``lower_rangey=(0.5, 1.5)``, a flag such as ``--stacked`` is
``stacked=True``, a repeatable option such as ``--lower`` takes a list. An
option with several spellings takes any of them (``hue`` or ``iterable``).
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import io
import os
import re
import warnings
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence, Union

from . import _capture

if TYPE_CHECKING:
    import pandas as pd
    from matplotlib.figure import Figure

#: What a kind function takes as ``data``: a DataFrame, a dict of DataFrames
#: by name, or data files as ``--datafile`` reads them (a path or a name under
#: the project's data root), one or several.
Data = Union["pd.DataFrame", Mapping[str, "pd.DataFrame"], str, os.PathLike, Sequence[Union[str, os.PathLike]]]

# Options a kind function does not take as keywords: the data is its first
# argument and the figure is returned (show it with plt.show() or in Jupyter).
EXCLUDED = frozenset({"help", "datafile", "show"})

# The spelling a keyword is documented under, when an option has several
# (the parser's dest otherwise, e.g. "iterable" for --iterable/--hue).
PREFERRED = {
    "iterable": "hue",
    "comparable": "style",
    "variables": "facet",
    "iterable_mapping": "hue_mapping",
    "iterable_color_mapping": "hue_color_mapping",
}


class PlotipusError(RuntimeError):
    """A plot that could not be drawn (missing data or column, invalid option value)."""


class PlotipusWarning(UserWarning):
    """A warning plotipus printed while drawing (shown with ``quiet=True``)."""


@dataclass
class Plot:
    """The result of a kind function: the drawn figures and, with
    ``save=True``, the files written. Jupyter shows it as its figure(s)."""

    figures: list[Figure] = field(default_factory=list)
    paths: list[Path] = field(default_factory=list)

    @property
    def figure(self) -> Figure:
        """The figure, when the call drew exactly one (else ValueError: see ``figures``)."""
        if len(self.figures) != 1:
            raise ValueError(f"this call drew {len(self.figures)} figures; use .figures")
        return self.figures[0]

    def _repr_png_(self) -> Optional[bytes]:
        if len(self.figures) != 1:
            return None
        return _png(self.figures[0])

    def _repr_html_(self) -> Optional[str]:
        if len(self.figures) < 2:
            return None
        import base64

        images = (base64.b64encode(_png(fig)).decode() for fig in self.figures)
        return "".join(f'<img src="data:image/png;base64,{data}"/>' for data in images)


def _png(fig) -> bytes:
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png")
    return buffer.getvalue()


# --- Keywords from the parser -----------------------------------------------------------


@dataclass(frozen=True)
class Keyword:
    """One keyword of a kind function: its parser dest and the actions that
    set it (a flag and its ``--no-`` twin share a dest)."""

    name: str
    dest: str
    actions: tuple


def _spellings(action) -> list[str]:
    return [o[2:] for o in action.option_strings if o.startswith("--") and not o.startswith("--no-")]


@lru_cache(maxsize=None)
def keywords(kind: str) -> dict[str, Keyword]:
    """Every keyword of ``kind`` (by any accepted spelling) -> its :class:`Keyword`."""
    from .legacy import kind_module

    parser = kind_module(kind).build_parser()
    by_dest: dict[str, list] = {}
    for action in parser._actions:
        if action.option_strings and action.dest not in EXCLUDED:
            by_dest.setdefault(action.dest, []).append(action)
    table: dict[str, Keyword] = {}
    for dest, actions in by_dest.items():
        spellings = list(dict.fromkeys(s for a in actions for s in _spellings(a)))
        name = PREFERRED.get(dest, dest if dest in spellings or not spellings else spellings[0])
        keyword = Keyword(name, dest, tuple(actions))
        for spelling in {name, dest, *spellings}:
            if re.fullmatch(r"[A-Za-z_]\w*", spelling):
                table[spelling] = keyword
    return table


def keyword_names(kind: str) -> list[str]:
    """The documented keyword of every option of ``kind``, one per option."""
    return sorted({k.name for k in keywords(kind).values()})


def _flag(action, negative=False) -> str:
    for option in action.option_strings:
        if option.startswith("--") and option.startswith("--no-") == negative:
            return option
    return action.option_strings[0]


def _words(value) -> list[str]:
    if isinstance(value, (str, os.PathLike)) or not isinstance(value, (list, tuple, set, frozenset, range)):
        return [_word(value)]
    return [_word(v) for v in value]


def _word(value) -> str:
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    return str(value)


def to_argv(kind: str, options: Mapping[str, Any]) -> list[str]:
    """The command-line words after ``plotipus <kind>`` for keyword ``options``
    (None values are left out). Raises TypeError for an unknown keyword."""
    table = keywords(kind)
    argv: list[str] = []
    given: dict[str, str] = {}
    for key, value in options.items():
        if value is None and key in table:
            continue
        if key not in table:
            close = difflib.get_close_matches(key, table, n=3)
            hint = f"; did you mean {', '.join(close)}?" if close else ""
            raise TypeError(f"plotipus.{kind}() got an unexpected keyword argument {key!r}{hint}")
        keyword = table[key]
        if keyword.dest in given:
            raise TypeError(f"plotipus.{kind}() got {given[keyword.dest]!r} and {key!r}, two spellings of one option")
        given[keyword.dest] = key
        argv += _option_words(kind, key, keyword, value)
    return argv


def _option_words(kind, key, keyword, value) -> list[str]:
    actions = keyword.actions
    positive = [a for a in actions if isinstance(a, (argparse._StoreTrueAction, argparse._StoreConstAction))
                and not isinstance(a, argparse._StoreFalseAction)]
    negative = [a for a in actions if isinstance(a, argparse._StoreFalseAction)]
    optional = [a for a in actions if isinstance(a, argparse.BooleanOptionalAction)]
    if positive or negative or optional:
        if not isinstance(value, bool):
            raise TypeError(f"plotipus.{kind}(): {key} takes True or False, got {value!r}")
        if optional:
            return [_flag(optional[0], negative=not value)]
        if value and positive:
            return [_flag(positive[0])]
        if not value and negative:
            return [_flag(negative[0])]
        return []  # a flag set to its default
    action = actions[0]
    flag = _flag(action)
    if isinstance(action, argparse._AppendAction) and not isinstance(action, argparse._ExtendAction):
        items = [value] if isinstance(value, str) or not isinstance(value, (list, tuple)) else list(value)
        words = []
        for item in items:
            words += [flag, *_words(item)]
        return words
    if action.nargs is None or action.nargs == "?":
        if isinstance(value, (list, tuple)):
            raise TypeError(f"plotipus.{kind}(): {key} takes one value, got {value!r}")
        # --flag=value keeps a value such as "-1" or "--" from reading as an option.
        return [f"{flag}={_word(value)}"]
    return [flag, *_words(value)]


def from_argv(kind: str, argv: Sequence[str]) -> dict[str, Any]:
    """The keywords of a command line (the words after ``plotipus <kind>``),
    the inverse of :func:`to_argv`: ``--datafile`` comes back as ``"data"``,
    a flag as True (False for its ``--no-`` twin), an option of several
    values as a list, numbers of a numeric option as numbers."""
    from .legacy import kind_module

    parser = kind_module(kind).build_parser()
    by_dest = {k.dest: k for k in keywords(kind).values()}
    groups: list[tuple[argparse.Action, str, list[str]]] = []
    for token in argv:
        flag, eq, inline = token.partition("=") if token.startswith("-") else (token, "", "")
        action = parser._option_string_actions.get(flag) if token.startswith("-") else None
        if action is None or (token.startswith("-") and re.fullmatch(r"-[\d.]+(e-?\d+)?", token)):
            if not groups:
                raise ValueError(f"{token!r}: a value before any option")
            groups[-1][2].append(token)
            continue
        groups.append((action, flag, [inline] if eq else []))
    options: dict[str, Any] = {}
    for action, flag, words in groups:
        if action.dest == "datafile":
            options["data"] = words[0] if len(words) == 1 else words
            continue
        name = by_dest[action.dest].name
        if not words and action.nargs == 0:
            options[name] = not (isinstance(action, argparse._StoreFalseAction) or flag.startswith("--no-"))
            continue
        values: list[Any] = [_number(w, action.type) for w in words]
        value = values[0] if action.nargs in (None, "?") else values
        if isinstance(action, argparse._AppendAction) and not isinstance(action, argparse._ExtendAction):
            options.setdefault(name, []).append(value)
        elif isinstance(action, argparse._ExtendAction) and name in options:
            options[name] += values
        else:
            options[name] = value
    # One value reads as itself (horizontal=-1, lower="ratio"), except one item of a repeated many-valued option.
    by_name = {k.name: k.actions[0] for k in by_dest.values()}
    return {k: v[0] if isinstance(v, list) and len(v) == 1 and not _repeated_many(by_name.get(k)) else v
            for k, v in options.items()}


def _repeated_many(action) -> bool:
    return isinstance(action, argparse._AppendAction) and not isinstance(action, argparse._ExtendAction) \
        and action.nargs not in (None, "?")


def _number(word: str, kind) -> Any:
    if kind in (int, float):
        try:
            return int(word) if re.fullmatch(r"-?\d+", word) else kind(word)
        except ValueError:
            return word
    return word


# --- Running a kind ---------------------------------------------------------------------

# Lines that start a printed message; only warnings and errors are kept.
_MESSAGE = re.compile(r"^(Warning|Error|Data file not found|Success|Note|Plotting for|DataFrame)\b:?\s*(.*)$")
_KEPT = ("Warning", "Error", "Data file not found")


def _messages(text: str) -> list[tuple[str, str]]:
    """``(kind, message)`` for each warning/error of plotipus's printed output
    (a message runs on until the next line that starts one or is blank)."""
    found: list[list[str]] = []
    open_message = False
    for line in map(str.strip, text.splitlines()):
        match = _MESSAGE.match(line)
        if match:
            found.append([match.group(1), match.group(2)])
            open_message = True
        elif open_message and line:
            found[-1][1] += " " + line
        else:
            open_message = False
    return [(kind, message.strip()) for kind, message in found if kind in _KEPT]


def run(kind: str, data: Data, options: Mapping[str, Any], *, save: bool = False, quiet: bool = True,
        name: str = "data") -> Plot:
    """Draw ``kind`` from ``data`` with keyword ``options`` (see :func:`to_argv`)."""
    import pandas as pd

    from .legacy import kind_module

    frames = None
    if isinstance(data, pd.DataFrame):
        frames = {name: data}
    elif isinstance(data, Mapping):
        frames = dict(data)
        if not frames or not all(isinstance(v, pd.DataFrame) for v in frames.values()):
            raise TypeError("data: a dict must map names to DataFrames")
    if frames is not None:
        datafiles = list(frames)
    elif isinstance(data, (str, os.PathLike)):
        datafiles = [os.fspath(data)]
    elif isinstance(data, Sequence) and data and all(isinstance(d, (str, os.PathLike)) for d in data):
        datafiles = [os.fspath(d) for d in data]
    else:
        raise TypeError(f"data: expected a DataFrame, a dict of DataFrames or data file names, got {type(data).__name__}")

    argv = ["--datafile", *datafiles, *to_argv(kind, options)]
    capture = _capture.Capture(save=save, frames=frames)
    token = _capture._current.set(capture)
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.ExitStack() as stack:
            if quiet:
                stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            try:
                kind_module(kind).main(argv)
            except SystemExit as error:
                lines = [line for line in err.getvalue().splitlines() if line.strip()]
                detail = lines[-1].split(" error: ", 1)[-1] if lines else str(error.code)
                raise PlotipusError(f"plotipus.{kind}(): {detail}") from None
    finally:
        _capture._current.reset(token)
        if err.getvalue() and not quiet:
            print(err.getvalue(), end="")
    messages = _messages(out.getvalue()) if quiet else []
    if not capture.figures:
        problems = [m if k != "Data file not found" else f"{k}: {m}" for k, m in messages if k != "Warning"]
        problems = problems or [m for _, m in messages]
        raise PlotipusError(f"plotipus.{kind}() drew no figure" + (": " + "; ".join(problems) if problems else ""))
    for _, message in messages:
        warnings.warn(message, PlotipusWarning, stacklevel=3)
    _detach(capture.figures)
    return Plot(list(capture.figures), list(capture.paths))


def _detach(figures) -> None:
    """Take the figures off pyplot's list of open figures, so that Jupyter
    shows the returned :class:`Plot` once (not also each open figure) and a
    loop of calls does not keep them all; they stay usable (savefig, display)."""
    import matplotlib.pyplot as plt

    for fig in figures:
        if plt.fignum_exists(fig.number):
            plt.close(fig)


# --- The kind functions -----------------------------------------------------------------


def line(
    data: Data,
    *,
    x: Optional[str] = None,
    y: Optional[str] = None,
    hue: Optional[str] = None,
    style: Optional[str] = None,
    facet: Optional[Sequence[str]] = None,
    lower: Union[str, Sequence[str], None] = None,
    plot_type: Optional[str] = None,
    labelx: Union[str, Sequence[str], None] = None,
    labely: Optional[str] = None,
    logx: bool = False,
    logy: bool = False,
    rangex: Optional[Sequence[float]] = None,
    rangey: Optional[Sequence[float]] = None,
    title: Optional[str] = None,
    medium: Optional[str] = None,
    save: Optional[bool] = None,
    output: Union[str, os.PathLike, Sequence[Union[str, os.PathLike]], None] = None,
    format: Union[str, Sequence[str], None] = None,
    quiet: bool = True,
    name: str = "data",
    **options: Any,
) -> Plot:
    """Series of ``y`` against ``x``, as ``plotipus line`` draws them.

    Parameters
    ----------
    data
        A DataFrame (one row per series, array cells, as for ``--datafile``),
        a dict of DataFrames by name, or data file name(s) as ``--datafile``
        takes them.
    x, y
        Columns of the x values and the y values.
    hue, style, facet
        Columns that colour the series (``--hue``), set their line style
        (``--style``) and split them into panels (``--facet``, the values
        to show).
    lower
        Lower panel(s): an operation (``"ratio"``, ``"difference"``, ...) or
        ``"column:NAME"``; a list draws one panel each.
    plot_type, labelx, labely, logx, logy, rangex, rangey, title, medium
        As the options of the same name (``plotipus line --help``).
    save, output, format
        Also write the figure, as the command line does: into ``output``
        (default: the project's plot directory), in ``format`` (default:
        png), under the name the command line gives it. Giving ``output``
        or ``format`` saves unless ``save=False``.
    quiet
        Leave out plotipus's progress output; its warnings are issued as
        :class:`PlotipusWarning`.
    name
        The name of a DataFrame ``data`` (its ``--datafile`` entry, used in
        the default title and file name).
    **options
        Every other option of ``plotipus line --help``, by its long name:
        ``errory_type="poisson"``, ``stacked=True``, ``lower_rangey=(0.5, 1.5)``.

    Returns
    -------
    Plot
        ``.figure`` (or ``.figures`` when ``--configs`` draws several) and,
        with ``save=True``, the written ``.paths``.

    Raises
    ------
    TypeError
        An unknown keyword or a value of the wrong shape.
    PlotipusError
        Nothing was drawn (missing data or column, an invalid option value).
    """
    named = dict(x=x, y=y, hue=hue, style=style, facet=facet, lower=lower, plot_type=plot_type, labelx=labelx,
                 labely=labely, logx=logx, logy=logy, rangex=rangex, rangey=rangey, title=title, medium=medium,
                 output=output, format=format)
    if save is None:
        save = output is not None or format is not None
    return run("line", data, {**named, **options}, save=save, quiet=quiet, name=name)


# The kinds that have a keyword function (plotipus.<kind>).
FUNCTIONS = ("line",)

# Keywords of a kind function's own (not parser options).
OWN = frozenset({"data", "save", "quiet", "name", "options"})

__all__ = ["FUNCTIONS", "Data", "Plot", "PlotipusError", "PlotipusWarning", "from_argv", "keyword_names", "line", "to_argv"]
