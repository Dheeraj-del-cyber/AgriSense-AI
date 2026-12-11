import glob
import os
import unittest

import cv2
import numpy as np

from server.handlers import model_handler


class YoloLeafDetectorTests(unittest.TestCase):
    @staticmethod
    def _encode_png(image_bgr):
        ok, buf = cv2.imencode(".png", image_bgr)
        assert ok
        return buf.tobytes()

    def test_rejects_solid_green_and_non_leaf_images(self):
        solid_green = np.full((320, 320, 3), (40, 180, 40), dtype=np.uint8)
        is_plant, green_pct, details = model_handler.plant_check_details(self._encode_png(solid_green))
        self.assertEqual(details["method"], "yolo_onnx")
        self.assertGreater(green_pct, 90.0)
        self.assertFalse(is_plant)

        biozyme_path = os.path.join("web", "assets", "images", "products", "biozyme.jpg")
        if os.path.exists(biozyme_path):
            with open(biozyme_path, "rb") as fp:
                is_plant_bottle, _, bottle_details = model_handler.plant_check_details(fp.read())
            self.assertFalse(is_plant_bottle)
            self.assertLess(bottle_details["yolo_confidence"], 0.30)

        moon_path = os.path.join("web", "assets", "images", "moon (1).png")
        if os.path.exists(moon_path):
            with open(moon_path, "rb") as fp:
                is_plant_moon, _, _ = model_handler.plant_check_details(fp.read())
            self.assertFalse(is_plant_moon)

    def test_accepts_real_leaf_samples_when_dataset_present(self):
        sample_paths = glob.glob(os.path.join("data", "dataset_combined", "train", "*", "*"))
        if not sample_paths:
            self.skipTest("Local training dataset not present")

        # Check one sample from each disease folder (first 5 classes for fast test)
        by_class = {}
        for path in sorted(sample_paths):
            cls = os.path.basename(os.path.dirname(path))
            if cls not in by_class:
                by_class[cls] = path
        for cls, path in by_class.items():
            with open(path, "rb") as fp:
                is_plant, _, details = model_handler.plant_check_details(fp.read())
            self.assertTrue(is_plant, f"Expected leaf image {cls} ({path}) to pass: {details}")

    def test_rejects_corrupt_bytes(self):
        is_plant, green_pct, details = model_handler.plant_check_details(b"not-an-image")
        self.assertFalse(is_plant)
        self.assertEqual(green_pct, 0.0)
        self.assertEqual(details["method"], "decode_failed")

    def test_onnx_disease_classifier_predicts_without_tensorflow(self):
        sample_paths = glob.glob(os.path.join("data", "dataset_combined", "train", "Apple Scab", "*"))
        if not sample_paths:
            self.skipTest("Local training dataset not present")
        with open(sorted(sample_paths)[0], "rb") as fp:
            result = model_handler.predict_image(fp.read())
        self.assertEqual(result.get("disease"), "Apple Scab")
        self.assertGreater(result.get("confidence", 0.0), 90.0)
