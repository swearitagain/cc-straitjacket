"""Read-only synthetic FK checks for two Nightreign pose profiles.

Usage: python -B pose_test.py before.json after.json [--json] [--require-improvement]

Coordinates are in the character's bind frame, Y up and -Z forward.
RootRotY receives a relative yaw. RootRotXZ receives a local -Z pitch
then a local X bank. Pelvis stays under RootPos, as in the native hierarchy.
This deliberately isolates pivot placement. It does not reconstruct recorded
movement, game IK, spinePelvisAnchor, other runtime drivers or cloth physics.
"""

import argparse
import json
import math
from functools import lru_cache
from pathlib import Path


CASES = [(p, 0, 0) for p in (0, 15, 30, 45, 60)] + [
    (p, b, y)
    for sign in (-1, 1)
    for p, b, y in (
        (0, sign * 25, 0),
        (0, 0, sign * 60),
        (45, sign * 20, 0),
        (45, 0, sign * 45),
        (45, sign * 20, sign * 45),
    )
]
TRACK = ("Spine", "Spine1", "Spine2", "Neck", "Head")
LEGS = tuple(
    (s + a, s + b) for s in ("L_", "R_") for a, b in (("Thigh", "Calf"), ("Calf", "Foot"), ("Foot", "Toe0"))
)
ROOTS = ("Master", "RootPos", "RootRotY", "RootRotXZ")


def quat(axis, degrees):
    a = math.radians(degrees) / 2
    result = [0.0, 0.0, 0.0, math.cos(a)]
    result[axis] = math.sin(a)
    return result


def mul(a, b):
    x, y, z, w = a
    i, j, k, r = b
    q = (
        w * i + x * r + y * k - z * j,
        w * j - x * k + y * r + z * i,
        w * k + x * j - y * i + z * r,
        w * r - x * i - y * j - z * k,
    )
    norm = math.hypot(*q)
    if norm < 1e-10 or not math.isfinite(norm):
        raise ValueError("Invalid orientation")
    return tuple(v / norm for v in q)


def rotate(q, p):
    x, y, z, w = q
    i, j, k = p
    return (
        (1 - 2 * y * y - 2 * z * z) * i + 2 * (x * y - w * z) * j + 2 * (x * z + w * y) * k,
        2 * (x * y + w * z) * i + (1 - 2 * x * x - 2 * z * z) * j + 2 * (y * z - w * x) * k,
        2 * (x * z - w * y) * i + 2 * (y * z + w * x) * j + (1 - 2 * x * x - 2 * y * y) * k,
    )


def fk(bones, pitch=0, bank=0, yaw=0):
    offsets = {"RootRotY": quat(1, yaw), "RootRotXZ": mul(quat(2, -pitch), quat(0, bank))}

    @lru_cache(None)
    def world(i):
        if i == -1:
            return (0, 0, 0), (0, 0, 0, 1), (1, 1, 1)
        if not 0 <= i < len(bones):
            raise ValueError(f"Invalid parent index {i}")
        b = bones[i]
        pt, pq, ps = world(b["parent"])
        t = rotate(pq, [v * s for v, s in zip(b["translation"], ps)])
        q = mul(pq, b["rotation"])
        if b["name"] in offsets:
            q = mul(q, offsets[b["name"]])
        return (tuple(a + v for a, v in zip(pt, t)), q, tuple(a * s for a, s in zip(ps, b["scale"])))

    out = {b["name"]: world(i)[0] for i, b in enumerate(bones)}
    if len(out) != len(bones) or not all(math.isfinite(v) for p in out.values() for v in p):
        raise ValueError("Duplicate bone name or non-finite position")
    return out


def measure(pos):
    hip = pos["Pelvis"]
    out = {"pelvis_y_cm": hip[1] * 100, "pelvis_z_cm": hip[2] * 100}
    for k in TRACK:
        x, y, z = (a - b for a, b in zip(pos[k], hip))
        out[k + "_height_cm"] = y * 100
        out[k + "_pitch_deg"] = math.degrees(math.atan2(-z, y))
        out[k + "_tilt3d_deg"] = math.degrees(math.atan2(math.hypot(x, z), y))
        out[k + "_side_cm"] = x * 100
        out[k + "_span_cm"] = math.hypot(x, y, z) * 100
    return out


def segments(pos):
    return {
        a + "-" + b: math.dist(pos[a], pos[b]) * 100
        for a, b in LEGS + (("Spine", "Spine1"), ("Spine1", "Spine2"))
    }


