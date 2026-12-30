import unittest
from decimal import Decimal, ROUND_HALF_UP

from nickname import iv_percentage, make_nickname


class NicknameTests(unittest.TestCase):
    def test_user_format(self):
        self.assertEqual(make_nickname("Pikachu", "♂", 14, 14, 14), "Pikachu♂93")
        self.assertEqual(make_nickname("Eevee", "♀", 15, 15, 15), "Eevee♀100")
        self.assertEqual(make_nickname("Mew", None, 0, 0, 0), "Mew0")
        self.assertEqual(make_nickname("Ditto", "", 15, 14, 15), "Ditto98")

    def test_shortens_species_and_preserves_suffix(self):
        self.assertEqual(
            make_nickname("Crabominable", "♂", 15, 15, 15), "Crabomin♂100"
        )
        self.assertEqual(
            make_nickname("Charizard", None, 15, 15, 15), "Charizard100"
        )
        self.assertEqual(make_nickname("Mr. Mime", "♂", 15, 15, 15), "Mr. Mime♂100")

    def test_unicode_normalization_and_truncation(self):
        self.assertEqual(
            make_nickname("  Flabe\u0301be\u0301  ", "♀", 15, 15, 15), "Flabébé♀100"
        )
        self.assertEqual(
            make_nickname("A😀BCDEF", "♂", 15, 15, 15, max_length=7), "A😀♂100"
        )

    def test_all_valid_ivs_round_correctly_and_stay_in_length_limit(self):
        for attack in range(16):
            for defense in range(16):
                for stamina in range(16):
                    expected = int(
                        (Decimal(attack + defense + stamina) * 100 / 45).quantize(
                            Decimal("1"), rounding=ROUND_HALF_UP
                        )
                    )
                    self.assertEqual(iv_percentage(attack, defense, stamina), expected)
                    for gender in ("♂", "♀", None):
                        nickname = make_nickname("Crabominable", gender, attack, defense, stamina)
                        self.assertLessEqual(len(nickname.encode("utf-16-le")) // 2, 12)
                        self.assertTrue(nickname.endswith(f"{gender or ''}{expected}"))

    def test_rejects_invalid_ivs(self):
        for invalid in (-1, 16, 1.5, "15", True, None):
            for position in range(3):
                values = [15, 15, 15]
                values[position] = invalid
                with self.subTest(invalid=invalid, position=position):
                    with self.assertRaises(ValueError):
                        iv_percentage(*values)

    def test_rejects_invalid_names_gender_and_lengths(self):
        for species in ("", "   ", None, "Pika\nchu", "Pika\ud800chu"):
            with self.subTest(species=repr(species)):
                with self.assertRaises(ValueError):
                    make_nickname(species, "♂", 15, 15, 15)
        for gender in ("male", "?", 1):
            with self.assertRaises(ValueError):
                make_nickname("Pikachu", gender, 15, 15, 15)
        for length in (0, -1, True, 12.0, 4):
            with self.assertRaises(ValueError):
                make_nickname("Pikachu", "♂", 15, 15, 15, max_length=length)
        with self.assertRaises(ValueError):
            make_nickname("😀", "♂", 15, 15, 15, max_length=5)


if __name__ == "__main__":
    unittest.main()
