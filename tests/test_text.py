# -*- coding: utf-8 -*-
"""Normalisation and page reading, without touching a corpus."""
import os
import sys
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from warraq import ocr
from warraq.normalize import (STEP_ORDER, content_terms, normalize, tokens,
                              variants, words)


class NormalisationTest(unittest.TestCase):
    def test_alef_forms_meet(self):
        for form in ("أحمد", "إحمد", "آحمد", "ٱحمد"):
            self.assertEqual(normalize(form), "احمد")

    def test_ya_and_alef_maqsura(self):
        self.assertEqual(normalize("على"), normalize("علي"))

    def test_ta_marbuta_becomes_ha(self):
        self.assertEqual(normalize("ميزانية"), "ميزانيه")

    def test_diacritics_are_dropped(self):
        self.assertEqual(normalize("وَطَنٌ"), "وطن")
        self.assertEqual(normalize("مُحَمَّد"), "محمد")

    def test_tatweel_is_dropped(self):
        self.assertEqual(normalize("مـــدة"), "مده")

    def test_hamza_and_seats_are_dropped(self):
        self.assertEqual(normalize("مسؤول"), "مسول")
        self.assertEqual(normalize("مسئول"), "مسول")
        self.assertEqual(normalize("مسوول"), "مسول")

    def test_doubled_letters_collapse(self):
        self.assertEqual(normalize("اللّه"), "اله")

    def test_arabic_indic_digits(self):
        self.assertEqual(normalize("٢٠٢٦"), "2026")
        self.assertEqual(normalize("۱۲۳"), "123")

    def test_bidi_controls_and_punctuation(self):
        self.assertEqual(normalize("عقد\u200f، مدة"), "عقد, مده")

    def test_tokens_dedupe_and_order(self):
        self.assertEqual(tokens("عقد صيانة عقد"), ["عقد", "صيانه"])

    def test_words_keep_duplicates(self):
        self.assertEqual(words("عقد العقد"), ["عقد", "العقد"])

    def test_stopwords_are_normalised(self):
        self.assertEqual(content_terms("متى يبدأ العمل؟"), ["يبدا", "العمل"])
        self.assertEqual(content_terms("متي يبدا العمل"), ["يبدا", "العمل"])

    def test_variants_cover_article_and_suffixes(self):
        vs = variants("الميزانية")
        self.assertIn("ميزانيه", vs)
        self.assertIn("الميزانيه", vs)

    def test_variants_are_bounded(self):
        self.assertLessEqual(len(variants("المستشفيات")), 10)

    def test_describe_is_ordered(self):
        self.assertEqual(STEP_ORDER[0], "unicode NFKC")
        self.assertTrue(any("ta marbuta" in s for s in STEP_ORDER))


class TsvTest(unittest.TestCase):
    def _row(self, block, par, line, word, left, top, w, h, conf, text):
        return "\t".join(["5", "1", str(block), str(par), str(line), str(word),
                          str(left), str(top), str(w), str(h), str(conf), text])

    def test_groups_words_into_lines(self):
        tsv = "\n".join(["level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
                         self._row(1, 1, 1, 1, 100, 50, 40, 20, 90, "عقد"),
                         self._row(1, 1, 1, 2, 150, 50, 40, 20, 80, "صيانة"),
                         self._row(1, 1, 2, 1, 100, 90, 60, 20, 70, "المادة")])
        lines = ocr.parse_tsv(tsv, 1000, 1000)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["text"], "عقد صيانة")
        self.assertAlmostEqual(lines[0]["conf"], 83.75, places=2)
        self.assertEqual(lines[0]["bbox"], (100, 50, 190, 70))
        self.assertAlmostEqual(lines[0]["norm_bbox"][0], 0.1, places=3)

    def test_ignores_empty_and_bad_rows(self):
        tsv = "\n".join(["header",
                         self._row(1, 1, 1, 1, 10, 10, 5, 5, 90, ""),
                         "\t".join(["5", "1", "1", "x", "1", "1", "1", "1", "1", "1", "9", "t"])])
        self.assertEqual(ocr.parse_tsv(tsv, 100, 100), [])

    def test_conf_is_weighted_by_length(self):
        tsv = "\n".join(["header",
                         self._row(1, 1, 1, 1, 0, 0, 10, 10, 100, "طويلجدا"),
                         self._row(1, 1, 1, 2, 20, 0, 10, 10, 0, "ب")])
        lines = ocr.parse_tsv(tsv, 100, 100)
        self.assertGreater(lines[0]["conf"], 50)


