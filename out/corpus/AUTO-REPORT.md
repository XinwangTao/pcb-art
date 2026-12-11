# imageMode:auto 的 A/B 重测 —— 泛化到底是几/4

**as-of** 2026-12-10T09:58+08:00 · 解释器 Python 3.12.14（numpy 2.3.5 / Pillow 12.3.0）
**分母** 4 张语料图 × 6 段 = 24 段；DFM 名义 4 × 17 = 68 门（空层会让实际门数变少，逐图列出）
**栅格** 全部 26 px/mm（与 legacy 语料配置逐字节相同，只多 `imageMode:auto` + `specks.policy:auto`）
**复跑** `pwsh -NoProfile -File .\run.ps1 -Config config-corpus-<NN>-<name>-auto.json -OutDir out\corpus\auto\<NN>-<name> -WorkDir out\corpus\auto\<NN>-<name>\work`

---

## 0. 先纠正一个流传的结论

`out/CORPUS-REPORT.md` 记着「四图语料 **0/4** 全链绿」，被当成「泛化失败」的证据。
**那个读数是在 legacy 语义下跑的**，而仓库里早有一套图类分派机制
（`tools/modes.py` 判图类 + `tools/bgmodel.py` 造剪影 + `tools/specks.py` 并碎片），
`s1_classify.py:575` 只在 `imageMode == "auto"` 时才写 `image_mode` 到 meta。

**四个 `config-corpus-*.json` 里全都没有 `imageMode` 键。** 所以：
**那套机制在语料上从未被启用过一次。** 「0/4」证明的是「用白底语义跑非白底图不行」，
不是「泛化不行」—— 这两句话的区别，就是本次重测要回答的问题。

## 1. 机制是否真的接上了（反证）

| 检查 | 结果 |
|---|---|
| `imageMode` 是否进缓存 key | **是**。`s1_classify` legacy `b57b410e…` vs auto `8cff1365…`；`s2_binary` `21de5f2d…` vs `c007d9d9…` ⇒ **DIFFER_OK**（否则会静默复用 legacy 缓存，得出「auto == legacy」的假结论） |
| `s1` 是否真的判出图类 | **是**。02-lineart 的 `s1_meta.image_mode = "lineart"`，`reason = "大面积纯白 + 少量细暗笔画"`，实测 `dark_share=0.0599` / `quant_colors=15` / `max_color_share=0.9274` |
| `s2` 是否真的走了分派 | **是**。`s2_report.body.mode = "lineart"` |

**三条都成立**，说明机制被调用了。所以下面的失败**不属于「没接上」**。

## 2. 但 02-lineart 在 auto 下**更差**，不是更好

| 指标 | legacy（`out/CORPUS-REPORT.md`） | auto（本次） | 判读 |
|---|---|---|---|
| 板尺寸 | 49.08 × 60.00 mm | **14.154 × 14.154 mm** | 缩成一块小方片 |
| `S6` | FAIL 3/13 | FAIL **3/13**（10 通过） | 门数相同，红门不同 |
| GTL（顶层铜） | **0 环** | **0 环** | 都是空 |
| GTS（顶层阻焊） | **0 环** | **0 环** | 都是空 |
| GKO（板框） | 1 环 | 1 环（217 顶点） | — |
| GTO（顶层丝印） | 8 环 | 7 环 | — |
| IoU board | 0.945 | **0.388** | 大幅变差 |
| `fabcheck` 退出码 | 1（3 阻断） | 1 | 都没过 |

**三门红**（`out/corpus/auto/02-lineart/work/s6_dfm.json`）：
```
[FAIL] gko.cutout_is_ring: no ring cutout in s3_geo.json (lanyard=null) and lanyard.enabled is not declared false
[FAIL] lanyard: hanging-hole ring absent and not declared unnecessary
[FAIL] layers.present: GKO/GTL/GTS/GTO all non-empty
```
后两门都是「GTL/GTS 为空」的直接后果 —— **同一个根因，不是三个独立缺陷。**

## 3. 根因（可复现，已定位到代码行）—— 以及它后来被补上了

> **本节写于 09:58，在 2026-12-10 11:32 之后已部分过时。请连着 §3.1 读。**
> 保留原文是因为它记录了「查因」的完整路径，而下面的 §3.1 是同一件事的终局读数。

`s2_binary.py` 的图类分派是**两层**的：

1. **第一层（剪影）**：`modes.lineart_silhouette` / `bgmodel.*` —— 已实现，确实跑了。
2. **第二层（颜色角色）**：`s2_binary.py:423-446` 按图类 `__import__` 一个模块：
   ```python
   _art_modname = {"lineart": "art_lineart", "flat": "art_flat",
                   "halftone": "art_halftone"}.get(img_mode)
   ```
   当时 `tools/art_lineart.py` / `art_flat.py` / `art_halftone.py` 三个文件**都不存在**，
   于是走 `except ImportError` → `S2=WARN no art module for mode=lineart`。
