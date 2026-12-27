"""table: aggregate --y per row group and column into a LaTeX (and HTML) table.

Rows are the loaded configurations (``Config``, optionally preceded by a
``--row_group`` column and followed by ``--row_name``); columns are the
values of ``--variable_name`` (default ``Variable``) listed in
``--variables``, optionally grouped by ``--column_group``. Each cell is the
``--agg`` (mean/sum) of --y over its rows, formatted with its propagated
error (``{y}Error``), a percentile band (``--error_band``) or alone.
``--stats``, ``--fit_params`` and ``--cutflow`` build other layouts from
whole rows: statistics of arrays, stored fits, and the yields of a
selection stage by stage with their efficiencies.
"""

import html
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
from rich import print as rprint

from .. import _capture, registry, style, uncertainty
from ..args import add_common_args
from ..format import format_value, format_with_band, format_with_error, format_with_interval
from ..intervals import clopper_pearson, garwood
from ..io import import_data, make_name_from_args, save_table_to_paths
from ..project import load_project
from ..selection import filter_dataframe
from . import _base

KIND = "table"
X_THRESHOLD_COLUMN = "XThreshold"


def build_parser():
    parser = _base.make_parser(KIND, "Aggregate --y into a LaTeX/HTML table (rows: configs, columns: --variables).")
    add_common_args(
        parser,
        ["datafile", "configs", "names", "variables", "iterable", "select", "save_values", "remove_value",
         "filename_select", "x", "rangex", "y", "output", "debug"],
        overrides={
            "names": {"flags": ["--names"]},
            "variables": {"flags": ["--variables", "-v"], "help": "Values of --variable_name shown as columns"},
            "debug": {"flags": ["--debug"]},
        },
    )
    add = parser.add_argument

    group = parser.add_argument_group("layout")
    add = group.add_argument
    add("--variable_title", "-t", "--labely", type=str, default=None,
        help="Display name of --y used as the column group header")
    add("--variable_name", "-n", type=str, default=None,
        help="Column pivoted into the table columns (default 'Variable', or 'Particle' with --name_columns)")
    add("--row_group", type=str, default=None,
        help="Column shown in front of Config in the row labels (e.g. one built with --derive_column)")
    add("--derive_column", nargs="+", default=None, metavar="NAME=prefix:SOURCE[:upper]",
        help="Add column NAME (when missing) from the text of SOURCE before the first '_'; ':upper' upper-cases NAME")
    add("--add_column", nargs="+", default=None, metavar="HOOK[=COLUMN]",
        help="Add a column with a plugin builder (registry.table_columns)")
    add("--rename_names", nargs="+", default=None,
        help="OLD=NEW pairs renaming samples (Name column and --names) so they are tabulated as one")
    add("--name_columns", action="store_true", help="Rows = configs, columns = names (sample prefix)")
    add("--row_name", "-r", type=str, default=None, help="Extra row-index column (e.g. Stage)")
    add("--row_name_mapping", type=str, default=None, help="Mapping renaming/ordering the --row_name values")
    add("--drop_config", action="store_true", help="Rows keyed only by --row_name")
    add("--x_thresholds", nargs="+", type=float, default=None,
        help="One row per threshold, keeping x >= each value (upper edge from --rangex)")
    add("--x_threshold_mode", choices=["lower", "exact"], default="lower",
        help="'lower': x >= threshold; 'exact': x == threshold")
    add("--x_threshold_label", type=str, default="{:g}", help="Format of the threshold row labels")
    add("--x_threshold_title", type=str, default="Threshold", help="Header of the threshold column")
    add("--column_group", type=str, default=None, help="Second column key: one group of columns per value")
    add("--column_group_order", nargs="+", type=str, default=None, help="--column_group values kept, in order")
    add("--column_group_titles", nargs="+", type=str, default=None, help="Titles of the --column_group_order values")
    add("--column_group_drop", nargs="+", type=str, default=None, metavar="GROUP=VARIABLE",
        help="Columns left out of one group only")
    add("--row_order", nargs="+", type=str, default=None, help="Order of the --row_name values inside each block")
    add("--block_rows", action="store_true", help="Blocked booktabs layout, config label on the first row of each block")
    add("--variable_titles", nargs="+", type=str, default=None, help="Titles of the --variables columns (with --column_group)")
    add("--row_titles", nargs="+", type=str, default=None, help="Titles of the --row_order values")
    add("--variable_units", nargs="+", type=str, default=None, help="Unit appended to each --variables column title")
    add("--variable_mapping", type=str, default=None, help="Mapping renaming/ordering the column titles")
    add("--label_mapping", type=str, default=None, help="Mapping applied to the row labels of the first column")
    add("--row_name_title", type=str, default=None, help="Header of the --row_name column with --block_rows")
    add("--first_header", type=str, default=None, help="Header of the first (row label) column")
    add("--emph", type=int, default=None, help="Index of the column wrapped in \\emph")
    add("--it", type=int, default=None, help="Index of the column wrapped in \\textit")

    group = parser.add_argument_group("values")
    add = group.add_argument
    add("--agg", choices=["mean", "sum", "std", "median"], default="mean",
        help="Aggregation of --y within each cell (std and median keep the quadrature-mean error; --no_error drops it)")
    add("--stats", nargs="+", default=None, choices=["mean", "var", "std", "median", "corr", "line", "n"],
        metavar="STAT",
        help="Statistics table instead: one row per data row (labelled by --row_name, else --hue), columns the "
        "statistics of its -x/-y arrays: mean, var, std, median (of x and y), corr (Pearson r), line (least-squares "
        "y = a + b x), n (points).")
    add("--cutflow", action="store_true",
        help="Cut flow instead: one row per selection stage (the --variable_name values, in --variables order or "
        "as they appear), and per --hue sample the events (sum of -y with its {y}Error, else the Garwood interval "
        "of the counts), the efficiency relative to the previous stage and the cumulative one relative to the "
        "first (Clopper-Pearson intervals of the counts, in --efficiency_scale units: percent).")
    add("--fit_params", action="store_true",
        help="Table of stored fits instead: one row per fit row (Params/ParamsError/ParamsLabel), one column per "
        "parameter.")
    add("--error_mode", choices=["quadrature", "linear", "std", "sem", "max"], default="quadrature",
        help="How per-row errors combine: quadrature (independent), linear (correlated), max, or std/sem "
        "of the raw --y values")
    add("--error_column", type=str, default=None, help="Column holding the --y error when not '{y}Error'")
    add("--no_error", action="store_true", help="Show values without errors")
    add("--clopper_pearson", nargs="+", default=None, metavar="COLUMN",
        help="PASS [TOTAL] count columns: each cell is the pooled efficiency PASS/TOTAL with its "
        "Clopper-Pearson interval, $value^{+up}_{-down}$ (TOTAL defaults to PASS / (--y / --efficiency_scale))")
    add("--poisson", default=None, metavar="COLUMN",
        help="Count column: each cell is the summed count of COLUMN with its Garwood (Poisson) interval, "
        "$n^{+up}_{-down}$. Without an error column this is automatic for integer counts summed per cell (or one "
        "per cell), and Clopper-Pearson for frames with Passed and Total columns.")
    add("--efficiency_scale", type=float, default=100.0,
        help="Value of --y at 100%% efficiency, with --clopper_pearson (default 100: --y in percent)")
    add("--confidence_level", type=float, default=0.6827, help="Coverage of the --clopper_pearson interval")
    add("--error_band", nargs=2, default=None, metavar=("LOW", "HIGH"),
        help="Columns of a band shown as 'value (LOW--HIGH)'")
    add("--error_band_variables", nargs="+", default=None, metavar="VARIABLE", help="Variables shown with the band")
    add("--band_fallback", default=None, metavar="COLUMN", help="Column shown when the band collapses")
    add("--band_fallback_unit", default=None, help="siunitx unit of --band_fallback")
    add("--band_fallback_mark", default=None, help="Math-mode mark after --band_fallback entries")
    add("--count_column", type=str, default=None, help="Column summed per cell and shown in parentheses")
    add("--derived_variable", nargs="+", default=None, metavar="NEW=SOURCE/DIVISOR",
        help="Column NEW = column SOURCE / DIVISOR")
    add("--melt", nargs="+", default=None, metavar="COLUMN",
        help="Wide input: these scalar columns become rows (name in --variable_name, value in --y)")
    add("--multiply", type=float, default=None, help="Scale --y (and errors) by this factor")
    add("--multiply_variable", nargs="+", default=None, metavar="VARIABLE=FACTOR", help="Scale one variable")
    add("--multiply_row", nargs="+", type=float, default=None, help="Per-config scale factors (matching --configs)")
    add("--missing", type=str, default=None, help="Text of empty cells (default NaN)")
    add("--decimals", type=int, default=None, help="Decimals of values without error (default 2)")
    add("--sig_figs", type=int, default=None, help="Significant figures of values without error")
    add("--threshold", type=float, default=1e-3, help="Values below this magnitude print as '---'")
    add("--zero_error_plain", action="store_true", help="Values with zero error print bare")
    add("--scientific", action="store_true", help="Always use scientific notation")
    add("--scientific_threshold_low", type=float, default=None)
    add("--scientific_threshold_high", type=float, default=None)
    add("--compact_error", action="store_true", help="value(error) notation for plain values")
    add("--compact_scientific", action="store_true", help="value(error) notation for scientific values")
    add("--siunitx", action="store_true", help="Wrap values in \\num{}")

    group = parser.add_argument_group("output")
    add = group.add_argument
    add("--title", type=str, default=None, help="Title row (and caption when --caption is not given)")
    add("--caption", type=str, default=None, help="LaTeX caption (wraps the tabular in --table_env)")
    add("--caption_file", type=str, default=None,
        help="Caption read from a file (path, or name in the project's captions_dir setting)")
    add("--header_title", type=str, default=None, help="Title row above \\toprule")
    add("--heading", type=str, default=None,
        help="Centred heading line above the tabular (writes \\centering and the text), for tables without a caption")
    add("--flat_header", action="store_true",
        help="One header row when the column group title is empty (-t ''): row label and column titles together")
    add("--footer_rows", nargs="+", default=None, metavar="ROW",
        help="LaTeX rows appended after a \\midrule at the bottom of the table, e.g. reference values not in the data")
    add("--label", type=str, default=None, help="\\label after the caption")
    add("--table_env", type=str, default="table*", help="Float environment; 'none' writes only the tabular")
    add("--bare", action="store_true", help="Shorthand for --table_env none")
    add("--no_table", action="store_true", help="Drop the \\begin/\\end{table} lines")
    add("--no_tabular", action="store_true", help="Also drop the \\begin/\\end{tabular} lines")
    add("--output_name", type=str, default=None, help="Fixed output file name")
    add("--html", action="store_true", help="Also write an HTML table")
    add("--markdown", action="store_true", help="Also write a Markdown table (.md; LaTeX cells kept as written)")
    add("--pdf", action="store_true",
        help="Also write the tabular as a PDF cropped to the table, compiled with pdflatex (needs a LaTeX installation "
        "with booktabs; siunitx for --siunitx)")
    return parser


