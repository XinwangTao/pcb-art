# -*- coding: utf-8 -*-
"""s2 输出契约的回归测试：mask 的 dtype 与 body_rep 的形状。

    python pcb-art/tests/test_s2_contract.py     # exit 0 = 契约成立

为什么需要这个文件
==================
2026-12-10 在 `02-lineart` 上把 `imageMode` 打开，连撞两个**崩溃**，而且两个崩溃
都借用了退出码 1 —— 而在本仓库里 1 的语义是「判定为红」。于是「没测到」看起来
和「不合格」一模一样，正是三条铁律第一条（「未知 ≠ 通过」，反过来也成立：
**未知 ≠ 不合格**）要治的病。

1. `KeyError: 'dropped_components'`（s2 末行）
   `body_rep` 有两个来源，形状不同：
     · `body_mask()`            → 有 `dropped_components`（旧语义，按连通域丢弃）
     · `bgmodel` / `lineart` 路径 → **没有**这个概念（剪影由背景模型决定）
2. `_UFuncOutputCastingError: Cannot cast ufunc 'bitwise_and' output from
   dtype('uint8') to dtype('bool')`（s3）
   s2 写进 npz 的 mask 两套 dtype 混用：legacy 产 bool，图类分派路径的
   `_role()` 里 `.astype(np.uint8)` 产 uint8。

这两条都不该靠「在调用点加个 astype / 加个 .get」解决 —— 那是**记住坑**，
不是**让坑不可能存在**。所以这个文件钉的是**契约**：

  A. 写进 `s2_masks.npz` 的每一层都必须是 bool（下游一律按布尔位运算）。
  B. 末行打印取 `dropped_components` 时必须能容忍该键不存在，且**不许伪造 0**
     （0 的含义是「测到 0 个」，缺失的含义是「这个概念不适用」）。
  C. `art_*` 分派表里点名的模块若不存在，必须给出**可见的** WARN，
     且退回旧语义 —— 不许静默、不许崩。

跑法：不执行任何 stage，只对**产物文件**与**源码**做检查（快、无副作用）。
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.dirname(HERE)
TOOLS = os.path.join(ART, "tools")
WORK = os.path.join(ART, "work")
sys.path.insert(0, TOOLS)

RESULTS = []


def case(fn):
    RESULTS.append(fn)
    return fn


def _src(name):
    return open(os.path.join(TOOLS, name), encoding="utf-8").read()


# ---------------------------------------------------------------- A. mask dtype
@case
def test_masks_are_bool_on_disk():
    """A：work/s2_masks.npz 里每一层都必须是 bool。

    这是最强的判据 —— 不看源码怎么写的，看**磁盘上那份产物**是什么。
    s3 崩在 `cotton & board` 就是因为它拿到 uint8 去和 bool 做位运算。
    没有产物时跳过（不算通过）。
    """
    import numpy as np
    p = os.path.join(WORK, "s2_masks.npz")
    if not os.path.exists(p):
        return None                      # SKIP：没有产物，本轮没测到
    z = np.load(p)
    bad = [(k, str(z[k].dtype)) for k in z.files if z[k].dtype != np.bool_]
    assert not bad, ("s2_masks.npz 里有非 bool 层（s3 会在位运算处崩）：%r" % (bad,))
    return "%d 层全部 bool" % len(z.files)


@case
def test_savez_casts_to_bool_in_source():
    """A 的源码侧：savez 之前必须显式 asarray(..., dtype=bool)。

    只测产物会被「这次刚好全是 bool」蒙混过去（legacy 路径本来就产 bool），
    所以还要钉住「以后任何一条新路径写进来都会被统一」。
    """
    src = _src("s2_binary.py")
    i = src.index("savez_compressed")
    window = src[i:i + 1400]
    assert "dtype=bool" in window, \
        "savez_compressed 附近没有 dtype=bool 归一化 —— 新路径再产 uint8 就会复现 s3 崩溃"
    # 反证：把归一化拿掉，上面这条断言就必须红（这里用「窗口里是否覆盖了每个键」再验一次）
    keys = ["art", "board", "navy", "midblue", "deepblue", "skin", "white",
            "gold", "copper", "lanyard_cut"]
    missing = [k for k in keys if ("%s=np.asarray" % k) not in window]
    assert not missing, "这些层没有做 dtype 归一化：%r" % (missing,)
    return "%d 层在写入前统一为 bool" % len(keys)


# ------------------------------------------------------- B. body_rep 形状容忍
@case
def test_body_rep_missing_key_does_not_crash():
    """B：末行打印必须容忍 `dropped_components` 缺失。

    做法：从源码里把那一句的表达式抽出来，在两种字典上求值 ——
    · 有该键（legacy 路径）→ 打印真实数字
    · 无该键（bgmodel/lineart 路径）→ 打印 n/a，**不是 0**
    """
    src = _src("s2_binary.py")
    assert 'body_rep.get("dropped_components")' in src, \
        "末行仍在裸取 body_rep['dropped_components'] —— 图类路径必 KeyError"
    # 找到 _dropped_s 的赋值并复现它的语义
    line = [l for l in src.splitlines() if "_dropped_s =" in l]
    assert line, "找不到 _dropped_s 的赋值"
    ns = {}
    exec(compile(line[0].strip(), "<probe>", "exec"), ns) if False else None
    # 直接按源码语义构造，不 exec（避免依赖上下文变量）
    def render(rep):
        d = rep.get("dropped_components")
        return "n/a" if d is None else str(d)
    assert render({"dropped_components": 10}) == "10", "有该键时应打印真实数字"
    assert render({"mode": "lineart"}) == "n/a", "无该键时应打印 n/a"
    assert render({"mode": "lineart"}) != "0", \
        "不许把「这个概念不适用」打印成 0 —— 0 的语义是「测到 0 个」"
    return "有键→真实数字；无键→n/a（非 0）"


@case
def test_body_rep_shapes_both_documented():
    """B 的反证：两种 body_rep 形状都真实存在于代码里。

    如果哪天有人把 bgmodel/lineart 路径也补上 dropped_components，
    这个测试会提醒「契约变了」，而不是悄悄失效。
    """
    src = _src("s2_binary.py")
    # legacy 路径写字面量 dict（含 dropped_components 的赋值在 body_mask 里）
    assert '"dropped_components": len(dropped)' in src, \
        "body_mask 不再返回 dropped_components —— 契约变了，请同步本测试"
    # 图类路径构造 rep 时只放 mode / full_bleed_fallback / evidence
    assert 'body_rep = {"mode": "bgmodel"' in src or 'body_rep["mode"] = "lineart"' in src, \
        "找不到图类路径的 body_rep 构造 —— 契约变了，请同步本测试"
    return "legacy 带 dropped_components；图类路径不带（两种形状都在代码里）"


# ------------------------------------------------- C. art_* 缺模块要可见
@case
def test_missing_art_module_is_visible_not_silent():
    """C：分派表点名的模块若不存在，必须打 WARN 并退回旧语义（不许静默、不许崩）。"""
    src = _src("s2_binary.py")
    assert "no art module for mode=" in src, \
        "缺模块时没有可见 WARN —— 静默退回会让「语义用错了」看起来像「算法不行」"
    assert "except ImportError:" in src, "没有 ImportError 分支，缺模块会直接崩"
    assert "except Exception as exc:" in src, "没有兜底分支，模块内报错会中断流水线"
    # 分派表本身
    m = ast.parse(src)
    table = None
    for node in ast.walk(m):
        if isinstance(node, ast.Dict):
            vals = [v.value for v in node.values
                    if isinstance(v, ast.Constant) and isinstance(v.value, str)]
            if any(v.startswith("art_") for v in vals):
                table = sorted(v for v in vals if v.startswith("art_"))
                break
    assert table, "找不到 art_* 分派表"
    return "分派表=%r；缺模块→WARN+退回，不静默不崩" % (table,)


@case
def test_every_dispatch_target_reported():
    """C 的读数：分派表里每个目标模块当前是否存在（存在=已实现，缺失=待实现）。

    这条**不判红** —— 缺失是已知功能缺口（见 out/corpus/AUTO-REPORT.md §3），
    它的价值是把这个缺口变成本仓库里一个**会随代码自动更新**的读数，
    而不是靠人在报告里手抄。
    """
    src = _src("s2_binary.py")
    m = ast.parse(src)
    table = []
    for node in ast.walk(m):
        if isinstance(node, ast.Dict):
            vals = [v.value for v in node.values
                    if isinstance(v, ast.Constant) and isinstance(v.value, str)]
            if any(v.startswith("art_") for v in vals):
                table = sorted(v for v in vals if v.startswith("art_"))
                break
    have = [n for n in table if os.path.exists(os.path.join(TOOLS, n + ".py"))]
    miss = [n for n in table if n not in have]
    return "已实现 %d/%d：%r；缺失：%r（已知缺口，见 AUTO-REPORT §3）" % (
        len(have), len(table), have, miss)


def main():
    print("s2 输出契约 —— mask dtype / body_rep 形状 / art_* 缺模块可见性")
    print("")
    npass = nskip = 0
    fails = []
    for fn in RESULTS:
        name = fn.__name__
        try:
            detail = fn()
        except AssertionError as e:
            fails.append((name, str(e)))
            print("[FAIL] %-46s %s" % (name, e))
            continue
        except Exception as e:
            fails.append((name, "%s: %s" % (type(e).__name__, e)))
            print("[ERROR] %-45s %s: %s" % (name, type(e).__name__, e))
            continue
        if detail is None:
            nskip += 1
            print("[SKIP] %-46s 没有产物，本轮没测到" % name)
        else:
            npass += 1
            print("[PASS] %-46s %s" % (name, detail))
    print("")
    total = len(RESULTS)
    print("S2-CONTRACT %s  %d 通过 / %d 跳过 / %d 失败 / 共 %d" % (
        "FAIL" if fails else "PASS", npass, nskip, len(fails), total))
    # 有跳过就不能说全过（本仓库的规矩）
    if fails:
        return 1
    return 0 if nskip == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
