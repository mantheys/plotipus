# Python

```python
import pandas as pd
import plotipus

df = pd.read_pickle("input/data/Distributions.pkl")   # or any DataFrame of the same shape
fig = plotipus.line(df, x="Bin", y="Counts", hue="Sample", lower="ratio").figure
```

## One function per kind

`plotipus.line(data, **options)` draws what `plotipus line` draws and returns
a `Plot`: `.figure` is the matplotlib Figure (`.figures` when `configs=`
draws several), and Jupyter shows it inline. Nothing is written unless you
ask: `save=True` (or `output=`, `format=`) writes the files the command line
would, under the same names, and `.paths` lists them. `line` is the first
kind with a function; the others follow, and `plotipus.plot` (below) runs
every kind.

`data` is a DataFrame (one row per series, array cells, the
[DataFrame convention](../README.md#your-own-data)), a dict of DataFrames by
name (`configs=`/`names=` select rows by their `Config`/`Name` columns), or
data file names as `--datafile` takes them (a path, or a name under the
project's `data_root`). A DataFrame is named `name="data"` in the default
title and file name.

Every option of `plotipus line --help` is a keyword, by its long name; the
keywords are read from the command-line parser, so the two cannot differ:

| command line | keyword |
|---|---|
| `-x E -y N` | `x="E", y="N"` |
| `--hue Sample` (also `--iterable`) | `hue="Sample"` (also `iterable=`) |
| `--style Stage`, `--facet a b` | `style="Stage"`, `facet=["a", "b"]` |
| `--stacked`, `--no-sci_in_label` | `stacked=True`, `sci_in_label=False` |
| `--lower_rangey 0.5 1.5` | `lower_rangey=(0.5, 1.5)` |
| `--lower ratio --lower column:Pull` | `lower=["ratio", "column:Pull"]` |

An unknown keyword raises `TypeError` (with the closest names), a plot that
cannot be drawn (a missing file or column, an invalid value) raises
`plotipus.PlotipusError`. The progress output is left out (`quiet=False`
prints it); plotipus's warnings are issued as `plotipus.PlotipusWarning`.
The functions leave matplotlib's backend alone and keep no figure open in
pyplot. The [web gallery](https://mantheys.github.io/plotipus/#gallery)
shows every `line` command as such a call (its Shell / Python switch).

## The command line from Python

```python
import plotipus

plotipus.plot("line", "--datafile", "Distributions", "-x", "Bin", "-y", "Counts", "--hue", "Sample")

from plotipus import load_frame, plot_data, create_common_subplots, format_with_error, style
style.configure("my_style.json")
fig, ax = create_common_subplots()
```

`plotipus.plot(kind, *arguments)` takes the words of a command line after
`plotipus KIND`, one string each, and draws, saves and prints exactly what
the command does. Every command of the [options reference](options.md) is
therefore also a Python call: for instance

```python
import plotipus

plotipus.plot(
    "map",
    "--datafile", "Posterior",
    "--corner", "Strength", "Mass", "Width",
    "--contour",
    "--corner_labels", r"$\mu$", "$m$ (GeV)", r"$\Gamma$ (GeV)",
)
```

LaTeX labels read best as raw strings (`r"$\mu$"`): the quotes a shell needs
around them are not part of the argument.

`load_frame(path)` reads one data file (`.pkl` or `.parquet`) as a
DataFrame; `save_frame(frame, path)` writes a frame as Parquet, array cells
(also 2D) included, so that `load_frame` and `--datafile` read it back
unchanged. Parquet needs pyarrow (`pip install 'plotipus[parquet]'`).
