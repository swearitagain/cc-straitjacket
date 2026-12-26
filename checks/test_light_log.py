import io
import unittest
from light_log import read_states


class LightLog(unittest.TestCase):
    def test_heap_rejection_is_not_a_success(self):
        state = read_states(
            io.StringIO(
                "1 SKIN_LIGHT_LOOK actor=0 skin=1720907 local=1 source=wardrobe glow=2.00\n"
                "2 SKIN_LIGHT_HEAP_OFF reason=top_in_use num=1000000 flags=1\n"
                "SKIN_LIGHT_TOTAL lit_draws=0 no_heap=104 heaps=0 refused=1\n"
                "SKIN_LIGHT_TOTAL lit_draws=0 no_heap=532 heaps=0 refused=1\n"
            )
        )
        self.assertEqual(state["wardrobe_levels"], [2.0])
        self.assertEqual(state["active_intervals"], 0)
        self.assertEqual(state["observations"][0]["no_heap_delta"], 428)
        self.assertEqual(state["heap_off"], ["top_in_use"])

    def test_only_local_skin_and_only_deltas(self):
        state = read_states(
            io.StringIO(
                "1 SKIN_LIGHT_LOOK skin=1720007 local=1 source=wardrobe glow=0.00\n"
                "2 SKIN_LIGHT_LOOK skin=1720607 local=0 source=cfg glow=0.20\n"
                "SKIN_LIGHT_TOTAL lit_draws=42\n"
                "SKIN_LIGHT_TOTAL lit_draws=42\n"
                "3 SKIN_LIGHT_LOOK skin=1710940 local=1 source=wardrobe glow=1.75\n"
                "SKIN_LIGHT_TOTAL lit_draws=12345\n"
                "4 SKIN_LIGHT_LOOK skin=1720307 local=1 source=wardrobe glow=1.25\n"
                "SKIN_LIGHT_TOTAL lit_draws=12400\n"
                "SKIN_LIGHT_TOTAL lit_draws=12408\n"
            )
        )
        self.assertEqual(state["wardrobe_levels"], [0.0, 1.25])
        self.assertEqual(state["active_intervals"], 1)
        self.assertEqual(state["observations"][-1]["lit_delta"], 8)


if __name__ == "__main__":
    unittest.main()