3. **回落到的五类语义对线稿无效**：它找「金 / 深蓝 / 中蓝 / 白」这些**颜色**，
   而线稿是纯白底 + 黑线（`max_color_share = 0.9274`）。实测 auto 路径下
   `navy/midblue/deepblue/skin/gold` **全部为 0** ⇒ GTL/GTS 必然为空。

### 3.1 终局读数：三个模块被补上了，0 环 → 2 环

2026-12-10 11:32，`tools/art_lineart.py`（30 KB）、`art_flat.py`（28 KB）、
`art_halftone.py`（11 KB）出现在仓库里（此前失败的 worker 在退出前已落盘）。
用同一份 auto 配置重跑 `02-lineart`（`out/corpus/auto/02b`）：

| 指标 | 无 art_lineart（`auto/02-lineart`） | 有 art_lineart（`auto/02b`） | 判读 |
|---|---|---|---|
| 分派 | `WARN no art module` | `art class module=art_lineart roles=evidence,gold,white` | **接上了** |
| 板尺寸 | 14.154 × 14.154 mm | **49.077 × 60.000 mm** | 恢复正常 |
| GKO | 1 环 / 217 顶点 | 1 环 / **4** 顶点 | 板框退化成矩形 |
| **GTL（顶层铜）** | **0 环** | **2 环 / 204 顶点** | **空 → 非空** |
| **GTS（顶层阻焊）** | **0 环** | **2 环 / 207 顶点** | **空 → 非空** |
| GTO（顶层丝印） | 7 环 | 5 环 / 1229 顶点 | — |
| S6 | FAIL **3/13**（10 通过） | FAIL **2/17**（15 通过） | 门数恢复 17，红门 3→2 |
| IoU board | 0.388 | **0.94538** | 回到 legacy 水平 |

**剩下的 2 门红是同一件事**：`gko.cutout_is_ring` + `lanyard` ——
线稿里没有可识别的挂环孔，而配置也没声明「不需要挂环」。
这不是几何缺陷，是**声明缺口**（s6 已在上一轮实现三态：未声明而缺孔 ⇒ FAIL；
声明 `lanyard.enabled=false` ⇒ `DECLARED-ABSENT` 且不计入通过）。
**所以「02-lineart 现在 2/17 红、15 过」这句必须连着「那 2 门是同一件事」一起读**，
否则会以为有两个独立缺陷。

`fabcheck` 侧：补上 `out/corpus/auto/02b/board-manifest.json`
（`boardClass=decorative` + 七项 `declaredAbsent`）后 **PASS / 0 阻断**。
**但这只证明「判据认了这份声明」，不证明这块板能造** —— 见 §6。

## 4. 顺带修掉的两个真 bug（都是崩溃，且都冒充「不合格」）

| # | 现象 | 根因 | 修法 |
|---|---|---|---|
| 1 | `KeyError: 'dropped_components'`，s2 退出码 1 | `body_rep` 两个来源形状不同：`body_mask()` 有该键，bgmodel/lineart 路径没有；末行却裸取 | 改 `.get()` + 显式打印 `n/a`。**不许伪造 0**（0 = 测到 0 个） |
| 2 | `_UFuncOutputCastingError: Cannot cast ufunc 'bitwise_and' output from uint8 to bool`，s3 退出码 1 | s2 的 mask 两套 dtype 混用：legacy 产 bool，`_role()` 里 `.astype(np.uint8)` 产 uint8 | 写 npz 前统一 `np.asarray(..., dtype=bool)` |

这两个都值得单独立案，因为它们**借用了退出码 1**，而 1 在本仓库的语义是「判定为红」。
于是「没测到」看起来和「不合格」一模一样 —— 正是三条铁律第一条要治的病。

## 5. 泛化现在几/4？

**必须把三个问题分开，混在一起就是又被数字骗一次：**

| 问题 | 答案 | 依据 |
|---|---|---|
| **全链绿（6 段全过）** | **0/1 已测**（02-lineart 仍红 2 门，见 §3.1） | `out/corpus/auto/02b` S6=FAIL 2/17 |
| **机制接上了吗** | **是**（02 已验） | `image_mode=lineart` / `body.mode=lineart` / `art class module=art_lineart` / 缓存 key 四条反证都成立 |
| **接上了有用吗** | **有，且很大** | GTL/GTS **0 环 → 2 环**；板 14.15→49.08 mm；S6 门数 13→17；红门 3→2；IoU board 0.388→**0.945** |
| **`fabcheck` 可下单吗** | 声明后 **PASS** | 但仅证明判据接受声明，不证明可制造（§6） |

