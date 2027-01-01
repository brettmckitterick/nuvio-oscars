"""Unit and schema tests for the Academy Awards Stremio addon and Nuvio Collection builder."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import build_oscars_addon as builder  # noqa: E402

DATA_CSV = REPO_ROOT / "data" / "oscars.csv"


class OrdinalTests(unittest.TestCase):
    def test_ordinals(self) -> None:
        cases = {
            1: "1st",
            2: "2nd",
            3: "3rd",
            4: "4th",
            11: "11th",
            12: "12th",
            13: "13th",
            21: "21st",
            53: "53rd",
            81: "81st",
            82: "82nd",
            83: "83rd",
            98: "98th",
            111: "111th",
            112: "112th",
            113: "113th",
        }
        for num, expected in cases.items():
            with self.subTest(num=num):
                self.assertEqual(builder.ordinal(num), expected)


class ParsingAndFilteringTests(unittest.TestCase):
    def test_active_categories_exclude_retired_and_scitech_special(self) -> None:
        catalogs = builder.parse_oscars_catalogs(DATA_CSV, min_year=1980)
        slugs = {cat.category.slug for cat in catalogs}
        canonicals = {cat.category.canonical for cat in catalogs}

        self.assertEqual(len(builder.CATEGORIES), 24)
        self.assertEqual(slugs, {spec.slug for spec in builder.CATEGORIES})
        self.assertNotIn("SOUND EDITING", canonicals)
        self.assertNotIn("MUSIC (Original Song Score or Adaptation Score)", canonicals)
        for cat in catalogs:
            self.assertGreaterEqual(cat.year, 1980)
            self.assertLessEqual(cat.year, 2025)
            self.assertGreaterEqual(cat.ceremony, 53)
            self.assertLessEqual(cat.ceremony, 98)

    def test_year_ordering_newest_first_within_categories(self) -> None:
        catalogs = builder.parse_oscars_catalogs(DATA_CSV, min_year=1980)
        years_by_slug: dict[str, list[int]] = {}
        for cat in catalogs:
            years_by_slug.setdefault(cat.category.slug, []).append(cat.year)

        for slug, years in years_by_slug.items():
            with self.subTest(slug=slug):
                self.assertEqual(years, sorted(years, reverse=True))
                self.assertEqual(years[0], 2025)

        self.assertEqual(years_by_slug["animated-feature"][-1], 2001)
        self.assertEqual(years_by_slug["makeup-and-hairstyling"][-1], 1981)
        self.assertEqual(years_by_slug["visual-effects"][-1], 1981)
        self.assertEqual(years_by_slug["casting"], [2025])

    def test_duplicate_film_dedup_and_winner_promotion(self) -> None:
        catalogs = builder.parse_oscars_catalogs(DATA_CSV, min_year=1980)
        by_id = {cat.catalog_id: cat for cat in catalogs}

        # 1980 Supporting Actor: Ordinary People (tt0081283) had Timothy Hutton (Winner) and Judd Hirsch.
        supporting_1980 = by_id["oscars-best-supporting-actor-1980"]
        ordinary = [f for f in supporting_1980.films if f.film_id == "tt0081283"]
        self.assertEqual(len(ordinary), 1)
        self.assertTrue(ordinary[0].is_winner)
        self.assertEqual(supporting_1980.films[0].film_id, "tt0081283")
        nominees_text = ordinary[0].combined_nominees()
        self.assertLess(nominees_text.index("Timothy Hutton"), nominees_text.index("Judd Hirsch"))

        # 1980 Original Song: Fame (tt0080716) had two nominated songs, one won.
        song_1980 = by_id["oscars-original-song-1980"]
        fame = [f for f in song_1980.films if f.film_id == "tt0080716"]
        self.assertEqual(len(fame), 1)
        self.assertTrue(fame[0].is_winner)
        self.assertIn("Dean Pitchford", fame[0].winning_nominees[0])
        self.assertIn("Lesley Gore", fame[0].other_nominees[0])

    def test_ties_place_all_winners_first(self) -> None:
        catalogs = builder.parse_oscars_catalogs(DATA_CSV, min_year=1980)
        by_id = {cat.catalog_id: cat for cat in catalogs}

        tie_catalog_ids = (
            "oscars-documentary-feature-1986",
            "oscars-live-action-short-1994",
            "oscars-live-action-short-2025",
        )
        for cid in tie_catalog_ids:
            with self.subTest(catalog_id=cid):
                films = by_id[cid].films
                winners = [f for f in films if f.is_winner]
                self.assertEqual(len(winners), 2)
                self.assertTrue(films[0].is_winner)
                self.assertTrue(films[1].is_winner)
                self.assertFalse(any(f.is_winner for f in films[2:]))

    def test_pipe_delimited_film_ids_handled_defensively(self) -> None:
        tsv = (
            "Ceremony\tYear\tClass\tCanonicalCategory\tCategory\tFilm\tFilmId\tName\tNominees\tNomineeIds\tWinner\tDetail\tNote\tCitation\n"
            "1\t1928\tActing\tACTOR IN A LEADING ROLE\tACTOR\tThe Noose|The Patent Leather Kid\ttt0019217|tt0018253|\tRichard Barthelmess\tRichard Barthelmess\tnm0001932\t\t\t\t\n"
            "1\t1928\tSciTech\tBEST PICTURE\tBEST PICTURE\tIgnored\ttt9999999\tSomeone\tSomeone\tnm1\tTrue\t\t\t\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "sample.csv"
            csv_path.write_text(tsv, encoding="utf-8")
            catalogs = builder.parse_oscars_catalogs(csv_path, min_year=1920)
            self.assertEqual(len(catalogs), 1)
            ids = [f.film_id for f in catalogs[0].films]
            self.assertEqual(ids, ["tt0019217", "tt0018253"])
            names = [f.title for f in catalogs[0].films]
            self.assertEqual(names, ["The Noose", "The Patent Leather Kid"])


class BuildArtifactsAndSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls.out_dir = Path(cls._tmpdir.name) / "dist"
        cls.base_url = "https://brettmckitterick.github.io/nuvio-oscars"
        cls.result = builder.build_addon(
            input_csv=DATA_CSV,
            output_dir=cls.out_dir,
            base_url=cls.base_url,
            min_year=1980,
        )
        cls.manifest = json.loads((cls.out_dir / "manifest.json").read_text(encoding="utf-8"))
        cls.collections = json.loads((cls.out_dir / "nuvio-collections.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_static_files_exist(self) -> None:
        self.assertTrue((self.out_dir / ".nojekyll").is_file())
        self.assertTrue((self.out_dir / "index.html").is_file())
        self.assertTrue((self.out_dir / "logo.png").is_file())
        self.assertTrue((self.out_dir / "manifest.json").is_file())
        self.assertTrue((self.out_dir / "nuvio-collections.json").is_file())

    def test_manifest_contract_and_show_in_home_false(self) -> None:
        self.assertEqual(self.manifest["id"], "com.brettmckitterick.nuvio.oscars")
        self.assertEqual(self.manifest["version"], "1.2.0")
        self.assertEqual(self.manifest["name"], "Academy Awards")
        self.assertEqual(self.manifest["logo"], f"{self.base_url}/logo.png")
        self.assertEqual(self.manifest["resources"], ["catalog"])
        self.assertEqual(self.manifest["types"], ["movie"])
        self.assertEqual(self.manifest["idPrefixes"], ["tt"])

        catalogs = self.manifest["catalogs"]
        self.assertEqual(len(catalogs), self.result.catalog_count)
        self.assertEqual(self.result.min_year_found, 1980)
        self.assertEqual(self.result.max_year_found, 2025)
        self.assertEqual(self.result.catalog_count, 1033 + 24 * 5)
        by_id = {entry["id"]: entry for entry in catalogs}
        self.assertEqual(by_id["oscars-best-picture-2030"]["name"], "2030 · 103rd · Best Picture")
        self.assertEqual(by_id["oscars-best-picture-2026"]["name"], "2026 · 99th · Best Picture")
        self.assertEqual(by_id["oscars-best-picture-2025"]["name"], "2025 · 98th · Best Picture")
        self.assertEqual(by_id["oscars-best-picture-1980"]["name"], "1980 · 53rd · Best Picture")
        for entry in catalogs:
            self.assertEqual(entry["type"], "movie")
            self.assertIs(entry["showInHome"], False)
            self.assertEqual(entry["extra"], [{"name": "genre", "isRequired": True}])
            cat_file = self.out_dir / "catalog" / "movie" / f"{entry['id']}.json"
            self.assertTrue(cat_file.is_file(), f"Missing catalog file {cat_file}")

    def test_future_year_slots_are_empty_and_prepended(self) -> None:
        bp_2026 = json.loads(
            (self.out_dir / "catalog" / "movie" / "oscars-best-picture-2026.json").read_text(encoding="utf-8")
        )
        self.assertEqual(bp_2026, {"metas": []})
        bp_folder = self.collections[0]["folders"][0]
        first_six = [src["catalogId"] for src in bp_folder["sources"][:6]]
        self.assertEqual(
            first_six,
            [
                "oscars-best-picture-2030",
                "oscars-best-picture-2029",
                "oscars-best-picture-2028",
                "oscars-best-picture-2027",
                "oscars-best-picture-2026",
                "oscars-best-picture-2025",
            ],
        )

    def test_catalog_meta_contract(self) -> None:
        bp_2025 = json.loads(
            (self.out_dir / "catalog" / "movie" / "oscars-best-picture-2025.json").read_text(encoding="utf-8")
        )
        metas = bp_2025["metas"]
        self.assertGreater(len(metas), 0)
        first = metas[0]
        self.assertEqual(first["type"], "movie")
        self.assertTrue(first["id"].startswith("tt"))
        self.assertEqual(first["poster"], f"https://images.metahub.space/poster/medium/{first['id']}/img")
        self.assertEqual(first["posterShape"], "poster")
        self.assertEqual(first["releaseInfo"], "2025")
        self.assertTrue(first["description"].startswith("Winner · 98th Oscars (2025) · "))
        self.assertTrue(metas[1]["description"].startswith("Nominee · 98th Oscars (2025) · "))

    def test_nuvio_collections_schema_and_cross_references(self) -> None:
        self.assertIsInstance(self.collections, list)
        self.assertEqual(len(self.collections), 1)
        col = self.collections[0]

        self.assertEqual(col["id"], "collection-oscars-categories")
        self.assertEqual(col["title"], "Academy Awards")
        self.assertIsNone(col["backdropImageUrl"])
        self.assertIs(col["pinToTop"], False)
        self.assertIs(col["focusGlowEnabled"], True)
        self.assertEqual(col["viewMode"], "FOLLOW_LAYOUT")
        self.assertIs(col["showAllTab"], False)

        folders = col["folders"]
        self.assertEqual(len(folders), 24)
        self.assertEqual([f["title"] for f in folders], [spec.title for spec in builder.CATEGORIES])

        manifest_ids = {entry["id"] for entry in self.manifest["catalogs"]}
        seen_folder_ids: set[str] = set()

        for spec, folder in zip(builder.CATEGORIES, folders):
            fid = folder["id"]
            self.assertTrue(fid and isinstance(fid, str))
            self.assertNotIn(fid, seen_folder_ids)
            seen_folder_ids.add(fid)

            self.assertEqual(fid, f"folder-oscars-{spec.slug}")
            self.assertEqual(folder["tileShape"], "LANDSCAPE")
            self.assertIs(folder["hideTitle"], True)
            self.assertIs(folder["focusGifEnabled"], False)
            self.assertIsNone(folder["focusGifUrl"])
            self.assertIsNone(folder["coverEmoji"])
            self.assertIsNone(folder["heroBackdropUrl"])
            self.assertIsNone(folder["heroVideoUrl"])
            self.assertIsNone(folder["titleLogoUrl"])

            expected_cover_url = f"{self.base_url}/covers/{spec.slug}.png"
            self.assertEqual(folder["coverImageUrl"], expected_cover_url)
            self.assertTrue((self.out_dir / "covers" / f"{spec.slug}.png").is_file())

            sources = folder["sources"]
            catalog_sources = folder["catalogSources"]
            self.assertGreater(len(sources), 0)
            self.assertEqual(len(sources), len(catalog_sources))

            for src, csrc in zip(sources, catalog_sources):
                self.assertEqual(src["provider"], "addon")
                self.assertEqual(src["addonId"], "com.brettmckitterick.nuvio.oscars")
                self.assertEqual(src["type"], "movie")
                self.assertIsNone(src["genre"])
                self.assertEqual(csrc["addonId"], src["addonId"])
                self.assertEqual(csrc["type"], src["type"])
                self.assertEqual(csrc["catalogId"], src["catalogId"])
                self.assertIsNone(csrc["genre"])
                self.assertIn(src["catalogId"], manifest_ids)
                self.assertTrue((self.out_dir / "catalog" / "movie" / f"{src['catalogId']}.json").is_file())

    def test_image_dimensions(self) -> None:
        with Image.open(self.out_dir / "logo.png") as logo:
            self.assertEqual(logo.size, (512, 512))

        cover_files = sorted((self.out_dir / "covers").glob("*.png"))
        self.assertEqual(len(cover_files), 24)
        for cover_path in cover_files:
            with self.subTest(cover=cover_path.name):
                with Image.open(cover_path) as img:
                    self.assertEqual(img.size, (640, 360))


if __name__ == "__main__":
    unittest.main()
