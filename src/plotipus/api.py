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
from typing import TYPE_CHECKING, Any, Literal, Mapping, Optional, Sequence, Union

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


@dataclass
class Table:
    """The result of :func:`table`: the table as a DataFrame and as text
    (LaTeX as the .tex file holds it, HTML, Markdown) and, when saved, the
    files written. Jupyter shows its HTML, ``print`` its Markdown."""

    frame: pd.DataFrame
    latex: str
    html: str
    markdown: str
    paths: list[Path] = field(default_factory=list)

    def __str__(self) -> str:
        return self.markdown

    def _repr_html_(self) -> str:
        return self.html

    def _repr_markdown_(self) -> str:
        return self.markdown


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
    options = dict(options)
    if isinstance(options.get("select"), Mapping):
        if options.get("save_values") is not None:
            raise TypeError(f"plotipus.{kind}(): select={{column: value}} already gives the values; leave out save_values")
        options["select"], options["save_values"] = _selection(kind, options["select"])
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


def _selection(kind: str, select: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """``--select`` columns and ``-s`` values of ``select={column: value or
    [values]}``; values past the last column belong to it, so only the last
    column can take several values (it is moved last when it is not)."""
    items = [(str(column), _words(value)) for column, value in select.items()]
    several = [item for item in items if len(item[1]) > 1]
    if len(several) > 1:
        raise TypeError(f"plotipus.{kind}(): select can give several values to one column only, got "
                        f"{', '.join(column for column, _ in several)}")
    items = [item for item in items if len(item[1]) <= 1] + several
    if any(not values for _, values in items):
        raise TypeError(f"plotipus.{kind}(): select needs a value for every column")
    return [column for column, _ in items], [v for _, values in items for v in values]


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
    if value is True and action.nargs in ("?", "*"):
        return [flag]  # the option alone (its const, or no values)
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
        if not words:  # nargs "?" or "*" given alone
            options[name] = True
            continue
        values: list[Any] = [_number(w, action.type) for w in words]
        value = values[0] if action.nargs in (None, "?") else values
        if isinstance(action, argparse._AppendAction) and not isinstance(action, argparse._ExtendAction):
            options.setdefault(name, []).append(value)
        elif isinstance(action, argparse._ExtendAction) and name in options:
            options[name] += values
        else:
            options[name] = value
    # --select COLUMNS -s VALUES reads as select={column: value}.
    if "select" in options and "save_values" in options:
        from .selection import selection_pairs

        pairs = selection_pairs(_as_list(options["select"]), _as_list(options["save_values"]))
        grouped: dict[str, list[Any]] = {}
        for column, value in pairs:
            grouped.setdefault(column, []).append(value)
        select = {column: values[0] if len(values) == 1 else values for column, values in grouped.items()}
        if _selection(kind, select) == ([str(c) for c in _as_list(options["select"])],
                                        [_word(v) for v in _as_list(options["save_values"])]):
            options["select"] = select
            del options["save_values"]
    # One value reads as itself (horizontal=-1, lower="ratio"), except one item of a repeated many-valued option.
    by_name = {k.name: k.actions[0] for k in by_dest.values()}
    return {k: v[0] if isinstance(v, list) and len(v) == 1 and not _repeated_many(by_name.get(k)) else v
            for k, v in options.items()}


def _as_list(value) -> list:
    return list(value) if isinstance(value, list) else [value]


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
    """``(kind, message)`` for each warning/error line of plotipus's printed
    output (printed unwrapped while a call captures it)."""
    found = [_MESSAGE.match(line.strip()) for line in text.splitlines()]
    return [(m.group(1), m.group(2).strip()) for m in found if m and m.group(1) in _KEPT]


def run(kind: str, data: Data, options: Mapping[str, Any], *, save: bool = False, quiet: bool = True,
        name: str = "data") -> Union[Plot, Table]:
    """Draw ``kind`` from ``data`` with keyword ``options`` (see :func:`to_argv`):
    a :class:`Table` for the table kind, else a :class:`Plot`."""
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
                stack.enter_context(_unwrapped())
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
    made = capture.tables if kind == "table" else capture.figures
    if not made:
        problems = [m if k != "Data file not found" else f"{k}: {m}" for k, m in messages if k != "Warning"]
        problems = problems or [m for _, m in messages]
        what = "made no table" if kind == "table" else "drew no figure"
        raise PlotipusError(f"plotipus.{kind}() {what}" + (": " + "; ".join(problems) if problems else ""))
    for _, message in messages:
        warnings.warn(message, PlotipusWarning, stacklevel=4)
    if kind == "table":
        text = capture.tables[0]
        return Table(text.frame, text.latex, text.html, text.markdown, list(capture.paths))
    _detach(capture.figures)
    return Plot(list(capture.figures), list(capture.paths))


# Options that write files: giving one saves unless save=False.
_WRITING = ("output", "format", "output_name", "html", "markdown", "pdf")


def _call(kind: str, values: dict[str, Any], options: dict[str, Any]) -> Any:
    """Run ``kind`` with the parameters of a kind function (its ``locals()``) and its ``**options``."""
    values = {k: v for k, v in values.items() if k != "options"}
    data, save, quiet, name = (values.pop(k) for k in ("data", "save", "quiet", "name"))
    if save is None:
        save = any(values.get(k) not in (None, False) or options.get(k) not in (None, False) for k in _WRITING)
    return run(kind, data, {**values, **options}, save=save, quiet=quiet, name=name)


@contextlib.contextmanager
def _unwrapped():
    """rich prints each message on one line (no wrapping at 80 columns), so that it can be read back."""
    from rich import get_console

    console = get_console()
    width = console._width
    console.width = 100_000
    try:
        yield
    finally:
        console._width = width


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
    return _call("line", locals(), options)



Medium = Literal["slides", "paper", "web", "all"]
Paths = Union[str, os.PathLike, Sequence[Union[str, os.PathLike]], None]


def scatter(
    data: Data,
    *,
    x: Optional[str] = None,
    y: Optional[str] = None,
    hue: Optional[str] = None,
    colorby: Optional[str] = None,
    sizeby: Optional[str] = None,
    labelx: Optional[str] = None,
    labely: Union[str, Sequence[str], None] = None,
    rangex: Optional[Sequence[float]] = None,
    rangey: Optional[Sequence[float]] = None,
    title: Optional[str] = None,
    medium: Optional[Medium] = None,
    save: Optional[bool] = None,
    output: Paths = None,
    format: Union[str, Sequence[str], None] = None,
    quiet: bool = True,
    name: str = "data",
    **options: Any,
) -> Plot:
    """Points of ``y`` against ``x``, as ``plotipus scatter`` draws them:
    coloured by the ``hue`` column (categories) or by the ``colorby`` column
    (a colour scale), sized by ``sizeby``.

    Every other option of ``plotipus scatter --help`` is a keyword, by its
    long name; ``data``, ``save``, ``output``, ``format``, ``quiet`` and
    ``name`` work as for :func:`line`. Returns a :class:`Plot`; raises
    TypeError for an unknown keyword, :class:`PlotipusError` when nothing
    could be drawn.
    """
    return _call("scatter", locals(), options)


def hist(
    data: Data,
    *,
    x: Union[str, Sequence[str], None] = None,
    hue: Optional[str] = None,
    bins: Optional[int] = None,
    hist_type: Optional[Literal["hist", "kde", "ecdf"]] = None,
    weight: Optional[str] = None,
    density: bool = False,
    flow: Optional[Literal["none", "hint", "show"]] = None,
    labelx: Optional[str] = None,
    labely: Optional[str] = None,
    logy: bool = False,
    rangex: Optional[Sequence[float]] = None,
    title: Optional[str] = None,
    medium: Optional[Medium] = None,
    save: Optional[bool] = None,
    output: Paths = None,
    format: Union[str, Sequence[str], None] = None,
    quiet: bool = True,
    name: str = "data",
    **options: Any,
) -> Plot:
    """Histograms of the per-event values in the ``x`` column(s), as
    ``plotipus hist`` draws them: one per ``hue`` value, ``bins`` bins,
    weighted by the ``weight`` column, as a histogram, KDE or ECDF
    (``hist_type``), under- and overflow per ``flow``.

    Every other option of ``plotipus hist --help`` is a keyword, by its
    long name; ``data``, ``save``, ``output``, ``format``, ``quiet`` and
    ``name`` work as for :func:`line`. Returns a :class:`Plot`; raises
    TypeError for an unknown keyword, :class:`PlotipusError` when nothing
    could be drawn.
    """
    return _call("hist", locals(), options)


def map(
    data: Data,
    *,
    x: Optional[str] = None,
    y: Optional[str] = None,
    z: Optional[str] = None,
    bins: Optional[int] = None,
    contour: bool = False,
    contour_sigmas: Optional[Sequence[float]] = None,
    corner: Optional[Sequence[str]] = None,
    corner_labels: Optional[Sequence[str]] = None,
    logz: bool = False,
    labelx: Optional[str] = None,
    labely: Optional[str] = None,
    title: Optional[str] = None,
    medium: Optional[Medium] = None,
    save: Optional[bool] = None,
    output: Paths = None,
    format: Union[str, Sequence[str], None] = None,
    quiet: bool = True,
    name: str = "data",
    **options: Any,
) -> Plot:
    """2D maps, as ``plotipus map`` draws them: a 2D histogram of ``x`` and
    ``y`` (or the ``z`` values on that grid), its credible ``contour``
    regions at ``contour_sigmas``, or a corner plot of the ``corner``
    variables (with ``contour=True``, a posterior corner plot).

    Every other option of ``plotipus map --help`` is a keyword, by its
    long name; ``data``, ``save``, ``output``, ``format``, ``quiet`` and
    ``name`` work as for :func:`line`. Returns a :class:`Plot`; raises
    TypeError for an unknown keyword, :class:`PlotipusError` when nothing
    could be drawn.
    """
    return _call("map", locals(), options)


def cat(
    data: Data,
    *,
    x: Optional[str] = None,
    y: Optional[str] = None,
    hue: Optional[str] = None,
    kind: Optional[Literal["line", "point", "lollipop", "bar", "box", "violin", "strip"]] = None,
    orient: Optional[Literal["v", "h"]] = None,
    sort: Optional[Literal["asc", "desc"]] = None,
    stacked: bool = False,
    errory: bool = False,
    labelx: Optional[str] = None,
    labely: Optional[str] = None,
    title: Optional[str] = None,
    medium: Optional[Medium] = None,
    save: Optional[bool] = None,
    output: Paths = None,
    format: Union[str, Sequence[str], None] = None,
    quiet: bool = True,
    name: str = "data",
    **options: Any,
) -> Plot:
    """A value of ``y`` per category of ``x``, as ``plotipus cat`` draws it:
    as points, lines, lollipops, bars, boxes, violins or strips (``kind``),
    one per ``hue`` value, ``stacked`` bars, ``sort``-ed categories.

    Every other option of ``plotipus cat --help`` is a keyword, by its
    long name; ``data``, ``save``, ``output``, ``format``, ``quiet`` and
    ``name`` work as for :func:`line`. Returns a :class:`Plot`; raises
    TypeError for an unknown keyword, :class:`PlotipusError` when nothing
    could be drawn.
    """
    return _call("cat", locals(), options)


def table(
    data: Data,
    *,
    y: Optional[str] = None,
    x: Optional[str] = None,
    hue: Optional[str] = None,
    facet: Optional[Sequence[str]] = None,
    stats: Optional[Sequence[Literal["mean", "var", "std", "median", "corr", "line", "n"]]] = None,
    cutflow: bool = False,
    title: Optional[str] = None,
    caption: Optional[str] = None,
    siunitx: bool = False,
    markdown: bool = False,
    html: bool = False,
    pdf: bool = False,
    save: Optional[bool] = None,
    output: Paths = None,
    quiet: bool = True,
    name: str = "data",
    **options: Any,
) -> Table:
    """A LaTeX table of ``y``, as ``plotipus table`` writes it: rows per
    config (or ``hue`` value), columns per ``facet`` value, or the ``stats``
    of the columns, or a ``cutflow``.

    Returns a :class:`Table`: ``.frame``, ``.latex`` (the .tex file),
    ``.html``, ``.markdown`` and, when saved, ``.paths``. Nothing is
    written unless ``save=True``, ``output=`` or one of ``markdown``,
    ``html`` and ``pdf`` (which also write a .md, .html or .pdf file; the
    PDF needs pdflatex). Every other option of ``plotipus table --help`` is a
    keyword; raises TypeError for an unknown keyword, :class:`PlotipusError`
    when no table could be made.
    """
    return _call("table", locals(), options)


# The kinds that have a keyword function (plotipus.<kind>).
FUNCTIONS = ("line", "scatter", "hist", "map", "cat", "table")

# Keywords of a kind function's own (not parser options).
OWN = frozenset({"data", "save", "quiet", "name", "options"})

# map is left out of __all__: "from plotipus.api import *" would hide the builtin map.
__all__ = ["FUNCTIONS", "Data", "Plot", "PlotipusError", "PlotipusWarning", "Table", "cat", "from_argv", "hist", "keyword_names", "line",
           "scatter", "table", "to_argv"]
