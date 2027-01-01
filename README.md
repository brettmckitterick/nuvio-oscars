# Academy Awards for Nuvio and Stremio

Static Stremio catalog addon and Nuvio Collection JSON built from [DLu/oscar_data](https://github.com/DLu/oscar_data).

## Live URLs

- Landing page: https://brettmckitterick.github.io/nuvio-oscars/
- Stremio manifest: https://brettmckitterick.github.io/nuvio-oscars/manifest.json
- Nuvio Collection JSON: https://brettmckitterick.github.io/nuvio-oscars/nuvio-collections.json

## Install in Nuvio

1. Install the Stremio catalog addon using `https://brettmckitterick.github.io/nuvio-oscars/manifest.json`.
   Each per-year catalog sets `"showInHome": false` and a required `genre` extra so the individual year rows stay off the Home screen across all Nuvio versions and Stremio, while remaining available inside the Academy Awards folders.
2. Import `https://brettmckitterick.github.io/nuvio-oscars/nuvio-collections.json` in Nuvio Collections settings to add a single `Academy Awards` row with all 24 category folders.

## Local build and tests

Requires Python 3.12 and `pillow`:

```bash
pip install pillow
python scripts/build_oscars_addon.py
python -m unittest discover -s tests -v
```

Build outputs are written to `dist/`, which is ignored by git and built automatically in GitHub Actions.

## Automatic seasonal refresh

Every category pre-registers empty future year catalogs through 2030 (`--future-through-year 2030`). Nuvio hides empty catalogs automatically, so future ceremonies appear at the top of each category folder across all profiles without re-importing `nuvio-collections.json`.

GitHub Actions handles updates automatically in [.github/workflows/deploy-pages.yml](./.github/workflows/deploy-pages.yml):

- **January through April:** checks `DLu/oscar_data` every Monday at 14:00 UTC to pick up nominations and winners automatically.
- **May through December:** checks on the 1st of each month at 14:00 UTC and pushes an empty keep-alive commit if the last commit is at least 45 days old, preventing GitHub from pausing scheduled workflows after 60 days of inactivity.
- **Pages deploys only when data changes:** scheduled runs skip rebuilding and deploying when `data/oscars.csv` is unchanged.

To refresh manually from your machine:

```bash
python scripts/build_oscars_addon.py --refresh
python -m unittest discover -s tests -v
```

Commit the updated `data/oscars.csv` and push to `main` to redeploy GitHub Pages.
