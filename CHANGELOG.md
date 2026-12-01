# Changelog

## 0.0.1 (2026-12-01), maintenance branch `maint/0.0.x`

The plotipus code from before the 0.1.0 redesign (commit `88c031c`, 2026-10-21),
released so that projects made with it keep a stable, citable version: their
figures regenerate pixel for pixel. 0.1.0 and later change the default style,
size and resolution, error bands, box plots, legend placement and colorbars
(see the CHANGELOG on `main`), so moving such a project to them changes its
figures.

- `table --heading TEXT` (a centred line above the tabular), `--footer_rows
  ROW ...` (LaTeX rows after a `\midrule` at the bottom) and `--flat_header`
  (one header row when the column group title is empty); also on `main`.
- Version 0.0.1; `CITATION.cff` and `.zenodo.json` added for the archive.

Projects pinned to this release: DUNE low-energy reconstruction paper
(DUNE/lowe_reco_paper_plots). New projects should use the latest release.
