import unittest

from PIL import Image, ImageDraw

from appraisal import AppraisalError, parse_appraisal


def fixture(values, *, last_width=96):
    image = Image.new("RGB", (640, 640), "white")
    draw = ImageDraw.Draw(image)
    entries = []
    for index, (label, value) in enumerate(zip(("Attack", "Defense", "HP"), values)):
        y = 100 + index * 80
        entries.append({"text": label, "confidence": 1.0, "bbox": {"x": 100, "y": y, "width": 80, "height": 20}})
        for segment in range(3):
            x = 100 + segment * 102
            width = last_width if index == 2 and segment == 2 else 96
            draw.rectangle((x, y + 30, x + width - 1, y + 45), fill=(226, 226, 224))
            fraction = max(0, min(1, value / 5 - segment))
            filled = round(width * fraction)
            if filled:
                color = (222, 125, 128) if value == 15 else (242, 166, 74)
                draw.rectangle((x, y + 30, x + filled - 1, y + 45), fill=color)
    return image, {"width": 640, "height": 640, "entries": entries}


class AppraisalTests(unittest.TestCase):
    def test_rounded_bars_with_fractional_ocr_coordinates(self):
        image = Image.new("RGB", (445, 310), "white")
        draw = ImageDraw.Draw(image)
        entries = []
        for text, x, y, width, value in (
            ("Attack", 35.8, 20.1, 111.8, 12),
            ("Defense", 35.7, 117.5, 133.0, 14),
            ("HP", 32.3, 219.3, 55.9, 15),
        ):
            entries.append(dict(text=text, confidence=1.0, bbox=dict(x=x, y=y, width=width, height=34.9)))
            top = round(y + 49)
            draw.rounded_rectangle((38, top, 412, top + 21), radius=11, fill=(226, 226, 224))
            color = (222, 125, 128) if value == 15 else (242, 166, 74)
            draw.rounded_rectangle((38, top, 37 + 25 * value, top + 21), radius=11, fill=color)
            for gap in (160, 285):
                draw.rectangle((gap, top, gap + 4, top + 21), fill="white")
        result = parse_appraisal(image, entries)
        self.assertEqual(result.ivs, (12, 14, 15))
        self.assertTrue(all(bar.row_spread < 0.04 for bar in result.bars))

    def test_every_iv_including_segment_boundaries_and_empty_bars(self):
        for value in range(16):
            with self.subTest(value=value):
                image, ocr = fixture((value, value, value))
                result = parse_appraisal(image, ocr)
                self.assertEqual(result.ivs, (value, value, value))
                self.assertTrue(all(bar.sampled_rows >= 3 for bar in result.bars))

    def test_mixed_values_and_unrelated_health_label(self):
        image, ocr = fixture((12, 14, 15))
        ocr["entries"].append({"text": "80 / 80 HP", "bbox": {"x": 200, "y": 40, "width": 100, "height": 20}})
        self.assertEqual(parse_appraisal(image, ocr).ivs, (12, 14, 15))

    def test_rejects_fractional_fill(self):
        image, ocr = fixture((12.5, 14, 15))
        with self.assertRaisesRegex(AppraisalError, "integer IV"):
            parse_appraisal(image, ocr)

    def test_rejects_missing_duplicated_or_low_confidence_labels(self):
        for mode in ("missing", "duplicate", "uncertain"):
            image, ocr = fixture((12, 14, 15))
            if mode == "missing":
                ocr["entries"].pop()
            elif mode == "duplicate":
                ocr["entries"].append(ocr["entries"][0].copy())
            else:
                ocr["entries"][0]["confidence"] = 0.6
            with self.subTest(mode=mode), self.assertRaises(AppraisalError):
                parse_appraisal(image, ocr)

    def test_rejects_inconsistent_bar_geometry(self):
        image, ocr = fixture((12, 14, 15), last_width=85)
        with self.assertRaises(AppraisalError):
            parse_appraisal(image, ocr)

    def test_rejects_non_prefix_fill(self):
        image, ocr = fixture((0, 14, 15))
        ImageDraw.Draw(image).rectangle((150, 130, 180, 145), fill=(242, 166, 74))
        with self.assertRaises(AppraisalError):
            parse_appraisal(image, ocr)

    def test_rejects_disagreeing_pixel_rows(self):
        image, ocr = fixture((12, 14, 15))
        ImageDraw.Draw(image).rectangle((340, 130, 365, 137), fill=(242, 166, 74))
        with self.assertRaises(AppraisalError):
            parse_appraisal(image, ocr)

    def test_rejects_stale_ocr_dimensions(self):
        image, ocr = fixture((12, 14, 15))
        ocr["width"] = 1080
        with self.assertRaises(AppraisalError):
            parse_appraisal(image, ocr)

    def test_rejects_invalid_confidence(self):
        for confidence in (float("nan"), float("inf"), -float("inf"), True, False, None, "1", [], {}, -0.1, 1.1, 0.79):
            image, ocr = fixture((12, 14, 15))
            ocr["entries"][0]["confidence"] = confidence
            with self.subTest(confidence=confidence), self.assertRaises(AppraisalError):
                parse_appraisal(image, ocr)

    def test_accepts_confidence_boundary_and_omitted_confidence(self):
        image, ocr = fixture((12, 14, 15))
        ocr["entries"][0]["confidence"] = 0.8
        del ocr["entries"][1]["confidence"]
        self.assertEqual(parse_appraisal(image, ocr).ivs, (12, 14, 15))

    def test_rejects_malformed_entries(self):
        image, _ = fixture((12, 14, 15))
        for ocr in (None, 1, "Attack", {}, {"entries": None}, {"entries": {}}, [None], [1], [{}], [{"text": 1}]):
            with self.subTest(ocr=ocr), self.assertRaises(AppraisalError):
                parse_appraisal(image, ocr)

    def test_validates_each_supplied_dimension(self):
        for dimension in ("width", "height"):
            for value in (None, True, "640", 640.0, 0, -1, 641):
                image, ocr = fixture((12, 14, 15))
                ocr.pop("height" if dimension == "width" else "width")
                ocr[dimension] = value
                with self.subTest(dimension=dimension, value=value), self.assertRaises(AppraisalError):
                    parse_appraisal(image, ocr)
            image, ocr = fixture((12, 14, 15))
            ocr.pop("height" if dimension == "width" else "width")
            self.assertEqual(parse_appraisal(image, ocr).ivs, (12, 14, 15))

    def test_rejects_invalid_label_boxes(self):
        for key in ("x", "y", "width", "height"):
            for value in (None, True, "100", float("nan"), float("inf"), -1, 641, 10**400):
                image, ocr = fixture((12, 14, 15))
                ocr["entries"][0]["bbox"][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(AppraisalError):
                    parse_appraisal(image, ocr)
        for box in (None, [], {}, {"x": 100, "y": 100, "width": 0, "height": 20},
                    {"x": 100, "y": 100, "width": 80, "height": 0},
                    {"x": 100, "y": 100, "width": 600, "height": 20},
                    {"x": 100, "y": 100, "width": 80, "height": 600}):
            image, ocr = fixture((12, 14, 15))
            ocr["entries"][0]["bbox"] = box
            with self.subTest(box=box), self.assertRaises(AppraisalError):
                parse_appraisal(image, ocr)


if __name__ == "__main__":
    unittest.main()
