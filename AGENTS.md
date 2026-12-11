# AGENTS.md · 给在这里干活的 AI 的作业契约

> 这份文件是给**在你之后进来的模型**读的。不是介绍，是硬约束。
> 如果你只读一段，读「三条铁律」。

本站环境事实（不要重新猜）：

```
WS 根        D:\dsh\ws            ← 所有命令的 cwd 必须是这里，不是 pcb-art\（见 §0）
项目         D:\dsh\ws\pcb-art
Python       C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
             3.12.14 / numpy 2.3.5 / Pillow 12.3.0 / **没有 scipy、opencv、skimage、shapely**
shell        pwsh（PowerShell 7）
```

**出处的可读性**：本文件大量引用 `out/_probe/…` 与 `out/_cache/…` 下的日志与报告 —— 那两个目录被
`.gitignore` 排除（`out/_probe/` 是一次性探针、`out/_cache/` 是 108 MB 缓存），**新 clone 里看不到**。
这类引用是「本机证据」：要在本机重跑才能核对。入库可直接打开的出处是 `out/_fullrun.log`、`out/*.md`、
`docs/*.md` 与 `work/s6_dfm.json`（`work/` 也不入库，但它由 `run.ps1` 重出）。

## §0 六个 stage 的路径是相对 `pcb-art\` 硬编码的

`s1_classify.py` 等六段写的是 `pcb-art/work/...`、`pcb-art/out/gerber/...`。所以：

- **cwd = `D:\dsh\ws`**（`run.ps1:128` 的 `Set-Location $root` 就是做这件事）；
- cwd = `D:\dsh\ws\pcb-art` ⇒ 会去找 `pcb-art\pcb-art\work`，**不存在**；
- cwd = 别处 ⇒ 会读写**默认基准板**的 work/gerber，把别的图的结果当自己的。

要单独重跑某一段（例如只重跑非基准板的 s6），按 `out/CORPUS-REPORT.md` §1 的「镜像 root」做：
造一个目录，让它的 `pcb-art\work` 与 `pcb-art\out\gerber` 指向该图产物，再把 cwd 放进去。
**不要**直接把 `--config` 换成语料配置就在 `D:\dsh\ws` 下跑 s6 —— 那会用基准板的 Gerber 量语料配置的阈值。

---

## 三条铁律

### ① 未知 ≠ 通过

**崩溃 / 没量到 ≠ 不合格，也 ≠ 合格。** 三态是落地方式：

- `tools/s6_dfm.py` 的 gate 状态是 **`PASS` / `FAIL` / `DECLARED-ABSENT`**（日志打印 `n/a`）。
  `DECLARED-ABSENT` **留在分母里**（`counts.total` 仍算它），**永不计入 `passed`**；
  有 `n/a` 时汇总行**永远不会**打印「17/17」（`out/CORPUS-REPORT.md` §10.3）。
- 退出码三档且不许混用：**`0` 全部适用门通过 / `1` 有门判红 / `2` 没量成**（`tools/s6_dfm.py`
  文件头 docstring）。`2` 必须同时写 `{"verdict":"UNMEASURED","measured":false,"error":...}`。
- 实测过的反例：`02/03/04` 三张图曾因 `s3_geo.json` 里 `"lanyard": null` 在**修前那版** `s6_dfm.py:145`
  （快照 `out/_probe/lanyard/s6_dfm.py.orig`）崩，
  `AttributeError: 'NoneType' object has no attribute 'get'`，**退出码是 1 而且不写 `s6_dfm.json`**
  —— 于是「未知」既没有文档、也没有独立退出码，从 `run.ps1` 视角与「不合格」完全不可区分。
  修复前后证据：`out/_probe/lanyard/REPORT.md` §2。
- `dict.get(k, default)` **只在键缺失时**用默认值；本流水线写的是 `"lanyard": None`（键总在）。
  读 JSON 时先判 `is None`，别指望默认值兜底。

### ② 不存在的东西必须在结论上可见

- 空层、缺挂环、跳过的门，**都要显式记，`n/a` 永不计入通过**。
- 现状里还有一处已知的「缺失不可见」：s6 的 gate 表按可用层裁剪 —— `02-lineart` 的 GTL/GTS 空 ⇒
  只跑 **13** 门，`04-halftone` 的 GTS 空 ⇒ 只跑 **15** 门（`out/CORPUS-REPORT.md` §5.2、§10.5）。
  引用这些分数**必须带分母**（`3/13` 不能写成 `3/17`）。
- 「这张图没有挂环」是一条**合法状态**，但它有两种，长得必须不一样：
  | 情形 | 判定 | `s6_dfm.json.lanyard.status` |
  |---|---|---|
  | config 显式声明 `lanyard.enabled=false` 且 GKO 确实没内孔 | `DECLARED-ABSENT`（不计通过、不计失败） | `declared-absent` |
  | 没声明、几何里 `lanyard` 为 `null`/缺键 | **`FAIL`**（缺孔且未声明不需要） | `absent-undeclared` |
  | 几何里有环 | 照旧量 | `measured` |
  「声明」**只认 config**，不认 `s2_report.json` 的 `"enabled": false` —— 那是**测量结果**
  （「我没找到闭合环」），不是意图。把测量当声明，这道门就变成恒真（`out/CORPUS-REPORT.md` §10.2）。

### ③ 不许伪造产物换通过

- **禁止**造 `BOM.xlsx` / `PnP.csv` / `Netlist.json` / `TestPoints` / 假 `Board.pdf` 让一块
  **0 器件装饰板**「看起来能贴片」。`docs/FABCHECK_NOTE.md` 把这条写成了口径：那些阻断全部源自
  「本板 0 器件」这个**正确的物理状态**。