def main(argv=None):
    return _base.main(__import__(__name__, fromlist=["run"]), argv)


# --- Helpers -------------------------------------------------------------------------


def _mapping(name):
    return style.get_mapping_dict(name) or {} if name else {}


def resolve_caption_file(value):
    """Caption text from a path, or from ``<captions_dir>/<name>.txt``."""
    candidates = [value] if value.endswith(".txt") else [value, f"{value}.txt"]
    for candidate in candidates:
        if os.path.exists(candidate):
            return Path(candidate).read_text().strip()
    project = load_project()
    captions = project._resolve(project.settings.get("captions_dir", "input/captions"))
    for candidate in candidates:
        path = captions / os.path.basename(candidate)
        if path.exists():
            return path.read_text().strip()
    print(f"Caption file not found: {value}")
    return None


def trim_environment_lines(text, no_table, no_tabular):
    """Drop the \\begin/\\end{table} (and with ``no_tabular`` {tabular}) lines."""
    kept = []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if no_table and stripped.startswith(("\\begin{table", "\\end{table")):
            continue
        if no_tabular and stripped.startswith(("\\begin{tabular", "\\end{tabular")):
            continue
        kept.append(line)
    return "".join(kept)


def derive_columns(df, specs):
    """``NAME=prefix:SOURCE[:upper]``: NAME from the text of SOURCE before '_'."""
    for spec in specs or []:
        name, _, rule = spec.partition("=")
        parts = rule.split(":")
        if parts[0] != "prefix" or len(parts) < 2:
            raise ValueError(f"Invalid --derive_column '{spec}' (expected NAME=prefix:SOURCE[:upper])")
        if name not in df.columns:
            df[name] = df[parts[1]].str.split("_").str[0]
        if "upper" in parts[2:]:
            df[name] = df[name].str.upper()
    return df


