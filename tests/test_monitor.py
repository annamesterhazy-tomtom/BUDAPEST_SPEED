from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
import zipfile


PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from budapest_speed_monitor import (
    canonical_url,
    is_speed_limit_candidate,
    matched_keywords,
    normalize_text,
    should_follow_internal_url,
    write_xlsx,
)


class MonitorTests(unittest.TestCase):
    def test_normalize_text_removes_hungarian_accents(self) -> None:
        self.assertEqual(normalize_text("Sebesség csökkentés"), "sebesseg csokkentes")

    def test_keyword_matching_finds_speed_and_traffic_terms(self) -> None:
        keywords = [
            "sebesség csökkentés",
            "tempó 30",
            "forgalomcsillapítás",
        ]
        result = matched_keywords(
            "A kerület új tempó 30 és sebesség csökkentés intézkedéseket vezet be.",
            keywords,
        )
        self.assertEqual(result, ["sebesség csökkentés", "tempó 30"])

    def test_canonical_url_removes_fragment(self) -> None:
        self.assertEqual(
            canonical_url("https://example.com/hirek/cikk/?id=1#top"),
            "https://example.com/hirek/cikk?id=1",
        )

    def test_any_configured_keyword_is_sufficient(self) -> None:
        self.assertTrue(
            is_speed_limit_candidate(
                "Egészséges utcák",
                "Általános forgalomcsillapítás és közterületi megújulás.",
                ["forgalomcsillapítás"],
            )
        )
        self.assertTrue(
            is_speed_limit_candidate(
                "30-as zóna jön",
                "A kerület több részén 30 km/h-s övezet lesz.",
                ["30-as zóna"],
            )
        )

    def test_write_xlsx_creates_links_sheet(self) -> None:
        row = {
            "run_date": "2026-03-23",
            "district": "I",
            "source_site": "www.budavar.hu",
            "article_title": "Tempo 30 bovites",
            "article_url": "https://www.budavar.hu/hirek/tempo-30",
            "published_date": "2026-03-22",
            "matched_terms": "tempó 30",
            "model_decision": "traffic_calming_related",
            "reason": "Article announces a district traffic-calming expansion.",
        }
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = pathlib.Path(tmp_dir) / "BUDAPEST_SPEED.xlsx"
            write_xlsx(str(output_path), "links", [row])
            self.assertTrue(output_path.exists())
            with zipfile.ZipFile(output_path) as archive:
                workbook_xml = archive.read("xl/workbook.xml").decode("utf-8")
                sheet_xml = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn('sheet name="links"', workbook_xml)
            self.assertIn("Tempo 30 bovites", sheet_xml)

    def test_should_follow_internal_url_skips_binary_files(self) -> None:
        self.assertTrue(should_follow_internal_url("https://example.com/hirek/cikk"))
        self.assertFalse(should_follow_internal_url("https://example.com/files/terkep.pdf"))

if __name__ == "__main__":
    unittest.main()
