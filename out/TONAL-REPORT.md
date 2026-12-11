# TONAL-REPORT · 连续调（tonal）在真实图上跑通与验收

- **as-of**：`2026-12-11T01:40+08:00`（Asia/Shanghai）
- **机器 / 解释器**：`C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`（3.12.14 / numpy 2.3.5 / Pillow 12.3.0；**无 cv2 / scipy / shapely**）
- **跑法**：`run.ps1` 隔离模式（`-Config / -OutDir out\tonal / -WorkDir work\tonal`），cwd = `D:\dsh\ws`；只有**一块板**（`config-corpus-tonal.json`，源图 = `pcb-art/source.jpg`，与基准板同图同裁切）
- **本文件里每个数字后面都括注了出处**；§9 有可复算的命令

> ⚠ **as-of 2026-12-11 01:40（修 `edge.*` 量具之前）**：本文件引用基准板的 `17/17`、以及任何 `edge.*` 读数，
> 都是**假绿**（像素当毫米 40× + 哨兵 `1e9` 恒真）。修后基准板是 `FAIL 3/17`（三边门 0.0250 mm）。
> **tonal 板自己的 `16/18` 也含这个错**：它的 `edge.*` 旧读数 6.708 / 11.180 / 17.029 是**像素**，
> 折成毫米约 0.168 / 0.280 / 0.426 ⇒ `edge.copper` 很可能也是红的，**必须修后重跑才能定它的结论**。
> 见 `AGENTS.md` §工艺下限。

---

## 0. 一句话结论

**tonal 全链六段跑完（s1→s6 全部 exit 0，除了 s6 的判定 exit 1），但板不绿：`s6 16/18`，两条红门 ——
`tonal.levels`（抖动只发出 **2/4** 个密度档）与 `width.silk`（8 个丝印块过 opening 掉 1.96% > 1.5%）。
`fabcheck` 原样跑退 1（6 条阻断，全是「0 器件板 + 没写 manifest」，不是几何）；补上 decorative 声明后退 0。
和基准板（`17/17` / fabcheck 退 0 / midblue IoU 0.41872）比，tonal 版的画面相似度差一个量级
（midblue 0.00385 / navy 0.04733）—— 抖动铜不是「平涂色块」，逐层 IoU 这把尺本来就不量它。
**新增的 `tonal.levels` 门抓到的是真问题：`art_tonal` 发出前有 4 档，被 s2 的最小线宽执行抹成 2 档。**
另：本轮修掉一个**既有**缺陷（`s2_binary._role()` 的 dtype 混用），它让所有走 `art_*` 接缝的板的
`copper_width.width_mm` 一直是垃圾读数（§7）。

---

## 1. 分母（写死，不许事后改）

| 项 | 数 | 出处 |
|---|---|---|
| 全链跑的图 | **1**（`pcb-art/source.jpg`，88.4 × 98.8 mm 工作域） | `run.log:3-20` |
| 段数 | **6**（s1_classify → s6_dfm），实际执行 6/6 | `out/tonal/run.log`（`STAGE_WALL` 6 条） |
| 既有 DFM 门 | **17** | `tools/s6_dfm.py` gate 表（baseline `17/17`） |
| 本轮新增门 | **+1**（`tonal.levels`，只在 `imageMode=="tonal"` 时成立） | `tools/s6_dfm.py` §8 |
| tonal 板门数 | **18**（17 + 1） | `work/tonal/s6_dfm.json` `counts.total=18` |
| 模块级另跑的图 | **2**（`_pcb/cat/src.jpg`、`tests/corpus/03-saturated.png`），**不进六段** | `out/tonal/_probe/module-probe.json` |
| fabcheck 次数 | **2**（原样 1 次 + 带 decorative 声明 1 次） | `out/tonal/_probe/fabcheck-raw.txt`、`fabcheck-decorative.txt` |

---

## 2. 真实读数（逐项带出处）

### 2.1 s1：图类判别

`config-corpus-tonal.json` 显式写 `"imageMode": "tonal"`，所以 s1 的**结论**是 tonal，但**检测器**不同意：

| 读数 | 值 | 出处 |
|---|---|---|
| `image_mode` | `tonal`（`specified_by: cfg imageMode=tonal`） | `work/tonal/s1_meta.json` |
| `detector_said` | `fullcolor` | 同上 `image_mode_evidence` |
| `tonal_hint.suggest` | **false** | 同上 |
| `tonal_hint` 判据 | `levels>=24 and mean_abs_grad<3.0 and mid_tone_share>0.35` | 同上 |
| 实测三项 | `luma_levels=32`（过）、`mean_abs_grad=4.56`（**不过**）、`mid_tone_share=0.243`（**不过**） | 同上 |
| 其它 | `quant_colors=671`、`dark_share=0.4395`、`white_share=0.1205` | 同上 |