- 正确做法是**声明**，不是伪造：`out/board-manifest.json` 用
  `{"boardClass":"decorative","declaredAbsent":["bom","pnp","netlist","board_pdf","testpoints","drill","steel_paste"],"rationale":...}`
  让 `pcb-auto/scripts/fabcheck.js` 抑制这七项。实测效果：该目录从「7 条阻断、整体退 1」
  变成「**0 阻断 / 1 警告 / 12 说明、退 0**」，警告是 `run.missing`（缺 `_run.json`，
  我们不是 pcb-auto 的流水线产物），**没有任何产物被伪造**（`docs/IMAGE2PCB.md` §6 末段）。
- 同理：不许把 `GTP/GBP`（钢网层）写成有内容；空层是「本板无器件」的字面事实，所以
  `s4_emit.py` 显式写**合法空 Gerber**（`s4_emit.py` 文件头注释）。
- 不许为了让门变绿去改阈值 —— 见 §5。

---

## 改代码前必须知道的 6 个几何不变量

全部由 `tests/test_invariants.py` 钉住（6/6，退出码即判据）。每个用例都先构造「错实现会照单全收」
的输入，再断言正确规则，**并断言错的那条规则在该输入上确实会失败** —— 测不出失败的断言不算证据。
实跑读数（2026-12-09，本机）：

| # | 不变量 | 判据 | 踩坑物证 |
|---|---|---|---|
| 1 | **Taubin 平滑必须在 `simplify` 之前** | `taubin→simplify` IoU **0.9656**；顺序反过来 **0.1100**（同一条 5 px 细线） | `tests/test_invariants.py::test_taubin_must_precede_simplify` 实跑；`tools/geo.py:768` 注释写明 Taubin 的反向位移「对 4px 宽的金线是致命的（越磨越细直到断）」；`tools/smoothbuf.py:19-21` 记参考仓库 4 pass 吃掉 5–7 mm 底边 ⇒ 板框内缩、铜露框外 |
| 2 | **Chaikin 有害**（Taubin 之后再加） | `chaikin=0` IoU 0.9656 vs `chaikin=1` IoU **0.9531** | 同上 `::test_chaikin_after_taubin_loses_accuracy`；`geo.py:821` 注释：Taubin 已把 90° 转角压到 ~1% |
| 3 | **`widen_to_min_width` 必须按骨架局部宽度** | 200×300 图上一个 2 px 细颈：连通域最大内切半径 **60.0 px**（会判「不用补」），骨架局部半宽 **1.0 px** ⇒ 补到 4.0 px（+308 px） | `::test_widen_uses_skeleton_local_width`；真实版：`out/DUAL-DELIVERY.md` §②，旧逻辑用「最细 1% 分位」把 `_need` 恒定成 1.54 px ⇒ **每次运行无条件把全部铜加粗 0.1155 mm**，补宽量 +322,922 px → 修后 +1,709 px |
| 4 | **量具分辨率 ≥ 设计栅格** | 1 px 细颈在设计栅格下 **1** 个连通域；同一 mm 几何在**半栅格**下 **2** 个（假断开） | `::test_measure_gauge_must_match_design_grid`；`out/report.md` §4-4：20 vs 40 px/mm 表现为「4 处间距不足」怎么调都不消失 |
| 5 | **优化侧与审计侧必须是同一把尺** | s3 曾自报 `GTS width 0.2915 mm`（全层 EDT 中位数），s6 从 Gerber 回读 `0.1118 mm`（逐连通域最窄），**分离 10.2×** | `out/_probe/dfm-fix/REPORT.md` §1.2/§1.3（反证脚本 `proof_two_rulers.py`：中位数尺 1.0250 mm PASS vs 逐连通域尺 0.1000 mm FAIL）；修法 = `geo.narrowest_per_component` 成为**唯一一份量具**，s3/s6 都调它，修后两侧同为 **0.1581 mm**（同文 §2.1、§3.2） |
| 6 | **`geo.dilate` 半径 <1 px 是空操作** | `dilate(mask, 0.5) == mask`；**100 次 0.4 px 膨胀一个像素都没变**；`dilate(mask,1.0)` 增 80 px；`on_subpixel="raise"` 会抛 `ValueError` | `::test_dilate_subpixel_is_noop_and_can_raise`；真实后果：s3 的补宽循环 `_need` 常落在 `(0.05, 1.0)` 区间 ⇒ **循环白转 6 次、以为补了其实没补**（`docs/IMAGE2PCB.md` §5.1） |

附带第 7 条（也在同一个测试文件里）：**水印/连通域判定必须在原图分辨率做，再投影回去**。截图里
水印与鞋之间有一线黑缝（源分辨率 2 个连通域），放大到 40 px/mm 后双线性插值把缝填平（变成 1 个），
水印就进了铜层和板框。实跑：源分辨率 2 comps / resize 往返 1 comp / **label 在原图再投影 2 comps**。

---

## 缓存纪律（最容易静默出错的一条）

`tools/cache.py` 的 `STAGES[...].code_deps` 声明「哪些源码字节定义了这个 stage 的函数」。
**改任何一个被 import 的模块，必须同步更新对应的 `code_deps`**，否则不是报错，而是**静默命中陈旧产物**
（旧的三段结果 + 新的源码，谁都不红）。

历史上真实漏过三处，**全部是同一类：函数内延迟 import**（顶层 `grep '^import'` 一个都看不到）：

| 漏的 | 后果 | 现在的登记 |
|---|---|---|
| `s3_art` 漏 `gerber.py` | 2026-12-09 起 s3 的成品多边形改用 `gerber.rasterize` 复核（PIL 与它差半个像素，会把 0.1118 mm 读成 0.050 mm）；不登记则改 `gerber.py` 后 s3 静默命中陈旧 `s3_geo.json` | `cache.py:110-111` |
| `s5_preview` 漏 `gerber.py` | s5 用 `gerber.rasterize` 从 Gerber 回读渲染；不登记则改 `gerber.py` 后静默命中陈旧 preview。**潜伏型**：不报错、不红闸门 | `cache.py:134` |
| `s1_classify` / `s2_binary` 漏 `modes` / `bgmodel` / `specks` | 三者都是函数内延迟 import（`s1_classify.py:544`、`s2_binary.py:352-353`、`399`）；启用 `imageMode: "auto"` 或碎片并回后，改它们不失效 | `cache.py:77-78`、`93-95` |