def compare(before, after):
    skels = [p["target"] for p in (before, after)]
    binds = [fk(t) for t in skels]
    lengths = [segments(t) for t in binds]
    rows = []
    movement = 0
    for case in CASES:
        posed = [fk(t, *case) for t in skels]
        for bind, p in zip(binds, posed):
            movement = max(
                movement,
                *(math.dist(bind[k], p[k]) * 1000 for k in {"Pelvis", *(a for edge in LEGS for a in edge)}),
            )
        old, new = map(measure, posed)
        rows.append(
            dict(
                pitch=case[0],
                bank=case[1],
                yaw=case[2],
                before=old,
                after=new,
                delta={k: new[k] - v for k, v in old.items()},
            )
        )
    leg_delta = max(abs(lengths[1][a + "-" + b] - lengths[0][a + "-" + b]) * 10 for a, b in LEGS)
    standing_delta = max(
        abs(rows[0]["delta"][k]) * 10 for k in ("pelvis_y_cm", "Head_height_cm", "Spine2_height_cm")
    )
    roots = [{b["name"]: b for b in t if b["name"] in ROOTS} for t in skels]
    mirror_delta = max(
        abs(l["after"][k + "_side_cm"] + r["after"][k + "_side_cm"]) * 10
        for l, r in zip(rows[5:10], rows[10:15])
        for k in TRACK
    )
    checks = {
        "native_roots_unchanged": roots[0] == roots[1],
        "source_unchanged": before["source"] == after["source"],
        "leg_segments_within_0.1mm": leg_delta < 0.1,
        "legs_stationary_within_0.1mm": movement < 0.1,
        "standing_heights_within_1mm": standing_delta < 1,
        "left_right_symmetry_within_1mm": mirror_delta < 1,
    }
    gains = {
        "waist_above_pelvis_0_to_60": all(r["after"]["Spine_height_cm"] > 0 for r in rows[:5]),
        "head_and_chest_higher_15_to_60": all(
            r["delta"][k + "_height_cm"] > 0 for r in rows[1:5] for k in ("Spine2", "Head")
        ),
        "head_less_forward_at_45_and_60": all(r["delta"]["Head_pitch_deg"] < 0 for r in rows[3:5]),
        "spine_segments_over_1cm": all(lengths[1][k] > 1 for k in ("Spine-Spine1", "Spine1-Spine2")),
    }
    return dict(
        scope="Synthetic FK only, no game animation, IK, anchors or physics",
        chest_landmark="Spine2",
        relative_to="Pelvis",
        segments_cm=lengths,
        max_leg_length_change_mm=leg_delta,
        max_leg_motion_mm=movement,
        max_standing_height_change_mm=standing_delta,
        max_mirror_error_mm=mirror_delta,
        invariants=checks,
        improvement_criteria=gains,
        cases=rows,
    )


def print_table(report):
    print(report["scope"])
    print("Heights in cm above Pelvis. Pitch is sagittal, tilt3d includes any side lean.")
    print("Each pair is before/after. Chest landmark = Spine2.")
    print(
        " pitch bank yaw |   waist cm   |   chest cm   |    head cm   | chest pitch  |  head pitch  | head tilt3d  | head gain cm"
    )
    for r in report["cases"]:
        print(f"{r['pitch']:6} {r['bank']:4} {r['yaw']:3}", end=" ")
        for k in (
            "Spine_height_cm",
            "Spine2_height_cm",
            "Head_height_cm",
            "Spine2_pitch_deg",
            "Head_pitch_deg",
            "Head_tilt3d_deg",
        ):
            print(f"| {r['before'][k]:5.1f}/{r['after'][k]:5.1f} ", end="")
        print(f"| {r['delta']['Head_height_cm']:+6.2f}")
    for k, v in report.items():
        if k not in ("scope", "relative_to", "chest_landmark", "cases"):
            print(k, json.dumps(v))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument(
        "--json", action="store_true", help="Emit all measures and deltas as JSON to stdout"
    )
    parser.add_argument(
        "--require-improvement", action="store_true", help="Also require synthetic improvement criteria"
    )
    args = parser.parse_args()
    profiles = [json.loads(p.read_text(encoding="utf-8-sig")) for p in (args.before, args.after)]
    report = compare(*profiles)
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2, allow_nan=False))
    else:
        print_table(report)
    return int(
        not all(report["invariants"].values())
        or (args.require_improvement and not all(report["improvement_criteria"].values()))
    )


if __name__ == "__main__":
    raise SystemExit(main())
