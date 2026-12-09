# -*- coding: utf-8 -*-
"""S2B - 双面板：合并两面的板框为同一条轮廓（GKO）。

## 为什么必须合并

一块板子只有**一条**外形。s2 对每一面独立算出 `board = dilate(art, margin)`，
正面和背面因图案不同（且背面裁掉了断岛）会得到两个略不同的 board。
若直接拿去生成 Gerber，GKO 会出现两套坐标——嘉立创会判为外形冲突。

## 做法

    1. art_union   = art_top | art_bottom
    2. board_union = dilate(art_union, margin) 后 fill_holes
    3. 两面的 npz 都覆盖为 board_union，并把 art 裁到 board_union 内
       （保证「铜/丝印/阻焊」不会跑到板外）
    4. 报告并集统计

## 为什么不直接用 dilate(union) 的并集 of boards

`dilate(art_top) | dilate(art_bottom)` 比 `dilate(art_top | art_bottom)` 略大
（先膨胀再并集会把边缘各扩一次）。后者才是「先合并图案、再统一留边」，
边距在全板一致——这正是嘉立创要求的。
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402

WORK = os.path.join("pcb-art", "work")
SIDES = ("top", "bottom")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))
    px = float(cfg["work_px_per_mm"])
    margin_px = float(cfg["board_margin_mm"]) * px

    z = {}
    rep = {}
    for side in SIDES:
        p = os.path.join(WORK, f"dual_{side}_s2_masks.npz")
        if not os.path.exists(p):
            print(f"S2B=FATAL missing {p} (run s2 --side first)", file=sys.stderr)
            return 2
        z[side] = dict(np.load(p))
        rep[side] = json.load(open(os.path.join(WORK, f"dual_{side}_s2_report.json"),
                                  "r", encoding="utf-8"))
        print(f"[{side}] art={int(z[side]['art'].sum()):,} "
              f"board={int(z[side]['board'].sum()):,}")

    # ---- 并集 ----
    art_union = z["top"]["art"] | z["bottom"]["art"]
    board_union = geo.dilate(art_union, margin_px)
    board_union = geo.fill_holes(board_union)

    # 并集自身也必须是单块（否则前面的断岛处理漏了）
    blab, bn = geo.label(board_union, 8)
    bsz = np.bincount(blab.ravel())
    bsz[0] = 0
    if bn > 1:
        main_id = int(bsz.argmax())
        dropped = int(board_union.sum()) - int(bsz[main_id])
        board_union = blab == main_id
        print(f"S2B=WARN union had {bn} components; kept largest "
              f"(dropped {dropped:,} px)", file=sys.stderr)

    print(f"\n并集 art   = {int(art_union.sum()):,} px")
    print(f"并集 board = {int(board_union.sum()):,} px  "
          f"({board_union.sum()/(px*px):.2f} mm^2)")

    # ---- 两面统一 ----
    for side in SIDES:
        d = z[side]
        old_board = int(d["board"].sum())
        d["board"] = board_union.copy()
        d["art"] = d["art"] & board_union
        # "skin" is a preview-only tint (bare soldermask); it still has to be
        # carried through here or the renderer loses it on the rewrite.
        for k in ("navy", "midblue", "deepblue", "white", "gold", "copper",
                  "skin"):
            d[k] = d[k] & board_union

        rep[side]["board"]["area_mm2"] = round(float(board_union.sum()) / (px * px), 3)
        rep[side]["board"]["components"] = 1
        rep[side]["board"]["islands"] = 0
        rep[side]["board"]["union_applied"] = True
        rep[side]["board"]["area_before_union_mm2"] = round(old_board / (px * px), 3)

        np.savez_compressed(
            os.path.join(WORK, f"dual_{side}_s2_masks.npz"),
            art=d["art"], board=d["board"],
            navy=d["navy"], midblue=d["midblue"], deepblue=d["deepblue"],
            white=d["white"], gold=d["gold"], copper=d["copper"],
            skin=d["skin"], lanyard_cut=d["lanyard_cut"],
        )
        json.dump(rep[side],
                  open(os.path.join(WORK, f"dual_{side}_s2_report.json"),
                       "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2, sort_keys=True)
        print(f"[{side}] board {old_board:,} -> {int(board_union.sum()):,} px")

    # 一致性断言：两面板框必须逐字节相同
    a = np.load(os.path.join(WORK, "dual_top_s2_masks.npz"))["board"]
    b = np.load(os.path.join(WORK, "dual_bottom_s2_masks.npz"))["board"]
    assert np.array_equal(a, b), "两面板框不一致"
    print("\n✓ 两面板框逐像素一致")

    summary = {
        "art_union_px": int(art_union.sum()),
        "board_union_px": int(board_union.sum()),
        "board_union_mm2": round(float(board_union.sum()) / (px * px), 3),
        "px_per_mm": px,
        "board_margin_mm": float(cfg["board_margin_mm"]),
    }
    json.dump(summary, open(os.path.join(WORK, "dual_s2b.json"), "w",
                             encoding="utf-8"), ensure_ascii=False, indent=2,
              sort_keys=True)
    print(f"S2B=PASS board={summary['board_union_mm2']}mm^2")
    return 0


if __name__ == "__main__":
    sys.exit(main())