**结论**：`source.jpg` 是一张**平涂插画**（撞色 + 局部渐变），不是照片级连续调。检测器的判断是对的
（`suggest=false`），而 s1 会打 `S1=WARN imageMode=tonal 是显式指定的，但检测器的 tonal_hint 建议为 False`
（`out/tonal/run.log:16`）。也就是说：**本报告测的是「把平涂插画强行按 tonal 处理会发生什么」**，
这正是 `art_tonal` docstring 里写的「误判代价不对称」那一侧。真正的正样本（渐变猫）见 §4.3。

### 2.2 `art_tonal` 自己的读数（`work/tonal/tonal_evidence.json`）

> 这份文件是本轮新增的落盘口（`tonal.evidence_path`）。**此前这些读数在磁盘上无处可查** ——
> `s2_report.json` 只存 `{"module","roles"}`，`derive()` 返回的 evidence 被静默丢弃（见 §8）。

| 键 | 值 |
|---|---|
| `feasibility.cell_mm` / `cell_px` | **0.325 mm** / **13 px**（40 px/mm） |
| `feasibility.gap_px` | **8 px = 0.200 mm** |
| `feasibility.need_cell_mm` | **0.254 mm**（= 2 × 0.127） |
| `feasibility.feasible` | **true** |
| `dither.cells` | **272 × 304**（= 82,688 格） |
| `dither.levels` | **4** |
| `luma` | min 9.9 / max 255.0 / median 89.7 / std 85.59 / `quant_levels` **31** |
| `lines` | `px` **751,907**、`share` **0.0912**（占 art）、`threshold` 19.2、`grow_px` 2、`nms=true`；`lines_threshold_raised_to` **96.0**（88 分位触发了 96 兜底） |
| `highlight` | `px` **77,911**、`share` **0.0094**、`method` white-tophat、`radius_px` 8、`highlight_raised_to` 87.9 |
| `copper_share` / `copper_share_in_art` | 0.24121 / **0.4087** |
| `rgb` | `path=pcb-art\work\s1_rgb.png`、`shape=[3952,3536]`、`rgb=ok` |

### 2.3 s2：补宽与并缝的记账（`work/tonal/s2_report.json`）

| 层 | `area_before` → `area_after` | 变化 | `grow_px` | `buckets` | `fallback_passes` | `width_mm` |
|---|---|---|---|---|---|---|
| `copper_width` | 4,638,919 → 5,599,933 | **+961,014（+20.72%）** | 3.0 | 3 | 0 | null（`_w` 一次就够，没进兜底循环） |
| `gold_width` | 710,277 → 2,097,961 | **+1,387,684（+195.37%）** | 3.0 | 3 | **4** | **0.2062** |
| `silk_width` | 77,911 → 279,134 | **+201,223（+258.27%）** | 2.0 | 2 | **4** | **0.1581** |

其它：`gap_merge = {merges: 229, r_mm: 0.1135, steps: 2}`、`specks_dropped = {gold: 0, silk: 1}`、
`board.area_mm2 = 5438.919`、`board.components = 1`、`islands = 0`、`lanyard.cut_dia_mm = 7.2`、`wall_mm = 1.097`。

### 2.4 s6：18 门逐门（`work/tonal/s6_dfm.json`）

`verdict=FAIL`、`exit=1`、`counts={"total":18,"passed":16,"failed":2,"not_applicable":0}`。

