# -*- coding: utf-8 -*-
"""S4B - 双面板 Gerber 输出。

## 层映射（关键）

s3 对每一面都算出一整套「顶面视角」的层：GTL(铜)/GTS(阻焊)/GTO(丝印)/GLB(背铜铺)。
双面板要的是：

    顶层 ← 正面 geo 的 GTL / GTS / GTO
    底层 ← 背面 geo 的 GTL / GTS / GTO   （重命名为 GBL / GBS / GBO）
    板框 ← 两面共用的 GKO（断言逐字节相同）

也就是说：**背面 geo 里的 "GTL" 就是物理板的底层铜**。
命名只反映「s3 把它当第 1 层算」，不反映最终用途。

## 为什么不直接用背面 geo 的 GBL

s3 的 GBL 是「整板铺地」（`erode(board) & ~dilate(gts)`），
作为双面艺术板的底层会盖掉图案。艺术板要的是**图案本身**做铜，
所以取背面 geo 的 GTL。

## Gerber 约定

所有层都是「从顶面看」，所以背面 geo 在 s0 阶段已经 X 镜像过，
这里直接输出即可（翻面后看到的背面与立绘一致）。

退出码：0 ok / 2 环境或一致性错误。
"""
import argparse
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gerber as gb  # noqa: E402

WORK = os.path.join("pcb-art", "work")
OUTDIR = os.path.join("pcb-art", "out", "gerber")

FILE_FUNCTION = {
    "GKO": "Profile,NP",
    "GTL": "Copper,L1,Top",
    "GBL": "Copper,L2,Bot",
    "GTS": "Soldermask,Top",
    "GBS": "Soldermask,Bot",
    "GTO": "Legend,Top",
    "GBO": "Legend,Bot",
    # 板上无器件，paste 层留空但是合法文件（与单面板一致）
    "GTP": "Paste,Top",
    "GBP": "Paste,Bot",
}
EXT = {
    "GKO": "gko", "GTL": "gtl", "GBL": "gbl", "GTS": "gts",
    "GBS": "gbs", "GTO": "gto", "GBO": "gbo", "GTP": "gtp", "GBP": "gbp",
}

# 最终层名 -> (来源面, 该面 geo 里的层名)
SOURCE = {
    "GKO": ("top", "GKO"),
    "GTL": ("top", "GTL"),
    "GTS": ("top", "GTS"),
    "GTO": ("top", "GTO"),
    "GBL": ("bottom", "GTL"),
    "GBS": ("bottom", "GTS"),
    "GBO": ("bottom", "GTO"),
    "GTP": None,
    "GBP": None,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))

    os.makedirs(OUTDIR, exist_ok=True)

    geo = {}
    for side in ("top", "bottom"):
        p = os.path.join(WORK, f"dual_{side}_s3_geo.json")
        if not os.path.exists(p):
            print(f"S4B=FATAL missing {p} (run s3 --side first)", file=sys.stderr)
            return 2
        geo[side] = json.load(open(p, "r", encoding="utf-8"))
        print(f"[{side}] {geo[side]['size_mm']}  "
              f"{len(geo[side]['layers'].get('GKO', []))} 板框环")

    # 一致性：两面板尺寸与板框必须完全相同
    st = geo["top"]["size_mm"]
    sb = geo["bottom"]["size_mm"]
    if [round(v, 4) for v in st] != [round(v, 4) for v in sb]:
        print(f"S4B=FATAL size mismatch top={st} bottom={sb}", file=sys.stderr)
        return 2
    kt = geo["top"]["layers"].get("GKO", [])
    kb = geo["bottom"]["layers"].get("GKO", [])
    if kt != kb:
        print("S4B=FATAL GKO differs between sides", file=sys.stderr)
        return 2
    print("✓ 两面 size_mm 与 GKO 完全一致")

    size = tuple(st)
    written = []

    for lname, ff in FILE_FUNCTION.items():
        g = gb.Gerber(size, file_function=ff)
        src = SOURCE[lname]
        n_poly = 0
        if src is not None:
            side, src_name = src
            for poly in geo[side]["layers"].get(src_name, []):
                g.region([[x, y] for x, y in poly["pts"]],
                         polarity=poly["polarity"])
                n_poly += 1
        path = os.path.join(OUTDIR, "art." + EXT[lname])
        g.save(path)
        written.append((lname, path, n_poly))

    # 钻孔：双面 art 板无吊绳孔（s2 已判定没有闭合环）
    holes = list(geo["top"].get("holes") or [])
    drl = os.path.join(OUTDIR, "art-npth.drl")
    gb.save_excellon(drl, holes, size)
    written.append(("DRILL", drl, len(holes)))

    zpath = os.path.join("pcb-art", "out", "Gerber.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for _, p, _ in written:
            z.write(p, arcname=os.path.basename(p))

    sizes = {os.path.basename(p): os.path.getsize(p) for _, p, _ in written}
    sizes[os.path.basename(zpath)] = os.path.getsize(zpath)

    layers_summary = {lname: n for lname, _, n in written}
    json.dump({
        "size_mm": list(size),
        "files": sizes,
        "holes": holes,
        "layers": layers_summary,
        "source_map": {k: (None if v is None else f"{v[0]}.{v[1]}")
                       for k, v in SOURCE.items()},
        "dual_sided": True,
    }, open(os.path.join(WORK, "dual_s4_emit.json"), "w", encoding="utf-8"),
        ensure_ascii=False, indent=2, sort_keys=True)

    print("\n层来源:")
    for lname in ("GKO", "GTL", "GTS", "GTO", "GBL", "GBS", "GBO"):
        s_ = SOURCE[lname]
        print(f"  {lname}  <- {s_[0]}.{s_[1]}  ({layers_summary[lname]} 多边形)")

    print("\nS4B=PASS " + " ".join(
        f"{os.path.basename(p)}={os.path.getsize(p)}B" for _, p, _ in written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
