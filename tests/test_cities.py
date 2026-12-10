import unittest
from pathlib import Path

from leadscout.server import CITIES_CSV, load_cities


class CityListTests(unittest.TestCase):
    def test_reference_list_loads_with_numbers_and_coordinates(self):
        cities = load_cities()
        self.assertGreater(len(cities), 2000)  # the 339 Census cities plus the GeoNames towns
        top = cities[0]
        self.assertEqual((top["city"], top["tier"]), ("Mumbai", 1))
        self.assertEqual(sum(c["pop_source"] == "Census 2011" for c in cities), 339)
        self.assertEqual(len({(c["city"], c["state"]) for c in cities}), len(cities))  # no repeats
        self.assertTrue(any(c["tier"] == 4 for c in cities))  # towns under 100k are in
        for c in cities:
            self.assertIsInstance(c["population"], int)
            self.assertTrue(6 < c["lat"] < 37 and 67 < c["lon"] < 98, c["city"])  # inside India's bounding box
            self.assertIn(c["city"], c["search_region"])

    def test_missing_file_gives_an_empty_list(self):
        self.assertEqual(load_cities(Path("/no/such/file.csv")), [])


if __name__ == "__main__":
    unittest.main()
