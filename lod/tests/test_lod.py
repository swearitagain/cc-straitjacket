from pathlib import Path
import json
import struct
import tempfile
import unittest
import zipfile

from build_lod import HOME, PARTS, WORK, build, digest, index, verify_zip


class SlotLODTests(unittest.TestCase):
    def setUp(self):
        WORK.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)

    def sample(self, switch=True):
        return HOME / "input" / ("glow-switch" if switch else "") / "CC_Straitjacket.zip"

    def result(self, switch=True):
        return HOME / "dist" / ("glow-switch" if switch else "glow") / "CC_Straitjacket.zip"

    def test_readback_both_variants(self):
        for switch in (True, False):
            with self.subTest(switch=switch):
                report = verify_zip(self.sample(switch), self.result(switch), self.tmp, 512, 1024)
                ref = json.loads(self.result(switch).with_suffix(".lod.json").read_bytes())
                self.assertEqual(report["output_sha256"], ref["output_sha256"])
                self.assertEqual(report["parts"], ref["parts"])
                self.assertEqual(report["texture_count"], 57)
                self.assertEqual(report["reduced_count"], 41)
                self.assertLess(report["lod_bytes"], 12 * 1024**2)
                parts = list(report["parts"].values())
                self.assertEqual(sum(r["geometry"]["mounts"] for r in parts), 44)
                self.assertEqual(sum(r["geometry"]["references"] for r in parts), 84 if switch else 112)
                self.assertEqual(sum(r["geometry"]["vertices"] for r in parts), 87268 if switch else 87136)
                self.assertEqual(len(set(r['skeleton_sha256'] for r in parts)), 1)
                self.assertTrue(all(r["geometry"]["bones"] == 280 for r in parts))
                with zipfile.ZipFile(self.result(switch)) as z:
                    self.assertIn("material/CCS3_CrimsonGlow.matbin", z.namelist())
                    self.assertEqual("skin.json" in z.namelist(), switch)
                    if switch:
                        self.assertTrue(json.loads(z.read("skin.json"))['parts']['am']['removable'])

    def test_rebuild_preserves_attachment_without_duplicate_low_parts(self):
        src = self.tmp / "with extras.zip"
        dest = self.tmp / "with extras lod.zip"
        # A synthetic GLB envelope tests arbitrary byte preservation only, not face compatibility.
        body = b'{"asset":{"version":"2.0"}} '
        glb = struct.pack("<4sIIII", b"glTF", 2, len(body) + 20, len(body), 0x4E4F534A) + body
        with zipfile.ZipFile(self.result()) as a, zipfile.ZipFile(src, "w") as b:
            for member in a.namelist():
                b.writestr(member, a.read(member))
            b.writestr("face.glb", glb)
        r = build(src, dest)
        self.assertEqual(r['preserved_members']['face.glb'], digest(glb))
        with zipfile.ZipFile(self.result()) as a, zipfile.ZipFile(dest) as b:
            self.assertEqual(b.read("face.glb"), glb)
            self.assertEqual(len(b.namelist()), len(a.namelist()) + 1)
            self.assertEqual(sorted(index(b)[1]), sorted(PARTS))
            for name in a.namelist():
                self.assertEqual(digest(a.read(name)), digest(b.read(name)), name)

    def test_malformed_and_in_place_refused(self):
        path = self.tmp / 'unsafe.zip'
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("../file", b"bad")
        with zipfile.ZipFile(path) as z:
            with self.assertRaisesRegex(ValueError, "Unsafe member"):
                index(z)
        with self.assertRaisesRegex(ValueError, "in place"):
            build(self.sample(), self.sample())

    def test_mismatched_main_refused(self):
        with self.assertRaisesRegex(ValueError, "Ancillary ZIP members differ"):
            verify_zip(self.sample(False), self.result(), self.tmp, 512, 1024)


if __name__ == "__main__":
    unittest.main()