class GlyphReconstructionTest(unittest.TestCase):
    def _line(self, chars):
        return {"spans": [{"size": 10.0, "chars": [
            {"c": c, "bbox": (x, 0, x + 6, 12)} for c, x in chars]}]}

    def test_arabic_word_is_flipped_to_logical_order(self):
        line = self._line([("ة", 0), ("ي", 6), ("ر", 12), ("و", 18), ("د", 24)])
        words_out = ocr._line_words(None, line)
        self.assertEqual([w["text"] for w in words_out], ["دورية"])

    def test_numerals_keep_left_to_right_order(self):
        line = self._line([("٢", 0), ("٠", 6), ("٢", 12), ("٦", 18)])
        self.assertEqual(ocr._line_words(None, line)[0]["text"], "٢٠٢٦")

    def test_ligature_glyph_stays_together(self):
        # visual order left to right: meem, lam-alef, seen
        line = {"spans": [{"size": 10.0, "chars": [
            {"c": "م", "bbox": (0, 0, 6, 12)},
            {"c": "ل", "bbox": (6, 0, 12, 12)},
            {"c": "ا", "bbox": (6, 0, 12, 12)},
            {"c": "س", "bbox": (12, 0, 18, 12)}]}]}
        self.assertEqual(ocr._line_words(None, line)[0]["text"], "سلام")

    def test_space_glyph_splits_words(self):
        line = self._line([("ب", 0), ("ا", 6), (" ", 12), ("ب", 18), ("ا", 24)])
        self.assertEqual([w["text"] for w in ocr._line_words(None, line)], ["اب", "اب"])


class ImageTest(unittest.TestCase):
    def _page_with_rules(self):
        img = Image.new("L", (600, 400), 255)
        d = ImageDraw.Draw(img)
        d.line((50, 100, 550, 100), fill=0, width=2)
        d.line((50, 300, 550, 300), fill=0, width=2)
        for y in (140, 170, 200):
            for x in range(60, 540, 24):
                d.rectangle((x, y, x + 16, y + 10), fill=0)
        return img

    def test_remove_rules_keeps_text(self):
        cleaned, removed = ocr.remove_rules(self._page_with_rules())
        self.assertGreater(removed, 500)
        self.assertEqual(cleaned.getpixel((300, 100)), 255)
        self.assertEqual(cleaned.getpixel((60, 145)), 0)

    def test_orientation_prefers_horizontal_lines(self):
        img = self._page_with_rules()
        self.assertEqual(ocr.estimate_orientation(img), 0)
        self.assertEqual(ocr.estimate_orientation(img.rotate(90, expand=True)), 90)

    def test_skew_is_small_on_a_straight_page(self):
        self.assertLess(abs(ocr.estimate_skew(self._page_with_rules())), 1.0)

    def test_arabic_letter_count(self):
        self.assertEqual(ocr.arabic_letter_count("عقد 2026"), 3)

    def test_has_usable_text(self):
        self.assertFalse(ocr.has_usable_text("2026 12 5"))
        self.assertTrue(ocr.has_usable_text(" ".join(["المادة الأولى من العقد"] * 3)))

    def test_tessdata_dir_has_arabic(self):
        self.assertTrue(os.path.exists(os.path.join(ocr.tessdata_dir(), "ara.traineddata")))


class NativePdfTest(unittest.TestCase):
    def test_native_lines_read_a_text_layer(self):
        import pymupdf
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=200)
        page.insert_text((40, 60), "Invoice 2026 total 4104", fontsize=12)
        lines = ocr.native_lines(page)
        self.assertTrue(lines)
        self.assertIn("2026", lines[0]["text"])
        self.assertIn("4104", lines[0]["text"])
        self.assertGreater(lines[0]["norm_bbox"][0], 0.0)
        self.assertLess(lines[0]["norm_bbox"][2], 1.0)
        doc.close()

    def test_page_without_text_has_no_lines(self):
        import pymupdf
        doc = pymupdf.open()
        page = doc.new_page(width=200, height=200)
        self.assertEqual(ocr.native_lines(page), [])
        doc.close()


if __name__ == "__main__":
    unittest.main()