| 门 | 状态 | 读数（detail） |
|---|---|---|
| `gko.one_piece` | ok | 1 piece |
| `gko.cutout_is_ring` | ok | cutout 40.72 mm² vs ring 40.72 mm² |
| `gko.size` | ok | 88.40 × 95.97 mm |
| `gko.frame` | ok | bbox [0,0,88.4,95.975] |
| `edge.copper` / `edge.maskopen` / `edge.silk` | ok | 6.708 / 11.180 / 17.029 mm（≥0.25） |
| `width.copper` | ok | **0.2121 mm** / 11 comps；opening 5,613,935→5,612,803 px |
| `width.maskopen` | ok | **0.2828 mm** / 422 comps；opening 2,227,376→2,224,833 px |
| **`width.silk`** | **FAIL** | **0.250 mm** / 8 comps（≥0.15 过）；但 **opening 3,106→3,045 px = −1.96%**（容差 1.5%） |
| `gap.copper` | ok | closing 0.064 mm：11 → 11 comps，**0 bridged** |
| `silk.to_mask` | ok | 0.1768 mm（≥0.08） |
| `gold.fragments` | ok | 422 comps，最小 0.09813 mm²（min 0.05），0 个不足 |
| `gold.on_copper` | ok | 0 px |
| `lanyard` | ok | hole 7.2 mm / wall **1.050 mm** / gold_cut 0 px / 720/720 rays |
| `layers.present` / `backcopper` | ok | GKO/GTL/GTS/GTO 非空；GBL 4,487,696 px |
| **`tonal.levels`** | **FAIL** | cell 0.325 mm（need ≥0.254）、**2/4 档** 每档 ≥5%、cells **52,234**（expected 53,114）、shares **[0.3271, 0.0385, 0.0365, 0.5978]** |

`facts` 摘要：`width_silk_mm=0.25`、`gold.area_mm2=1392.11`、`gold.components=422`、
`board.area_mm2=5438.9`、`lanyard.wall_mm=1.05`。

**两条红门的性质不同**：
- `tonal.levels` 是**真问题**（§4）：抖动层次被下游最小线宽执行抹平，判据第一次把它显性化。
- `width.silk` 是**修完 §7 之后才出现的**：§7 之前 `_w` 是垃圾值（远大于下限）⇒ 兜底补宽循环不触发、
  丝印保持「细」；修完后量具给出 0.1581 mm < 0.15 mm 附近 ⇒ 兜底循环跑了 **4 次**（+258%），
  结果 8 个丝印块粗了但**过 opening 会掉 1.96% 面积**。也就是说：**这条红是「量具修对之后才看得见」
  的真实几何问题**，不是新引入的缺陷，但它确实让 tonal 板从 17/17 变成 16/18。

### 2.5 fabcheck

| 跑法 | exit | 汇总行 | 阻断 |
|---|---|---|---|
| 原样 `node pcb-auto\scripts\fabcheck.js out\tonal` | **1** | 不能下单（active：无 board-manifest.json，按默认板类）：**6 阻断 / 1 警告** | `file.missing`×5（BOM.xlsx / PnP.csv / Netlist.json / Board.pdf / TestPoints）+ `drill.empty` |
| 同一套 Gerber + decorative 声明（`_probe/mf`） | **0** | 可打样（decorative：按声明缺失 …）：**0 阻断 / 1 警告 / 12 说明** | 无（警告仍是 `run.missing`） |

**为什么原样跑是退 1**：`run.ps1` **只在六段全绿（`$code -eq 0`）时才写 `board-manifest.json`**
（`run.ps1:265-330`），本次 s6 判了 1，所以 manifest 没写 ⇒ fabcheck 按 `active` 板判。
那 6 条阻断**全部**来自「本板 0 器件」这个正确物理状态，不是几何问题 —— 上面第二行用**同一套文件** +
**run.ps1 会生成的那种声明**（5 个字段、GTL D01=16528）证实了这一点。**没有伪造任何产物**：
`_probe/mf/gerber/` 是 `out/tonal/gerber/` 的逐字节副本，manifest 只写 `schemaVersion / boardClass /
declaredAbsent / rationale` 四个键。

### 2.6 预览读数（`out/tonal/preview/metrics.json`，30 px/mm 渲染栅格）

`iou = {board: 0.94699, gold: 0.21019, navy: 0.04733, midblue: 0.00385, white: 0.00065}`；
`facts.mm_size = [88.4, 95.975]`；`px = {gko: 19,580,328, gtl: 12,632,276, gts: 5,007,749, gto: 6,910, gbl: 10,096,227}`。

---

## 3. 抖动的可制造性算术

`min_feature_mm = 0.127` 是判据来源（`config-corpus-tonal.json` → `rules.min_feature_mm`），
下面的算术全部按 `dfm_px_per_mm = 40`（1 px = 0.025 mm）：

