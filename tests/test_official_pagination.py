import unittest
from unittest.mock import patch

from src.official import search_official_bills


class PublicSearchPaginationTests(unittest.TestCase):
    def test_revised_filter_checks_next_page_after_introductions(self):
        first = [
            {"fieldMap": {"packageid": f"BILLS-119hr{number}ih", "title": "Introduced"}}
            for number in range(1, 81)
        ]
        second = [
            {
                "fieldMap": {"packageid": "BILLS-119hr2001eh", "title": "Revised"},
                "line2": "Congressional Bills. Engrossed in House. Monday, July 20, 2026.",
            }
        ]

        def page(_query, offset=0, page_size=80):
            self.assertEqual(page_size, 80)
            return {"resultSet": first if offset == 0 else second}

        with patch.dict("os.environ", {"GOVINFO_API_KEY": "", "DATA_GOV_API_KEY": ""}), patch(
            "src.official._public_search", side_effect=page
        ) as search:
            results = search_official_bills("revised", 119, limit=1)

        self.assertEqual(search.call_count, 2)
        self.assertEqual(results[0]["number"], 2001)
        self.assertEqual(results[0]["versions"], ["eh"])


if __name__ == "__main__":
    unittest.main()
