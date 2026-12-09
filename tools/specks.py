# -*- coding: utf-8 -*-
"""碎片清理：把过小色块「并回邻色」而不是直接删掉（纯 numpy，无 cv2/scipy）。

为什么需要这个模块
------------------
`pcb-art/tools/s2_binary.py::drop_specks()` 的口径是「面积 < 阈值就删」，
删完是一块类别 0。落在主体内部就是洞，落在主体边缘就是把细节啃掉。
实测（`pcb-art/out/_fullrun.log`、`pcb-art/out/CORPUS-REPORT.md`）：
基准板 s2 阶段删掉 silk 小片 1254 个、gold 18 个；语料 `02-lineart` 丢
silk 小片 804 个、`04-halftone` 丢 694 个。蕾丝齿口、睫毛、白挑染、星尘、
碎金这类「成簇的小细节」是整批消失的，不是零星掉一点。

本模块把参考实现
`_tmp/pcb-art-board/scripts/make_geometry.py::merge_specks()`（181-229 行）+
`speck_detail_flags()`（146-178 行）用 numpy 重写，四件事：

1. **并回而不是删**：小块的替换色 = 「膨胀 1 px 的邻环」里票数最多的角色，
   所以主体内部不会留洞、边缘细节变成邻色而不是消失。
2. **面积阈值按 mm²**：0.02 mm² 是物理量，换分辨率不漂移。参考实现踩过的坑：
   固定像素阈值让同一张图在不同分辨率下分色差 79%。
3. **细长块豁免**：bbox 对角 >= 1 mm 的块不清理。蕾丝边、睫毛、白挑染、
   发丝分束都是细长条，按面积过滤会整条消失——这是「细节没了」的主因。
4. **聚集度判细节层**（policy='auto'）：待清理的小块里，「1 mm 半径内有同类
   同伴」的视为有意细节（星尘/珠链/碎金/蕾丝点都是成簇出现的），孤立散点才是
   噪点；有同伴的小块面积占比 >= 0.02% → 整层豁免。
   为什么不用数量占比或面积占比：噪点数量占比照样能很高（大色块图上撒几十个
   点就有 3%），成簇细节的面积占比又常常 <0.05%，两个指标都把细节和噪点混在
   一起；只有「有没有同伴」能把两者分开。

参考实现有三处不能照抄，这里改掉了，原因写在各函数里：

- 参考实现用 N×N 距离矩阵数同伴（`dd = sqrt(...)`，N 可达上千 → 内存爆）。
  这里按 1 mm 网格分桶、只比 3×3 邻格，N=5000 也是秒级。
- 参考实现的投票把类别 0（背景）也算进票箱，票数最多就写成 0。主体掩膜内部
  一旦有背景像素就成了洞——本模块禁止把 0 投成替换色（不变量，见 merge_specks）。
- 参考实现逐色块扫 `cls[y0:y1, x0:x1]` 求 bbox；这里一次性算出全部候选块的
  bbox，避免「块数 × 整图」的重复扫描。

复用 `geo.label()` 的行程式连通域（与整条流水线同一份实现，不另写一份口径）。
"""
import os
import sys

import numpy as np

# 与 s2_binary.py 一致：允许 `python pcb-art/tools/specks.py` 或任何把本目录
# 加进 sys.path 的调用方都能直接 import geo。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402

# 邻环半径（px）。geo.dilate 用的是欧氏距离盘：r=1.0 时 sq<=1 只覆盖上下左右
# 四格，对角方向（sq=2）进不来；要等价 cv2.dilate(np.ones((3,3))) 的全 8 邻域
# 必须 r>=sqrt(2)。取 1.5：欧氏盘下 sq<=2.25 恰好含 8 邻域（第二环 sq=4 不含）；
# 万一 geo.dilate 改成正弦/切比雪夫度量，max(|dx|,|dy|)<=1.5 也仍是 8 邻域，
# 两种度量下都只差「对角算不算」这一点，不会吃到第二环。
_NEIGH_R_PX = 1.5

# 「有同伴的小块面积占比」门槛：0.02%（参考实现就是 0.02%，不是 2%）。
_DETAIL_SHARE = 0.0002

# 网格分桶的格子边长 = 1mm 对应的像素数，所以只需要看 3×3 邻格。
_CELL_STRIDE = 1 << 32

# 分块矩阵元素上限，控制一次广播的内存（256K 个 float64 ≈ 2MB）。
_BUDDY_CHUNK = 1 << 18


# ------------------------------------------------------------------ 输入规整