反过来的错误也犯过并已纠正：`s5_preview` 曾**多列** `geo.py`，而 s5 里一个 `geo` 引用都没有
（ast + grep 双向确认）。**多列不会产生陈旧缓存，但会让「表 == 事实」这个前提失效，
下一次真漏项就没人信表了** —— 依赖表的唯一价值是与事实一致（`cache.py:129-133`）。

现在这条由 `tests/repo_check.py` 的 **R6「code_deps 覆盖率」**钉住：它用 `ast` 解析每个 stage
主脚本的**真实 import 闭包（含传递依赖）**，漏一项就红。改任何一个被 import 的模块时，
**先跑 `python tests/repo_check.py`**（秒级、纯标准库）。

另外两条缓存语义，别改：

- `CACHEABLE_EXITS = (0, 1)`（`tools/cache.py:53`）：`exit=1` 是「确定性地判定这批几何不可制造」，
  可重放；`exit=2` 是「这台机器此刻的环境问题」，**永不入缓存**，否则把瞬时故障冻成永久结论。
- 命中前逐文件复核 `meta.json` 里记录的 sha256（不符即当未命中重跑）。`out/_cache/` 是 **108 MB**、
  换台机器必然 miss —— 它的价值是「热跑 0.96 s」，不是「提交上去」。

### 崩溃 ≠ 判定（2026-12-10 实测事故，已修 + 已钉住）

**事故**：`s2_binary` 在 `np.savez(...)` **之前**抛 `numpy._ArrayMemoryError`（当时 3 个全链并发，
连 15.4 MiB 都分配失败）。进程退出码是 **1** —— 而 `CACHEABLE_EXITS` 含 1 —— 于是旧 `store()`
把磁盘上**上一次运行留下的** `s2_masks.npz` / `s2_report.json` 按新 key 存进了缓存，
`meta.json` 里 `exit:1`、`stderr` 是堆栈。下次同 key 命中就「成功恢复」了**另一个输入的产物**。
这是最坏的一类污染：不报错、不红闸门、结论完全错（`out/_cache/s2_binary/73a6a70f2bac3637/` 是物证，
已随修复失效）。

**三条防线**（改动都在 `tools/cache.py`，由 `tests/test_cache.py::test_crash_is_not_a_verdict_and_is_not_cached` 钉住，
反证已验证「去掉任一条该用例就红」）：

| 防线 | 实现位置 | 规则 |
|---|---|---|
| ① 堆栈即环境问题 | `run_stage()` 尾部 | `stderr` 含 `Traceback (most recent call last)` ⇒ 记 `exit=2`，**不入缓存**；真判红（exit=1 且无堆栈）仍记 1 |
| ② 命中时拒用崩溃条目 | `run_stage()` 命中判定 | `meta.stderr` 含堆栈即当**未命中**（历史上已污染的条目因此自动失效，不用手工删缓存） |
| ③ 只快照本次写出的文件 | `store(..., t_start=)` | 输出文件 `mtime < t_start - 1s` ⇒ 记进 `meta.stale_skipped` 并**跳过**，不复制进缓存 |

**给下一个人的判据**：看到 `CACHE=MISS ... （跳过 N 个陈旧产物）` 或 `CACHE=SKIP ... 程序异常退出`，
说明上一次该 stage 崩过，产物不可信 —— 先看 stderr，别从读数推断结论。

### 内存：s2 曾因并发 OOM（已修，峰值降 4 倍）

`geo._dist_sq_to_seeds()` 曾同时持有 `f` / `mid` / `gt` / `res` 四个**全图 float64**：
基准板 3952×3536 = 13.97 M px，每份 **111.8 MB**，四份 ≈ 447 MB，加转置拷贝与返回视图峰值摸到 700 MB+。
已改为**只保留一份 `f`**（第一趟原地写回、第二趟对 `f.T` 切片原地写回、返回 `ft.T` 视图零拷贝），
同时活着的大数组从 4 份降到 1 份。**输出逐位相同**（6 种形态实测 `np.array_equal == True`，
含稀疏点/实心块/带洞/全 True/全 False/准真实尺寸；`test_geo.py` 520 条仍全绿）。

**但并发仍是风险**：三个全链同时跑 ≈ 3×150 MB 峰值之上的叠加足以触发 OOM。
跑全链前先确认没有别的 stage 在跑（`Get-CimInstance Win32_Process -Filter "Name='python.exe'"`），
或干脆串行。**OOM 不是「判红」，是「没量成」**。收口验证用 `tests/final-verify.ps1`：
它检测到别的 pcb-art 进程就**判 exit 2 而不是硬跑**（把「没法量」与「量出来不合格」分开）。

### board-manifest.json：由 `run.ps1` 自动产出（2026-12-10 新增）

**事故**：`run.ps1` 原先**不产** `board-manifest.json`。而 `fabcheck` 在没有 manifest 时
**按 `active` 板处理**，于是同一块板会出现两种结论：

