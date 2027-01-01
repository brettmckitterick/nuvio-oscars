#!/usr/bin/env python3
"""Build the static Academy Awards Stremio catalog addon and Nuvio Collection JSON."""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
import shutil
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from PIL import Image, ImageDraw, ImageFont
else:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        Image = None  # type: ignore[assignment]
        ImageDraw = None  # type: ignore[assignment]
        ImageFont = None  # type: ignore[assignment]

ADDON_ID = "com.brettmckitterick.nuvio.oscars"
ADDON_VERSION = "1.2.0"
ADDON_NAME = "Academy Awards"
DEFAULT_BASE_URL = "https://brettmckitterick.github.io/nuvio-oscars"
DEFAULT_FUTURE_THROUGH_YEAR = 2030
UPSTREAM_CSV_URL = "https://raw.githubusercontent.com/DLu/oscar_data/main/oscars.csv"
EXCLUDED_CLASSES = frozenset({"SciTech", "Special"})


@dataclass(frozen=True)
class CategorySpec:
    """Definition of one active Academy Award category."""

    canonical: str
    title: str
    slug: str


CATEGORIES: tuple[CategorySpec, ...] = (
    CategorySpec("BEST PICTURE", "Best Picture", "best-picture"),
    CategorySpec("DIRECTING", "Best Director", "best-director"),
    CategorySpec("ACTOR IN A LEADING ROLE", "Best Actor", "best-actor"),
    CategorySpec("ACTRESS IN A LEADING ROLE", "Best Actress", "best-actress"),
    CategorySpec("ACTOR IN A SUPPORTING ROLE", "Best Supporting Actor", "best-supporting-actor"),
    CategorySpec("ACTRESS IN A SUPPORTING ROLE", "Best Supporting Actress", "best-supporting-actress"),
    CategorySpec("WRITING (Original Screenplay)", "Original Screenplay", "original-screenplay"),
    CategorySpec("WRITING (Adapted Screenplay)", "Adapted Screenplay", "adapted-screenplay"),
    CategorySpec("ANIMATED FEATURE FILM", "Animated Feature", "animated-feature"),
    CategorySpec("INTERNATIONAL FEATURE FILM", "International Feature", "international-feature"),
    CategorySpec("DOCUMENTARY (Feature)", "Documentary Feature", "documentary-feature"),
    CategorySpec("CASTING", "Casting", "casting"),
    CategorySpec("CINEMATOGRAPHY", "Cinematography", "cinematography"),
    CategorySpec("FILM EDITING", "Film Editing", "film-editing"),
    CategorySpec("MUSIC (Original Score)", "Original Score", "original-score"),
    CategorySpec("MUSIC (Original Song)", "Original Song", "original-song"),
    CategorySpec("ART DIRECTION", "Production Design", "production-design"),
    CategorySpec("COSTUME DESIGN", "Costume Design", "costume-design"),
    CategorySpec("MAKEUP AND HAIRSTYLING", "Makeup & Hairstyling", "makeup-and-hairstyling"),
    CategorySpec("SOUND MIXING", "Sound", "sound"),
    CategorySpec("VISUAL EFFECTS", "Visual Effects", "visual-effects"),
    CategorySpec("SHORT FILM (Animated)", "Animated Short", "animated-short"),
    CategorySpec("SHORT FILM (Live Action)", "Live Action Short", "live-action-short"),
    CategorySpec("DOCUMENTARY (Short Subject)", "Documentary Short", "documentary-short"),
)

CATEGORY_BY_CANONICAL: dict[str, CategorySpec] = {spec.canonical: spec for spec in CATEGORIES}


@dataclass
class FilmNominationGroup:
    """Aggregated nominations for a single film within one category and year."""

    film_id: str
    title: str
    is_winner: bool = False
    winning_nominees: list[str] = field(default_factory=list)
    other_nominees: list[str] = field(default_factory=list)

    def add_nomination(self, nominee_label: str, won: bool) -> None:
        if won:
            self.is_winner = True
        if not nominee_label:
            return
        target = self.winning_nominees if won else self.other_nominees
        if nominee_label not in target:
            target.append(nominee_label)

    def combined_nominees(self) -> str:
        ordered: list[str] = []
        for label in (*self.winning_nominees, *self.other_nominees):
            if label not in ordered:
                ordered.append(label)
        return "; ".join(ordered)