def _scale(values, factors):
    return [np.asarray(v) * f if v is not None else v for v, f in zip(values, factors)]


def _melt(df, args):
    """Scalar columns of --melt become rows (array cells of --x and the band carried along)."""
    is_array = {c: df[c].map(lambda v: isinstance(v, (list, tuple, np.ndarray))).any() for c in df.columns}
    carried = [c for c in [args.x, *(args.error_band or [])] if c in df.columns and c not in args.melt]
    scalar_cols = [c for c in df.columns if c not in args.melt and not is_array[c]]
    df = df.melt(id_vars=scalar_cols + carried, value_vars=args.melt, var_name=args.variable_name, value_name=args.y)
    hashable = [c for c in df.columns if c != "Signal" and c != args.y and not is_array.get(c, False)]
    if any(is_array.values()):
        return df.drop_duplicates(subset=hashable + [args.variable_name])
    return df.drop_duplicates(subset=[c for c in df.columns if c != "Signal"] if "Signal" in df.columns else None)


def _error_aggregator(args):
    if args.error_mode == "std":
        return lambda x: np.std(x, ddof=1) if len(x) > 1 else 0.0
    if args.error_mode == "sem":
        return lambda x: np.std(x, ddof=1) / np.sqrt(len(x)) if len(x) > 1 else 0.0
    if args.error_mode == "linear":
        return (lambda x: np.sum(x)) if args.operation == "sum" else (lambda x: np.sum(x) / len(x))
    if args.error_mode == "max":
        return lambda x: np.max(x)
    if args.operation == "sum":
        return lambda x: np.sqrt(np.sum(x**2))
    return lambda x: np.sqrt(np.sum(x**2)) / len(x)


def _one_row_per_cell(points, row_index, args):
    """Whether every table cell holds a single row (so its mean is its sum)."""
    keys = [c for c in [*row_index, args.variable_name] if c in points.columns]
    return not keys or int(points.groupby(keys).size().max()) == 1


def _check_bounds(points, y, y_error, args):
    """U4: warn, per variable, when stored symmetric errors cross 0 for a
    quantity that is never negative, or 100% for an efficiency (every
    value at most 1, or at most --efficiency_scale)."""
    for variable, part in points.groupby(args.variable_name):
        values = part[y].astype(float).to_numpy()
        errors = part[y_error].astype(float).to_numpy()
        finite = values[np.isfinite(values)]
        scale = 1.0 if finite.size and np.all(finite <= 1) else args.efficiency_scale
        name = str(variable) if str(variable) else y
        uncertainty.check_bounds(args, name, y_error, values, errors, errors, scale)


def _row_label(x, group, show_group, show_config):
    """Row label of a (group, Config) index entry: group, config or both."""
    if not group:
        return f"{x}"
    if show_group and show_config:
        return f"{x[0]} {x[1]}"
    return f"{x[0]}" if show_group else f"{x[1]}"


# --- Table ---------------------------------------------------------------------------


