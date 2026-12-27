"""Write the example data of input/plots/example_scripts.txt (and of the
figures of docs/options.md): Distributions.pkl, and the files derived from
it: the per-config files of the --configs example, Moments.pkl for the table
and scalar-cell cat examples and Yields.pkl for the stacked cat example;
and Posterior.pkl, Oscillation.pkl and Volume.pkl, the posterior samples of the corner-plot examples.

    python make_data.py          # into input/data
    python make_data.py DIR      # into DIR (the gallery's data)
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

rng = np.random.default_rng(1)
out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "input" / "data"
out.mkdir(parents=True, exist_ok=True)


# Distributions: the common distributions of physics, as per-event samples
# (Value, Smeared, Weight) and as prebinned histograms (Bin, Counts) of the
# same events, with the true expectation (Expected) and its pull. One row per
# (distribution, sample); `line --variable_column Distribution --variables ...`
# draws one panel each. "Simulation" has 10x the events of "Data", weighted
# down to the same normalisation. The Gaussian rows also store a Gaussian fit
# and a chi2 scan of its mean and width (MeanScan, SigmaScan, Chi2Scan). The
# "Resonance" rows are a Higgs-like search instead: Data and its two simulated
# components, Background and Signal, each weighted to its expected yield.
def _distributions():
    from scipy import optimize, stats

    landau = getattr(stats, "landau", stats.moyal)
    integer = lambda lo, hi: np.arange(lo, hi + 1.5) - 0.5  # noqa: E731
    positive = np.linspace(0, 12, 49)  # one binning for the positive, skewed shapes, so they overlay bin by bin
    return {
        "Gaussian": (stats.norm(0, 1), np.linspace(-4, 4, 41)),
        "Poisson": (stats.poisson(4), integer(0, 14)),
        "Binomial": (stats.binom(20, 0.3), integer(0, 14)),
        "Exponential": (stats.expon(scale=2), positive),
        "Uniform": (stats.uniform(0, 1), np.linspace(-0.25, 1.25, 31)),
        "Breit-Wigner": (stats.cauchy(91.19, 2.50 / 2), np.linspace(81, 101, 41)),
        "Landau": (landau(2, 0.5), positive),
        "Log-normal": (stats.lognorm(0.5, scale=1.5), positive),
        "Chi-squared": (stats.chi2(3), positive),
    }, stats, optimize


def _chi2_scan(centres, counts, errors, total, width):
    means = np.linspace(-0.12, 0.12, 61)
    sigmas = np.linspace(0.85, 1.10, 61)
    mm, ss = np.meshgrid(means, sigmas)
    keep = errors > 0
    x, c, e = centres[keep], counts[keep], errors[keep]
    model = total * width * np.exp(-0.5 * ((x - mm[..., None]) / ss[..., None]) ** 2) / (ss[..., None] * np.sqrt(2 * np.pi))
    chi2 = (((c - model) / e) ** 2).sum(axis=-1)
    return means, sigmas, chi2 - chi2.min()


distributions, stats, optimize = _distributions()
rows = []
for name, (dist, edges) in distributions.items():
    centres, width = 0.5 * (edges[1:] + edges[:-1]), np.diff(edges)
    spread = min(dist.std(), np.diff(dist.ppf([0.16, 0.84]))[0] / 2)
    for sample, n in (("Data", 2000), ("Simulation", 20000)):
        value = dist.rvs(n, random_state=rng).astype(float)
        smeared = value * rng.normal(1, 0.05, n) + rng.normal(0, 0.1 * spread, n)
        weight = np.full(n, 2000 / n)
        counts = np.histogram(value, edges, weights=weight)[0]
        errors = np.sqrt(np.histogram(value, edges, weights=weight**2)[0])
        if isinstance(dist.dist, stats.rv_discrete):
            expected = 2000 * dist.pmf(np.round(centres))
        else:
            expected = 2000 * np.diff(dist.cdf(edges))
        row = {"Distribution": name, "Sample": sample,
               "Value": value, "Smeared": smeared, "Residual": smeared - value, "Weight": weight,
               "Bin": centres, "Counts": counts, "CountsError": errors, "Expected": expected,
               "Pull": np.divide(counts - expected, errors, out=np.zeros_like(counts), where=errors > 0)}
        if name == "Gaussian":
            keep = errors > 0
            params, cov = optimize.curve_fit(lambda x, a, b, c: a * np.exp(-0.5 * ((x - b) / c) ** 2),
                                             centres[keep], counts[keep], p0=(counts.max(), 0, 1),
                                             sigma=errors[keep], absolute_sigma=True)
            row |= {"FitFunctionLabel": "Gaussian", "Params": params, "ParamsError": np.sqrt(np.diag(cov)),
                    "ParamsLabel": ["A", r"$\mu$", r"$\sigma$"]}
            row["MeanScan"], row["SigmaScan"], row["Chi2Scan"] = _chi2_scan(centres, counts, errors, 2000, width[0])
        rows.append(row)

edges = np.linspace(100, 160, 31)
centres = 0.5 * (edges[1:] + edges[:-1])
components = {"Background": (stats.truncexpon(60 / 30, loc=100, scale=30), 5000),
              "Signal": (stats.norm(125, 2), 300)}
truth = {name: n * np.diff(dist.cdf(edges)) for name, (dist, n) in components.items()}
samples = {"Data": (np.concatenate([dist.rvs(rng.poisson(n), random_state=rng) for dist, n in components.values()]),
                    None, sum(truth.values()))}
for name, (dist, n) in components.items():
    samples[name] = (dist.rvs(10 * n, random_state=rng), 0.1, truth[name])
for sample, (value, w, expected) in samples.items():
    weight = np.full(value.size, 1.0 if w is None else w)
    smeared = value + rng.normal(0, 1.5, value.size)
    counts = np.histogram(value, edges, weights=weight)[0]
    errors = np.sqrt(np.histogram(value, edges, weights=weight**2)[0])
    row = {"Distribution": "Resonance", "Sample": sample, "Value": value, "Smeared": smeared,
           "Residual": smeared - value, "Weight": weight, "Bin": centres, "Counts": counts,
           "CountsError": errors, "Expected": expected,
           "Pull": np.divide(counts - expected, errors, out=np.zeros_like(counts), where=errors > 0)}
    if sample == "Data":
        # A signal + background fit of the data, drawn with its two components.
        model = lambda x, a, mu, sigma, b, tau: (a * np.exp(-0.5 * ((x - mu) / sigma) ** 2)  # noqa: E731
                                                 + b * np.exp(-x / tau))
        params, cov = optimize.curve_fit(model, centres, counts, p0=(100, 125, 2, 5000 * np.exp(100 / 30) / 15, 30),
                                         sigma=np.maximum(errors, 1), absolute_sigma=True)
        row |= {"FitFunction": "gaussian_plus_exponential", "FitFunctionLabel": "Signal + background", "Params": params,
                "ParamsError": np.sqrt(np.diag(cov)),
                "ParamsLabel": ["$A_s$", r"$m$", r"$\sigma$", "$A_b$", r"$\tau$"],
                "ParamsUnit": ["", "GeV", "GeV", "", "GeV"],
                "FitComponents": {"Signal": ["gaussian", [0, 1, 2]], "Background": ["exponential", [3, 4]]}}
    rows.append(row)
# The error of the stacked simulation total, on each simulated row (U9): its statistical error
# (the weights' in quadrature), and that with a 10% background and 5% signal normalisation
# systematic added in quadrature.
simulated = [row for row in rows if row["Distribution"] == "Resonance" and row["Sample"] != "Data"]
stat = np.sqrt(sum(np.square(row["CountsError"]) for row in simulated))
syst = np.hypot(*(scale * row["Counts"] for scale, row in zip((0.10, 0.05), simulated)))
for row in simulated:
    row["StackStatError"], row["StackTotalError"] = stat, np.hypot(stat, syst)

# Bivariate Gaussian: correlated (X, Y) samples for 2D histograms and their sigma regions.
cov = [[1.0, 0.9], [0.9, 2.25]]  # sigma_x = 1, sigma_y = 1.5, rho = 0.6
for sample, n in (("Data", 2000), ("Simulation", 20000)):
    xy = rng.multivariate_normal([0, 0], cov, n)
    rows.append({"Distribution": "Bivariate Gaussian", "Sample": sample, "X": xy[:, 0], "Y": xy[:, 1],
                 "Weight": np.full(n, 2000 / n)})
# Response = Measured / True of every event sample (NaN where True is 0), for scatter plots that spread
# the resolution over the y axis instead of along the diagonal.
for row in rows:
    if "Value" in row:
        value = np.asarray(row["Value"], dtype=float)
        row["Response"] = np.divide(row["Smeared"], value, out=np.full(value.shape, np.nan), where=value != 0)
frame = pd.DataFrame(rows)
frame.to_pickle(out / "Distributions.pkl")

# Per-config files ({config}_{name}_{datafile}.pkl) for --configs/--names: the
# prebinned Landau histograms of each sample.
for sample in ("Data", "Simulation"):
    row = frame[(frame.Distribution == "Landau") & (frame.Sample == sample)].iloc[0]
    config = sample.lower()
    pd.DataFrame([{"Bin": row.Bin, "Counts": row.Counts, "CountsError": row.CountsError, "Config": config,
                   "Name": "landau"}]).to_pickle(out / f"{config}_landau_Histogram.pkl")

# Moments: mean and standard deviation of every 1D sample with their errors,
# one row per (distribution, sample, moment), for the table example and the
# cat example of scalar cells.
moments = []
for row in frame[frame.Value.notna()].itertuples():
    value = np.asarray(row.Value, dtype=float)
    n, mean, std = value.size, value.mean(), value.std(ddof=1)
    for name, v, e in (("Mean", mean, std / np.sqrt(n)), ("Std", std, std / np.sqrt(2 * (n - 1)))):
        moments.append({"Config": row.Distribution, "Sample": row.Sample, "Variable": name, "Value": v,
                        "ValueError": e})
pd.DataFrame(moments).to_pickle(out / "Moments.pkl")

# Yields: the Resonance counts summed in three mass regions (the sidebands and
# the signal region), one scalar per (region, sample), for the stacked cat example.
regions = {"Low sideband": (100, 120), "Signal region": (120, 130), "High sideband": (130, 160)}
yields = []
for row in frame[frame.Distribution == "Resonance"].itertuples():
    for region, (low, high) in regions.items():
        inside = (row.Bin > low) & (row.Bin < high)
        yields.append({"Region": region, "Sample": row.Sample, "Counts": float(np.sum(row.Counts[inside])),
                       "CountsError": float(np.sqrt(np.sum(row.CountsError[inside] ** 2)))})
pd.DataFrame(yields).to_pickle(out / "Yields.pkl")
# Posterior: samples of the three parameters of a peak fit (signal strength, mass and width; injected at
# 1, 125 GeV and 2.4 GeV) as two experiments and their combination would report them, one row per
# experiment with one array per parameter, for the posterior corner plot (map --corner --contour).
# A resolves the mass, B the signal strength (which it trades against the width); the widths are
# log-normal, so their marginals are skewed. The combination reweights nothing: it is drawn from the
# product of the two Gaussian approximations.
truth = np.array([1.0, 125.0, np.log(2.4)])
experiments = {
    "Experiment A": (np.array([0.06, -0.05, 0.03]), np.array([0.22, 0.25, 0.16]), {(0, 2): 0.55}),
    "Experiment B": (np.array([-0.03, 0.12, -0.02]), np.array([0.12, 0.55, 0.22]), {(0, 2): -0.5, (1, 2): 0.3}),
}
posterior, precision, weighted_mean = [], np.zeros((3, 3)), np.zeros(3)
for experiment, (shift, sigma, correlations) in experiments.items():
    correlation = np.eye(3)
    for (i, j), rho in correlations.items():
        correlation[i, j] = correlation[j, i] = rho
    covariance = correlation * np.outer(sigma, sigma)
    precision += np.linalg.inv(covariance)
    weighted_mean += np.linalg.inv(covariance) @ (truth + shift)
    posterior.append((experiment, rng.multivariate_normal(truth + shift, covariance, 40000)))
combined = np.linalg.inv(precision)
posterior.append(("Combined", rng.multivariate_normal(combined @ weighted_mean, combined, 40000)))
pd.DataFrame([{"Experiment": experiment, "Strength": draws[:, 0], "Mass": draws[:, 1], "Width": np.exp(draws[:, 2])}
              for experiment, draws in posterior]).to_pickle(out / "Posterior.pkl")
# Oscillation: a posterior with the shapes that one interval per parameter cannot describe, after the fits of
# neutrino oscillation experiments: a mixing parameter with two peaks (one on each side of 0.5), a cyclic phase
# whose peak sits at the end of its axis, a mass splitting, a second mixing parameter that the data measure well,
# a label per draw for a discrete hypothesis that was sampled with the parameters (the mass ordering), and a
# derived parameter, a function of the two mixings and the phase. Two rows of independent draws: the posterior
# and the prior (flat in each parameter), whose derived parameter is far from flat.
def invariant(mixing, small, phase):
    return np.sqrt(0.307 * 0.693 * mixing * (1 - mixing) * small) * (1 - small) * np.sin(phase)


draws = 80000
normal = rng.random(draws) < 0.78
upper = rng.random(draws) < np.where(normal, 0.74, 0.62)
mixing = np.where(upper, rng.normal(0.565, 0.017, draws), rng.normal(0.458, 0.015, draws))
phase = rng.normal(np.where(normal, 0.86, -0.52) * np.pi, np.where(normal, 0.21, 0.17) * np.pi)
phase = (phase + np.pi) % (2 * np.pi) - np.pi  # cyclic: stored in [-pi, pi)
splitting = rng.normal(np.where(normal, 2.45, 2.42) + 0.6 * (mixing - 0.52), 0.035)
small = rng.normal(0.0221, 0.0007, draws)
flat = {"Mixing": rng.uniform(0.38, 0.64, draws), "Phase": rng.uniform(-np.pi, np.pi, draws),
        "Splitting": rng.uniform(2.25, 2.65, draws), "Small": rng.uniform(0.019, 0.025, draws)}
pd.DataFrame([
    {"Sample": "Posterior", "Mixing": mixing, "Phase": phase / np.pi, "Splitting": splitting, "Small": small,
     "Invariant": invariant(mixing, small, phase), "Ordering": np.where(normal, "normal", "inverted")},
    {"Sample": "Prior", "Mixing": flat["Mixing"], "Phase": flat["Phase"] / np.pi, "Splitting": flat["Splitting"],
     "Small": flat["Small"], "Invariant": invariant(flat["Mixing"], flat["Small"], flat["Phase"]),
     "Ordering": np.where(rng.random(draws) < 0.5, "normal", "inverted")},
]).to_pickle(out / "Oscillation.pkl")
# Volume: weighted draws with their log-likelihood, for a model whose posterior is shaped by the prior volume.
# The fraction f of an extra component is bounded at 0; the component's scale m matters only when f is not 0, so
# small f has more prior volume and the marginal posterior of f is highest at the bound, while the likelihood
# peaks at f = 0.07. Draws from the flat prior, weighted by the likelihood (the ones that carry weight are kept).
draws = 600000
fraction, scale, rate = rng.uniform(0, 0.25, draws), rng.uniform(3.0, 4.3, draws), rng.uniform(62, 80, draws)
chi2 = ((fraction - 0.07) / 0.04) ** 2 + (fraction / 0.02) ** 2 * ((scale - 3.55) / 0.4) ** 2 + ((rate - 68 - 45 * fraction) / 0.9) ** 2
keep = chi2 < 30
pd.DataFrame([{"Model": "Extra component", "Fraction": fraction[keep], "Scale": scale[keep], "Rate": rate[keep],
               "Weight": np.exp(-0.5 * chi2[keep]), "LogLike": -0.5 * chi2[keep]}]).to_pickle(out / "Volume.pkl")
# SolarScan: Delta-chi2 maps of two toy experiments over the solar mixing and mass splitting (1e-5 eV^2), Gaussian
# with correlated parameters and one best fit: fixing the mixing narrows the interval of the splitting.
mixing, splitting = np.linspace(0.22, 0.39, 41), np.linspace(3.0, 10.0, 43)
u, v = np.meshgrid(mixing - 0.304, splitting - 6.0)
scans = {"Experiment A": (0.016, 0.8, -0.6), "Experiment B": (0.022, 1.1, -0.3)}  # sigmas and correlation
pd.DataFrame([{"Experiment": name, "Mixing": mixing, "Splitting": splitting,
               "DeltaChi2": ((u / a) ** 2 - 2 * rho * (u / a) * (v / b) + (v / b) ** 2) / (1 - rho**2)}
              for name, (a, b, rho) in scans.items()]).to_pickle(out / "SolarScan.pkl")
print(f"Example data written to {out}")