@dataclass
class CategoryYearCatalog:
    """All films and ceremony metadata for a single category-year catalog."""

    category: CategorySpec
    year: int
    ceremony: int
    films: list[FilmNominationGroup]

    @property
    def catalog_id(self) -> str:
        return f"oscars-{self.category.slug}-{self.year}"

    @property
    def catalog_name(self) -> str:
        return f"{self.year} · {ordinal(self.ceremony)} · {self.category.title}"


@dataclass(frozen=True)
class BuildResult:
    """Summary counts produced by a build."""

    output_dir: Path
    catalog_count: int
    category_count: int
    min_year_found: int
    max_year_found: int


def ordinal(n: int) -> str:
    """Return the English ordinal representation for a positive integer."""
    if 11 <= (n % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def download_oscars_csv(dest: Path, url: str = UPSTREAM_CSV_URL) -> None:
    """Download the upstream tab-delimited Oscar dataset to dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "nuvio-oscars-builder/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read()
    dest.write_bytes(data)


def _extract_nominee_label(row: dict[str, str]) -> str:
    name = (row.get("Name") or "").strip()
    if name:
        return name
    nominees = (row.get("Nominees") or "").strip()
    if nominees:
        parts = [part.strip() for part in nominees.split("|") if part.strip()]
        return ", ".join(parts)
    return ""


def _iter_film_pairs(row: dict[str, str]) -> Iterable[tuple[str, str]]:
    """Yield (film_id, film_title) pairs, splitting pipe-delimited multi-film rows."""
    raw_ids = [item.strip() for item in (row.get("FilmId") or "").split("|")]
    raw_titles = [item.strip() for item in (row.get("Film") or "").split("|")]
    for idx, film_id in enumerate(raw_ids):
        if not film_id:
            continue
        if idx < len(raw_titles) and raw_titles[idx]:
            title = raw_titles[idx]
        elif raw_titles and raw_titles[0]:
            title = raw_titles[0]
        else:
            title = film_id
        yield film_id, title


def parse_oscars_catalogs(
    csv_path: Path,
    min_year: int = 1980,
    future_through_year: int = 0,
) -> list[CategoryYearCatalog]:
    """Parse oscars.csv into ordered CategoryYearCatalog objects, optionally adding empty future year slots."""
    ceremony_by_key: dict[tuple[str, int], int] = {}
    films_by_key: dict[tuple[str, int], dict[str, FilmNominationGroup]] = defaultdict(dict)
    ceremony_by_year: dict[int, int] = {}

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        for row in reader:
            row_class = (row.get("Class") or "").strip()
            if row_class in EXCLUDED_CLASSES:
                continue

            canonical = (row.get("CanonicalCategory") or "").strip()
            spec = CATEGORY_BY_CANONICAL.get(canonical)
            if spec is None:
                continue

            year_str = (row.get("Year") or "").strip()
            if len(year_str) != 4 or not year_str.isdigit():
                continue
            year = int(year_str)
            if year < min_year:
                continue

            ceremony_str = (row.get("Ceremony") or "").strip()
            if not ceremony_str.isdigit():
                continue
            ceremony = int(ceremony_str)

            won = (row.get("Winner") or "").strip() == "True"
            nominee_label = _extract_nominee_label(row)
            key = (spec.canonical, year)
            ceremony_by_key[key] = ceremony
            ceremony_by_year[year] = ceremony

            film_map = films_by_key[key]
            for film_id, film_title in _iter_film_pairs(row):
                group = film_map.get(film_id)
                if group is None:
                    group = FilmNominationGroup(film_id=film_id, title=film_title)
                    film_map[film_id] = group
                group.add_nomination(nominee_label=nominee_label, won=won)

    max_populated_year = max(ceremony_by_year) if ceremony_by_year else 0
    max_populated_ceremony = ceremony_by_year.get(max_populated_year, 0)
    future_years = (
        list(range(future_through_year, max_populated_year, -1))
        if max_populated_year and future_through_year > max_populated_year
        else []
    )

    catalogs: list[CategoryYearCatalog] = []
    for spec in CATEGORIES:
        for future_year in future_years:
            catalogs.append(
                CategoryYearCatalog(
                    category=spec,
                    year=future_year,
                    ceremony=max_populated_ceremony + (future_year - max_populated_year),
                    films=[],
                )
            )
        years = sorted(
            (yr for (canon, yr) in films_by_key if canon == spec.canonical),
            reverse=True,
        )
        for year in years:
            film_map = films_by_key[(spec.canonical, year)]
            sorted_films = sorted(
                film_map.values(),
                key=lambda item: (not item.is_winner, item.title.casefold(), item.film_id),
            )
            catalogs.append(
                CategoryYearCatalog(
                    category=spec,
                    year=year,
                    ceremony=ceremony_by_key[(spec.canonical, year)],
                    films=sorted_films,
                )
            )
    return catalogs


def build_manifest(catalogs: list[CategoryYearCatalog], base_url: str, min_year: int = 1980) -> dict:
    """Build the Stremio manifest dictionary."""
    clean_base = base_url.rstrip("/")
    return {
        "id": ADDON_ID,
        "version": ADDON_VERSION,
        "name": ADDON_NAME,
        "description": f"Oscar nominees by category and year since {min_year}, winner listed first.",
        "logo": f"{clean_base}/logo.png",
        "resources": ["catalog"],
        "types": ["movie"],
        "idPrefixes": ["tt"],
        "catalogs": [
            {
                "type": "movie",
                "id": cat.catalog_id,
                "name": cat.catalog_name,
                "showInHome": False,
                "extra": [{"name": "genre", "isRequired": True}],
            }
            for cat in catalogs
        ],
    }


def build_catalog_payload(cat: CategoryYearCatalog) -> dict:
    """Build a single Stremio catalog JSON payload."""
    ceremony_label = f"{ordinal(cat.ceremony)} Oscars ({cat.year})"
    metas = []
    for film in cat.films:
        status = "Winner" if film.is_winner else "Nominee"
        nominees = film.combined_nominees()
        description = f"{status} · {ceremony_label} · {nominees}" if nominees else f"{status} · {ceremony_label}"
        metas.append(
            {
                "id": film.film_id,
                "type": "movie",
                "name": film.title,
                "poster": f"https://images.metahub.space/poster/medium/{film.film_id}/img",
                "posterShape": "poster",
                "releaseInfo": str(cat.year),
                "description": description,
            }
        )
    return {"metas": metas}


def build_nuvio_collections(catalogs: list[CategoryYearCatalog], base_url: str) -> list[dict]:
    """Build the Nuvio Collection JSON structure."""
    clean_base = base_url.rstrip("/")
    by_slug: dict[str, list[CategoryYearCatalog]] = defaultdict(list)
    for cat in catalogs:
        by_slug[cat.category.slug].append(cat)

    folders = []
    for spec in CATEGORIES:
        cat_years = by_slug.get(spec.slug, [])
        sources = [
            {
                "provider": "addon",
                "addonId": ADDON_ID,
                "type": "movie",
                "catalogId": cat.catalog_id,
                "genre": None,
            }
            for cat in cat_years
        ]
        catalog_sources = [
            {
                "addonId": ADDON_ID,
                "type": "movie",
                "catalogId": cat.catalog_id,
                "genre": None,
            }
            for cat in cat_years
        ]
        folders.append(
            {
                "id": f"folder-oscars-{spec.slug}",
                "title": spec.title,
                "coverImageUrl": f"{clean_base}/covers/{spec.slug}.png",
                "focusGifUrl": None,
                "focusGifEnabled": False,
                "coverEmoji": None,
                "tileShape": "LANDSCAPE",
                "hideTitle": True,
                "heroBackdropUrl": None,
                "heroVideoUrl": None,
                "titleLogoUrl": None,
                "sources": sources,
                "catalogSources": catalog_sources,
            }
        )

    return [
        {
            "id": "collection-oscars-categories",
            "title": ADDON_NAME,
            "backdropImageUrl": None,
            "pinToTop": False,
            "focusGlowEnabled": True,
            "viewMode": "FOLLOW_LAYOUT",
            "showAllTab": False,
            "folders": folders,
        }
    ]


_FONT_CANDIDATES: dict[str, tuple[str, ...]] = {
    "serif_bold": (
        r"C:\Windows\Fonts\georgiab.ttf",
        r"C:\Windows\Fonts\timesbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
    ),
    "sans_bold": (
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ),
    "sans_regular": (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    ),
}

_RESOLVED_FONTS: dict[str, str | None] = {}


def find_font_path(kind: str) -> str | None:
    """Resolve an available TrueType font path on Windows or Linux."""
    if kind in _RESOLVED_FONTS:
        return _RESOLVED_FONTS[kind]

    for candidate in _FONT_CANDIDATES.get(kind, ()):
        if Path(candidate).is_file():
            _RESOLVED_FONTS[kind] = candidate
            return candidate

    search_roots = (Path("/usr/share/fonts"), Path(r"C:\Windows\Fonts"))
    patterns = {
        "serif_bold": ("*serif*bold*.ttf", "*georgia*b*.ttf", "*times*bd*.ttf"),
        "sans_bold": ("*sans*bold*.ttf", "*segoe*b*.ttf", "*arial*bd*.ttf"),
        "sans_regular": ("*sans*.ttf", "*segoe*.ttf", "*arial*.ttf"),
    }.get(kind, ("*.ttf",))

    for root in search_roots:
        if not root.is_dir():
            continue
        for pattern in patterns:
            matches = sorted(root.rglob(pattern))
            if matches:
                resolved = str(matches[0])
                _RESOLVED_FONTS[kind] = resolved
                return resolved

    _RESOLVED_FONTS[kind] = None
    return None


def _require_pillow() -> None:
    if Image is None or ImageDraw is None or ImageFont is None:
        raise RuntimeError("Pillow is required to generate PNG cover images. Install it with: pip install pillow")


def load_font(kind: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a TrueType font at the requested pixel size."""
    _require_pillow()
    path = find_font_path(kind)
    if path is not None:
        return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _draw_vertical_gradient(
    width: int,
    height: int,
    top_rgb: tuple[int, int, int],
    bottom_rgb: tuple[int, int, int],
) -> Image.Image:
    _require_pillow()
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    denom = max(height - 1, 1)
    for y in range(height):
        t = y / denom
        color = tuple(int(round(top_rgb[i] + (bottom_rgb[i] - top_rgb[i]) * t)) for i in range(3))
        draw.line([(0, y), (width, y)], fill=color)
    return image


def _draw_star(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    outer_r: float,
    inner_r: float,
    fill: tuple[int, int, int],
) -> None:
    points: list[tuple[float, float]] = []
    for i in range(10):
        angle = -math.pi / 2 + i * (math.pi / 5)
        radius = outer_r if i % 2 == 0 else inner_r
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    draw.polygon(points, fill=fill)


def _draw_laurel_emblem(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    radius: int,
    gold: tuple[int, int, int],
    soft_gold: tuple[int, int, int],
) -> None:
    """Draw a geometric gold laurel ring and central five-point star."""
    stroke = max(2, radius // 11)
    ring_box = [cx - radius, cy - radius, cx + radius, cy + radius]
    draw.arc(ring_box, start=125, end=245, fill=gold, width=stroke)
    draw.arc(ring_box, start=295, end=55, fill=gold, width=stroke)

    inner_r = int(radius * 0.78)
    inner_box = [cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r]
    draw.arc(inner_box, start=138, end=232, fill=soft_gold, width=max(1, stroke - 1))
    draw.arc(inner_box, start=308, end=42, fill=soft_gold, width=max(1, stroke - 1))

    pedestal_w = int(radius * 0.52)
    pedestal_y = cy + int(radius * 0.72)
    draw.line(
        [(cx - pedestal_w, pedestal_y), (cx + pedestal_w, pedestal_y)],
        fill=gold,
        width=max(2, stroke - 1),
    )
    _draw_star(draw, cx, cy, outer_r=radius * 0.44, inner_r=radius * 0.19, fill=gold)


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0])