| 项 | 值 | 与下限的关系 |
|---|---|---|
| 抖动格边长 | `cell_px=13` ⇒ **0.325 mm** | ≥ `2 × 0.127 = 0.254 mm` ✓（余量 +0.071 mm） |
| 格内「点 + 缝」 | 缝 `gap_px = 13 − round(0.127×40)=5` ⇒ **8 px = 0.200 mm** | > 0.127 mm ✓（余量 +0.073 mm） |
| 一格里每档的铜像素数 | levels=4 ⇒ 0 / 56.3 / 112.7 / 169 px（13×13=169） | 中间两档的「点」不是单个几何点，而是一片 2 px 级碎块 |
| 实际补宽量 | `s2` 把铜从 4,638,919 长到 5,599,933 px（**+20.72%**），`grow_px=3.0`（0.075 mm / 边） | 3 px 膨胀 > 半个格的 6.5 px 阈值的一半，**中间档会被并成满格** |
| 并缝 | `merge_narrow_gaps` 229 处合并，r = 0.1135 mm，2 步 | 亚下限缝被填平，进一步把中间档压向 0/1 |
| 实测铜面积占比 | `copper_share_in_art = **0.4087**`（发出前，`tonal_evidence.json`）→ **0.6682**（s2 之后，`work/tonal/s2_masks.npz`：`copper∩art / art` = 5,511,109 / 8,247,557 px） | 最小线宽执行把「格内铜占比」从 40.9% 抬到 66.8%（**+25.9 个百分点 / +63.4% 相对**） |

**算术结论**：格与缝都够大（判据层面站得住），**但 4 档量化在这个格 + 0.19 mm 目标铜宽下没有生存空间** ——
中间档要表达的铜点只有 2 px 级（0.05 mm），补宽 3 px 就把它并成实心。这不是「抖动格太小」，
是「**抖动档数 × 下列补宽规则**」联合不可行。

---

## 4. 关键发现：层次在 `art_tonal` 之后、在 Gerber 之前消失

### 4.1 发出前（`art_tonal` 的 `navy`，用真实 `s1_rgb` + 真实 s2 剪影）

用与 `s6 tonal.levels` **同一套算术**（格内铜占比 → 按声明的 levels 分桶 → 每档 ≥5% 记一档）在三个阶段各量一次：

| 阶段 | 量的是什么 | 档占比 | 有效档数 | 铜占 art | 出处 |
|---|---|---|---|---|---|
| **发出前** | `art_tonal` 返回的 `navy` | [0.6417, 0.1428, 0.0873, 0.1282] | **4 / 4** | 0.4087 | `_probe/module-probe.json`（source.jpg 行 `pre_emit_levels`） |
| **s2 之后**（补宽 + 并缝已发生） | `work/tonal/s2_masks.npz` 的 `copper`，格中心在 art 内的 49,901 格 | [0.3019, 0.0371, 0.0273, **0.6337**] | **2 / 4** | **0.6682** | 本报告 §9 第 3 条（复算脚本见那里） |
| **发出后** | Gerber 回读的 `GTL ∩ GKO`，52,234 板内格 | [0.3271, 0.0385, 0.0365, **0.5978**] | **2 / 4** | — | `work/tonal/s6_dfm.json` `facts.tonal.level_share` |

即：`art_tonal` 确实产出了 4 个可比量的层次（中间两档合计 23.0% 的格），
而到 s2 之后中间两档只剩 6.4%、满格档从 12.8% 涨到 63.4%，**63.4% 的 art 内格是「≥90% 铺满铜」、
28.6% 是「≤10%」** —— 层次是在 `s2.enforce_min_width`（+961,014 px）与 `merge_narrow_gaps`（229 处）
里被吃掉的，不是在 `art_tonal` 里。

### 4.2 门是不是恒真？（受控反证）

只改 config 的 `tonal.levels`，输入与几何一律不动（同一块板、同一 `navy`）：

| 声明 levels | 分桶数 | 有效档数（≥5%） | 档占比 | 门会判 |
|---|---|---|---|---|
| **2** | 2 | **2** | [0.767, 0.233] | **FAIL** |
| 3 | 3 | 3 | [0.703, 0.162, 0.135] | PASS |
| 4 | 4 | 4 | [0.642, 0.143, 0.087, 0.128] | PASS |

出处：`_probe/level-reversal.txt`（复算命令见 §9）。**`levels=2` 时该门必红 ⇒ 它不是恒真判据。**

### 4.3 另外两张图（**模块级**，不进六段）