| 情形 | fabcheck | 打断言 |
|---|---|---|
| 有人手工在 `out\lineart\` 放了 manifest | **exit 0 / 0 阻断** | — |
| 同一次运行的 harvest 目录 `out\final\02-lineart\`（干净重跑、没人补） | **exit 1 / 7 阻断** | 全是 `BOM.xlsx` / `PnP.csv` / `Netlist.json` / `Board.pdf` / `TestPoints` / 钻孔 / 钢网 —— 这七项对 **0 器件板本就不存在** |

这不是「板有问题」，是**声明没跟上产线**，正是铁律②「不存在的东西必须在结论上可见」要消灭的误读。
现在 `run.ps1` 在六段全绿后自动写 `board-manifest.json`（已存在的**不覆盖**，尊重更详细的 rationale）。

**两个已经踩过的坑，改这段代码前必读**：

1. **只许写这 5 个字段**：`schemaVersion` / `boardClass` / `declaredAbsent` / `emptyLayers` / `rationale`。
   `fabcheck` 对未知字段是 **fail closed** —— 多写一个 `generator` 或 `generatedAt` 就让整份声明作废
   （`manifest.invalid`），5 块板 fabcheck 会从 exit 0 集体退回 exit 1。时间戳这类元数据不要塞进来。
2. **中文不许在双引号字符串里做多行 `+` 拼接**：PowerShell 会因全角冒号 `：` 判错表达式边界，
   报 `表达式中缺少右括号「)」` 的 **ParserError，整个 `run.ps1` 直接跑不起来**
   （不是运行时错误，是全脚本解析失败）。用 here-string（`@'...'@`），需要插值就 `.Replace('__X__', ...)`。

**判据**：`node pcb-auto\scripts\fabcheck.js <dir>` 的 `summary.line` 出现
`可打样（decorative：按声明缺失 …）：0 阻断` 才算真绿。看到 `不能下单（active：…）`
说明 manifest 缺失或被判无效 —— 查 `mf.errors`，别从阻断条数猜。

---

## 工艺下限不可放宽

`config.json` 的 `rules` 就是判据来源，`s6_dfm.py` 不自己写死数字（只从 config 读）：

| 项 | 下限 | config 键 | 当前实测（**基准板** = 仓库根 `config.json` + `source.jpg`，`as-of 2026-12-11 12:36`） |
|---|---|---|---|
| 铜宽 / 开窗宽 | **0.127 mm** | `rules.min_feature_mm` | 铜 **0.150** / 开窗 0.158 mm（基准板；修几何前 0.180） |
| 丝印最小宽 | **0.15 mm** | `rules.silk_min_mm` | 0.180 mm（基准板） |
| 丝印离开窗（附着力） | **0.08 mm** | `rules.silk_to_mask_mm` | 0.177 mm（基准板） |
| 铜/开窗/丝印离板边 | **0.25 mm** | `rules.edge_clear_mm`（板框外扩 `board_margin_mm=0.5`） | 铜 **0.2828** / 开窗 **0.3182** / 丝印 **0.4697** mm（**基准板**，**PASS**，2026-12-11 修几何后；修前 0.0250 = 阶段②，见下方「量具自身也是判据」表）。**鲸娘板** `as-of 13:45`（修板形后）= **0.4507 / 0.5303 / 1.4773 mm**，规则同为 0.25 |
| 挂环壁厚 | **1.0 mm** | `lanyard.min_wall_mm` | 1.025 mm（基准板） |
| 金碎片最小面积 | **0.05 mm²** | `rules.min_area_mm2` | 最小 0.0525 mm²（基准板；鲸娘板 0.07375 mm²） |
| 铜-铜间距 | 闭运算 `min_feature_mm/2` 不桥接 | `rules.min_feature_mm` | **38 → 38**、0 bridged（基准板；修几何前 43 → 43） |

**鲸娘板（`examples/whale-lion/`）与基准板是两块不同的板，读数不许混用**：铜 **0.200** / 开窗 **0.180** /
丝印 **0.180** mm、丝印离开窗 **0.168** mm、铜-铜间距 **30 → 30**（0 bridged）、沉金 **1602.92 mm² / 100 件**、
背铜 4,662,163 px（`examples/whale-lion/EXPECTED.json` 的 `facts`，`as-of 2026-12-11 13:45`）。
两块板共用同一份 `rules`，读数不同是**几何不同**，不是阈值不同 —— 引用任何一行都要先看清是哪块板。

实测读数：`out/_probe/dfm-fix/run-final-cached.log:45-62`（**该日志是 2026-12-09 修 `edge.*` 量具之前跑的**，
其中 `edge.*` 三行是假绿，见下方「量具自身也是判据」；其余各行修后未变）。
上表 `edge.*` 那一行的**当前**读数取自 `work/s6_dfm.json`（2026-12-11 12:36 全链，`S6=PASS 17/17`）——
引用任何一行都要先看清它是哪个阶段、哪次运行。

**要「让它变绿」只能改几何，不许改阈值。** 反证：把 `min_feature_mm` 从 0.127 调到 0.5
（`out/_probe/dfm-fix/config-min050.json`，**这份反证 config 不是当前板**）⇒ `S6=FAIL 3/17`（`width.copper`、`width.maskopen`、
`gap.copper`），退出码 1 —— 说明这套判据不是恒真的（`out/_probe/dfm-fix/REPORT.md` §3.4）。
换实现也不能换来「松一档」：s6 换量具后在**修复前那套 Gerber** 上重跑，`facts` 15/15 个键逐值相同、
仍然 `S6=FAIL 1/17`（同文 §2.2）。

#### 量具自身也是判据（2026-12-11）

**事故**：`edge.copper / edge.maskopen / edge.silk` 三门曾是**假绿**。两个错叠在同一个算式里：

| # | 机制 | 放宽了多少 |
|---|---|---|
| A | `geo.edt()` 在掩膜**没有 False 像素**时返回哨兵 `1e9`（公开契约），旧 `s6_dfm.py` 把它当距离直接比 `edge_clear_mm` | `1e9 >= 0.25` **恒真** ⇒ 没量到 = 通过 |
| B | `edt` 返回的是**像素**，`edge_clear_mm` 是**毫米**，中间没有 `/ px_per_mm` | 判据放宽 `px_per_mm` = **40×**；日志又把像素标成 mm |

所以 `facts.edge_copper_mm = 7.2111` 其实是 **7.211 px = 0.1803 mm**（单这条就低于 0.25），而真实板边处更低。

**三阶段 + 阶段④（同一块板、同一份规则，读数怎么变 —— 引用时必须写清是哪个阶段）**：

| 阶段 | `edge.copper / maskopen / silk`（基准板，mm） | 基准板 s6 | 鲸娘板 s6 | 机制 |
|---|---|---|---|---|
| ① 修量具前（假绿） | `7.2111`（其实是 **px**）/ 哨兵 `1e9` | `PASS 17/17` | `PASS 15/17`（2 n/a） | 像素当毫米（放宽 40×）+ 哨兵恒真 |
| ② 修量具后（真红） | **0.0250 / 0.0250 / 0.0250** | **`FAIL 3/17`**（14 passed） | **`FAIL 2/17`**（13 passed + 2 n/a） | 量具修对了，暴露**几何**违规：`board = dilate(art, 0.5 mm)` 被栅格框裁掉，全出血板上留边塌成 0 |
| ③ 修几何后（真绿） | **0.2828 / 0.3182 / 0.4697** | **`PASS 17/17`** | **`PASS 15/17`**（2 n/a = `DECLARED-ABSENT`） | s2 先 pad 出 `margin_px+2` 再 `dilate`；s3 出口 `_clamp()` 夹到 `erode(board, edge_px)` 内 |
| ④ 修板形后（真剪影，**当前**） | **0.2828 / 0.3182 / 0.4697**（未变） | **`PASS 17/17`** | **`PASS 15/17`**（2 n/a），鲸娘板 `edge` 变 **0.4507 / 0.5303 / 1.4773** | `crop` 改全幅 880×1280 + `imageMode: "auto"` ⇒ `art` = 角色剪影、`GKO` 32 → **2327** 顶点；板 72.200×92.325 → **71.05×91.25 mm**（面积 −23.4%）。**阈值仍未动** |

阶段②的 0.0250 有两条**互相独立**的口径一致：`np.pad(gko,1)` 与「四周留 20 px 重光栅化」。
鲸娘板阶段③ = `0.5006 / 1.300 / 0.550`。规则 `edge_clear_mm = 0.25` **从 ① 到 ④ 一个数都没动**。
**阶段④ 只改了 `examples/whale-lion/config.json`，`tools/` 一个字节没动** —— 它的读数是「几何/配置变了」，
不是「判据松了」：鲸娘板 `edge` 从 0.5006/1.300/0.550 变成 0.4507/0.5303/1.4773，是因为板框从裁切矩形
换成角色剪影（板 = 剪影 + 0.5 mm，铜离板边天然 ≥0.5 mm），而不是量具又动了一次。

**阶段③：几何修好了，读数才是真的 ≥0.25（2026-12-11 12:21–12:50，两块板串行全链）**

- **两处几何改动，两块板各取所需**（行号已自己 grep 过）：
  1. `tools/s2_binary.py:591` 的 `pad_px = int(np.ceil(margin_px)) + 2`：先把画布按 `board_margin_mm`
     撑大再 `board = geo.dilate(art, margin_px)`（`:614`）。`:585` 的注释写明「pad is background, so
     the outline is the same geometric shape it always…」。**鲸娘板三门全靠它**（0.0250 → 0.5006 / 1.300 / 0.550，
     `_clamp` 零裁剪）。⚠ **阶段③当时**该板的板形还是**裁剪矩形**（深蓝底被判进 NAVY=铜，`art` = 整幅 crop），
     所以那一轮的绿是「板比画面大 0.5 mm」换来的余量，**不是剪影修好了** —— 剪影是同日**阶段④**才修掉的
     （见下「阶段④：板形」小节；现在板形是 1 环 / 2327 顶点）。
  2. `tools/s3_art.py:221-226`：`edge_px = edge_mm * px + tol_px + 1.0`、`_clamp()`（`:226-241`）把
     GTL/GTS/GTO/GBL（`:299`、`:367`、`:385-386`）停在 `erode(board, edge_px)` 内。**基准板靠它收口**：
     留边之后 GTL 仍只有 0.125、GTO 0.2121，是裁剪把它们抬到 0.2915（s3 自测）。
- **裁剪代价（`work/s3_geo.json` 顶层 `edge_clearance`，不是 `stats` 下）**：`enforced_mm = 0.2875` 是
  **派生预算**（`0.25 + simplify_tol 0.0125 + 1 px 0.025`），不是新阈值；s6 仍按 0.25 判。
  基准板 **GTL 裁 0.0931 mm² / 149 px / 2 个连通域被削边**、**GTO 0.0169 mm² / 27 px / 1 个**、
  GTS / GBL **0**，合计 **0.1100 mm² / 176 px**（四层成品面积的 0.0012%，**0 个连通域被整块删掉**）；
  鲸娘板四层 **0 mm²**（只证明没削东西）。
- **代价：外框长大**（把 0.5 mm 边距在裁切方向真的让出来）：基准板 `88.400 × 95.975` →
  **`89.400 × 96.475` mm**（+1.0 × +0.5 mm，板面积 +0.166%）；鲸娘板 `71.200 × 91.325` →
  **`72.200 × 92.325` mm**（+1.0 × +1.0 mm，面积 +2.51%）。两块仍在嘉立创 ≤100×100 mm 档内，
  **但外框变了就是另一张板**，报价与装配件要跟着改。
- **出处**：基准板 `work/s6_dfm.json`（`verdict=PASS`、`counts 17/17/0`、`facts.edge_*_mm` 三值、
  `gko.size 89.40 x 96.47`）+ 日志 `_reports/artpcb/work/task22-base-run.log`（`S6=PASS 17/17`、
  `TIMING total=901.12s`）；鲸娘板 `_reports/artpcb/work/pcbart3-work/s6_dfm.json` +
  `pcbart3-out/preview/metrics.json`（`S6=PASS 15/17`、`edge 0.5006/1.300/0.550`、`mm_size 72.2 × 92.325`）+
  `task22-whale-run.log`（`TIMING total=807.59s`）。完整证据包 `_reports/artpcb/EDGE-GEOMETRY-FIX.md`（`_reports/` 在工作区根、**不入库**，属本机证据）。
  回归：`tests/run_tests.ps1` **11 组 / 836 条 / exit 0**、`repo_check` **GREEN 7/7**。
- **为什么外框增量不对称（基准板 +1.0 × +0.5，鲸娘板 +1.0 × +1.0）**：看 `s2_report.json` 的
  `body.art_bbox_px` 相对设计帧有哪几条边触界 —— 基准板是 `[0,35,933,1043]`（**左/右/下三边出血**，
  上边本来就有 35 px 余量）⇒ 宽度左右各长 0.5 mm、高度只下边长 0.5 mm；鲸娘板是 `[0,0,753,966]`
  （**四边全触**）⇒ 宽高各 +1.0 mm。别拿「各向 +1 mm」当通则，以 `s6_dfm.json` 的 `gko.size` 为唯一读数。

**阶段④：板形从裁切矩形修成角色剪影（同日 12:50–13:50；全链 13:30–13:45，`TIMING total=893.27s` / exit 0）**

- **根因是两个条件叠在一起，缺一不可**（只说「`crop` 贴边所以是矩形」只讲对了一半）：
  1. `examples/whale-lion/config.json` 的 `crop` = `28,169,782,1136`（754×967）**正好等于主体 bbox**，
     裁完画面里一点背景都不剩 ⇒ `bgmodel.border_connected_background()` 找不到背景；
  2. `s1_classify.py:579` 的 `imageMode` 缺省 `off` ⇒ `s2_binary.py:354-396` 走 legacy `body_mask()`，
     **bgmodel 根本没被调用**。只删 crop、或只开 `auto`，`art` 都还是整幅。
- **修法（只改 config，`tools/` 一个字节没动）**：`crop` 全幅 `0,0,880,1280` + `"imageMode": "auto"`
  （`crop` 键**不能删**，`s1_classify.py:524` 是 `cfg["crop"]` 硬取）。图类必须落在 **`fullcolor`**
  （`s1_meta.json` 的 `image_mode`）—— 若判成 `flat`，`art_flat.py:123` 的 `frame_art=True` 会把 art
  打回整幅、板形又变回矩形；原图直判是 `halftone`（JPEG 噪点误判），上采样到设计帧才是 `fullcolor`。
- **读数（`_reports/artpcb/SHAPE-FIX.md`，pcbart3 → pcbart4）**：art 占设计帧 **100% → 49.01%**；
  `GKO` **32 → 2327** 顶点（仍是 **1 个环** —— 剪影本来就该是 1 环，**环数不是判据**）；板面积/自身 bbox
  **1.0 → 0.78721**；四个 365² 角块 board 占比 99.92% → **3.7% / 11.8% / 0% / 0.24%**；
  板 **72.200 × 92.325 → 71.05 × 91.25 mm**（**面积 −23.4%**）；`edge` **0.4507 / 0.5303 / 1.4773 mm**；
  `S6` 仍 **`PASS 15/17`**（2 `DECLARED-ABSENT`）。
- **`board IoU` 0.99996 → 0.78663 不是退化**：`s5_preview.py:253` 的 `src_board = src != BLACK`，而深蓝底
  判 NAVY（black 0.0%）⇒ `src_board` ≡ 整帧。板 = 裁切矩形时比值**定义上恒为 1**（0.99996 只是栅格误差）；
  现在渲染栅格 = 板自身 bbox ⇒ 它变成**板面积 / 板 bbox 面积** = 0.78663。**它仍不是「与源图轮廓的
  形状吻合度」**（`src_board` 还是全 True），别拿它当剪影准确度。navy IoU 0.88137 → 0.53734 同理：
  `src_navy` 含整片深蓝背景，板缩成剪影后背景不再算铜。
- **交叉验证（比任何单侧读数都硬）**：另一条独立实现（skill `pcb-art-board`，直写嘉立创 EDA 专业版，
  与本仓不共享任何几何代码）出的板是 **71.03 × 91.24 mm**（板面 5156.87 mm²，`_reports/artpcb/SPEC.md:74`），
  本仓修板形后 **71.05 × 91.25 mm**（5103.72 mm²）—— **板尺寸差 0.02 mm**，板面差 1.0%。
  两条完全不同的路径各自算出同一个剪影闭环，这才是「板形是剪影」的证据。
- **出处**：日志 `_reports/artpcb/work/task26-shape-run.log`（`TIMING total=893.27s`、`exit 0`、
  `S6=PASS 15/17`）；中间产物 `_reports/artpcb/work/pcbart4-work/{s2_report.json,s3_geo.json,s6_dfm.json}`；
  交付物 `pcbart4-out/preview/metrics.json`（`iou.board 0.78663`）；完整证据包
  `_reports/artpcb/SHAPE-FIX.md`（`_reports/` 在工作区根、**不入库**，属本机证据）；改前基线 `pcbart3-*`
  保留对照。回归：`tests/run_tests.ps1` **11 组 / 836 条**、`repo_check` **GREEN 7/7**。
- **外框变了就是另一个件**：`71.200 × 91.325`（修几何前）→ `72.200 × 92.325`（阶段③）→
  **`71.05 × 91.25`（阶段④）** 是**三个不同的板**，报价 / 装配件 / 面板化都要重算；仍在 ≤100×100 mm 档内。

**判据（写/改量具的人要守）**：

- `edge.*` 的 `value_mm` **必须是毫米**（`d_px / px_per_mm`）；日志里不许再把像素当 mm 打印。
- 拿到 `geo.edt()` 的哨兵（`geo.EDT_SENTINEL`）⇒ **必须 `FAIL`**，`detail` 写明 not measured；`facts.edge_boundary` 要区分「栅格自带边界」与「1 px pad 补出来的边界」。
- 由 `tests/test_s6_edge_sentinel.py`（**7 条**）钉住；反证：只去掉 pad ⇒ `TESTS FAIL 3/7`，只去掉哨兵判据 ⇒ `TESTS FAIL 1/7`（两条都去掉 4/7）。**测不出失败的断言不算证据。**
- **别再把 `17/17` 当既定事实引用**：它自己就当过一次假绿（阶段①）。引用 `edge.*` 必须连**阶段 + as-of** 一起写（当前 = 阶段④：基准板 2026-12-11 12:36、鲸娘板 13:45 修板形后）。
- **板形判据：别看 `board IoU`，看 `GKO` 顶点数与 `art` 占帧比。** `s5` 的 `board IoU` 在「板 = 裁切矩形」时会**趋近 1** —— 那是 `src_board ≡ 整帧` 的**定义必然，不是质量**（鲸娘板修板形前 0.99996，修后 0.78663）。真判据是 **`s3_geo.json` 的 `stats.GKO.vertices`**（剪影 **≫ 32**；鲸娘板 2327 vs 矩形 32 —— **环数不是判据，矩形也是 1 环**）与 **`art` 占设计帧比**（深底插画应在 **45–55%**；鲸娘板 49.01%，≈100% 就是整幅）。辅助判据：板面积 / 自身 bbox（矩形恒 1.0，鲸娘板 0.78721）、四个 365² 角块 board 占比（矩形 99.92% × 4，剪影 3.7% / 11.8% / 0% / 0.24%）、`s2_report.body.mode == "bgmodel"` 且 `is_full_bleed false`、`s1_meta.json` 的 `image_mode == "fullcolor"`。
- **余量只剩 1.3 px**：基准板 s3 自测 **0.2915**、s6 从 Gerber 回读 **0.2828**（差 0.0087 mm ≈ 0.35 px，是多边形重光栅化漂移）。判据：`s6` 的 `edge_*_mm` 与 `s3` 的 `min_edge_after_mm` 差值应一直 **≤ 0.01 mm**；再动边框/简化参数就可能把它推穿 0.25。
- **未证**：`_clamp()` 在「去掉 s2 留边」时能否**独立**兜住（反向实验没做）。鲸娘板 `_clamp` 零裁剪 ⇒ 它只在「留边之后仍短」这条路径上被基准板一块板考过。

---

## 提交前

```powershell
# 1) 仓库自检（秒级、纯标准库）：大文件 / 该忽略没忽略 / 密钥 / 必需文件 / 语料 / code_deps 覆盖率 / 可移植性
python D:\dsh\ws\pcb-art\tests\repo_check.py            # 期望 REPO_CHECK GREEN checks=7/7，exit 0

