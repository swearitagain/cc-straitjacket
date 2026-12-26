"""Re-render contact sheets and offline preview HTML using cc-release final verified face & 64-clip voice."""
from pathlib import Path
import sys, json, hashlib, base64, struct, wave, io
import numpy as np

HERE = Path(__file__).resolve().parent
MODELS = HERE.parents[1]
LABEL = "CC皮肤"
ORIGINAL = MODELS / "cc-release" / "out"
sys.path.insert(0, str(MODELS / "cc-expression" / "src"))
import validate as vr


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def encoded(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def load_release_targets():
    H = vr.Head(vr.BASE)
    doc, field = vr.read_glb((ORIGINAL / "face" / "face.glb").read_bytes())
    delta = {}
    for mesh in doc["meshes"]:
        n = mesh["name"]
        v, t = H.original[n]
        prim = mesh["primitives"][0]
        for semantic, key in [("POSITION", "p"), ("NORMAL", "n"), ("TEXCOORD_0", "uv")]:
            src = v[key][:, :2] if key == "uv" else v[key]
            assert np.array_equal(src, field(prim["attributes"][semantic]))
        assert np.array_equal(t, field(prim["indices"]).reshape(-1, 3))
        names = mesh["extras"]["targetNames"]
        assert names == list(vr.SHAPES)
        delta[n] = {}
        for name, tr in zip(names, prim["targets"], strict=True):
            d, dn = field(tr["POSITION"]), field(tr["NORMAL"])
            assert d.shape == dn.shape == v["p"].shape
            delta[n][name] = (d, dn)
    assert set(delta) == set(H.original)
    return H, delta


def generate():
    vr.H, vr.d = load_release_targets()
    target = HERE / "preview"
    target.mkdir(exist_ok=True)
    vr.page(
        [(k, 1) for k in vr.SHAPES],
        vr.LABELS,
        4,
        LABEL + "   /   16 组面部形变",
        "离线网格预览　·　从定稿 face.glb 读回　·　正面近景，不含游戏着色、光晕与动态发丝",
    ).save(target / "expressions.png")
    keys = [("Blink", v) for v in (0, 0.25, 0.5, 0.75, 1)] * 2
    vr.page(
        keys,
        ["正面"] * 5 + ["转头 25°"] * 5,
        5,
        LABEL + "   /   眨眼闭合",
        "离线线性插值　·　相同镜头与纹理　·　实际眨眼节奏由游戏控制",
        True,
    ).save(target / "blink.png")


def assemble():
    original = (ORIGINAL / "拘束服试听与表情.html").read_text("utf-8-sig")
    voice = (HERE.parent / "dist" / f"{LABEL}.png").read_bytes()
    face = (HERE / "preview/expressions.png").read_bytes()
    blink = (HERE / "preview/blink.png").read_bytes()
    assert struct.unpack_from(">II", voice, 16) == (256, 256)
    assert struct.unpack_from(">II", face, 16) == (1216, 1431)
    prev = (ORIGINAL / "face/expressions.png").read_bytes()
    assert original.count(encoded(prev)) == 1
    page = original.replace(encoded(prev), encoded(face))
    page = page.replace("C.C. 白色拘束服 · 日语与表情", "CC皮肤 · 日语与表情").replace(
        '<header><span>PERSONAL REVIEW　/　C.C.　·　日本語</span><h1>白色拘束服</h1><p id="totals"></p></header>',
        '<header><img alt="CC皮肤" src="data:image/png;base64,'
        + encoded(voice)
        + '"/><div><span>本地试听　/　日本語</span><h1>CC皮肤</h1><p id="totals"></p></div></header>',
    )
    page = page.replace(
        "</style>",
        """
header{display:flex;gap:18px;align-items:center}
header img{display:block;width:96px;height:96px;object-fit:cover;border-radius:16px}
details{margin-top:18px;border-top:1px solid var(--line);padding-top:12px}
summary{cursor:pointer;font-size:14px;color:var(--green)}
details img{width:100%;height:auto;display:block;margin-top:10px;border-radius:8px}
@media(max-width:540px){header{gap:10px}header img{width:71px;height:71px;border-radius:11px}#totals{font-size:12px}header span{font-size:10px}}
</style>""",
    )
    page = page.replace(
        "<footer>",
        '<details><summary>查看眨眼闭合过程　·　正面与转头 25°</summary><img alt="CC皮肤 · 眨眼闭合过程" src="data:image/png;base64,'
        + encoded(blink)
        + '"/></details><footer>',
    )
    assert "<h1>CC皮肤</h1>" in page and "拘束服" not in page and "<title>CC皮肤 · 日语与表情" in page
    assert page.split("<script>")[1] == original.split("<script>")[1]
    assert page.split("<footer>")[1].split("</footer>")[0] == original.split("<footer>")[1].split("</footer>")[0]
    clips = json.loads(page.split(", clips=", 1)[1].split(", poses=", 1)[0])
    assert len(clips) == 64, f"expected 64 clips, got {len(clips)}"
    for code, snd in clips.items():
        raw = base64.b64decode(snd, validate=True)
        with wave.open(io.BytesIO(raw), "rb") as wav:
            assert wav.getframerate() == 48000 and wav.getnframes() > 0
    dest = HERE / (LABEL + "试听与表情.html")
    dest.write_text(page, "utf-8", newline="\n")
    print(dest, sha(dest.read_bytes()), "Clips checked:", len(clips))
    info = {
        "source": str(ORIGINAL),
        "source_html_normalized": sha(original.encode("utf-8")),
        "output_html": sha(dest.read_bytes()),
        "portrait": sha(voice),
        "expressions": sha(face),
        "blink": sha(blink),
        "voiceClips": len(clips),
        "sameJavaScript": True,
        "sameSourceCredits": True,
    }
    (HERE / "audit.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", "utf8")


if __name__ == "__main__":
    if "--html-only" not in sys.argv:
        generate()
    assemble()
