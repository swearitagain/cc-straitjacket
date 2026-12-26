"""Synthetic unit tests, no game files or external executables required."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from glow import inspect_material, make_material
from glow_mesh import compact, select_rubies
from mesh_io import dt


class RubyMesh(unittest.TestCase):
    def setUp(self):
        self.v = np.zeros(9, dtype=dt)
        self.v["uv"][:, 0] = [0.70, 0.31, 0.50, 0.75, 0.015, 0.62, 0.412, 0.805, 0.612]
        self.v["p"][:, 0] = np.arange(len(self.v))
        self.v["w"][:, 0] = 1.0
        self.t = np.array([[0, 2, 5], [3, 1, 7], [2, 8, 0], [1, 6, 4]], dtype="<u4")

    def test_no_missing_or_duplicate_triangles(self):
        selected = select_rubies(self.v, self.t)
        self.assertEqual(selected.tolist(), [True, False, True, False])
        for mask in (selected, ~selected):
            v, t = compact(self.v, self.t[mask])
            self.assertEqual(t.dtype, np.dtype("<u4"))
            self.assertEqual(self.v[self.t[mask]].tobytes(), v[t].tobytes())

    def test_mixed_atlas_face_rejected(self):
        self.v["uv"][0, 0] = 0.48
        with self.assertRaisesRegex(ValueError, "boundary"):
            select_rubies(self.v, self.t)

    def test_no_unlit_or_empty_replacement(self):
        for value in (0.174, 0.61, 0.9, np.nan):
            self.v["uv"][:, 0] = value
            with self.assertRaises(ValueError):
                select_rubies(self.v, self.t)

    def test_bad_material_and_overflow(self):
        for value in (b"", bytes(55), b"MAB\0" + bytes(65)):
            with self.assertRaises(ValueError):
                inspect_material(value)
        for strength, halo in [(0, 0.5), (0.1, 0), (np.inf, 1), (0.3, np.nan), (0.02, 4.5)]:
            with self.assertRaises(ValueError):
                make_material(None, strength, halo)


if __name__ == "__main__":
    unittest.main()