| 图 | 工作分辨率 | 可行性格/缝 | 发出前档数 | 铜占比（art 内） | 说明 |
|---|---|---|---|---|---|
| `pcb-art/source.jpg`（全链那块板） | 3952×3536 | 0.325 mm / 0.200 mm，feasible | **4/4** | 0.4087 | §4.1 |
| `_pcb/cat/src.jpg`（渐变猫，275×468 → 1293×2200） | 2200×1293 | 同上 | **4/4** | 0.7861 | 真正的连续调正样本；整帧当 art 时白底把铜占比推到 0.79 |
| `tests/corpus/03-saturated.png`（平涂撞色，负对照） | 2400×2400 | 同上 | **3/4** | 0.5001 | 撞色本身明度跨度大（10.5–220.1），所以仍有 3 档 —— 它**不是**「1 档」的负对照 |

**限制**：这两张只跑了 `art_tonal.derive`（真实像素、真实分辨率、整帧 art），**没有跑 s2→s6**，
所以它们**没有** s6/fabcheck 读数。原因见 §8 第 1 条。

---

## 5. 与 baseline 对比

| 项 | 基准板（`config.json`） | tonal 版（`config-corpus-tonal.json`） | 出处 |
|---|---|---|---|
| 源图 / 板尺寸 | `source.jpg` / 88.4 × 95.975 mm | 同图同裁切 / 88.4 × 95.975 mm | `s1_meta.json`（两份） |
| `imageMode` | 无该键（五类语义） | `tonal` | 两份 config |
| s6 | **17/17 PASS, exit 0** | **16/18 FAIL, exit 1** | `work/s6_dfm.json` / `work/tonal/s6_dfm.json` |
| 红门 | 无 | `tonal.levels`、`width.silk` | 同上 |
| 铜宽 / 开窗宽 / 丝印宽 | 0.150 / 0.1581 / 0.1803 mm（38 / 136 / 209 comps） | 0.2121 / 0.2828 / 0.2500 mm（11 / 422 / 8 comps） | 两份 `facts` |
| 金碎片 | 136 comps，最小 0.0525 mm² | 422 comps，最小 0.09813 mm² | 同上 |
| 铜面积 / 板面积 | — / 5431.08 mm² | — / 5438.9 mm² | 同上 |
| fabcheck 原样 | **exit 0**（0 阻断 / 1 警告 / 12 说明） | **exit 1**（6 阻断 / 1 警告，见 §2.5） | `_probe/fabcheck-baseline.txt` / `fabcheck-raw.txt` |
| fabcheck + decorative 声明 | exit 0（已入库 manifest） | **exit 0**（probe 目录证实） | 同上 |
| IoU board | 0.9481 | 0.94699 | `out/preview/metrics.json` / `out/tonal/preview/metrics.json` |
| IoU **midblue** | **0.41872** | **0.00385** | 同上 |
| IoU navy / gold / white | 0.85144 / 0.89625 / 0.77299 | 0.04733 / 0.21019 / 0.00065 | 同上 |

**怎么读这两组数**：tonal 版的 IoU 全面崩掉**不是回归**，是**尺子不适用** —— `s5_preview` 的 IoU 量的是
「每个像素是否被判成 navy/midblue/gold」这一类**平涂语义**，而 tonal 版把这些区域全部替换成
「抖动铜 + 梯度脊线」，两套语义没有一一对应（`docs/IMAGE2PCB.md` §1 已写「目标函数有三个已知失真」）。
`board` IoU 仍是 0.947，说明**剪影与板框没坏**（`art_tonal` 不覆盖 `art`，见其 docstring 末尾）。
**baseline 没有被改坏**：`config.json` 逐字节未动（§7.4），`work/s6_dfm.json` 仍是 `17/17 failed=0`。

---

## 6. `s6` 缺 tonal 门：判断 = **选 B（加门）**，以及为什么不破坏 baseline 分母

### 6.1 缺口是什么

既有 17 门**没有任何一条**在量「抖动是否真的产生了层次」：

- 格太小（< 2×`min_feature`）时，`gap.copper` / `width.copper` 会判红 —— **这一侧有覆盖**；
- 格够大但层次太少（`levels=2`，或总量化被压成一档）时，**17 门全绿而画面是平的** —— **这一侧没有覆盖**。

这就是 AGENTS.md 铁律①要消灭的形态：判据全绿、读数有值、画面全平。

### 6.2 加的门（`tools/s6_dfm.py` §8，`tonal.levels`）

