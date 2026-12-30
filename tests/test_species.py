import json
import unittest
from unittest.mock import patch

from species import _species_by_name, known_species


class SpeciesTests(unittest.TestCase):
    def tearDown(self):
        _species_by_name.cache_clear()

    def test_exact_names(self):
        for name in ("Pikachu", "Mr. Mime", "Farfetch’d", "Nidoran♀", "Nidoran♂"):
            with self.subTest(name=name):
                self.assertEqual(known_species(name)["name"], name)
        for name in ("pikachu", "PIKACHU", " Pikachu", "Pikachu ", "Mr Mime", "Farfetch'd", "Nidoran", "MissingNo.", ""):
            with self.subTest(name=name):
                self.assertIsNone(known_species(name))

    def test_unicode_normalization(self):
        self.assertEqual(known_species("Flabe\u0301be\u0301"), known_species("Flabébé"))

    def test_returned_records_are_copies(self):
        record = known_species("Pikachu")
        record["name"] = "Changed"
        record["id"] = 0
        self.assertEqual(known_species("Pikachu"), {"id": 25, "name": "Pikachu", "gender_rate": 4})

    def test_bundled_catalogue_integrity(self):
        records = _species_by_name()
        self.assertEqual(len(records), 1025)
        self.assertEqual({record["id"] for record in records.values()}, set(range(1, 1026)))
        self.assertEqual(known_species("Magnemite")["gender_rate"], -1)
        self.assertEqual(known_species("Nidoran♂")["gender_rate"], 0)
        self.assertEqual(known_species("Nidoran♀")["gender_rate"], 8)

    def test_malformed_catalogues(self):
        valid = {"id": 1, "name": "Bulbasaur", "gender_rate": 1}
        bad_records = [None, [], {}, "Bulbasaur"]
        for key, values in (
            ("id", (None, True, 0, -1, "1", 1.0)),
            ("name", (None, 1, "", " Bulbasaur", "Bulbasaur ")),
            ("gender_rate", (None, True, -2, 9, "1", 1.0)),
        ):
            for value in values:
                bad_records.append({**valid, key: value})
            bad_records.append({k: v for k, v in valid.items() if k != key})
        catalogues = [None, {}, [], "catalogue"] + [[row] for row in bad_records]
        catalogues += [[valid, {**valid, "name": "Ivysaur"}],
                       [valid, {**valid, "id": 2}],
                       [{**valid, "name": "Flabébé"}, {**valid, "id": 2, "name": "Flabe\u0301be\u0301"}]]
        for catalogue in catalogues:
            _species_by_name.cache_clear()
            with self.subTest(catalogue=catalogue), patch("species.Path.read_text", return_value=json.dumps(catalogue)):
                with self.assertRaisesRegex(ValueError, "Species|species"):
                    known_species("Bulbasaur")

    def test_invalid_json_has_clear_error(self):
        _species_by_name.cache_clear()
        with patch("species.Path.read_text", return_value="{"):
            with self.assertRaisesRegex(ValueError, "Invalid species catalogue JSON"):
                known_species("Bulbasaur")


if __name__ == "__main__":
    unittest.main()