def build_table(df, args):
    """The formatted table as a DataFrame (header levels as columns)."""
    config_dict = _mapping("config_dict")
    group = args.row_group
    n_configs, n_names = len(args.configs or []), len(args.names or [])

    if args.name_columns:
        # Config stays the configuration; Particle is the sample prefix of Name.
        df["Config"] = df["Config"].map(lambda x: config_dict.get(x, x))
        df["Particle"] = df["Name"].str.split("_").str[0]
    elif n_names <= 1:
        df["Config"] = df["Config"].map(lambda x: config_dict.get(x, x))
    else:
        particle_dict = _mapping("particle_dict")
        df["Config"] = df["Name"].str.split("_").str[0].map(lambda x: particle_dict.get(x, x))

    if args.variables is None:
        if args.name_columns:
            args.variables = sorted(df[args.variable_name].unique().tolist())
        else:
            args.variables = [""]
            df[args.variable_name] = ""
    # NaN pivot values are dropped unless --variables asks for "None".
    if "None" in args.variables:
        df[args.variable_name] = df[args.variable_name].fillna("None")

    subset = filter_dataframe(df, args)
    group_values = []
    if args.column_group:
        group_values = args.column_group_order or sorted(subset[args.column_group].dropna().unique())
        subset = subset[subset[args.column_group].isin(group_values)]

    y, y_error = args.y, f"{args.y}Error"
    cols = [args.x, y] if args.x is not None else [y]
    if y_error in subset.columns:
        cols.append(y_error)
    if f"{args.x}Error" in subset.columns:
        cols.append(f"{args.x}Error")
    band_columns = [*(args.error_band or []), *([args.band_fallback] if args.band_fallback else [])]
    cols.extend(band_columns)
    if args.count_column:
        cols.append(args.count_column)
    binomial = bool(args.clopper_pearson) and not args.no_error
    efficiency_scale = args.efficiency_scale
    # U10: without an error column the interval follows the quantity (F3, F4):
    # efficiencies with their Passed/Total trials, integer counts (below).
    automatic = (not args.no_error and not args.error_band and not binomial and not args.poisson
                 and y_error not in subset.columns and args.error_mode not in ("std", "sem")
                 and args.stats is None and not args.fit_params and not args.cutflow)
    auto_binomial = automatic and {"Passed", "Total"} <= set(subset.columns) and y not in ("Passed", "Total")
    if auto_binomial:
        binomial = True
        args.clopper_pearson = ["Passed", "Total"]
    if binomial:
        pass_column = args.clopper_pearson[0]
        total_column = args.clopper_pearson[1] if len(args.clopper_pearson) > 1 else None
        cols.extend(c for c in (pass_column, total_column) if c is not None and c not in cols)
    poisson = args.poisson if not args.no_error else None
    if poisson and poisson not in cols:
        cols.append(poisson)

    lead = [group] if group else []
    row_index = ([args.row_name] if args.row_name else []) if args.drop_config else lead + ["Config"] + ([args.row_name] if args.row_name else [])
    if args.x_thresholds is not None:
        row_index = row_index + [X_THRESHOLD_COLUMN]
    custom_rows = bool(args.row_name) or args.drop_config or args.x_thresholds is not None

    points = subset.explode(column=cols).dropna(subset=cols + [args.variable_name])

    if args.x_thresholds is not None and args.x is not None:
        points[args.x] = points[args.x].astype(float)
        upper = args.rangex[1] if args.rangex is not None else np.inf
        print(f"Applying x-axis thresholds {args.x_thresholds} (upper edge {upper})")
        parts = []
        for threshold in args.x_thresholds:
            if args.x_threshold_mode == "exact":
                keep = np.isclose(points[args.x], threshold)
            else:
                keep = (points[args.x] >= threshold) & (points[args.x] <= upper)
            part = points[keep].copy()
            part[X_THRESHOLD_COLUMN] = threshold
            parts.append(part)
        points = pd.concat(parts, ignore_index=True)
    elif args.rangex is not None and args.x is not None:
        points[args.x] = points[args.x].astype(float)
        print(f"Applying x-axis range filter: {args.rangex[0]} to {args.rangex[1]}")
        points = points[(points[args.x] >= args.rangex[0]) & (points[args.x] <= args.rangex[1])]

    if binomial and total_column is None:
        # Totals recovered from the stored efficiency, before any rescaling of --y.
        total_column = f"{pass_column}Total"
        passed, efficiency = points[pass_column].astype(float), points[y].astype(float)
        points[total_column] = (passed * args.efficiency_scale / efficiency).round()

    if auto_binomial:
        # The cells keep the stored efficiency's scale (a fraction or percent).
        efficiency = points[y].astype(float) * points[total_column].astype(float) / points[pass_column].astype(float)
        efficiency = efficiency[np.isfinite(efficiency)]
        efficiency_scale = 100.0 if len(efficiency) and float(np.median(efficiency)) > 2 else 1.0
        uncertainty.warn_interval(args, y, y, "clopper_pearson", f"{pass_column}/{total_column}")
    if automatic and not auto_binomial and len(points) and uncertainty.is_counts(points[y]):
        if args.operation == "sum" or _one_row_per_cell(points, row_index, args):
            poisson = y
            uncertainty.warn_interval(args, y, y, "poisson")
    if args.error_mode in ("std", "sem") and not args.no_error and len(points) and uncertainty.is_counts(points[y]):
        rprint(f"[yellow]Warning:[/yellow] {y} holds counts: --error_mode {args.error_mode} gives their spread, "
               f"not their uncertainty (style guide U10); --poisson {y} prints Garwood intervals.")
    if poisson:
        # The counts as stored, before --multiply rescales --y.
        points["_PoissonCount"] = points[poisson].astype(float)

    variable_column = args.variable_name if args.variable_name in points.columns else "Variable"
    for item in args.multiply_variable or []:
        variable, factor = item.rsplit("=", 1)
        mask = points[variable_column].astype(str) == variable
        for column in [y, *([y_error] if y_error in points.columns else []), *(args.error_band or [])]:
            points.loc[mask, column] = points.loc[mask, column] * float(factor)

    if args.derived_variable:
        extra = []
        for item in args.derived_variable:
            new_name, ratio = item.split("=", 1)
            source, divisor = ratio.rsplit("/", 1)
            part = points[points[variable_column].astype(str) == source].copy()
            part[variable_column] = new_name
            part[y] = part[y] / float(divisor)
            if y_error in part.columns:
                part[y_error] = part[y_error] / float(divisor)
            extra.append(part)
        points = pd.concat([points, *extra], ignore_index=True)

    if args.multiply is not None:
        points[y] = points[y] * args.multiply
        for band_column in args.error_band or []:
            points[band_column] = points[band_column] * args.multiply
        if y_error in points.columns:
            points[y_error] = points[y_error] * args.multiply

    keys = row_index + ([args.column_group] if group_values else []) + [args.variable_name]
    from_spread = args.error_mode in ("std", "sem")
    has_error = (y_error in points.columns or from_spread) and not args.no_error
    op = args.operation
    if args.error_band and not args.no_error:
        table = points.groupby(keys).agg({column: [op] for column in [y, *band_columns]})
        band_variables = args.error_band_variables
        table[y] = table.apply(
            lambda row: format_with_band(row, args=args)
            if band_variables is None or row.name[-1] in band_variables
            else format_value(row, args=args),
            axis=1,
        )
        table = table.drop(columns=[(column, op) for column in band_columns])
    elif binomial:
        # Counts pool over the cell's rows: value and interval are those of sum(PASS)/sum(TOTAL).
        counts = points.groupby(keys)[[pass_column, total_column]].sum()
        scale = efficiency_scale * (args.multiply if args.multiply is not None else 1)
        cells = []
        for passed, total in zip(counts[pass_column], counts[total_column]):
            if not total > 0:
                cells.append("---")
                continue
            low, high = clopper_pearson(passed, total, args.confidence_level)
            cells.append(format_with_interval(scale * passed / total, scale * low, scale * high, args=args))
        table = pd.DataFrame({(y, op): cells}, index=counts.index)
    elif poisson:
        # Counts pool over the cell's rows: value and interval are those of the summed count.
        counts = points.groupby(keys)["_PoissonCount"].sum()
        factor = args.multiply if args.multiply is not None else 1
        cells = []
        for n in counts:
            low, high = garwood(n, args.confidence_level)
            cells.append(format_with_interval(factor * n, factor * float(low), factor * float(high), args=args))
        table = pd.DataFrame({(y, op): cells}, index=counts.index)
    elif has_error:
        if not from_spread:
            _check_bounds(points, y, y_error, args)
        if from_spread:
            # The error comes from the spread of --y itself.
            points[y_error] = points[y]
        table = points.groupby(keys).agg({y: [op], y_error: _error_aggregator(args)})
        table[y] = table.apply(lambda row: format_with_error(row, args=args), axis=1)
        table = table.drop(columns=[(y_error, "<lambda>")])
    else:
        table = points.groupby(keys).agg({y: [op]})
        table[y] = table.apply(lambda row: format_value(row, args=args), axis=1)
    table.columns = table.columns.droplevel(1)

    if args.count_column:
        counts = points.groupby(keys)[args.count_column].sum().reindex(table.index).fillna(0).astype(int)
        number = (lambda n: f"\\num{{{n}}}") if args.siunitx else str
        table[y] = [f"{value} ({number(n)})" if n > 0 else "--" for value, n in zip(table[y], counts)]

    if group_values:
        table = table.reset_index()
        group_key = [args.column_group, args.variable_name]
    else:
        group_key = args.variable_name
    value_name = args.variable_title if args.variable_title is not None else y
    table = table.rename(columns={y: value_name}).pivot_table(
        index=row_index, columns=group_key, values=[value_name], aggfunc="first"
    )

    # Row labels from the (group, Config) index, unless the layout is custom.
    if not custom_rows:
        if args.name_columns:
            show = (False, True) if n_configs <= 2 else (True, True)
        elif n_names <= 1:
            show = (True, False) if n_configs <= 2 else (True, True)
        elif n_configs == 1:
            show = (False, True)
        else:
            show = (True, True)
        table.index = table.index.map(lambda x: _row_label(x, group, *show))
        table.index.name = "Particle" if n_names > 1 and not args.name_columns else "Configuration"

    if args.x_thresholds is not None:
        label = args.x_threshold_label.format
        if isinstance(table.index, pd.MultiIndex):
            level = table.index.names.index(X_THRESHOLD_COLUMN)
            table.index = table.index.set_levels([label(v) for v in table.index.levels[level]], level=level)
        else:
            table.index = table.index.map(label)
        table.index.names = [args.x_threshold_title if n == X_THRESHOLD_COLUMN else n for n in table.index.names]

    if args.row_name and args.row_name_mapping:
        # Rename the --row_name values and order them like the mapping keys.
        row_mapping = _mapping(args.row_name_mapping)
        is_multi = isinstance(table.index, pd.MultiIndex)
        present = list(dict.fromkeys(table.index.get_level_values(args.row_name) if is_multi else table.index))
        ordered = [v for v in row_mapping if v in present] + [v for v in present if v not in row_mapping]
        if is_multi:
            table = table.reindex(ordered, level=args.row_name).rename(index=row_mapping, level=args.row_name)
        else:
            table = table.reindex(ordered).rename(index=row_mapping)

    if group_values:
        wanted = pd.MultiIndex.from_tuples(
            [(table.columns.get_level_values(0)[0], g, v) for g in group_values for v in args.variables]
        )
        table = table.reindex(columns=wanted)
    else:
        table = table.reindex(columns=args.variables, level=1)

    variable_mapping = _mapping(args.variable_mapping) if not group_values else {}
    if variable_mapping:
        present = list(dict.fromkeys(table.columns.get_level_values(1)))
        ordered = [v for v in variable_mapping if v in present] + [v for v in present if v not in variable_mapping]
        table = table.reindex(columns=ordered, level=1)

    if not custom_rows:
        if n_configs == 1 and n_names > 1 and not args.name_columns:
            table = table.reindex(style.mappings.get("particle_order", []), level="Particle")
        if (n_configs > 2 and n_names == 1) or (args.name_columns and n_configs > 2):
            table = table.reindex(style.mappings.get("config_order", []), level="Configuration")

    # Column titles: --variable_mapping, then component names (--name_columns), then units.
    units = dict(zip(args.variables, args.variable_units)) if args.variable_units is not None else {}
    if (variable_mapping or args.name_columns or units) and not group_values:
        component = _mapping("component")

        def _display(raw):
            if raw in variable_mapping:
                label = variable_mapping[raw]
            elif args.name_columns and isinstance(raw, str):
                label = component.get(raw, raw.capitalize())
            else:
                label = raw
            unit = units.get(raw)
            return f"{label} ({unit})" if unit else label

        table.columns = pd.MultiIndex.from_tuples([(c[0], _display(c[1])) for c in table.columns])

    table = table.dropna(how="all")
    if args.missing is not None:
        table = table.fillna(args.missing)

    if args.block_rows and (args.row_name or args.x_thresholds is not None):
        # Blocks follow --configs, rows inside a block follow --row_order.
        config_rank = {config_dict.get(c, c): i for i, c in enumerate(args.configs or [])}
        row_rank = {v: i for i, v in enumerate(args.row_order or [])}
        order = [
            (config_rank.get(idx[-2], len(config_rank)), row_rank.get(idx[-1], len(row_rank)), idx[-1] if args.row_name else i)
            for i, idx in enumerate(table.index)
        ]
        table = table.iloc[sorted(range(len(order)), key=order.__getitem__)]
    elif args.melt:
        # Melted tables: rows follow --configs (labels may start with the group).
        names = [str(config_dict.get(c, c)) for c in args.configs or []]

        def _rank(idx):
            label = str(idx[-1] if isinstance(idx, tuple) else idx)
            return next((i for i, n in enumerate(names) if label == n or label.endswith(" " + n)), len(names))

        order = [_rank(idx) for idx in table.index]
        table = table.iloc[sorted(range(len(order)), key=order.__getitem__)]

    table = table.reset_index()

    if group_values:
        if args.column_group_drop:
            drop = {tuple(item.split("=", 1)) for item in args.column_group_drop}
            table = table[[c for c in table.columns if (c[1], c[2]) not in drop]]
        titles = dict(zip(group_values, args.column_group_titles or group_values))
        variable_titles = dict(zip(args.variables, args.variable_titles or args.variables))
        table.columns = pd.MultiIndex.from_tuples(
            [(titles.get(c[1], c[1]), variable_titles.get(c[2], c[2])) if c[1] != "" else (c[0], "") for c in table.columns]
        )

    if args.row_titles and args.row_order and args.row_name:
        row_titles = dict(zip(args.row_order, args.row_titles))
        for col in table.columns:
            if col[0] == args.row_name:
                table[col] = table[col].map(lambda v: row_titles.get(v, v))
    return table