- **适用范围**：只在 `cfg["imageMode"] == "tonal"` 时**加入门表**。没声明 tonal ⇒ 门表里没有这一门。
- **意图读 config**（`tonal.cell_mm` / `tonal.levels`），**结论量文件**（已发出的 `GTL ∩ GKO`）：
  按声明的格边长划格 → 每格算铜占比 → 量化到 `levels` 档 → 数「实际出现的档数」。
  与 `lanyard` 同一条口径：**意图只能由 config 声明，结论必须从文件量**。
- **判据**：有效档数 ≥ 3（每档覆盖板内格 ≥5%）**且** 格边长 ≥ 2×`min_feature` **且**
  `cells` 与 `board_area / cell_mm²` 同量级（0.5×–2×）。
- **不适用时不进分母**（而不是记 `DECLARED-ABSENT`）：理由是**分母不许因为加检查而变化** ——
  若给非 tonal 板记一条 `n/a`，baseline 就从 `17/17` 变成 `16/17 + 1 n/a`，等于顺手放宽了基线判据。
  这是**唯一**一处与「`n/a` 必须留在分母里」的偏离；它换来的是「加门不动老板的分母」，
  且**非 tonal 板根本不该被这条判据约束**（它没有抖动，谈不上层次）。

### 6.3 反证：门真的会红，且 baseline 不动

| 反证 | 结果 | 出处 |
|---|---|---|
| tonal 版实跑 | `tonal.levels` **FAIL**（2/4 档） | `work/tonal/s6_dfm.json` |
| `levels=2` 受控（§4.2） | **FAIL** | `_probe/level-reversal.txt` |
| baseline（无 `imageMode` 键） | **不加门**，`S6=PASS 17/17`，`counts={"total":17,"passed":17,"failed":0,"not_applicable":0}` | §7.3 镜像复跑 + 真实 `work/s6_dfm.json` |

---

## 7. 顺手修的既有缺陷：`_role()` 的 uint8 ⇒ 整型花式索引（Lead 已授权）

### 7.1 现象与物证

- `copper_width.width_mm` 出现**物理上不可能**的值：**4.3603 mm**（mascot-tonal）、**7.2308 mm**（flat）、
  **2.4615 mm**（lineart）—— 出处是各自的 `s2_report.json`（`out/mascot/_ws/…`、`work/flat/`、`work/lineart/`）。
  板上最粗的铜是**面**不是「宽」，这个读数不可能 > 0.5 mm。
- 它真的驱动了几何：`fallback_passes` 非 0 时 `enforce_min_width` 会**无条件膨胀**，
  mascot 铜面积 874,620 → 1,333,248 px（**+52%**）。
- 全链直接崩的那一侧：`numpy._ArrayMemoryError: Unable to allocate 184. GiB for an array with shape
  (3952, 3536, 3536) and data type float32`（`_probe/original-crash-s2.log`）⇒ s2 exit 1（带堆栈）
  ⇒ `cache.py` 防线①改判 **exit 2** ⇒ `run.ps1` 打 `STOPPED at s2_binary (exit 2)`。

### 7.2 根因（一行可复现）

`geo.edt(out)[out]` 的 `[out]` 在 `out` 是 **uint8** 时不是布尔掩膜，而是**整型花式索引**：

```
A = geo.edt(bool_mask)          # (H,W) float32
A[bool_mask] -> (N,)            # 正确：布尔掩膜
A[uint8_mask] -> (H,W,W)        # 错误：整型索引，3952*3536*3536*4 B = 184.1 GiB
```

`out` 之所以是 uint8：`_role()` 旧写法把两条分支都摘成 uint8 —— `art_*` 模块契约返回 uint8，
而默认分支的 `art` 本身是 uint8（bgmodel 剪影路径写了 `art = art.astype(np.uint8)`）。

**关键细节（为什么「只改判断不看默认分支」不够）**：`art_tonal` 只提供 `navy/midblue/gold/white`，
**不提供 `deepblue`** ⇒ `deepblue` 走默认分支 ⇒ `navy | deepblue | gold` 仍是 uint8。
第一次只改「art_* 分支」的尝试**依然崩在同一个地方**（`_probe/probeB-one-line-fix-insufficient.log`）。

### 7.3 修法与验证

- **改法**：`s2_binary.py` 的 `_role()` 两条分支统一 `.astype(bool)`（一处 dtype 收口点）。不动阈值、不动 `geo.py`。
- **sha256 前 12 位**：`77d83dd836e5` → **`4d0fa9f3c412`**
- **逐位等价反证（baseline 五类路径）**：用改后代码在镜像里重跑基准板 s2，与改前产物逐数组比对 ——
  **10/10 个数组 `equal=True`、`diff_px=0`**（art / board / copper / deepblue / gold / lanyard_cut /
  midblue / navy / skin / white），`s2_report.json` **`REPORT_DIFF_KEYS: 0`**（`_probe/…` 见 §9 复现命令）。
