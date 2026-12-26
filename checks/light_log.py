"""Correlate local light settings with actual draws in a PoseRetarget log.

Only emit render counters and skin IDs. The application reports counters for all draws,
so attribution requires a controlled session with one visible appearance.
"""

import argparse
import json
from pathlib import Path
import re


def read_states(lines, model=7906):
    fields = re.compile(r"\b(\w+)=([^\s]+)")
    settings = []
    heaps = []
    for line in lines:
        tokens = line.split()
        if not tokens:
            continue
        stamp = tokens[0] if tokens[0].isdigit() else None
        kind = tokens[1] if stamp and len(tokens) > 1 else tokens[0]
        if kind not in ("SKIN_LIGHT_HEAP_OFF", "SKIN_LIGHT_LOOK", "SKIN_LIGHT_TOTAL"):
            continue
        vals = dict(fields.findall(line))
        if kind == "SKIN_LIGHT_LOOK":
            if vals.get("local") != "1":
                continue
            sid = int(vals["skin"])
            selected = sid in {1720001 + 100 * h + model - 7900 for h in range(10)}
            settings.append(
                dict(
                    skin=sid,
                    selected=selected,
                    source=vals.get("source"),
                    brightness=float(vals.get("brightness", "1")),
                    glow=float(vals.get("glow", "1")),
                    samples=[],
                )
            )
        elif kind == "SKIN_LIGHT_HEAP_OFF":
            heaps.append(vals.get("reason", "unspecified"))
        elif settings:
            settings[-1]["samples"].append(
                {
                    k: int(vals.get(k, 0))
                    for k in ("lit_draws", "plain_draws", "no_heap", "refused", "heaps", "failures")
                }
            )
    observations = []
    for s in settings:
        if not s["selected"]:
            continue
        rows = s.pop("samples")
        s["intervals"] = len(rows)
        if rows:
            s["last"] = rows[-1]
            if len(rows) > 1:
                s["lit_delta"] = rows[-1]["lit_draws"] - rows[0]["lit_draws"]
                s["no_heap_delta"] = rows[-1]["no_heap"] - rows[0]["no_heap"]
        observations.append(s)
    return dict(
        wardrobe_levels=sorted({s["glow"] for s in observations if s["source"] == "wardrobe"}),
        heap_off=heaps,
        active_intervals=sum(s.get("lit_delta", 0) > 0 for s in observations),
        observations=observations,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--model", type=int, default=7906)
    args = parser.parse_args()
    with args.log.open(encoding="utf-8-sig", errors="replace") as f:
        print(json.dumps(read_states(f, args.model), indent=2))
