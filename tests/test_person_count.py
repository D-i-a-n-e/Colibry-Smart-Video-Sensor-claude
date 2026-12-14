"""Checks of the person-count model contract and of the bundled dataset.

Run from the repository root:  python -m unittest discover -s tests -v
Requires TensorFlow 2.18, Pillow and scikit-learn (see requirements.txt).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "training"))

import train_own_count_cnn as trainer  # noqa: E402


class ModelContractTests(unittest.TestCase):
    def test_input_output_shapes(self) -> None:
        model = trainer.build_model()
        self.assertEqual(tuple(model.input_shape[1:]), (30, 40, 1))
        self.assertEqual(tuple(model.output_shape[1:]), (4,))

    def test_exactly_two_trainable_layers(self) -> None:
        model = trainer.build_model()
        trainable = [layer.name for layer in model.layers if layer.trainable_weights]
        self.assertEqual(trainable, ["conv2d", "class_logits"])
        self.assertEqual(model.count_params(), 19_244)


class DatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        images, labels, records, *_ = trainer.load_archive(trainer.DEFAULT_ARCHIVE)
        cls.images, cls.labels, cls.records = images, labels, records

    def test_current_archive_contents(self) -> None:
        self.assertEqual(self.images.shape, (110, 30, 40, 1))
        self.assertGreaterEqual(float(self.images.min()), 0.0)
        self.assertLessEqual(float(self.images.max()), 1.0)
        # 13 / 58 / 25 / 14 images for 1 / 2 / 3 / 4 people
        self.assertEqual(np.bincount(self.labels).tolist(), [13, 58, 25, 14])

    def test_validation_split_holds_out_whole_scenes(self) -> None:
        groups = np.asarray([record["group"] for record in self.records])
        train_idx, val_idx = trainer.stratified_group_split(self.labels, groups, 0.2, 42)
        self.assertFalse(set(groups[train_idx]) & set(groups[val_idx]))
        self.assertEqual(len(train_idx) + len(val_idx), len(self.labels))


if __name__ == "__main__":
    unittest.main()