def _number(value, args):
    """A statistic as text: --sig_figs significant figures, else --decimals (2)."""
    if value is None or not np.isfinite(value):
        return args.missing or "---"
    if args.sig_figs:
        return f"{value:.{args.sig_figs}g}"
    return f"{value:.{2 if args.decimals is None else args.decimals}f}"


def _row_key(args):
    return args.row_name or args.iterable


def build_stats_table(df, args):
    """--stats: one row per data row, the statistics of its -x/-y arrays as
    columns ("Mean x", "Var y", "Corr", "Line", ...; sample variance)."""
    rows = filter_dataframe(df, args)
    key = _row_key(args)
    x_name, y_name = args.x or "x", args.y or "y"
    records = []
    for _, row in rows.iterrows():
        y = np.asarray(row[args.y], dtype=float).ravel()
        x = np.asarray(row[args.x], dtype=float).ravel() if args.x else None
        finite = np.isfinite(y) & (np.isfinite(x) if x is not None else True)
        y, x = y[finite], (x[finite] if x is not None else None)
        record = {key or "Row": row[key] if key and key in row else len(records) + 1}
        for stat in args.stats:
            arrays = [(x_name, x), (y_name, y)] if x is not None else [(y_name, y)]
            if stat in ("mean", "var", "std", "median"):
                for name, values in arrays:
                    value = {"mean": np.mean, "median": np.median,
                             "var": lambda v: np.var(v, ddof=1), "std": lambda v: np.std(v, ddof=1)}[stat](values)
                    record[f"{stat.capitalize()} {name}"] = _number(value, args)
            elif stat == "n":
                record["N"] = str(len(y))
            elif x is None:
                rprint(f"[yellow]Warning:[/yellow] --stats {stat} needs -x; column skipped.")
            elif stat == "corr":
                record["Corr"] = _number(np.corrcoef(x, y)[0, 1], args)
            elif stat == "line":
                slope, intercept = np.polyfit(x, y, 1)
                sign = "-" if intercept < 0 else "+"
                record["Line"] = f"${y_name} = {_number(slope, args)}\\,{x_name} {sign} {_number(abs(intercept), args)}$"
        records.append(record)
    return pd.DataFrame(records)


