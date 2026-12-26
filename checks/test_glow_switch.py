"""Check the optional wardrobe layer without needing any game assets."""

import json
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from glow_switch import lift, skin_note
from mesh_io import dt, name


class GlowSwitch(unittest.TestCase):
    def test_note_only_allows_hiding_the_extra_layer(self):
        note = json.loads(skin_note())
        self.assertEqual(note, {"name": name, "parts": {"am": {"name": "红宝石光晕", "removable": True}}})

    def test_offset_does_not_disturb_weights_or_uv_seams(self):
        for part, normal, clearance in [
            ("bd", [-0.124, -0.615, -0.779], 0.00036),
            ("hd", [0.829, -0.141, -0.541], 0.00027),
        ]:
            normal = np.array(normal)
            normal /= np.linalg.norm(normal)
            u = np.cross(normal, [0, 1, 0])
            v = np.cross(normal, u)
            src = np.zeros(5, dtype=dt)
            src["p"] = np.array([u, v, -u, -v, u]) * 0.01 + [0, 1.55, 0]
            src["uv"][:, 0] = np.linspace(0.51, 0.72, 5)
            src["i"][:, :2] = [15, 38]
            src["w"][:, :2] = [0.4, 0.6]
            original = src.copy()
            layer = lift(src, part)
            np.testing.assert_array_equal(src, original)
            for key in dt.names:
                if key != "p":
                    np.testing.assert_array_equal(layer[key], src[key])
            expected = np.broadcast_to(normal * clearance, (5, 3))
            np.testing.assert_allclose(layer["p"] - src["p"], expected, atol=1e-7)

    def test_different_master_orientation_stops_build(self):
        src = np.zeros(4, dtype=dt)
        src["p"][:, :2] = [[0, 0], [0, 1], [1, 1], [1, 0]]
        for part in ("hd", "bd"):
            with self.assertRaises(ValueError):
                lift(src, part)


if __name__ == "__main__":
    unittest.main()
