# REVIEW.md —— 独立复核报告（全新上下文，全部读数自己重跑）

复核人：`review-verify`（独立 worker，只读复核）
复核时间窗：**2026-12-09 20:09 – 20:43 +08:00**
被复核对象：`pcb-art\` 图片→PCB 流水线的「新增模块 + 默认关闭钩子」改动

> ⚠ **as-of 2026-12-09（修 `edge.*` 量具之前）**：本复核里 `work/s6_dfm.json` 的 `17/17 门 PASS`
> 与 `edge_copper 7.2111` / `edge_maskopen 8.6023` 都是**假绿** —— 量具把 `geo.edt()` 的**像素**当**毫米**
> 比规则（放宽 40×），板铺满栅格时哨兵 `1e9` 恒真。2026-12-11 修量具后基准板真值是
> `edge.copper / edge.maskopen / edge.silk = 0.0250 mm`（规则 0.25）⇒ **`S6=FAIL 3/17`**。
> 复核的其它结论（R1/R6、config 未改、逐字节一致等）不受影响。见 `AGENTS.md` §工艺下限。

基线快照：`pcb-art\out\baseline-snapshot-20261209-180218\`（内含 `SHA256.txt`）

> **本次复核的两个环境事实（影响所有读数的解释，请先读）**
> 1. **复核期间有别的 agent 在并发跑流水线**：`pcb-art\tools\cache.py run --stage s2_binary`
>    （PID 5092 @20:08:38、PID 50072 @20:10:09、PID 51156 @20:30:49 s3_art、PID 6828 @20:39:22），
>    以及另一个 agent 在跑 `pcb-art\tests\run_tests.py --only ...`（PID 22968 @20:31:08）。
>    所以：(a) `pcb-art\work\` 在我复核期间被重写过；(b) 所有**耗时**读数含 CPU 争用，偏大。
> 2. **有人以错误的 cwd 在跑实验**，在 `pcb-art\pcb-art\` 下造出了镜像树（违反 AGENTS.md §0）。
>    这棵树在我复核期间从 24 文件/34.80 MiB 长到 **60 文件/77.86 MiB**，是 R1 判红的**唯一**原因（见 P1）。

> ### ⚠️ 复核对象在漂移（必须连同版本号读本报告）
>
> 复核期间**另一个 agent 正在改同一批文件**。所以下面每条读数都绑定「我测它时的版本」，
> 不要把它们当成「当前 HEAD 的性质」。我实际观察到的版本变动：
>
> | 文件 | 我测的时候 | 复核结束时 | 变化 |
> |---|---|---|---|
> | `tests/test_modes.py` | 12819 B / mtime **20:00:04**（`_dot_grid` 是 python 双循环） | 13185 B / mtime **20:46:17**（`_dot_grid` 已**向量化**） | 我的 P3 读数对应旧版；新版我已重测（1.3 s / 25 条） |
> | `tools/s1_classify.py` | mtime 20:30:47（`demote_thin_midblue` 已带 `mode=` 参数） | 同（sha256_12 `4BEB87821FA8`） | 我的 D7 读数对应此版 |
> | `config-midblue.json` / `config-midblue-comp.json` | 复核期间新增 | 新增 | 属并发 worker 的 midblue 改进实验，**不在**我的复核对象内 |
>
> **版本钉子（我最后一次刷新探针副本时，20:48:26，repo sha256_12）**：
> `bgmodel.py 07FD44BFC74D` · `modes.py 35CD972FBFF9` · `geo.py 167656C2D166` ·
> `s1_classify.py 4BEB87821FA8` · `test_modes.py 391966863ECB` · `config.json 065797939831`
>
> 影响：**P3（测试耗时）在我复核期间被并发 worker 修掉了**，我保留原始读数并标注「已修」，
> 不把它算进最终判定；**P1（R1 判红）与 P2（假量具）在复核结束时仍然成立，且我已在最终版本上重验**。

---

## 1. 结论

**总评：YELLOW。** 分三条子结论，别把它们混成一句：

| 子结论 | 判定 | 依据（一行） |
|---|---|---|
| **核心声明「默认关闭 ⇒ 基准板读数不变」** | **GREEN** | `config.json` 逐字节未变；`geo.py` 既有 11 函数 AST 全同；真实产物里**没有任何**新路径键 ⇒ 运行时确实走的是历史分支；读数与声称值逐位相符 |
| **仓库闸门（提交前 ①）** | **RED** | `repo_check.py` **exit 1 / checks=5/6 / failed=R1**，三次复跑全红；**「期望 exit 0、GREEN 6/6」这个声称是假的** |
| **量具能失败（AGENTS.md 硬要求）** | **1 条真 / 1 条假** | 打断 `modes._dark_structure` → `1-lineart-mode-detected` 变红（真量具）；打断 `bgmodel.subject_from_bg` 的 `geo.fill_holes` → `11-hole-filled` **仍然绿**（假量具，见 P2） |
| **无伪造产物（铁律③）** | **GREEN** | 全仓库无 `BOM.xlsx`/`PnP.csv`/`Netlist.json`；`board-manifest.json` 仍是 `decorative` + 7 项 `declaredAbsent` |
| **测试套件耗时（P3）** | **复核期间已被并发 worker 修复** | 旧版（mtime 20:00:04）实测 **237.81 s**；新版（mtime 20:46:17，`_dot_grid` 向量化）实测 **41.69 s**（含并发争用），`modes` 单组 **4.94 s**，单独跑 `test_modes.py` **1.3 s / 25 条** |

**为什么不是 GREEN**：`repo_check` 是 AGENTS.md §提交前 的第 ① 条硬闸门，它现在是红的，而任务书声称它是绿的。
**为什么不是 RED**：R1 判红**不可归因于被复核的源码改动**——把 `pcb-art\pcb-art\` 这棵错误 cwd 镜像树排除后，
最大待跟踪文件从 13.33 MiB 降到 **2.19 MiB**（`tests/corpus/04-halftone.png`），R1 就会是绿的（实测见 §3-P1）。

**关键读数（全部我自己实测，出处已括注）**：
- `work/s6_dfm.json` → `verdict: PASS`，**17/17 门 PASS**（`failed:0, not_applicable:0`）；铜 **0.1803** / 开窗 **0.1581** / 丝印 **0.1803** mm（`pcb-art/work/s6_dfm.json`）
- `out/preview/metrics.json` → IoU **board 0.9481 / gold 0.89449 / white 0.77336 / navy 0.80457 / midblue 0.37829**（`pcb-art/out/preview/metrics.json`）
- 板尺寸 **88.4 × 95.975 mm**（`s6_dfm.json.facts.board.bbox_mm` 与 `metrics.json.facts.mm_size` 两处一致）
- `config.json` 与快照 **逐字节相同**：`065797939831782DD579441B37135F5B1B84802BC1BF4926589937590DEF556F`（两处 `Get-FileHash` 一致）
- `fabcheck.js` → **exit 0**；`run_tests.ps1` → **exit 0**（10 组 / 811 条断言）

---

## 2. 逐条检查表

| # | 检查项 | 我跑的命令 | 退出码 | 实测读数（出处） | 判定 |
|---|---|---|---|---|---|
| A1 | 读作业契约 | `read pcb-art/AGENTS.md`（232 行） | — | 三条铁律 / 6 个几何不变量 / 缓存纪律 / 工艺下限 / 提交前 均已读 | ✅ |
| A2 | 读 R6 契约 | `read tests/repo_check.py:548-721` | — | R6 = 用 ast 解析每 stage **传递 import 闭包**，漏一项即红 | ✅ |
| B1 | 仓库自检（第 1 次） | `& $py pcb-art\tests\repo_check.py` | **1** | `REPO_CHECK RED checks=5/6 failed=R1`；files=162；R1 有 **4** 项红，最大 13.33 MiB（`pcb-art/out/exp-midblue/_ws/...`） | ❌ **红** |
| B2 | 仓库自检（收尾，20:50:49） | 同上（重定向到文件后取 `$LASTEXITCODE`，不经管道） | **1** | `RED checks=5/6 failed=R1`；files=**188**；R1 有 **7** 项红；R2/R3/R4/R5/R6 全绿 | ❌ **红** |
| B3 | 测试全绿（旧版，20:15） | `pwsh -NoProfile -File pcb-art\tests\run_tests.ps1` | **0** | `TESTS GREEN 10 组 / 10 组通过 / 0 组跳过 / 0 组失败 · 断言 811 条 · 累计 237.81s`（`modes` 单组 227.57 s） | ✅（旧版，见 P3） |
| B3b | 测试全绿（**当前版**，20:50） | 同上 | **0** | `TESTS GREEN 10 组 / 10 组通过 / 0 组跳过 / 0 组失败 · 断言 811 条 · 累计 41.69s`（`modes` 单组 **4.94 s**；wall 44.5 s） | ✅ **当前版** |
| B4 | 退出码四档没被削弱 | `read tests/run_tests.ps1`（138 行） | — | 0/1/3/2 四档语义完整保留，末尾 `exit $exit` 透传 run_tests.py 的码 | ✅ |
| C1 | s6 门数与判定 | 读 `work/s6_dfm.json`（`gates` 是 **list**，字段名是 `state` 不是 `status`） | — | 17 条 `state` 全 `PASS`；`counts={passed:17,total:17,failed:0,not_applicable:0}` | ✅ |
| C2 | s6 工艺读数 | 同上 `facts` | — | 铜 **0.1803**（43 comps）/ 开窗 **0.1581**（133）/ 丝印 **0.1803**（211）mm；`silk_to_mask_mm` **0.1768**；`edge_copper` **7.2111** / `edge_maskopen` **8.6023**（**⚠ 这两个是像素当毫米的假绿，真值 0.0250 mm；见文首 ⚠**）；挂环壁 **1.025** mm；金最小 **0.0525** mm²、`fragments_below_min:0`；`gap_copper` **43→43、bridged 0** | ✅（除 ⚠ 两值） |
| C3 | IoU 五项 | 读 `out/preview/metrics.json` | — | board **0.9481** / gold **0.89449** / white **0.77336** / navy **0.80457** / midblue **0.37829** | ✅ |
| C4 | 板尺寸 | `s6_dfm.json` + `metrics.json` | — | **88.4 × 95.975 mm**（两处一致） | ✅ |
| C5 | fabcheck | `node D:\dsh\ws\pcb-auto\scripts\fabcheck.js D:\dsh\ws\pcb-art\out` | **0** | `boardManifest.boardClass=decorative`，`declaredAbsent` 7 项齐全 | ✅ |
| C6 | **config 未改阈值** | `Get-FileHash` 当前 vs 快照 | — | `065797939831782DD579441B37135F5B1B84802BC1BF4926589937590DEF556F` **两处相同**；另 6 个 `config-*.json` 也全部 `SAME` | ✅ **最关键一条通过** |
| C7 | `geo.py` 既有函数未改 | 自写 `_tmp/review-probe/ast_diff.py`（ast 逐 `FunctionDef` 比对 `ast.dump()`） | 0 | snapshot defs 28 → current 35：**ADDED 7 / REMOVED 0 / CHANGED 0**；新增仅 `disc_mask/disc_dilate/disc_erode/disc_open/disc_close/winding_sign/winding_restore`；**11 个点名既有函数逐个 `identical (ast.dump byte-equal)`**；新增 def 全部在最后一个旧 def（`round_trip_iou` L849）之后 ⇒ **纯 EOF 追加，无插入** | ✅ |
| C8 | `cache.py` 改动面 | 同上 ast diff | 0 | 只有 `@STAGES` 变了，**无任何函数体变化** | ✅ |
| C9 | R6 覆盖率（声称修了延迟 import 洞） | `repo_check.py` R6 段 | 0 | `6/6 个 stage 的 code_deps 覆盖了各自的 import 闭包`；`s1_classify: 覆盖 4 个模块（bgmodel, geo, modes, s1_classify）`、`s2_binary: 覆盖 5 个模块（bgmodel, geo, modes, s2_binary, specks）` | ✅ 与 AGENTS.md 点名的三处延迟 import 洞对上 |
| D1 | **基准图不许判成 lineart/halftone** | `_tmp/review-probe/probe_real.py` | 0 | `source.jpg → fullcolor`、`work/s1_rgb.png → fullcolor`；对照 `02-lineart→lineart`、`03-saturated→flat`、`04-halftone→halftone` | ✅ **重点项通过** |
| D2 | palette 真实图 | 同上 | 0 | `SELFTEST=PASS (16 checks, 0 failed)`；`source.jpg` k=6 / classify 得 4 个类（1,685,766 + 247,590 + 228,761 + 92,123 px） | ✅ |
| D3 | silhouette 真实图 | 同上 | 0 | `source.jpg` subject share **0.2705**、`s1_rgb.png` **0.6063**（旧 near-white 模型） | ✅ |
| D4 | specks 真实输入 | 同上（`work/s1_classmap.npy` 3952×3536 + `s2_masks.npz['board']`） | 0 | `merge_specks → replaced 0`、`holes_pre_existing 429301`、`holes_created 0` | ✅（见 P8 观察） |
| D5 | smoothbuf 真实输入 | 同上（真实 board mask，40 px/mm） | 0 | `solve_buffer_radius → r_mm 0.06, iou 0.99999, n_rings 2`，**耗时 164.49 s** | ✅（见 P7 观察） |
| D6 | metrics 对现有产物采集 | `metrics.main(--baseline out --candidate out --work-* work ...)` | 0 | `iou.board=0.94810 dfm=PASS 17/17 loss=0.17007 missing=0`；`COMPARE verdict=unchanged regressions=0 improvements=0` | ✅ **工具独立复现了 0.9481 与 17/17** |
| D7 | 「默认关闭」代码层 | `read s1_classify.py:550-614`、`read s2_binary.py:336-411` | — | s1：`midblueThinDemote` 真值才跑、`imageMode=="auto"` 才跑（默认 `"off"`）；s2：`imageMode=="auto" and img_mode is not None` 双条件、`speck_policy!="off"` 才跑；两条新路径都有异常回退到历史 `body_mask` | ✅ |
| D8 | 「默认关闭」运行时证据 | 读真实产物键 | — | `s1_meta.json` **无** `image_mode` / `thin_midblue_to_navy_px`；`s2_report.json` **无** `speck_merge`、`body` **无** `mode` 键 ⇒ **运行时确实走了历史分支** | ✅ **最强证据** |
| E1 | 反证 ①（任务书建议的那条） | 见 §4 | 0 | 去掉 `geo.fill_holes` → `11-hole-filled`/`11-single-piece` **仍然 ok** | ❌ **假量具（P2）** |
| E2 | 反证 ② | 见 §4 | 1 | `_dark_structure` 换成「内切半径中位数」→ `1-lineart-mode-detected` **FAIL（mode=fullcolor）**，driver exit **1** | ✅ **真量具** |
| F1 | 伪造产物扫描 | `Get-ChildItem -Recurse -Include BOM.xlsx,PnP.csv,Netlist.json,*.kicad_pcb,TestPoints*` | — | **none found** | ✅ |
| F2 | gerber 层内容 | `Get-ChildItem out\gerber` | — | 恰好 10 个：`gtl/gbl/gto/gbo/gts/gbs/gtp/gbp/gko` + `art-npth.drl`（76 B 空钻孔）；`gtp` 183 B / `gbp` 184 B 是**合法空层** | ✅ |
| F3 | board-manifest 未被改成「宣称有产物」 | `Get-Content out\board-manifest.json` | — | 仍是 `{"schemaVersion":1,"boardClass":"decorative","declaredAbsent":[7 项],"rationale":...}` | ✅ |
| F4 | git 可用性（任务书说「无 .git」） | `git -C pcb-art rev-parse --show-toplevel` | 0 | **`pcb-art/.git` 存在**，git 2.55.0，仅 1 个 commit `4a0cfce` ⇒ 任务书「git 不可用」不成立（见 P5） | ⚠️ |

---

## 3. 发现问题

### P1 —— 【高】`repo_check` 是红的，任务书「exit 0 / GREEN 6/6」的声称不成立

**证据**（三次复跑，全部 exit 1）：
```
第 1 次（复核前段）  REPO_CHECK RED checks=5/6 failed=R1   files=162  R1 红 4 项
第 2 次（20:41:59）  REPO_CHECK RED checks=5/6 failed=R1   files 数未截取；同刻归因脚本测得 >5MiB 文件 3 个
第 3 次（20:42:30）  REPO_CHECK RED checks=5/6 failed=R1   files=187  R1 红 7 项
```
（R1 的红项数从 4 → 3 → 7 变化，不是闸门抖动，是并发实验目录在**持续新增**大文件；见下方根因。）
R1 报的具体文件（第 1 次原文）：
```
✗ pcb-art/out/exp-midblue/_ws/pcb-art/out/_cache/s1_classify/61e33087915516a0/files/pcb-art/work/s1_classmap.npy  13.33 MiB > 5 MiB
✗ pcb-art/out/exp-midblue/_ws/pcb-art/out/_cache/s1_classify/61e33087915516a0/files/pcb-art/work/s1_rgb.png      7.21 MiB > 5 MiB
✗ pcb-art/out/exp-midblue/_ws/pcb-art/work/s1_classmap.npy                                                       13.33 MiB > 5 MiB
✗ pcb-art/out/exp-midblue/_ws/pcb-art/work/s1_rgb.png                                                            7.21 MiB > 5 MiB
```

**根因（已定量归因）**：全部超限文件都在 **`pcb-art\pcb-art\`** 这棵「重复仓库名」镜像树里 —— 即
**以 `cwd = pcb-art\` 跑 stage 的产物**，正是 AGENTS.md §0 警告的失败模式
（`cwd = D:\dsh\ws\pcb-art ⇒ 会去找 pcb-art\pcb-art\work`）。
实测归因（`git ls-files --cached --others --exclude-standard` 逐文件取 size）：

| 口径 | 待跟踪文件 | 最大文件 | R1 |
|---|---|---|---|
| 现状（含镜像树） | 187 | **13.33 MiB** `pcb-art/out/exp-mbcomp/_ws/.../s1_classmap.npy` | **红** |
| 排除 `pcb-art/` 前缀（= 镜像树 60 文件 / 77.86 MiB） | 127 | **2.19 MiB** `tests/corpus/04-halftone.png` | **绿** |

**为什么这是高优先级**：`repo_check` 是 AGENTS.md §提交前 的第 ① 条；`?? pcb-art/` 在 `git status` 里是
**未跟踪目录**，`git add .` 会把 77.86 MiB 一次性加进去 —— 这正是 R1 存在的目的。
**不是被复核源码的错**：`git diff HEAD --stat` 只有 `run.ps1 (+37)` 与 `tests/run_tests.py (+1)`，
镜像树是**运行期 cwd 错误**产生的，不是提交内容。但它在我复核期间从 24→60 文件持续增长，
说明**还有进程在继续以错误 cwd 跑**。

**建议（属主需做，我无权写）**：删 `pcb-art\pcb-art\`；跑 stage 一律 `cwd = D:\dsh\ws`（或按
`out/CORPUS-REPORT.md` §1 的「镜像 root」正规做法，且镜像 root 建在 `out\` 下并进 `.gitignore`）；
把 `exp-*` 实验产物统一落到已被忽略的路径。

---

### P2 —— 【中】`test_modes.py::test_subject_fills_holes` 是**假量具**：删掉 `geo.fill_holes` 它不红

**任务书 §E 建议的反证（原话：「把 `bgmodel.subject_from_bg` 里的 `geo.fill_holes` 去掉 →
`test_modes.py` 的 `11-hole-filled` 应当变红」）实测不成立。**

| 步骤 | 命令 | 结果 |
|---|---|---|
| 对照组（干净副本） | `drive.py test_lineart_frame_stripped test_subject_fills_holes` | `DRIVER RESULT 6/6 ok`，exit **0** |
| 改坏（删 `fill_holes`，patch 已确认生效） | 同上 | `11-hole-filled subj[100,100]=1` **仍然 ok**；`DRIVER RESULT 6/6 ok`，exit **0** ❌ |
| 复原（sha256_12 `07FD44BFC74D` 与仓库一致） | 同上 | `6/6 ok`，exit **0** |

**证明 patch 确实生效、且 `fill_holes` 确实有承重**（同一进程内对照）：
```
imported from: _tmp\review-probe\ws\tools\bgmodel.py   patched? True
with broken (no fill_holes): subj[100,100] = 0     <- 洞留下了
with clean  (fill_holes):    subj[100,100] = 1     <- 洞被回填
```
**根因（为什么这条用例看不见）**：用例的 fixture 先过 `bgmodel.border_connected_background`，
而**非贴边连通**的内部白洞根本不会被标成背景：
```
test-11 fixture: bg_mask[100,100] = 0   (0 => 进 subject_from_bg 之前就已经是前景)
```
于是 `subj = (bg==0)` 天生就在洞里是 1，`fill_holes` 在这条 fixture 上是 **no-op**。

**判定**：按 AGENTS.md「量具要能失败 / 测不出失败的断言不算证据」，`11-hole-filled` +
`11-single-piece` 两条断言**不能钉住它们声称钉住的性质**（函数 docstring 写「孔洞回填是必须的」）。
**不是产品缺陷**（`fill_holes` 对「bg_mask 里存在内部背景区」的输入是承重的，已实测 0 vs 1），
**是测试缺陷**：要补一条 fixture，其中 `bg_mask` 带内部背景区（或直接单测 `subject_from_bg` 的该契约）。

---

### P3 —— 【已修·保留作证】旧版新测试把套件从「约 12 s」拖到 **237.81 s**；当前版已降到 41.69 s

> **状态更新**：并发 worker 在我复核期间把 `_dot_grid` 向量化了（`test_modes.py` mtime
> 20:00:04 → **20:46:17**），其新 docstring 自己写明「早期版本用 python 双循环逐点画圆，
> 1200×1200 的夹具本身就要 700+ 秒」。我在**当前版**上重测：`test_modes.py` 单独 **1.3 s / 25 条**，
> 全套 **41.69 s**。**本条不再构成缺陷**，但保留原始读数与根因，因为它是「夹具慢 ≠ 被测代码慢」
> 这个坑的物证。

| 项 | 旧版读数（20:15） | 当前版读数（20:50） | 出处 |
|---|---|---|---|
| 全套 10 组累计 | **237.81 s** | **41.69 s** | `run_tests.ps1` 输出 |
| 其中 `modes` 一组 | **227.57 s**（占 227.57/237.81 = **95.7%**） | **4.94 s** | 同上 |
| 单独跑 `test_modes.py` | — | **1.3 s**（25/25 PASS，exit 0） | 直接跑 `python pcb-art\tests\test_modes.py` |
| 其余 9 组合计 | 10.24 s | 36.75 s | 同上 |
| AGENTS.md 声称 | 「9 组 / 786 条断言 / **约 12 s**」 | 仍写 12 s（见 P4） | `pcb-art/AGENTS.md:167` |
| `run_tests.ps1` 自称目标 | 「clone 下来**一分钟内**」 | 已回到一分钟内 | `pcb-art/tests/run_tests.ps1:29` |

**旧版的根因（已定量拆分，不是模糊判断）**：`tests/test_modes.py::_dot_grid(1200,1200,12,1.5)`
这个 **fixture 生成器**本身：
```
_dot_grid(1200,1200,12,1.5)  =   211.75 s     <- 99 x 99 = 9801 次迭代 x 1,440,000 px = 1.41e10 元素运算
detect_image_mode(that img)  =     0.37 s     <- 被测代码只占 0.37/(211.75+0.37) = 0.2%
fixture share of the pair    = 99.8%
```
`test_detection_is_fast` 断言的是 `detect_image_mode < 5 s`（旧版实测 0.37 s、当前版 0.35 s，
**两种版本都通过**），但它为造那张 1200×1200 网点图付了 211.75 s ——
**成本记在被测代码账上，收益却是 fixture 的**。修法（并发 worker 采用的）与我的建议一致：
把逐点画圆改成向量化距离场，复杂度从 O(dots·H·W) 降到 O(H·W)。
⚠ 41.69 s 仍在**有并发负载**时测得（同刻另有 agent 在跑 stage），无负载应更低；
旧版 237.81 s 同样含争用，但 95.7% 与 99.8% 这两个**占比**与争用无关。

---

### P4 —— 【低】AGENTS.md 的数字与组数已过时（文档漂移）

- `pcb-art/AGENTS.md:167`：「9 组 / 786 条断言 / 约 12 s」→ 实测 **10 组 / 811 条 / 237.81 s**。
- `pcb-art/AGENTS.md:176-177`：组清单 `invariants / cache / palette / metrics / silhouette / smoothbuf / specks / geo / gerber`
  **漏了 `modes`**（`tests/run_tests.py` 的 `SUITES` 已加）。
- AGENTS.md 是「给下一个模型读的硬约束」，其数字失真的代价是下一个人按错误预算做决策。

### P5 —— 【低】任务书的事实错误：**git 可用**

任务书 §F 写「`git` 不可用（本工作区无 `.git`），改用文件哈希」。实测 `pcb-art/.git` 存在
（git 2.55.0，`rev-parse --show-toplevel` 正常，仅 1 个 commit `4a0cfce`）。
我因此**同时**用了 git diff 与快照哈希两条独立路径（结论一致）。这条不影响判定，但说明任务书的
前提有一处不成立；若照它只做哈希比对，会丢掉「`run.ps1` 与 `tests/run_tests.py` 有未提交改动」这个事实。

### P6 —— 【观察】`palette.py` 不是「新增模块」，而是一次**非纯追加**重构

任务书列「新增 5 个模块」实际列了 7 个，且 `palette.py` 在快照里**已存在**（23258 B → 现 40668 B）。
AST 比对：**ADDED 9**（`classify_anchored/lab_anchors/merge_close_clusters/nearest_anchor_class/rgb_to_lab/_centers_bgr_to_lab/_kmeanspp_init/_lloyd/@KMEANS_MAX_SAMPLES`）、
**REMOVED 1**（`_l_quantile_centers`）、**CHANGED 2**（`kmeans_lab`、`selftest`）。
- **不影响基准板**：`palette` 只被 `tests/eval_palette.py` 与 `tests/test_palette.py` import，
  **不在任何 stage 的 import 闭包里**（R6 输出 6 个 stage 均未覆盖 `palette.py` 可佐证）。
- 被删的 `_l_quantile_centers` 已无任何引用（grep 全 `tools/` + `tests/` 为 0 命中）；`eval_palette` 可正常 import。
- 但它是**默认关闭叙事之外**的一次真实行为重构，任务书未提及，属「声称与事实的偏差」。

### P7 —— 【观察】`smoothbuf.solve_buffer_radius` 在真实板 mask 上 **164.49 s**

真实输入 `work/s2_masks.npz['board']`（3952×3536, 40 px/mm）。它不在默认流水线路径上（默认关闭），
所以**对基准板零影响**；但一旦启用，单次求解 164 s 会让全链从 16 分钟再显著变长。建议作者确认是否可降采样求解。

### P8 —— 【观察】`specks.merge_specks` 在真实板上报 `holes_pre_existing: 429301`

同一调用 `replaced 0`、`holes_created 0`。`holes_pre_existing` 的单位/口径未在该模块 docstring 说明，
429301 这个量级（占整幅 work 图 3952×3536 = **13,974,272 px** 的 **3.07%**）值得作者确认是「板内既有镂空」
还是「bg 模型留下的孔」。
**不构成判定问题**（默认关闭 + s6 `gko.one_piece` 仍 PASS）。

### P9 —— 【观察】`04-halftone` 上 `bgmodel` 的 `subj_share = 1.0000`

实测（`probe_real.py`）：`04-halftone.png → bg=0.3314, subj=1.0000`，即背景模型把**整幅**判成主体。
这与 `s2_binary.py:367-374` 的 `is_full_bleed` 兜底分支设计一致（「满幅背景 = 图上没有可分辨的板形」），
属**已知且被显式记录**的状态，不是静默错误；但它意味着半调图不能靠 bgmodel 得到板形，
只能靠 `halftone_feasibility` 判「不可直接做」。记录在此以免下一个人误读成缺陷。

---

## 4. 反证记录（E 段：改坏 → 变红 → 复原 → 变绿）

**做法**：`Copy-Item` 出 `_tmp/review-probe/ws/`（tools + tests + config + source.jpg，4.23 MiB / 90 文件），
在**副本**里改，**仓库文件一字未动**（复核对仓库始终只读）。驱动器 `_tmp/review-probe/drive.py`
调用副本里 `tests/test_modes.py` 的**真实测试函数**，复用其 `check()`/`RESULTS` 计账；
文件级退出码由同文件 `main()`（L270-280：`n_ok == n_all ? 0 : 1`）决定。

### 4.1 反证 ①（任务书建议的那条）—— **失败：改坏了也不红**（= P2）

```
[E0 对照]  DRIVER RESULT 6/6 ok                        exit 0
[E1 改坏]  tools/bgmodel.py  return geo.fill_holes(subj).astype(np.uint8)
                        ->   return subj.astype(np.uint8)   # BROKEN-BY-REVIEW
           patched L145  (sha256_12 C5CDDA3AC80E)
           DRIVER RESULT 6/6 ok    <-- 11-hole-filled 仍 ok  exit 0   ❌ 量具不红