def build_fit_params_table(df, args):
    """--fit_params: one row per stored fit, ``label`` columns holding
    value $\\pm$ error in each parameter's ParamsFormat (else --decimals)."""
    rows = filter_dataframe(df, args)
    if "Params" in rows.columns:
        rows = rows[rows["Params"].apply(lambda p: isinstance(p, (list, tuple, np.ndarray)))]
    key = _row_key(args)
    records = []
    for _, row in rows.iterrows():
        params = list(row["Params"])
        sequence = (list, tuple, np.ndarray)
        errors = list(row["ParamsError"]) if "ParamsError" in row and isinstance(row["ParamsError"], sequence) else [None] * len(params)
        labels = (list(row["ParamsLabel"]) if "ParamsLabel" in row and isinstance(row["ParamsLabel"], sequence)
                  else [f"p{i}" for i in range(len(params))])
        formats = list(row["ParamsFormat"]) if "ParamsFormat" in row and isinstance(row["ParamsFormat"], sequence) else [None] * len(params)
        record = {key or "Fit": row[key] if key and key in row else len(records) + 1}
        for label, value, error, fmt in zip(labels, params, errors, formats):
            fmt = fmt or f".{2 if args.decimals is None else args.decimals}f"
            text = format(value, fmt)
            if error is not None and not args.no_error:
                text = f"${text} \\pm {format(error, fmt)}$"
            record[label] = text
        records.append(record)
    return pd.DataFrame(records)


def _stage_total(rows, args):
    """(events, error or None, integer?) of the rows of one stage and sample: the sum of their -y values
    (inside --rangex of -x), the error from {y}Error in quadrature."""
    total, variance, has_error, integer = 0.0, 0.0, True, True
    error_column = f"{args.y}Error"
    for _, row in rows.iterrows():
        y = np.atleast_1d(np.asarray(row[args.y], dtype=float))
        keep = np.isfinite(y)
        if args.x and args.rangex is not None and args.x in row.index:
            x = np.atleast_1d(np.asarray(row[args.x], dtype=float))
            keep &= (x >= args.rangex[0]) & (x <= args.rangex[1])
        total += float(np.sum(y[keep]))
        integer &= bool(np.all(np.isclose(y[keep], np.round(y[keep]))))
        if error_column in row.index and row[error_column] is not None and np.size(row[error_column]):
            error = np.atleast_1d(np.asarray(row[error_column], dtype=float))
            variance += float(np.sum(error[keep] ** 2)) if error.size == y.size else np.nan
        else:
            has_error = False
    error = np.sqrt(variance) if has_error and np.isfinite(variance) else None
    return total, error, integer


def _efficiency(passed, total, integer, args):
    """An efficiency cell: Clopper-Pearson for counts, a binomial error otherwise; '---' without entries."""
    if not total > 0:
        return "---"
    scale = args.efficiency_scale
    if integer:
        low, high = clopper_pearson(round(passed), round(total), args.confidence_level)
        return format_with_interval(scale * passed / total, scale * low, scale * high, args=args)
    efficiency = min(max(passed / total, 0.0), 1.0)
    error = np.sqrt(efficiency * (1 - efficiency) / total)
    return format_with_interval(scale * efficiency, scale * (efficiency - error), scale * (efficiency + error), args=args)


def build_cutflow_table(df, args):
    """--cutflow: one row per stage, per sample the events with their error and the relative and
    cumulative efficiencies (columns under the sample name when there are several)."""
    rows = filter_dataframe(df, args)
    stage_column = args.variable_name
    if stage_column not in rows.columns:
        raise KeyError(f"--cutflow: no stage column '{stage_column}' (set --variable_name)")
    present = list(dict.fromkeys(rows[stage_column].tolist()))
    stages = [v for v in args.variables if v in present] if args.variables not in (None, [""]) else present
    samples = list(dict.fromkeys(rows[args.iterable].tolist())) if args.iterable else [None]
    unit = r" (\%)" if args.efficiency_scale == 100 else ""  # escaped: the header is LaTeX
    stage_title = args.first_header or stage_column
    columns = {(stage_title, ""): [str(stage) for stage in stages]}
    warned = False
    for sample in samples:
        subset = rows if sample is None else rows[rows[args.iterable] == sample]
        totals = [_stage_total(subset[subset[stage_column] == stage], args) for stage in stages]
        events, relative, cumulative = [], [], []
        for i, (total, error, integer) in enumerate(totals):
            if error is not None:
                events.append(format_with_error({(args.y, args.operation): total, (f"{args.y}Error", "<lambda>"): error},
                                                args=args))
            elif integer:
                low, high = garwood(total, args.confidence_level)
                events.append(format_with_interval(total, float(low), float(high), args=args))
            else:
                events.append(format_value({(args.y, args.operation): total}, args=args))
            if not integer and not warned:
                rprint("[yellow]Warning:[/yellow] --cutflow: the yields are not integer counts; the efficiencies get "
                       "a binomial error instead of the Clopper-Pearson interval.")
                warned = True
            if i == 0:
                relative.append("---")
                cumulative.append("---")
                continue
            both_integer = integer and totals[i - 1][2]
            relative.append(_efficiency(total, totals[i - 1][0], both_integer, args))
            cumulative.append(_efficiency(total, totals[0][0], integer and totals[0][2], args))
        group = "" if sample is None else str(sample)
        columns[(group, "Events")] = events
        columns[(group, f"Rel. eff.{unit}")] = relative
        columns[(group, f"Cum. eff.{unit}")] = cumulative
    table = pd.DataFrame(columns)
    if samples == [None]:
        table.columns = [c[1] or c[0] for c in table.columns]
    return table