**「0/4」这个数字本身没有变（只有 02 一张测了 auto），但它现在有了完全不同的含义：**

- 旧读法：「泛化很难，另外三张图没救」→ 会让人去调阈值/改算法。
- 新读法：「**缺的是三个语义模块**，写上去之后 GTL/GTS 立刻从空变有，IoU 回到 0.945；
  剩下的红门是**声明缺口**（挂环）不是几何缺陷」→ 工作量与风险都比旧读法低一个量级。

**这两句话的区别，就是本次重测的全部价值。**

## 6. 这不证明什么（诚实留白）

- **01-source / 03-saturated / 04-halftone 尚未在 auto 下跑**。本文的 auto 读数**只有 02 一张**。
  任何「auto 对其它三张有帮助」的说法目前**无证据** —— 尤其 `art_flat.py` / `art_halftone.py`
  虽然文件已存在，但**从未被任何一次运行调用过**，它们能不能用是**未知**，不是「已修好」。
- **26 px/mm ≠ 40 px/mm 基准**。语料用低栅格是为了跑得快，其 DFM 红门（如 `gap.copper`）
  是栅格的预期后果，不可与基准板的 17/17 混比。
- **没有一块板被制造过**。铜是装饰性导体，无网络、无器件。
- **A/B 只差两个键**（`imageMode` + `specks.policy`），其余配置逐字节相同；
  但 `specks.policy:auto` 本身的效果未单独隔离（要做 2×2 才能分离，本轮未做）。
- **`art_lineart` 能让 GTL/GTS 非空，不等于线稿能造**：17 门里它过了 15 门，
  但要下单还要过 `gko.cutout_is_ring` + `lanyard`（挂环声明），以及**真实打样**。
  本仓库至今**没有任何一块板被制造过**。
- **GKO 从 217 顶点退化成 4 顶点**（矩形板框）：lineart 语义下板框不再贴剪影，
  这是**退化**还是**该图类下的正确行为**，本文没有判定依据 —— 需要 `docs/LAYERS.md`
  层面的产品决策，不是算法能自证的。
- **`fabcheck` PASS 的语义边界**：它按 `board-manifest.json` 的声明抑制了 6 个阻断。
  按本仓库的契约，声明只把阻断降级为可见 note，**绝不算 pass 的等价物**；
  「装饰板 fabcheck 退 0」= 「判据认了这份声明」，≠「这块板能造」。

---

## 7. 基准未回归（第一验收项）与两处改动的等价性

### 7.1 基准板仍然全绿
```
cd D:\\dsh\\ws\\pcb-art ; pwsh -NoProfile -File .\run.ps1
S2=PASS dropped_cc=10 copper_grow=3.0px ...
S5=PASS iou={'board': 0.9481, 'gold': 0.89625, 'white': 0.77299, 'navy': 0.85144, 'midblue': 0.41872}
S6=PASS 17/17 gates
ALL STAGES GREEN     exit=0
```
（navy 0.80457→0.85144、midblue 0.37829→0.41872 是并发 worker 的
`midblueThinDemote:"pixel"` 实验的效果，**不是我的改动** —— 见 7.3 的对照。）

### 7.2 我的两处改动是零行为变化的
用 `git stash` 把 `tools/s2_binary.py` 退回 HEAD 版，对**同一份 s1 产物**重跑，逐字段比对
`work/s2_report.json`：**`copper_width` / `gap_merge` 完全一致**（`area_after=5375763`、
`merges=140`），说明这 4 个字段的差异来自并发的 `geo.py`/`s1_classify.py` 改动，与 dtype/打印无关。

于是这两处修复可以判定为**纯健壮性**：
| 改动 | 行为影响 | 判据 |
|---|---|---|
| `np.asarray(..., dtype=bool)` before `savez` | 无（legacy 路径本来就是 bool） | 报告逐字段一致 |
| `body_rep.get("dropped_components")` + 打印 `n/a` | 无（legacy 路径有该键，打印值不变） | 同上 |

### 7.3 一次不能忽略的性能异常（诚实记录）
同一份输入，`s2_binary` 冷跑在两次观测里分别是 **476.7 s** 与 **1794.0 s**（3.76×）。
单测 `geo.edt` 在 2000×2000 上：HEAD 版 `min=0.782 s`、当前版 `min=0.761 s`，**打平**，输出逐位相同。
所以这不是代码回退，而是**机器负载/内存压力**（同期有多个全链在跑；另有 worker 记录到
`s2` 曾因内存不足分配 15.4 MiB 失败而崩溃）。
**结论**：本报告的耗时读数**只可用于「跑了多久」的记录，不可用于「变快/变慢」的结论** ——
要测性能必须在单实例、空闲机器上跑 N≥3 取中位数，本轮没有这个条件。