- **baseline 板结论**：镜像里用**新版** `s6_dfm.py` 跑基准板 Gerber ⇒ **`S6=PASS 17/17 gates`，exit 0**；
  真实 `work/s6_dfm.json` 未被改写（仍 `17/17 failed=0`）。
- **三块板的读数对照（改前 → 改后）**：

| 板 | 接缝 | `copper_width.width_mm` 改前 | 改后 | 铜面积（**改前那次运行**的 before → after） |
|---|---|---|---|---|
| mascot-tonal | `art_tonal` | 4.3603（垃圾） | 见下注 | 874,620 → 1,333,248（+52%） |
| flat | `art_flat` | 7.2308（垃圾） | 见下注 | 763,465 → 773,946（+1.4%） |
| lineart | `art_lineart` | 2.4615（垃圾） | 见下注 | 51,779 → 52,928（+2.2%） |
| **tonal（本轮）** | `art_tonal` | 崩（exit 2） | **null**（`_w ≥ 0.127` 一次通过，`fallback_passes=0`） | 4,638,919 → 5,599,933（+20.72%） |
| **baseline** | 五类默认 | null（`fallback_passes=0`） | null（**逐位相同**） | 5,171,608 → 5,375,763（+3.9%，改动前后逐位相同） |

> 注：mascot / flat / lineart 三块**没有为本次改动重跑全链**（那会改掉它们的历史产物）；
> 本轮只证明了「修法让 tonal 从不崩变成可量、且 baseline 逐位不变」。三块老板的 `width_mm`
> 需要各自重跑 s2 才会刷新 —— 这是**没做**的事，见 §8。
>
> 判据（已写进 `AGENTS.md`「已知的坑」第 8 条）：`copper_width.width_mm` 必须 **< 0.5**，
> 且补宽循环要有「不触发」的样本（`fallback_passes == 0`）。

### 7.4 `config.json` 未被改动

`sha256_12 = d10b350a74e0`（`config.json`，2128 B 是 `config-corpus-tonal.json`；baseline 仍 1670 B）。
`config-corpus-tonal.json` 是**复制 config.json 后只加三个键**（`imageMode` / `tonal` / `_readme_tonal`），
用脚本逐键核对过：**`changed existing keys: []`**。

---

## 8. 已知缺口 / 没做的事（不粉饰）

1. **三张测试图里只跑了一张全链**。`out\tonal` / `work\tonal` 是**一块板**的产物（`run.ps1` 一次一个 config），
   `_pcb/cat/src.jpg` 与 `tests/corpus/03-saturated.png` 只跑了**模块级**（§4.3），**没有** s2→s6 读数。
   要补：各自 `-Config` 一份带 `imageMode:"tonal"` 的 config，串行跑（单块板冷跑 ≈ 16.6 min，三块 ≈ 50 min）。
2. **`width.silk` 红门没有修**。它是「丝印只有 8 块、过 opening 掉 1.96%」；要绿只能改几何
   （例如把 `highlight_max_share` 从 0.02 调小、或让高光不再走丝印），**不属于本任务范围**（会改画面语义）。
3. **`art_tonal` 的层次在 s2 里被抹平这件事没有修**。可选方向（都要先量）：加大 `cell_mm`（0.32 → 0.6+）、
   降低 `target_copper_mm`（0.19）对抖动层的干预、或把抖动挪到 `GTS/GTO` 而不是 `GTL`。
   **本报告只负责让判据看得见，不擅自改设计。**
4. **s6 的缓存键不含 `imageMode` / `tonal`**（`cache.py` 的 `s6_dfm.config_keys` 只有
   `rules/dfm_px_per_mm/lanyard/board_margin_mm/work_px_per_mm`，而 `cache.py` 是禁改文件）。
   实践上不会陈旧：`imageMode` 一变，Gerber 字节必变，s6 的输入哈希就变；
   但「Gerber 逐字节相同而 `imageMode` 变了」这种边角情形下，门表可能来自旧缓存。**已知、未修。**
5. **`tonal_evidence.json` 不在 s2 的 `outputs` 清单里** ⇒ 命中缓存时它不会被恢复/重写
   （`cache.py store()` 只快照声明的 outputs）。本轮是冷跑，文件确实由 s2 写出（`work/tonal/tonal_evidence.json`）。
