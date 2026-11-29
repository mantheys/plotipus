"""The keyword-argument Python API (plotipus.api): plotipus.line(df, ...)."""

import inspect
import os
import subprocess
import sys
import warnings
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure

import plotipus
from plotipus import api
from plotipus.kinds import line as line_kind


@pytest.fixture
def spectra():
    x = np.arange(0.5, 10, 1.0)
    rows = []
    for config in ("Nominal", "Shifted"):
        for sample, scale in (("A", 1.0), ("B", 2.0)):
            rows.append({"Energy": x, "Counts": scale * np.exp(-x / 3), "CountsError": 0.01 * np.ones_like(x),
                         "Sample": sample, "Stage": "Raw", "Config": config})
    return pd.DataFrame(rows)


# --- The keywords cannot drift from the parser ------------------------------------------


def test_every_parser_option_is_a_keyword():
    parser = line_kind.build_parser()
    dests = {k.dest for k in api.keywords("line").values()}
    missing = sorted({a.dest for a in parser._actions if a.option_strings and a.dest not in api.EXCLUDED} - dests)
    assert not missing, f"options of `plotipus line` with no keyword of plotipus.line(): {missing}"


def test_every_named_parameter_is_a_parser_option():
    table = api.keywords("line")
    parameters = set(inspect.signature(plotipus.line).parameters) - api.OWN
    assert parameters <= set(table), sorted(parameters - set(table))
    # A named parameter is the documented spelling of its option.
    assert all(table[p].name == p for p in parameters), [p for p in parameters if table[p].name != p]


@pytest.mark.parametrize("options, argv", [
    ({"x": "E", "y": "N", "hue": "Sample"}, ["-x", "E", "-y", "N", "--hue", "Sample"]),
    ({"x": "E", "y": "N", "iterable": "Sample", "style": "Stage"}, ["-x", "E", "-y", "N", "--hue", "Sample", "-c", "Stage"]),
    ({"y": "N", "lower": ["ratio", "column:S"]}, ["-y", "N", "--lower", "ratio", "--lower", "column:S"]),
    ({"y": "N", "lower": "ratio", "lower_rangey": (0.5, 1.5)}, ["-y", "N", "--lower", "ratio", "--lower_rangey", "0.5", "1.5"]),
    ({"y": "N", "select": ["Stage", "Raw"], "stacked": True}, ["-y", "N", "--select", "Stage", "Raw", "--stacked"]),
    ({"y": "N", "sci_in_label": False, "logy": True, "logx": False}, ["-y", "N", "--no-sci_in_label", "--logy"]),
    ({"y": "N", "error_label": False, "facet": ["a", "b"]}, ["-y", "N", "--no-error_label", "--variables", "a", "b"]),
    ({"y": "N", "horizontal": [-1, 2.5], "title": "-- a title"}, ["-y", "N", "--horizontal", "-1", "2.5", "--title=-- a title"]),
    ({"y": "N", "output": Path("out"), "format": ["png", "pdf"]}, ["-y", "N", "-o", "out", "--format", "png", "pdf"]),
])
def test_keywords_parse_as_the_command_line(options, argv):
    parser = line_kind.build_parser()
    from_keywords = parser.parse_args(["--datafile", "D", *api.to_argv("line", options)])
    assert from_keywords == parser.parse_args(["--datafile", "D", *argv])


@pytest.mark.parametrize("options, match", [
    ({"lowr": "ratio"}, "did you mean lower"),
    ({"hue": "A", "iterable": "B"}, "two spellings"),
    ({"stacked": "yes"}, "True or False"),
    ({"y": ["N", "M"]}, "one value"),
    ({"show": True}, "unexpected keyword"),
])
def test_keyword_errors(options, match):
    with pytest.raises(TypeError, match=match):
        api.to_argv("line", options)


# --- Drawing ----------------------------------------------------------------------------


def test_dataframe_in_memory(make_project, spectra):
    out = make_project({})
    backend = matplotlib.get_backend()
    result = plotipus.line(spectra[spectra.Config == "Nominal"], x="Energy", y="Counts", hue="Sample", lower="ratio")
    assert isinstance(result, plotipus.Plot) and isinstance(result.figure, Figure)
    assert result.paths == [] and not out.exists()  # nothing written by default
    assert len(result.figure.axes) == 2  # upper and lower panel
    assert plt.get_fignums() == []  # detached from pyplot: Jupyter shows the returned Plot once
    assert matplotlib.get_backend() == backend
    assert result._repr_png_()[:4] == b"\x89PNG"