[E2 复原]  bgmodel sha256_12 = 07FD44BFC74D  == 仓库同值
           DRIVER RESULT 2/2 ok                        exit 0
```
**为什么**（决定性证据，同一进程内 broken vs clean 对照）：
```
with broken (no fill_holes): subj[100,100] = 0
with clean  (fill_holes):    subj[100,100] = 1
test-11 fixture: bg_mask[100,100] = 0    <- 内部洞在进 subject_from_bg 前就已是前景
```
⇒ `fill_holes` 是承重的，但**这条 fixture 造不出它的差别**。

### 4.2 反证 ② —— **成功：改坏就红，复原就绿**

改法（复现 docstring 里点名的那把「错尺子」：逐连通域最大内切半径中位数）：
```
tools/modes.py::_dark_structure
-   sk = geo.skeleton(dark); sk_len = float(sk.sum())
-   mean_w = float(dark.sum()) / sk_len if sk_len > 0 else 0.0
+   dt = geo.edt(dark)
+   maxr = np.zeros(n + 1, np.float64)
+   np.maximum.at(maxr, flat, dt.ravel().astype(np.float64))
+   mean_w = float(np.median(maxr[1:])) * 2.0   # BROKEN-BY-REVIEW
```
```
[E3 改坏]  patched L104
           FAIL 1-lineart-mode-detected  mode=fullcolor      <-- 期望 lineart，实得 fullcolor
           ok   1-frame-stripped / 1-silhouette-not-whole-frame / 1-square-kept / 5-halftone-mode
           DRIVER RESULT 4/5 ok    RED: 1-lineart-mode-detected      exit 1   ✅ 量具变红
