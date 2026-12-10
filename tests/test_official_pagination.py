import unittest
from unittest.mock import patch

from src.official import search_official_bills


class PublicSearchPaginationTests(unittest.TestCase):
    def test_bill_verification_fetches_only_requested_versions(self):
        from src.govinfo import fetch_bill

        with patch("src.govinfo._load_version", return_value=None) as load:
            fetch_bill(119, "hr", 6310, only_versions=["ih", "eh"])

        self.assertEqual({call.args[1] for call in load.call_args_list}, {"ih", "eh"})
        self.assertEqual(load.call_count, 2)

    def test_revised_package_is_visible_without_introduction_in_search_page(self):
        payload = {
            "resultSet": [
                {"fieldMap": {"packageid": "BILLS-119hr6310eh", "title": "Revised bill"}},
                {"fieldMap": {"packageid": "BILLS-119hr1830eh", "title": "Another revised bill"}},
            ]
        }
        with patch.dict("os.environ", {"GOVINFO_API_KEY": "", "DATA_GOV_API_KEY": ""}), patch(
            "src.official._public_search", return_value=payload
        ):
            results = search_official_bills("revised", 119)

        self.assertEqual({item["number"] for item in results}, {6310, 1830})

    def test_multiple_revised_bills_are_collected_across_pages(self):
        first = [
            {"fieldMap": {"packageid": f"BILLS-119hr{number}ih", "title": "Bill"}}
            for number in range(1, 81)
        ]
        second = [
            {"fieldMap": {"packageid": f"BILLS-119hr{number}eh", "title": "Revised"}}
            for number in (1, 2, 3)
        ]

        with patch.dict("os.environ", {"GOVINFO_API_KEY": "", "DATA_GOV_API_KEY": ""}), patch(
            "src.official._public_search",
            side_effect=lambda _query, offset=0, page_size=80: {
                "resultSet": first if offset == 0 else second
            },
        ):
            results = search_official_bills("updated", 119)

        self.assertEqual([item["number"] for item in results], [1, 2, 3])

    def test_revised_filter_checks_next_page_after_introductions(self):
        first = [
            {"fieldMap": {"packageid": f"BILLS-119hr{number}ih", "title": "Introduced"}}
            for number in range(1, 81)
        ]
        second = [
            {
                "fieldMap": {"packageid": "BILLS-119hr1eh", "title": "Revised"},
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
        self.assertEqual(results[0]["number"], 1)
        self.assertEqual(results[0]["versions"], ["ih", "eh"])


if __name__ == "__main__":
    unittest.main()