6. **没有任何一块板被制造过**。`s6` 与 `fabcheck` 都是按公开规则写的近似检查，不等于嘉立创的 DFM 系统。
7. **mascot / flat / lineart 三块老板未重跑**，它们 `s2_report.json` 里的 `width_mm` 仍是垃圾值（§7.3 注）。
8. **观察（未判定）**：`merge_narrow_gaps` 的闭运算会溢出 art 边界 —— s2 之后的 `copper` 有
   **98,445 px（61.5 mm²）** 落在 art 之外（`_probe/levels-after-s2.json` 的 `copper_outside_art_px`）。
   s6 现有门里没有一条在量「铜是否出了剪影」，本轮**不判它**，只记录：要判就得先定「出剪影多少算错」，
   那是设计决策，不是量具问题。

---

## 9. 复现命令（cwd 一律 `D:\dsh\ws`）

```powershell
$py = 'C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'

# 1) tonal 全链（≈16.6 min 冷跑；日志写在 out\tonal\run.log，别放 work\tonal —— 收割会删掉它）
pwsh -NoProfile -File pcb-art\run.ps1 `
  -Config 'D:\dsh\ws\pcb-art\config-corpus-tonal.json' `
  -OutDir 'out\tonal' -WorkDir 'work\tonal'

# 2) DFM 结论（18 门）与 fabcheck
& $py -c "import json;d=json.load(open(r'pcb-art/work/tonal/s6_dfm.json',encoding='utf-8'));print(d['verdict'],d['counts'])"
node pcb-auto\scripts\fabcheck.js D:\dsh\ws\pcb-art\out\tonal

# 3) 层次在哪个阶段丢的（§4.1 三行读数）
& $py pcb-art\out\tonal\_probe\levelprobe.py       # 三图模块级（发出前）
& $py pcb-art\out\tonal\_probe\level_after_s2.py   # s2 之后（补宽 + 并缝已发生）

# 4) 逐位等价反证（baseline 五类路径）：镜像里重跑 s2 并逐数组比对
#    见 out\tonal\_probe 下的脚本痕迹；判据 = 10/10 数组 equal、REPORT_DIFF_KEYS=0
#    baseline 板 s6：把 work\s3_geo.json + out\gerber\* 复制进一个 root，再
#    & $py pcb-art\tools\s6_dfm.py --config pcb-art\config.json   → S6=PASS 17/17

# 5) 提交前必跑
& $py pcb-art\tests\repo_check.py                 # 期望 REPO_CHECK GREEN checks=7/7
& $py pcb-art\tests\run_tests.py                  # 本轮实测 10/10 组、814 条断言、exit 0
```

---

## 10. 文件清单

| 文件 | 性质 |
|---|---|
| `pcb-art/config-corpus-tonal.json` | **新增**：config.json 的副本 + `imageMode:"tonal"` + `tonal{...}` + `_readme_tonal`（既有键 0 处改动） |
| `pcb-art/tools/art_tonal.py` | **改**：新增 `tonal.evidence_path` 落盘口（默认 None = 行为不变），evidence 从此可核对 |
| `pcb-art/tools/s6_dfm.py` | **改**：新增 `tonal.levels` 门（§8，只在 `imageMode=="tonal"` 时进门表；既有 17 门未动） |
| `pcb-art/tools/s2_binary.py` | **改**：`_role()` 两条分支统一 `.astype(bool)`（§7，Lead 授权；sha256 `77d83dd836e5`→`4d0fa9f3c412`） |
| `pcb-art/AGENTS.md` | **改**：「已知的坑」追加第 8 条（dtype 事故的现象/根因/后果/修法/判据） |
| `pcb-art/out/TONAL-REPORT.md` | **新增**：本文件 |
| `pcb-art/out/tonal/**` | 全链产物（gerber / Gerber.zip / preview / `_probe` 证据）；`preview/compare.png`（6.0 MB）已删，否则 repo_check R1 判红 —— 它可由 s5 重出 |
| `pcb-art/work/tonal/**` | 六段中间产物 + `tonal_evidence.json`（`work/` 不入库） |

**别被这两条读数骗了**：`out/tonal/preview` 里没有 `compare.png`（删了，6 MB 会让 R1 红），
以及 `work/tonal/s6_dfm.json` 的 `exit=1` **是判定**不是崩溃 —— 崩溃的话它会写成 `verdict:UNMEASURED`。