def _wrap_title_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    if _text_width(draw, text, font) <= max_width:
        return [text]

    words = text.split()
    if len(words) < 2:
        return [text]

    best_split: tuple[int, list[str]] | None = None
    for idx in range(1, len(words)):
        line1 = " ".join(words[:idx])
        line2 = " ".join(words[idx:])
        w1 = _text_width(draw, line1, font)
        w2 = _text_width(draw, line2, font)
        score = max(w1, w2)
        if best_split is None or score < best_split[0]:
            best_split = (score, [line1, line2])
    return best_split[1] if best_split is not None else [text]


def generate_cover_image(title: str, out_path: Path) -> None:
    """Generate a 640x360 dark charcoal and gold category cover PNG."""
    width, height = 640, 360
    gold = (214, 173, 96)
    soft_gold = (158, 126, 68)
    border_gold = (120, 96, 52)
    ivory = (246, 241, 231)

    img = _draw_vertical_gradient(width, height, (34, 34, 38), (11, 11, 14))
    draw = ImageDraw.Draw(img)

    # Subtle outer frame and inner hairline border.
    draw.rectangle([(16, 16), (width - 17, height - 17)], outline=border_gold, width=2)
    draw.rectangle([(24, 24), (width - 25, height - 25)], outline=(64, 54, 34), width=1)

    _draw_laurel_emblem(draw, cx=width // 2, cy=88, radius=30, gold=gold, soft_gold=soft_gold)

    eyebrow_font = load_font("sans_bold", 15)
    eyebrow = "A C A D E M Y   A W A R D S"
    draw.text((width // 2, 146), eyebrow, font=eyebrow_font, fill=gold, anchor="mm")

    # Small gold divider below eyebrow.
    draw.line([(width // 2 - 54, 168), (width // 2 + 54, 168)], fill=soft_gold, width=2)

    max_text_width = width - 96
    title_font = load_font("serif_bold", 44)
    lines = _wrap_title_lines(draw, title, title_font, max_text_width)
    if len(lines) == 2 and max(_text_width(draw, line, title_font) for line in lines) > max_text_width:
        title_font = load_font("serif_bold", 38)
        lines = _wrap_title_lines(draw, title, title_font, max_text_width)

    if len(lines) == 1:
        draw.text((width // 2, 236), lines[0], font=title_font, fill=ivory, anchor="mm")
    else:
        draw.text((width // 2, 212), lines[0], font=title_font, fill=ivory, anchor="mm")
        draw.text((width // 2, 264), lines[1], font=title_font, fill=ivory, anchor="mm")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)


def generate_logo_image(out_path: Path) -> None:
    """Generate the 512x512 Academy Awards addon logo PNG."""
    size = 512
    gold = (214, 173, 96)
    soft_gold = (158, 126, 68)
    border_gold = (128, 102, 55)
    ivory = (246, 241, 231)

    img = _draw_vertical_gradient(size, size, (36, 36, 40), (10, 10, 13))
    draw = ImageDraw.Draw(img)

    draw.rectangle([(22, 22), (size - 23, size - 23)], outline=border_gold, width=3)
    draw.rectangle([(34, 34), (size - 35, size - 35)], outline=(68, 56, 34), width=1)

    _draw_laurel_emblem(draw, cx=size // 2, cy=188, radius=92, gold=gold, soft_gold=soft_gold)

    title_font = load_font("serif_bold", 42)
    sub_font = load_font("sans_bold", 20)
    draw.text((size // 2, 344), "ACADEMY", font=title_font, fill=ivory, anchor="mm")
    draw.text((size // 2, 396), "AWARDS", font=title_font, fill=gold, anchor="mm")
    draw.text((size // 2, 444), "STREMIO CATALOGS", font=sub_font, fill=soft_gold, anchor="mm")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)


def render_index_html(
    base_url: str,
    catalog_count: int,
    category_count: int,
    min_year: int,
    max_year: int,
) -> str:
    """Render the static landing page HTML."""
    clean_base = base_url.rstrip("/")
    manifest_url = f"{clean_base}/manifest.json"
    collections_url = f"{clean_base}/nuvio-collections.json"
    escaped_manifest = html.escape(manifest_url)
    escaped_collections = html.escape(collections_url)

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Academy Awards for Nuvio &amp; Stremio</title>
  <style>
    :root {{
      --bg: #0c0c0f;
      --surface: #16161b;
      --border: #3a3120;
      --gold: #d6ad60;
      --text: #f5f1e7;
      --muted: #b6afa2;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top, #1e1c18 0%, var(--bg) 55%);
      color: var(--text);
      line-height: 1.55;
      padding: 2rem 1rem 4rem;
    }}
    main {{
      max-width: 780px;
      margin: 0 auto;
    }}
    header {{
      display: flex;
      align-items: center;
      gap: 1.25rem;
      margin-bottom: 1.75rem;
    }}
    header img {{
      width: 76px;
      height: 76px;
      border-radius: 12px;
      border: 1px solid var(--border);
    }}
    h1 {{
      margin: 0;
      font-size: 1.85rem;
      letter-spacing: 0.01em;
    }}
    .subtitle {{
      margin: 0.25rem 0 0;
      color: var(--muted);
    }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 0.75rem;
      margin: 1.5rem 0;
    }}
    .stat {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.9rem 1rem;
    }}
    .stat strong {{
      display: block;
      font-size: 1.35rem;
      color: var(--gold);
    }}
    .stat span {{
      font-size: 0.88rem;
      color: var(--muted);
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.25rem;
      margin-bottom: 1rem;
    }}
    .card h2 {{
      margin: 0 0 0.5rem;
      font-size: 1.1rem;
      color: var(--gold);
    }}
    .url-row {{
      display: flex;
      gap: 0.5rem;
      flex-wrap: wrap;
      margin-top: 0.75rem;
    }}
    input[type="text"] {{
      flex: 1 1 320px;
      padding: 0.6rem 0.75rem;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: #0b0b0e;
      color: var(--text);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.88rem;
    }}
    button, a.btn {{
      padding: 0.6rem 0.95rem;
      border-radius: 8px;
      border: 1px solid var(--gold);
      background: rgba(214, 173, 96, 0.14);
      color: var(--text);
      font-weight: 600;
      font-size: 0.9rem;
      cursor: pointer;
      text-decoration: none;
      display: inline-flex;
      align-items: center;
    }}
    button:hover, a.btn:hover {{
      background: rgba(214, 173, 96, 0.28);
    }}
    ol {{
      margin: 0.5rem 0 0 1.2rem;
      padding: 0;
    }}
    li + li {{ margin-top: 0.4rem; }}
    .status {{
      font-size: 0.85rem;
      color: var(--gold);
      margin-top: 0.5rem;
      min-height: 1.2em;
    }}
    @media (max-width: 600px) {{
      .stats {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <main>
    <header>
      <img src="./logo.png" alt="Academy Awards addon logo">
      <div>
        <h1>Academy Awards</h1>
        <p class="subtitle">Static Stremio catalog addon and Nuvio Collection for Oscar nominees, winner listed first.</p>
      </div>
    </header>

    <section class="stats" aria-label="Catalog statistics">
      <div class="stat">
        <strong>{category_count}</strong>
        <span>Active categories</span>
      </div>
      <div class="stat">
        <strong>{min_year} to {max_year}</strong>
        <span>Years covered</span>
      </div>
      <div class="stat">
        <strong>{catalog_count}</strong>
        <span>Category-year catalogs</span>
      </div>
    </section>

    <section class="card">
      <h2>1. Install the Stremio catalog addon</h2>
      <p>Add this manifest URL in Nuvio or Stremio. Individual year catalogs set <code>showInHome: false</code> and a required <code>genre</code> extra so they stay off Home and open only inside the Academy Awards collection folders.</p>
      <div class="url-row">
        <input id="manifest-url" type="text" readonly value="{escaped_manifest}" aria-label="Manifest URL">
        <button type="button" onclick="copyText('manifest-url', 'manifest-status')">Copy URL</button>
      </div>
      <div id="manifest-status" class="status" role="status"></div>
    </section>

    <section class="card">
      <h2>2. Import the Nuvio Collection</h2>
      <p>Import <code>nuvio-collections.json</code> in Nuvio to add a single Academy Awards Home row with 24 category folders.</p>
      <div class="url-row">
        <input id="collections-url" type="text" readonly value="{escaped_collections}" aria-label="Collections JSON URL">
        <button type="button" onclick="copyJson('{escaped_collections}', 'collections-status')">Copy JSON</button>
        <a class="btn" href="./nuvio-collections.json" download="nuvio-collections.json">Download JSON</a>
      </div>
      <div id="collections-status" class="status" role="status"></div>
    </section>

    <section class="card">
      <h2>Setup steps</h2>
      <ol>
        <li>Install the addon using the <code>manifest.json</code> URL above.</li>
        <li>Download or copy <code>nuvio-collections.json</code> and import it in Nuvio Collections settings.</li>
        <li>Open any of the 24 category folders on Home to browse nominees by year, newest first, with the winner at the top.</li>
      </ol>
    </section>
  </main>

  <script>
    async function copyText(inputId, statusId) {{
      const el = document.getElementById(inputId);
      const status = document.getElementById(statusId);
      try {{
        await navigator.clipboard.writeText(el.value);
        status.textContent = "Copied to clipboard.";
      }} catch (_err) {{
        el.select();
        document.execCommand("copy");
        status.textContent = "Copied to clipboard.";
      }}
    }}

    async function copyJson(url, statusId) {{
      const status = document.getElementById(statusId);
      try {{
        const res = await fetch(url);
        if (!res.ok) throw new Error("HTTP " + res.status);
        const text = await res.text();
        await navigator.clipboard.writeText(text);
        status.textContent = "Copied nuvio-collections.json to clipboard.";
      }} catch (err) {{
        status.textContent = "Could not copy automatically: " + err.message;
      }}
    }}
  </script>
</body>
</html>
"""


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def build_addon(
    input_csv: Path,
    output_dir: Path,
    base_url: str = DEFAULT_BASE_URL,
    min_year: int = 1980,
    future_through_year: int = DEFAULT_FUTURE_THROUGH_YEAR,
) -> BuildResult:
    """Generate the complete static Stremio addon and Nuvio Collection output directory."""
    catalogs = parse_oscars_catalogs(
        input_csv,
        min_year=min_year,
        future_through_year=future_through_year,
    )
    if not catalogs:
        raise ValueError(f"No matching Oscar catalogs found in {input_csv} for min_year={min_year}")

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    manifest = build_manifest(catalogs, base_url=base_url, min_year=min_year)
    _write_json(output_dir / "manifest.json", manifest)

    catalog_dir = output_dir / "catalog" / "movie"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    for cat in catalogs:
        _write_json(catalog_dir / f"{cat.catalog_id}.json", build_catalog_payload(cat))

    collections = build_nuvio_collections(catalogs, base_url=base_url)
    _write_json(output_dir / "nuvio-collections.json", collections)

    covers_dir = output_dir / "covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    for spec in CATEGORIES:
        generate_cover_image(spec.title, covers_dir / f"{spec.slug}.png")

    generate_logo_image(output_dir / "logo.png")

    populated_years = [cat.year for cat in catalogs if cat.films] or [cat.year for cat in catalogs]
    min_year_found = min(populated_years)
    max_year_found = max(populated_years)
    index_html = render_index_html(
        base_url=base_url,
        catalog_count=len(catalogs),
        category_count=len(CATEGORIES),
        min_year=min_year_found,
        max_year=max_year_found,
    )
    (output_dir / "index.html").write_text(index_html, encoding="utf-8")

    return BuildResult(
        output_dir=output_dir,
        catalog_count=len(catalogs),
        category_count=len(CATEGORIES),
        min_year_found=min_year_found,
        max_year_found=max_year_found,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/oscars.csv"), help="Path to oscars.csv TSV.")
    parser.add_argument("--output-dir", type=Path, default=Path("dist"), help="Output directory for static files.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Hosted base URL without trailing slash.")
    parser.add_argument("--min-year", type=int, default=1980, help="Earliest 4-digit film year to include.")
    parser.add_argument(
        "--future-through-year",
        type=int,
        default=DEFAULT_FUTURE_THROUGH_YEAR,
        help="Pre-register empty future year catalogs through this film year (0 disables).",
    )
    parser.add_argument("--refresh", action="store_true", help="Re-download oscars.csv before building.")
    parser.add_argument(
        "--only-refresh",
        action="store_true",
        help="Only download oscars.csv and exit without building dist.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.refresh or args.only_refresh:
        download_oscars_csv(args.input)
    if args.only_refresh:
        print(f"Downloaded latest dataset to {args.input}")
        return 0
    result = build_addon(
        input_csv=args.input,
        output_dir=args.output_dir,
        base_url=args.base_url,
        min_year=args.min_year,
        future_through_year=args.future_through_year,
    )
    print(
        f"Built {result.catalog_count} catalogs across {result.category_count} categories "
        f"({result.min_year_found}-{result.max_year_found}) in {result.output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