[E4 复原]  modes sha256_12 = 35CD972FBFF9  == 仓库同值
           DRIVER RESULT 6/6 ok                                      exit 0   ✅ 恢复绿
```
数值自洽：该 fixture 的暗成分 = 「3 px 细框」+「40×40 实心块」，正确尺子给
`area/skeleton ≈ 4.3 px`（≤ 8 ⇒ lineart）；错尺子给 `median([3,40]) = 21.5 px`
（> 8 且 `stroke_frac = 21.5/240 = 0.0896 > 0.010` ⇒ 掉出 lineart 分支 ⇒ fullcolor）。
**结论**：`1-lineart-mode-detected` 是**真量具**，能区分两把尺子。

### 4.3 反证小结

| 反证 | 改坏的函数 | 期望变红的断言 | 实测 | 判定 |
|---|---|---|---|---|
| ①（任务书建议） | `bgmodel.subject_from_bg` 去 `fill_holes` | `11-hole-filled` | **仍绿** | ❌ 假量具（P2） |
| ②（我另选） | `modes._dark_structure` 换错尺子 | `1-lineart-mode-detected` | **变红 exit 1**，复原后 exit 0 | ✅ 真量具 |

**未做**：没有在改坏副本上跑完整 `test_modes.py` 拿「文件级 exit=1」。
原因：该文件在改坏版上因 `_dot_grid` 的 211.75 s + 并发争用超过 20 分钟仍未结束（日志空 = stdout 缓冲），
我主动终止。**已有证据等价且更精确**：①driver 逐断言给出 `RED: 1-lineart-mode-detected` 且 exit 1；
②文件级码由 `main()` 的 10 行逻辑直接决定（`n_ok != n_all → 1`），已读源码确认（`tests/test_modes.py:270-280`）。

---

## 5. 没能验证的部分（诚实清单，不许假装覆盖）

1. **没有重跑 `run.ps1` 全链（16 分钟）**，所以**没有独立重新生成基准板**。
   我验证的是「现有产物读数 + 代码路径 + 缓存依赖表」三者一致，而不是「重新跑一遍得到同样读数」。
   现有产物的 mtime 为：`s6_dfm.json 20:02:11`、`s3_geo.json 19:59:04`、`preview/metrics.json 19:57:07`
   —— **都早于我的复核开始时间 20:09**，且复核期间未被改动（收尾复查 mtime 不变）。
   期间并发的 s1/s2 重跑（20:08 / 20:17）没有改动 s3/s6/preview 产物。
2. **没有验证「CACHE=HIT/MISS」**。要验证缓存语义必须跑 stage，而跑 stage 会写 `pcb-art\work\`，
   超出我的只读复核边界。R6 只证明了**依赖表覆盖 import 闭包**（静态），不等于运行时确实失效正确。
3. **没有验证 4 张语料配置（`config-corpus-0*.json`）的读数不变**，只验证了基准板 `config.json`。
   语料图只用来做 `detect_image_mode` 的判别对照（D1）。
4. **没有拿到 R1 的「绿」实测**。镜像树属另一个 agent 的在写产物，且不在我的写范围
   （我只有 `pcb-art/out/REVIEW.md` 与 `_tmp/review-probe` 的写权）。绿是**反证式**结论
   （排除镜像树后最大文件 2.19 MiB < 5 MiB），不是实测的 `checks=6/6`。
5. **耗时读数含 CPU 争用**。复核期间有 ≥4 个并发 python 进程（含另一个 agent 的 `run_tests.py`），
   所以 237.81 s / 227.57 s / 211.75 s / 164.49 s 的**绝对值偏大**；可用的稳定结论是
   「`modes` 占 95.7%」与「fixture 占该用例 99.8%」这类**占比**。
6. **没有验证 `demote_thin_midblue()` 打开后的行为**（`midblueThinDemote: true`）。
   任务书只要求验证「默认关闭零回归」，打开后的正确性属另一条待验证路径。
   同理 `imageMode: "auto"`、`specks.policy != "off"` 三条新路径**都只验证了「关着的时候不生效」**。
7. **没有验证 midblue IoU 0.37829 的改进方案**（`config-midblue.json` / `exp-midblue` / `exp-mbcomp`
   是并发 worker 的在进行为，不是我这一片复核的对象；我也没有参与其产物）。

---

## 6. 给 Lead 的决策点

1. **`repo_check` 的 RED 要不要拦发布？** 它是 AGENTS.md §提交前 第 ① 条。我的判定：
   **拦**，但归因是「错误 cwd 的镜像树」而非源码改动 —— 清掉 `pcb-art\pcb-art\` 后应立刻回 6/6（反证已给）。
   **注意它在我复核期间还在长（24→60 文件）**，说明还有进程在错误 cwd 下跑，需要先停掉再清。
2. **任务书「REPO_CHECK GREEN checks=6/6 / exit 0」这句声称必须撤回或改写**（三次实测均 exit 1）。
3. **P2 的假量具要不要修？** 我倾向修：AGENTS.md 把「量具要能失败」写成硬要求，
   而这条是**任务书自己指定的反证**，结果不成立。修法已给（补一条 `bg_mask` 带内部背景区的 fixture）。
4. **P3 的 237.81 s 要不要在合并前修？** 它直接违反 `run_tests.ps1:29` 的「一分钟」自述目标，
   且根因是 3 行可改的 fixture 生成器（改法已给）。