def blocked_tabular(table, args, label_mapping, n_group):
    """Booktabs tabular with one block of rows per configuration; the first
    ``n_group`` columns form the block label (shown on its first row)."""
    cols = list(table.columns)
    n_lead = sum(1 for c in cols if c[1] == "")
    value_cols = cols[n_lead:]
    groups = []
    for c in value_cols:
        if groups and groups[-1][0] == c[0]:
            groups[-1][1] += 1
        else:
            groups.append([c[0], 1])
    lines = [f"\\begin{{tabular}}{{ll{'c' * len(value_cols)}}}", "\\toprule"]
    # No group row when every value column sits under one empty title.
    if not (len(groups) == 1 and not str(groups[0][0]).strip()):
        lines.append(" & " + "".join(f" & \\multicolumn{{{n}}}{{c}}{{{t}}}" for t, n in groups) + " \\\\")
    lines.append(" & ".join(["Configuration", str(args.row_name_title or args.row_name)] + [c[1] for c in value_cols]) + " \\\\")
    lines.append("\\midrule")
    previous = None
    for _, row in table.iterrows():
        block = tuple(row.iloc[:n_group])
        first = " ".join(str(v) for v in block)
        first = label_mapping.get(first, first)
        if block == previous:
            first = ""
        elif previous is not None:
            lines.append("\\addlinespace")
        previous = block
        name = str(row.iloc[n_group])
        cells = [first, label_mapping.get(name, name)] + [str(v) for v in row.iloc[n_lead:]]
        lines.append(" & ".join(cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    return "\n".join(lines) + "\n"


HTML_TEMPLATE = """
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8">
            <style>
                body {
                    font-family: Arial, sans-serif;
                    margin: 20px;
                }
                table {
                    border-collapse: collapse;
                    margin-top: 20px;
                }
                th, td {
                    border: 1px solid #ddd;
                    padding: 8px;
                    text-align: center;
                }
                th {
                    background-color: #4CAF50;
                    color: white;
                }
                tr:nth-child(even) {
                    background-color: #f2f2f2;
                }
                tr:hover {
                    background-color: #ddd;
                }
                td:first-child, th:first-child {
                    text-align: left;
                }
            </style>
        </head>
        <body>
            <h1>TITLE</h1>
        TABLE
        </body>
        </html>
        """


def _header_text(column):
    if isinstance(column, tuple):
        return " ".join(str(level) for level in column if str(level).strip())
    return str(column)


def markdown_table(table, title=None):
    """``table`` as a Markdown pipe table, below its ``title`` in bold: the
    first column left-aligned, the others centred (as the LaTeX ``l c c
    ...``); levels of a multi-level header are joined, LaTeX in the cells is
    kept as written."""
    def cell(value):
        return str(value).replace("|", "\\|").replace("\n", " ")

    header = [cell(_header_text(c)) for c in table.columns]
    rows = ["| " + " | ".join(header) + " |", "|" + "|".join([":---"] + [":---:"] * (len(header) - 1)) + "|"]
    rows += ["| " + " | ".join(cell(v) for v in row) + " |" for row in table.itertuples(index=False)]
    return (f"**{title}**\n\n" if title else "") + "\n".join(rows) + "\n"


# A document whose page is the size of the tabular (no float, caption or label: those belong to a paper).
PDF_TEMPLATE = r"""\documentclass{article}
\usepackage[T1]{fontenc}
\usepackage{amsmath,booktabs}
\IfFileExists{siunitx.sty}{\usepackage{siunitx}}{}
\IfFileExists{multirow.sty}{\usepackage{multirow}}{}
\pagestyle{empty}
\newsavebox\plotipustable
\begin{document}
\begin{lrbox}{\plotipustable}
TABULAR\end{lrbox}
\pdfpagewidth=\dimexpr\wd\plotipustable+2em\relax
\pdfpageheight=\dimexpr\ht\plotipustable+\dp\plotipustable+2em\relax
\hoffset=-1in \voffset=-1in \oddsidemargin=1em \topmargin=1em \headheight=0pt \headsep=0pt
\parindent=0pt \topskip=0pt
\vbox to 0pt{\usebox\plotipustable\vss}
\end{document}
"""


def pdf_source(tabular):
    """The LaTeX document of :func:`write_pdf` for a ``tabular`` environment."""
    return PDF_TEMPLATE.replace("TABULAR", tabular, 1)


def write_pdf(path, tabular):
    """Compile a ``tabular`` environment with pdflatex into ``path``, on a
    page cropped to the table."""
    import shutil
    import subprocess
    import tempfile

    if shutil.which("pdflatex") is None:
        raise SystemExit("--pdf needs pdflatex (a LaTeX installation with booktabs) on the PATH.")
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "table.tex"
        source.write_text(pdf_source(tabular))
        result = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", source.name], cwd=work,
                                capture_output=True, text=True)
        if result.returncode:
            errors = [line for line in result.stdout.splitlines() if line.startswith("!")]
            raise SystemExit(f"--pdf: pdflatex failed: {'; '.join(errors) or result.stdout[-500:]}")
        shutil.copyfile(Path(work) / "table.pdf", path)


def run(args):
    if args.bare:
        args.table_env = "none"
    # The formatters read the aggregation as ``operation``.
    args.operation = ("stats" if args.stats else "fit_params" if args.fit_params else "cutflow" if args.cutflow
                      else args.agg)
    if args.variable_name is None:
        args.variable_name = "Particle" if args.name_columns else "Variable"

    df = import_data(args)
    if args.error_column and args.error_column in df.columns:
        df[f"{args.y}Error"] = df[args.error_column]
    if args.rename_names:
        rename = dict(pair.split("=", 1) for pair in args.rename_names)
        if "Name" in df.columns:
            df["Name"] = df["Name"].replace(rename)
        if args.names:
            args.names = list(dict.fromkeys(rename.get(n, n) for n in args.names))
    if df.empty:
        print("No data to plot. Exiting.")
        return None

    for spec in args.add_column or []:
        hook, _, column = spec.partition("=")
        if hook not in registry.table_columns:
            raise KeyError(f"No table column builder '{hook}' (available: {', '.join(registry.table_columns)})")
        df = registry.table_columns[hook](df, args, column or hook)
    if args.melt:
        df = _melt(df, args)
    if args.multiply_row is not None:
        # Per-config factors, keyed by the raw --configs values.
        factors = df["Config"].map(dict(zip(args.configs, args.multiply_row))).fillna(1.0)
        for column in [args.y, f"{args.y}Error", *(args.error_band or [])]:
            if column in df.columns:
                df[column] = _scale(df[column], factors)
    df = derive_columns(df, args.derive_column)

    if args.cutflow:
        table = build_cutflow_table(df, args)
    elif args.stats or args.fit_params:
        table = build_stats_table(df, args) if args.stats else build_fit_params_table(df, args)
    else:
        table = build_table(df, args)
    print(table.to_string(index=False))

    label_mapping = _mapping(args.label_mapping)
    if label_mapping:
        table.iloc[:, 0] = table.iloc[:, 0].map(lambda v: label_mapping.get(v, v))
    if args.first_header is not None:
        first = table.columns[0]
        new_first = (args.first_header,) + tuple("" for _ in first[1:]) if isinstance(first, tuple) else args.first_header
        table.columns = [new_first] + list(table.columns[1:])
        if isinstance(first, tuple):
            table.columns = pd.MultiIndex.from_tuples(table.columns)
    if args.it is not None and 0 <= args.it < table.shape[1]:
        table.iloc[:, args.it] = "\\textit{" + table.iloc[:, args.it] + "}"
    if args.emph is not None and 0 <= args.emph < table.shape[1]:
        table.iloc[:, args.emph] = "\\emph{" + table.iloc[:, args.emph] + "}"

    filename = args.output_name or make_name_from_args(args, prefix=None, suffix="table.tex")
    if args.table_env == "none":
        filename = filename.replace(".tex", "_tabular.tex")
    elif args.no_tabular:
        filename = filename.replace(".tex", "_no_tabular.tex")
    elif args.no_table:
        filename = filename.replace(".tex", "_no_table.tex")

    caption = args.caption
    if caption is None and args.caption_file is not None:
        caption = resolve_caption_file(args.caption_file)
    if caption is None:
        caption = args.title

    def latex_text(bare=False):
        """The .tex file; ``bare``: the tabular alone (for --pdf), without caption, float or trimming."""
        if args.block_rows:
            n_group = (1 if args.row_group else 0) + (0 if args.drop_config else 1)
            tabular = blocked_tabular(table, args, label_mapping, n_group)
        else:
            tabular = table.to_latex(index=False, column_format="l" + "c" * (table.shape[1] - 1),
                                     multicolumn_format="c", bold_rows=False, escape=False)
        width = table.shape[1]
        if args.flat_header:
            # Drop an empty column-group row: its row-label cell moves down to the column titles.
            tabular = re.sub(r"^(.*?) & \\multicolumn\{\d+\}\{c\}\{\} \\\\\n *& ", r"\1 & ", tabular, count=1, flags=re.M)
        if args.header_title:
            tabular = tabular.replace("\\toprule\n", f"\\multicolumn{{{width}}}{{c}}{{{args.header_title}}} \\\\\n\\toprule\n", 1)
        if args.title:
            title_row = f"\\multicolumn{{{width}}}{{c}}{{{args.title}}} \\\\\n\\midrule\n"
            tabular = tabular.replace("\\toprule\n", "\\toprule\n" + title_row, 1)
        if args.footer_rows:
            rows = "".join(row.strip().removesuffix("\\\\").rstrip() + " \\\\\n" for row in args.footer_rows)
            tabular = tabular.replace("\\bottomrule", f"\\midrule\n{rows}\\bottomrule", 1)
        if args.heading:
            tabular = f"\\centering\n{args.heading}\\\\\n{tabular}"
        if bare:
            return tabular
        if caption is not None and args.table_env != "none":
            label = f"\\label{{{args.label}}}\n" if args.label else ""
            tabular = (f"\\begin{{{args.table_env}}}[t]\n{tabular}\\caption{{{caption}}}\n{label}"
                       f"\\end{{{args.table_env}}}\n")
        if args.no_table or args.no_tabular:
            tabular = trim_environment_lines(tabular, no_table=True, no_tabular=args.no_tabular)
        return tabular

    def write_latex(path):
        with open(path, "w") as handle:
            handle.write(latex_text())

    from ..selection import report_unmatched_removals

    report_unmatched_removals(args)
    capture = _capture.current()
    if capture is not None:
        capture.tables.append(_capture.TableText(frame=table.copy(), latex=latex_text(),
                                                 html=table.to_html(index=False, border=0), markdown=markdown_table(table, args.title)))
    save_table_to_paths(write_latex, args.output, filename)

    if args.markdown:
        def write_markdown(path):
            with open(path, "w") as handle:
                handle.write(markdown_table(table, args.title))

        save_table_to_paths(write_markdown, args.output, make_name_from_args(args, prefix=None, suffix="table.md"))
    if args.pdf:
        save_table_to_paths(lambda path: write_pdf(path, latex_text(bare=True)), args.output,
                            filename[:-len(".tex")] + ".pdf" if filename.endswith(".tex") else filename + ".pdf")

    if args.html:
        content = (HTML_TEMPLATE.replace("TITLE", html.escape(args.title or "Table"), 1)
                   .replace("TABLE", table.to_html(index=False, border=0), 1))

        def write_html(path):
            with open(path, "w") as handle:
                handle.write(content)

        save_table_to_paths(write_html, args.output, make_name_from_args(args, prefix=None, suffix="table.html"))
    return filename


# --- Legacy command lines ------------------------------------------------------------


def _legacy_aggregate_table(tokens):
    from ..legacy import option_values, rename

    score = option_values(tokens, "--adjcl_selection_score")
    tokens = rename(tokens, {"--operation": "--agg", "--adjcl_selection_score": None, "--note": None})
    # The old script always built an upper-cased Geometry (config prefix) row level.
    tokens += ["--derive_column", "Geometry=prefix:Config:upper", "--row_group", "Geometry"]
    if score:
        tokens += ["--add_column", f"adjcl_selection_score={score[0]}"]
    return tokens


LEGACY = {"script_aggregate_table": _legacy_aggregate_table}