# 2) 测试：退出码即结论，必须 0（11 组 / 836 条断言 / 约 14 s，2026-12-11 复跑）
pwsh -NoProfile -File D:\dsh\ws\pcb-art\tests\run_tests.ps1

# 3) 全链：必须 0（默认走缓存，热跑约 1 s，不会花 16 分钟）
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1

# 4) 读一遍六段日志，确认没有 CACHE=MISS 混在你没预期的段里
```

- 测试入口是 `tests/run_tests.ps1`，但它只是**薄包装**：真正的测试表只有 `tests/run_tests.py`
  一份（11 组：invariants / cache / palette / metrics / silhouette / smoothbuf / specks / modes / geo / gerber / s6_edge）。
  `eval_palette.py` 是**评估工具**不是测试，默认不跑（`--include-eval` 才跑，且内部加 `--no-write`）。
- 测试的退出码有四档，**别只看 0/1**：`0` 全绿 / `1` 有失败 / **`3` 有 SKIP（缺依赖或缺文件，
  没测全 ⇒ 不算通过）** / `2` 环境问题（没有可用 python、版本太低）。1 / 2 / 3 都算红。
- **「测试不该有副作用」本身是一条判据**：`run_tests.py` 跑前跑后对 `work/` 与 `out/gerber/`
  做快照复检，变了就报红（CI 上还加 `-StrictSideEffects`，因为 runner 上不会有别人在写）。
- `run.ps1` 只有在**六段全绿**时才退 0（`run.ps1:191-198` 遇非零立即 `break` 并打印
  `STOPPED at <stage> (exit N)`）。注意它把 `exit 1`（判红）与 `exit 2`（没量成）**同罚**，
  所以看到红的 run 要回去读 `work/s6_dfm.json` 的 `verdict`，不要从 `run.ps1` 的退出码推断结论。
- **CI 不跑全链**（`.github/workflows/ci.yml:11-18` 写了理由：16 分钟会让没人看 CI）。
  所以「CI 绿」证明的是**仓库健康 + 11 组断言**，**不证明这块板还是绿的** —— 后者只有本地 `run.ps1` 能回答。

---

## 改文件的规矩

| 规则 | 原因 |
|---|---|
| **一个文件只有一个写者** | 两个 agent 并发写同一路径会互相覆盖，而且**不会报错** |
| 改前记 `sha256_12`，改后打印落地的那一行 | `.bak` / `.orig` 不是备份，是陷阱（本仓库里 `config.json.bak-*` 一律被 `.gitignore` 排除） |
| 判据只锚**稳定子串** | 锚整句散文，散一改闸门就自腐 |
| 量具要能**失败** | 只在好样本上跑一遍不算验证；反证 config 见 `out/_probe/dfm-fix/config-min050.json` |
| 不许写没有分母的百分比 | `3/13` 不是 `3/17`；`0/4` 不是「接近通过」；`dirs: 0` 不是「全部通过」是**没有样本** |
| 数字必须能指到出处 | 每个读数后面括注文件路径；本仓库的规矩是「不许给一个没有数字支撑的判断」 |
| 改 `.md` 前先确认它是不是**唯一维护位置** | 读数在 `out/*.md`、原理在 `docs/IMAGE2PCB.md`、判据在 `docs/FABCHECK_NOTE.md`、导航在 `docs/README.md` |

## 已知的坑（都踩过）

1. **`docs/FABCHECK_NOTE.md` 写的是「fabcheck 整体退 1、7 条阻断」**——那是**接入
   `board-manifest.json` 之前**的状态。现在的读数是**退 0 / 0 阻断 / 1 警告**
   （`docs/IMAGE2PCB.md` §6、`out/board-manifest.json`）。两处并存不是矛盾，是时间差；
   引用时写清 as-of。
2. **`width.maskopen` 曾经是红门**（`0.112 < 0.127`），根因是 s3 用「全层 EDT 中位数」自报合格。
   已修（改判据 + 向上取整到 ≥1 px + 与 s6 同一个光栅器），现在 0.158 mm。
   历史读数仍保留在 `docs/IMAGE2PCB.md` §4 的「状态 B」里，**不要当成当前值**。
3. **`out/_fullrun.log` 与 `out/preview/metrics.json` 不是同一次运行**：前者是 12/07 的 5 档分色
   （`gold 0.83561`），后者是 12/09 修完 DFM 后的 7 档分色（`gold 0.89449`）。引用 IoU 要连文件一起引。
4. **测试有 11 组，但「11 组全绿」也只覆盖断言，不覆盖全链**：`tests/run_tests.ps1` 跑 836 条断言
   （~14 s），不含 `run.ps1`（16 分钟）。**「测试绿」≠「板是绿的」**，两个都要跑。
   另外 `eval_palette.py` 不在默认表里 —— 它是评估工具，会写 `out/corpus/palette-eval.md`
   （入库产物），把它塞进每次测试会让「测试」变成「重算一份报告」。
5. **`run.ps1` 的双面板段不存在**：`s0_dual`…`s6b_dfm_dual` 不在 `run.ps1` 的 `$stages` 表里，
   要手工按 `out/DUAL-DELIVERY.md` §复现命令 逐段跑。
6. **Gerber 的闭合有两套「对」**：我们按规范依赖 `G37` 自动闭合，而 `fabcheck` 用「末个 D01 到
   D02 起点」量。已在 `s4_emit` 显式补一段回到起点的 D01 —— 对合规解析器是冗余，对这类解析器才是闭合
   （`out/report.md` §3 的 G37 踩坑）。
7. **别用最终产物反推中间状态**：`out/DUAL-DELIVERY.md` §一处自我纠错，脚本加载的是「统一后」的
   classmap，argmax 选到别的连通域，得出「protect ∩ face = 0」的荒谬结论。
8. **走 `art_*` 接缝的板，`copper_width.width_mm` 曾经一直是垃圾读数**（2026-12-11 实测并修复）：
   - **现象**：`s2_report.json` 的 `copper_width.width_mm` 出现物理上不可能的铜宽 ——
     4.3603 mm（mascot-tonal）/ 7.2308 mm（flat）/ 2.4615 mm（lineart）。板上最粗的铜是**面**
     不是「宽」，这个值不可能 > 0.5 mm。同一份报告里 `fallback_passes` 非 0，说明它真的驱动了
     `enforce_min_width` 的 `while _w < min_mm` 补宽循环（mascot 铜面积 874,620 → 1,333,248 px，**+52%**）。
   - **根因**：`_role()` 把两条分支的 dtype 统一成了 **uint8**（art_* 模块契约返回 uint8，
     五类默认语义返回 bool；默认分支的 `art` 本身是 uint8，因为 bgmodel 剪影路径写了
     `art = art.astype(np.uint8)`）。于是 `enforce_min_width` 里 `geo.edt(out)[out]` 从**布尔掩膜
     索引**退化成**整型花式索引**：`A[bool] → (N,)`，而 `A[uint8] → (H,W,W)`。
   - **后果**：小板（2200×1293 ⇒ 13.7 GiB）侥幸分配成功，于是**只量错、不崩** —— 判据全绿、
     读数有值、值是垃圾；基准板尺寸（3952×3536 ⇒ `(3952,3536,3536)` float32 = **184.1 GiB**）
     连分配都失败，`numpy._ArrayMemoryError` ⇒ s2 exit 1（带堆栈）⇒ `cache.py` 防线①改判
     exit 2 ⇒ `run.ps1` 打 `STOPPED at s2_binary (exit 2)`。这就是「崩溃借用了判定的退出码」的
     又一个变体：**同一条 bug 在大板上是「没量成」、在小板上是「量错了」**。
   - **修法**：`s2_binary.py` 的 `_role()` 两条分支统一 `.astype(bool)`（`np.asarray(m).astype(bool)
     & np.asarray(art, bool)`）。只改一处 dtype 收口点，不动任何阈值。五类路径本来就是 bool ⇒
     逐位等价（当轮量具下基准板仍 `17/17`、`failed=0`；**2026-12-11 修 `edge.*` 量具后同一块板是 `FAIL 3/17`（阶段②），同日修几何后是 `PASS 17/17`（阶段③）**，
     见 §工艺下限 · 量具自身也是判据）。
   - **判据**：`copper_width.width_mm` 必须 **< 0.5**，且补宽循环要有「不触发」的样本
     （`fallback_passes == 0` 或 `width_mm` 与逐连通域量具同量级）。看到 4~7 mm 的值，
     先怀疑 dtype，别怀疑几何。

## 这个仓库明确不是什么

- 不是「图像格式转换」：它是带工艺可行域的逆问题，解不唯一、目标函数（逐层 IoU）有三个已知失真
  （`docs/IMAGE2PCB.md` §1、§2）。
- 不是电路：铜是没有网络的孤岛，短路在本板上无意义（`docs/FABCHECK_NOTE.md` §电气语义）。
- 不是已验证的可制造性：`s6` 17 门与 `fabcheck` 都是**按公开规则写的近似检查**，不等于嘉立创的
  DFM 系统。**没有任何一块板被制造过。**