def test_quiet_by_default(make_project, spectra, capsys):
    make_project({})
    frame = spectra.drop(columns="CountsError")
    with pytest.warns(api.PlotipusWarning, match="no error column"):
        plotipus.line(frame[frame.Config == "Nominal"], x="Energy", y="Counts", hue="Sample")
    assert capsys.readouterr().out == ""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        plotipus.line(spectra, x="Energy", y="Counts", hue="Sample", quiet=False)
    assert "Plotting for Config" in capsys.readouterr().out


def test_dict_of_frames_and_configs(make_project, spectra):
    make_project({})
    result = plotipus.line({"Spectra": spectra}, x="Energy", y="Counts", hue="Sample", configs=["Nominal", "Shifted"])
    assert len(result.figures) == 2
    with pytest.raises(ValueError, match="use .figures"):
        _ = result.figure
    assert result._repr_html_().count("<img") == 2


def test_save_writes_what_the_command_line_writes(make_project, spectra, tmp_path):
    make_project({"Spectra": spectra})
    argv = ["--datafile", "Spectra", "-x", "Energy", "-y", "Counts", "--hue", "Sample", "--lower", "ratio"]
    env = {**os.environ, "MPLBACKEND": "Agg"}
    cli = Path(sys.executable).parent / "plotipus"
    subprocess.run([str(cli), "line", *argv, "-o", str(tmp_path / "cli")], check=True, env=env, capture_output=True)
    # A first call with other options: no state may leak into the next one.
    plotipus.line(spectra, x="Energy", y="Counts", hue="Config", stacked=True, logy=True)
    result = plotipus.line({"Spectra": spectra}, x="Energy", y="Counts", hue="Sample", lower="ratio", output=tmp_path / "py")
    [written] = result.paths
    expected = tmp_path / "cli" / written.name
    assert written.read_bytes() == expected.read_bytes()


def test_file_names_as_data(make_project, spectra):
    out = make_project({"Spectra": spectra})
    result = plotipus.line("Spectra", x="Energy", y="Counts", hue="Sample", save=True)
    assert [p.parent for p in result.paths] == [out]


@pytest.mark.parametrize("data, options, match", [
    ("Missing", {"y": "Counts"}, "Data file not found"),
    (None, {"y": "Counts", "hue": "Nope"}, "Hue column 'Nope' was not found"),
    (None, {"y": "Counts", "plot_type": "bogus"}, "invalid choice"),
    ({"A": None}, {"y": "Counts"}, None),
])
def test_errors_raise(make_project, spectra, data, options, match):
    make_project({})
    data = spectra if data is None else data
    error = TypeError if isinstance(data, dict) else api.PlotipusError
    with pytest.raises(error, match=match):
        plotipus.line(data, x="Energy", **options)


def test_command_line_and_plot_unchanged(make_project, spectra):
    out = make_project({"Spectra": spectra})
    outputs = plotipus.plot("line", "--datafile", "Spectra", "-x", "Energy", "-y", "Counts", "--hue", "Sample")
    assert outputs == ["spectra_energy_counts_sample_line.png"] and (out / outputs[0]).exists()


def _line_commands():
    root = Path(__file__).resolve().parents[1]
    lines = [line[len("plotipus "):] for line in (root / "docs" / "options.md").read_text().splitlines()
             if line.startswith("plotipus line ")]
    for listing in ("examples/input/plots/example_scripts.txt", "examples/gallery/input/plots/gallery_scripts.txt"):
        lines += [line for line in (root / listing).read_text().splitlines() if line.startswith("line ")]
    return lines


def test_every_documented_command_as_keywords():
    """Each line command of the docs and the gallery, turned into keywords (as the web gallery's Python tab shows
    it) and back, parses as the command itself."""
    import shlex

    commands = _line_commands()
    assert len(commands) > 50
    parser = line_kind.build_parser()
    for command in commands:
        tokens = shlex.split(command)[1:]
        options = api.from_argv("line", tokens)
        data = options.pop("data")
        argv = ["--datafile", *([data] if isinstance(data, str) else data), *api.to_argv("line", options)]
        assert parser.parse_args(argv) == parser.parse_args(tokens), command
