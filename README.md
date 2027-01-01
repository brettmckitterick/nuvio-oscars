# Academy Awards for Nuvio and Stremio

Static Stremio catalog addon and Nuvio Collection JSON built from [DLu/oscar_data](https://github.com/DLu/oscar_data).

## Live URLs

- Landing page: https://brettmckitterick.github.io/nuvio-oscars/
- Stremio manifest: https://brettmckitterick.github.io/nuvio-oscars/manifest.json
- Nuvio Collection JSON: https://brettmckitterick.github.io/nuvio-oscars/nuvio-collections.json

## Install in Nuvio

1. Install the Stremio catalog addon using `https://brettmckitterick.github.io/nuvio-oscars/manifest.json`.
   Each per-year catalog sets `"showInHome": false` so the individual year rows stay off the Home screen.
2. Import `https://brettmckitterick.github.io/nuvio-oscars/nuvio-collections.json` in Nuvio Collections settings to add a single `Academy Awards` row with all 24 category folders.

## Local build and tests

Requires Python 3.12 and `pillow`:

```bash
pip install pillow
python scripts/build_oscars_addon.py
python -m unittest discover -s tests -v
```

Build outputs are written to `dist/`, which is ignored by git and built automatically in GitHub Actions.

## Annual refresh

After each Academy Awards ceremony, update `data/oscars.csv` from upstream and rebuild:

```bash
python scripts/build_oscars_addon.py --refresh
python -m unittest discover -s tests -v
```

Commit the updated `data/oscars.csv` and push to `main` to redeploy GitHub Pages.
