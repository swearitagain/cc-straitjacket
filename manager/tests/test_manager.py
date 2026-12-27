"""Unit regressions that run without a game, launcher, signing identity or local assets."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import manager as api  # noqa: E402


class WardrobeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.receipt = self.root / "receipt.json"

    def test_single_outfit_receipt_becomes_one_managed_slot(self):
        old = dict(
            schema="CCSkin.Receipt.v1",
            product=api.PRODUCT,
            id=api.PACK_ID,
            slot=6,
            version="1.1.1",
            skinFiles={"white": "test"},
            voiceInstalled=True,
            voiceFiles={"27163": "test"},
        )
        self.receipt.write_text(json.dumps(old), encoding="utf-8")
        original = self.receipt.read_bytes()
        normalized = api.read_receipt(self.root)
        self.assertEqual(list(normalized["outfits"]), ["straitjacket"])
        self.assertEqual(normalized["outfits"]["straitjacket"]["model"], 7906)
        self.assertEqual(normalized["outfits"]["straitjacket"]["version"], "1.1.1")
        self.assertEqual(normalized["voiceFiles"], old["voiceFiles"])
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_foreign_receipt_is_not_adopted(self):
        for key, value in (
            ("schema", "Other.v1"),
            ("product", "unrelated"),
            ("id", "not-cc"),
        ):
            item = dict(
                schema="CCSkin.Receipt.v1", product=api.PRODUCT, id=api.PACK_ID, slot=0
            )
            item[key] = value
            self.receipt.write_text(json.dumps(item), encoding="utf-8")
            self.assertIsNone(api.read_receipt(self.root))

    def test_slot_binding(self):
        seen = set()
        for slot in range(30):
            result = json.loads(api.build_pose_bytes(b'{"skinIds":[]}', slot))
            ids = [1720001 + slot + hero * 100 for hero in range(10)]
            self.assertEqual(result["skinIds"], ids)
            self.assertTrue(seen.isdisjoint(ids))
            seen.update(ids)
        self.assertEqual(len(seen), 300)

    def test_appearance_only_leaves_voice_alone(self):
        action = api.scan_voices(
            self.root, {"id": 27163, "included": False}, {"voiceInstalled": True}
        )
        self.assertEqual(action["state"], "external")
        self.assertFalse(action["managed"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_switches_and_detached_head_warning(self):
        rows = []
        for i in range(6):
            parts = ["hd", "bd", "am"] + (["lg"] if i == 5 else [])
            data = dict(parts=parts, partInfo={"am": {"hide": True}})
            if i == 5:
                data["partInfo"]["lg"] = {"name": "魔女头纱", "hide": True}
            rows.append(
                dict(
                    slot=i,
                    displayName="CC皮肤",
                    id="gothic_witch" if i == 5 else "example",
                    ourRow={"parts": parts},
                    skinRowState="正常",
                    poseRowState="正常",
                    meta={"skin": data, "id": "gothic_witch" if i == 5 else "example"},
                )
            )
        sel = self.root / "selections.txt"

        def tips(suit, head, body, item, leg):
            content = (
                f"slot_layout 2\n10 -1 {suit} {head} {body} {item} {leg} 100 -1 -1 0\n"
            )
            sel.write_text(content, encoding="utf-8")
            result = api.wardrobe_tips(self.root, rows)
            self.assertEqual(content, sel.read_text(encoding="utf-8"))
            return result

        for head in range(7900, 7906):
            for accessory in range(7900, 7906):
                self.assertFalse(tips(7905, head, -1, accessory, -2))
        self.assertFalse(tips(7905, -1, -1, -2, -2))
        self.assertTrue(tips(7905, -2, -1, -1, -1))
        self.assertTrue(tips(7903, -1, -2, -1, -1))
        self.assertTrue(tips(7903, -1, -1, -1, -2))

    def test_one_pack_format(self):
        self.assertEqual(api.PACK_SCHEMA, "CCSkin.Pack.v4")
        self.assertEqual(api.parse_semver("2.0.0"), (2, 0, 0))
        self.assertIsNone(api.parse_semver("2.0"))


if __name__ == "__main__":
    unittest.main()