def _prepare(cls, subj, scale_mm_per_px):
    """统一成 (类别图 int, 主体掩膜 bool, scale)。非法输入直接报错，不猜。"""
    c = np.asarray(cls)
    if c.ndim != 2:
        raise ValueError("cls must be 2-D (H,W), got shape %r" % (c.shape,))
    s = np.asarray(subj)
    if s.shape != c.shape:
        raise ValueError("subj shape %r != cls shape %r" % (s.shape, c.shape))
    scale = float(scale_mm_per_px)
    if not np.isfinite(scale) or scale <= 0.0:
        raise ValueError("scale_mm_per_px must be > 0, got %r"
                         % (scale_mm_per_px,))
    return c, (s != 0), scale


def _roles(cls):
    """图里实际出现的角色（类别 0 = 背景，不算角色），升序 python int。"""
    vals = np.unique(cls)
    return [int(v) for v in vals if int(v) != 0]


# ------------------------------------------------------------- 同伴计数（聚集度）

def _buddy_counts(px, py, r_px):
    """逐点统计 r_px 半径内的同伴数（不含自身）。

    为什么不用 N×N 距离矩阵：参考实现直接 `(pts[:,None]-pts[None])**2` 建
    N×N 矩阵，N=5000 就是 200MB、N 上万直接爆内存。这里把点按「边长 = r」的
    网格归档：半径 r 内的同伴只可能落在自身格的 3×3 邻格里（格坐标差 >=2 时
    该轴距离必然 > r），所以只比邻格，复杂度 O(N × 邻域点数) 而不是 O(N²)。
    单格过密时按 _BUDDY_CHUNK 分块广播，内存恒定。
    """
    n = int(px.size)
    counts = np.zeros(n, dtype=np.int64)
    if n < 2:
        return counts
    r = float(r_px)
    if not np.isfinite(r) or r <= 0.0:
        raise ValueError("r_px must be > 0, got %r" % (r_px,))

    cell = np.floor(np.stack([px, py], axis=1) / r).astype(np.int64)
    keys = cell[:, 0] * _CELL_STRIDE + cell[:, 1]
    uniq, inv = np.unique(keys, return_inverse=True)
    order = np.argsort(inv, kind="stable")
    bounds = np.searchsorted(inv[order], np.arange(uniq.size + 1))
    buckets = [order[bounds[i]:bounds[i + 1]] for i in range(uniq.size)]
    cxs = uniq // _CELL_STRIDE
    cys = uniq % _CELL_STRIDE

    r2 = r * r
    for bi in range(uniq.size):
        mem = buckets[bi]
        parts = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nk = (cxs[bi] + dx) * _CELL_STRIDE + (cys[bi] + dy)
                pos = int(np.searchsorted(uniq, nk))
                if pos < uniq.size and uniq[pos] == nk:
                    parts.append(buckets[pos])
        # parts 至少含自身这一格（bi 自己），所以并集非空、自身一定在并集里。
        union = parts[0] if len(parts) == 1 else np.concatenate(parts)
        ux, uy = px[union], py[union]
        step = max(1, _BUDDY_CHUNK // max(1, ux.size))
        for s in range(0, mem.size, step):
            chunk = mem[s:s + step]
            d2 = ((px[chunk, None] - ux[None, :]) ** 2
                  + (py[chunk, None] - uy[None, :]) ** 2)
            counts[chunk] = (d2 <= r2).sum(axis=1) - 1  # 减去自身
    return counts


# ----------------------------------------------------------------- 单层扫描

def _scan_role(cls, subj, role, scale, min_area_mm2, keep_diag_mm):
    """扫一个角色层，返回清理池（面积够小 + 不够细长）的全部信息。

    返回 dict：
      lab/n        连通域标签图与个数
      total_px     该层落进主体的像素数（细节层占比的分母）
      ids          待清理块的连通域 id（已剔除细长块）
      areas_px     对应块面积（像素）
      px/py        对应块 bbox 中心（像素坐标）
      bbox         (row0,row1,col0,col1) 逐块包围盒，merge 时按窗口切片
      skipped_by_diag  因「bbox 对角 >= keep_diag_mm」被豁免的块数
    """
    H, W = cls.shape
    m = (cls == role) & subj
    lab, n = geo.label(m, 8)
    info = {
        "lab": lab, "n": int(n), "total_px": int(np.count_nonzero(m)),
        "ids": np.zeros(0, dtype=np.int64),
        "areas_px": np.zeros(0, dtype=np.int64),
        "px": np.zeros(0), "py": np.zeros(0),
        "bbox": None, "skipped_by_diag": 0,
    }
    if n == 0:
        return info

    # 面积用一次 bincount 拿全：逐块 np.count_nonzero 是 O(块数 × 整图)。
    areas = np.bincount(lab.ravel(), minlength=n + 1)
    small = np.flatnonzero(areas[1:] * (scale * scale) < float(min_area_mm2)) + 1
    if small.size == 0:
        return info

    # bbox 只对候选块算：LUT 一次挑出候选像素，再 ufunc.at 归并极值。
    lut = np.zeros(n + 1, dtype=bool)
    lut[small] = True
    sel = np.flatnonzero(lut[lab])
    ys, xs = np.divmod(sel, W)
    lbl = lab.ravel()[sel]
    r0 = np.full(n + 1, H, dtype=np.int64)
    r1 = np.full(n + 1, -1, dtype=np.int64)
    c0 = np.full(n + 1, W, dtype=np.int64)
    c1 = np.full(n + 1, -1, dtype=np.int64)
    np.minimum.at(r0, lbl, ys)
    np.maximum.at(r1, lbl, ys)
    np.minimum.at(c0, lbl, xs)
    np.maximum.at(c1, lbl, xs)

    # 细长豁免：bbox 对角 >= keep_diag_mm 的块不清理（蕾丝/睫毛/白挑染）。
    hh = r1[small] - r0[small] + 1
    ww = c1[small] - c0[small] + 1
    diag_mm = np.hypot(ww, hh) * scale
    keep = diag_mm < float(keep_diag_mm)
    info["skipped_by_diag"] = int(np.count_nonzero(~keep))
    ids = small[keep]
    if ids.size == 0:
        return info
    info["ids"] = ids
    info["areas_px"] = areas[ids]
    info["px"] = (c0[ids] + c1[ids] + 1) / 2.0   # bbox 中心，与参考实现同口径
    info["py"] = (r0[ids] + r1[ids] + 1) / 2.0
    info["bbox"] = (r0[ids], r1[ids], c0[ids], c1[ids])
    return info


def _detail_from_scan(info, scale_mm_per_px):
    """由一次单层扫描判「细节层」。

    判定（照参考实现 146-178 行）：
      候选块 <3 个 → 不是细节层；
      否则数每块 1 mm 半径内的同伴，「有同伴」的块面积占该层总面积 >= 0.02%
      → 细节层。
    """
    if info["ids"].size < 3:
        return False
    buddies = _buddy_counts(info["px"], info["py"], 1.0 / float(scale_mm_per_px))
    detail_px = int(info["areas_px"][buddies >= 1].sum())
    return detail_px / max(1.0, float(info["total_px"])) >= _DETAIL_SHARE


# --------------------------------------------------------------------- 对外 API

def speck_detail_flags(cls, subj, scale_mm_per_px, min_area_mm2=0.02,
                       keep_diag_mm=1.0):
    """逐角色判定是否为「细节层」，返回 {role_id(int): bool}。

    细节层 = 「待清理的小块成簇出现」的层，整层豁免清理。
    只返回图里实际出现的角色（类别 0 = 背景不算角色）。
    """
    cls, subj, scale = _prepare(cls, subj, scale_mm_per_px)
    flags = {}
    for role in _roles(cls):
        info = _scan_role(cls, subj, role, scale, min_area_mm2, keep_diag_mm)
        flags[role] = _detail_from_scan(info, scale)
    return flags


def _merge_role(out, cls, info):
    """把一个角色层的候选块逐个并回邻色，返回替换块数。"""
    H, W = out.shape
    lab = info["lab"]
    r0, r1, c0, c1 = info["bbox"]
    n_rep = 0
    for k, y0, y1, x0, x1 in zip(info["ids"].tolist(), r0.tolist(),
                                 r1.tolist(), c0.tolist(), c1.tolist()):
        # 窗口外扩 1 px：邻环（膨胀 1 px 再减自身）必须完整落在窗口内，
        # 否则贴边的块会少算一侧的票、换错颜色。
        wy0 = y0 - 1 if y0 > 0 else 0
        wy1 = y1 + 2 if y1 + 2 <= H else H
        wx0 = x0 - 1 if x0 > 0 else 0
        wx1 = x1 + 2 if x1 + 2 <= W else W
        blk = lab[wy0:wy1, wx0:wx1] == k
        ring = geo.dilate(blk, _NEIGH_R_PX) & (~blk)
        neigh = cls[wy0:wy1, wx0:wx1][ring]
        # 类别 0 不参与投票：参考实现把背景也算进票箱，票数最多就写成 0，
        # 主体内部于是被凿出洞。这里只允许「换成另一个角色」。
        neigh = neigh[neigh != 0]
        if neigh.size == 0:
            continue                     # 孤立块（四周无任何非背景像素）保持原样
        repl = int(np.bincount(neigh).argmax())
        out[wy0:wy1, wx0:wx1][blk] = repl
        n_rep += 1
    return n_rep


def merge_specks(cls, subj, scale_mm_per_px, policy='auto', min_area_mm2=0.02,
                 keep_diag_mm=1.0):
    """把过小色块并回周边主导色（不直接删、不留洞）；细长块保留。

    返回 (cls_out, stats)。stats 键：
      replaced        总替换块数
      per_role        {role_id: 该层替换块数}（含被豁免、计 0 的层）
      detail_layers   被判为细节层而整层豁免的角色（policy='auto' 才有意义）
      policy          本次策略字符串
      skipped_by_diag 因细长豁免（bbox 对角 >= keep_diag_mm）没清理的块数
      holes_created   本次替换造出来的洞（必须为 0，函数内断言）
      holes_pre_existing 输入本身在 subj 内就有的类别 0 像素（上游问题，不算本次）

    policy：
      'auto' 细节层整层豁免，其余层按物理阈值清零星噪点（默认，推荐）
      'keep' 全保留，一块都不动（连连通域都不扫）
      'off'  所有层都按物理阈值清理（等价旧行为，只是「并回」而不是「删」）
    """
    if policy not in ("auto", "keep", "off"):
        raise ValueError("policy must be 'auto'|'keep'|'off', got %r"
                         % (policy,))
    cls, subj, scale = _prepare(cls, subj, scale_mm_per_px)
    out = cls.copy()
    roles = _roles(cls)
    per_role = {r: 0 for r in roles}
    replaced = 0
    skipped_by_diag = 0
    detail_layers = []

    if policy != "keep":           # keep 全保留：连连通域都不用扫
        for role in roles:
            info = _scan_role(cls, subj, role, scale, min_area_mm2,
                              keep_diag_mm)
            skipped_by_diag += info["skipped_by_diag"]
            if policy == "auto" and _detail_from_scan(info, scale):
                detail_layers.append(role)
                continue
            if info["ids"].size == 0:
                continue
            n_rep = _merge_role(out, cls, info)
            replaced += n_rep
            per_role[role] += n_rep

    holes_final = int(np.count_nonzero((out == 0) & subj))
    holes_before = int(np.count_nonzero((cls == 0) & subj))
    holes_created = holes_final - holes_before
    stats = {
        "replaced": int(replaced),
        "per_role": per_role,
        "detail_layers": sorted(detail_layers),
        "policy": policy,
        "skipped_by_diag": int(skipped_by_diag),
        "holes_created": int(holes_created),
        "holes_pre_existing": int(holes_before),
    }
    # 硬不变量：并回邻色绝不能把主体内的像素变成类别 0（不许造洞）。
    assert holes_created == 0, (
        "merge_specks created %d background pixels inside subj "
        "(holes_final=%d, holes_before=%d)" % (
            holes_created, holes_final, holes_before))
    return out, stats


def compare_with_drop(cls_before, cls_after, subj):
    """量化「并回」相对「直接删除」（旧 drop_specks 口径）的收益。

    旧做法把被清掉的小块像素直接写成类别 0，所以：
      detail_pixels_kept  并回后仍然非 0、但被改色的像素数
                          = 旧做法会删掉、现在被救回来的细节像素数
      holes_created       subj 内类别 0 像素的增量（旧做法 > 0，并回必须 0）
      changed_px          两组类别图不同的像素数
    """
    before = np.asarray(cls_before)
    after = np.asarray(cls_after)
    if before.shape != after.shape:
        raise ValueError("cls_before %r != cls_after %r"
                         % (before.shape, after.shape))
    s = np.asarray(subj) != 0
    if s.shape != before.shape:
        raise ValueError("subj shape %r != cls shape %r" % (s.shape, before.shape))
    changed = before != after
    rescued = changed & (before != 0) & (after != 0)
    holes_after = int(np.count_nonzero((after == 0) & s))
    holes_before = int(np.count_nonzero((before == 0) & s))
    return {
        "detail_pixels_kept": int(np.count_nonzero(rescued)),
        "holes_created": int(holes_after - holes_before),
        "changed_px": int(np.count_nonzero(changed)),
    }
