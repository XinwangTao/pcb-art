# CHANGELOG

本文件记录**能对上物证**的里程碑。格式参考 Keep a Changelog，但**不使用语义化版本号** ——
本仓库还没有打 tag / 发过版，所以用「日期 + 代码状态」标识，避免编出对不上的版本。

> 每条都给出**可复算的依据**（日志、报告、快照文件）。没有物证的结论不写进来 —— 那是口号，不是记录。
> 日期取自仓库内文件的 mtime 与日志内的 as-of；两者的出处逐条注明。
> **当前状态以 [README](README.md) 与 `out/*.md` 为准**，本文件只说明「什么时候变成这样」。
>
> **出处可读性**：凡出处以 `out/_probe/…` / `out/_cache/…` 开头的，是**本机证据** —— 这两个目录被
> `.gitignore` 排除，新 clone 里看不到原始日志，需要在同一台机器上重跑才能核对。带日志行号的
> `out/_fullrun.log`、`out/*.md`、`docs/*.md` 是入库的，可直接点开。

---

## 2026-12-11 · `edge.*` 假绿 → 真红 → 修几何变真绿（量具 bug + 几何真违规 + 裁剪记账）

**主题：一道判据把「没量到」读成「通过」、又把像素当毫米，于是旗舰基准板的板边铜一直没被发现；
把量具修对之后暴露的是几何真违规，最后一笔靠改几何（不是改阈值）变回真绿。**

- **① 假绿：两个错叠在同一个算式里**（`tools/s6_dfm.py` 的 `edge.*`）：
  `geo.edt()` 在掩膜没有 False 像素时返回哨兵 `1e9`（公开契约），旧代码把它直接比
  `rules.edge_clear_mm` ⇒ `1e9 >= 0.25` **恒真**；而 `edt` 返回的是**像素**、规则是**毫米**，
  中间没有 `/ px_per_mm` ⇒ 判据被放宽 **40×**（`px_per_mm=40`），日志还把像素标成 mm。
  历史读数 `facts.edge_copper_mm = 7.2111` 其实是 **7.211 px = 0.1803 mm**。
- **② 真红：量具修对后的真值**（两条互相独立的口径一致：`np.pad(gko,1)` 与「四周留 20 px 重光栅化」）：
  基准板 `edge.copper / maskopen / silk = 0.0250 / 0.0250 / 0.0250 mm`，鲸娘板
  `0.0250 / 0.8000 / 0.0250 mm`；规则 `edge_clear_mm = 0.25` **从没改过** ⇒ 两块板都真的不合格，
  基准板 `S6` 由假绿 `PASS 17/17` 变 **`FAIL 3/17`**、鲸娘板由 `PASS 15/17`（2 n/a）变 **`FAIL 2/17`**。
- **③ 修几何后才真绿（当前）**：根因是 `board = dilate(art, 0.5 mm)` 被栅格框裁掉 —— 出血方向上
  0.5 mm 余量塌成 0。两处**纯几何**改动：
  ① `tools/s2_binary.py:591` 先 `pad_px = ceil(margin_px)+2` 再 `dilate`（`:614`）——鲸娘板三门全靠它
  （`0.0250 → 0.5006 / 1.300 / 0.550`，`_clamp` 零裁剪）；② `tools/s3_art.py:221-241` 的 `_clamp()`
  把 GTL/GTS/GTO/GBL 夹到 `erode(board, edge_px)` 内 —— 基准板靠它收口（裁剪前 GTL 0.125 / GTO 0.2121）。
  实测：基准板 **`S6=PASS 17/17`**、`edge 0.2828 / 0.3182 / 0.4697`；鲸娘板 **`S6=PASS 15/17`**（2 n/a）。
- **这一笔没有修剪影，别读成「鲸娘板修好了」**：**阶段③当时**该板的板形还是**裁剪矩形**（深蓝底被判进
  NAVY=铜，`art` = 整幅 crop `754×967`，`GKO` 1 环 / 32 顶点 / 6666.09 mm² ≈ 外框 6665.87 mm²），
  修几何只是把 0.5 mm 边距让出来。`examples/whale-lion/EXPECTED.json` 的 `open_issues.board.silhouette`
  与 `edge.sentinel` **在那一轮结束时**是 open（`board.silhouette` 已于同日晚些时候的「板形修复」里改
  `resolved`，见本条最后一段）。
- **裁剪记账**（`s3_geo.json` **顶层** `edge_clearance`，不在 `stats` 下）：基准板 GTL 裁
  **0.0931 mm² / 149 px / 2 个连通域被削边**、GTO **0.0169 mm² / 27 px / 1 个**、GTS/GBL **0**，
  合计 **0.1100 mm² / 176 px**（四层成品面积的 0.0012%，**0 个连通域被整块删掉**）；鲸娘板 **0 mm²**。
  `enforced_mm = 0.2875` 是派生预算（`0.25 + simplify_tol 0.0125 + 1 px 0.025`），不是新阈值。
- **代价：外框长大**——基准板 `88.400 × 95.975` → **`89.400 × 96.475` mm**（+1.0 × +0.5，面积 +0.166%），
  鲸娘板 `71.200 × 91.325` → **`72.200 × 92.325` mm**（+1.0 × +1.0，面积 +2.51%）。仍在 ≤100×100 mm 档内，
  但外框变了就是另一张板，报价/装配件要跟着改。
- **阈值一个都没动**：`edge_clear_mm = 0.25`、`min_feature_mm = 0.127` 全程未改（本机用
  `git show HEAD:config.json` 与当前文件逐键比对：`rules` 整块相同、`board_margin_mm` 两边都是 0.5，
  唯一新增键是无关的 `midblueThinDemote`）。
- **修法（量具）**：`edge_record()` 先判哨兵（命中即 `FAIL` + `detail` 写「NOT measured」）+ 像素换算毫米；
  `edge_clearance()` 先 `np.pad(gko,1)` 让板边可量。由 `tests/test_s6_edge_sentinel.py`（**7 条**）钉住，
  反证：只去掉 pad ⇒ 3/7 红，只去掉哨兵判据 ⇒ 1/7 红。
- **回归**：`tests/run_tests.ps1` **11 组 / 836 条 / exit 0**；`python tests/repo_check.py` **GREEN 7/7**。
  两块板串行冷跑（无并发）：基准板 `TIMING total=901.12s`、鲸娘板 `807.59s`。
- 文档侧：`AGENTS.md` 的「量具自身也是判据」改成**三阶段表** + 阶段③细节与「余量只剩 1.3 px」判据；
  `README.md` 的当前断言改为 `PASS 17/17` / `PASS 15/17` 并更新尺寸与 IoU；`NOTICE.md` 改成
  「两个错都修了、几何也修了，但依然没有一块板被制造过」；`docs/IMAGE2PCB.md` 的 7.211 / 0.0250
  按阶段标注（历史 vs 当前），历史数字一个都没删。
- 依据：`work/s6_dfm.json`、`work/s3_geo.json`（顶层 `edge_clearance`）、
  `_reports/artpcb/work/task22-base-run.log`、`task22-whale-run.log`、
  `_reports/artpcb/work/pcbart3-work/s6_dfm.json` + `pcbart3-out/preview/metrics.json`、
  完整证据包 `_reports/artpcb/EDGE-GEOMETRY-FIX.md`（**本机证据**，`_reports/` 不入库）。

### 同日追加 · 板形修复：鲸娘板从「裁切矩形」变成真角色剪影（12:50–13:50；全链 `TIMING total=893.27s` / exit 0）

- **根因是两个条件叠在一起，缺一不可**：`examples/whale-lion/config.json` 的 `crop` =
  `28,169,782,1136`（754×967）**正好等于主体 bbox**，裁完画面里一点背景都不剩 ⇒
  `bgmodel.border_connected_background()` 找不到背景；**并且** `imageMode` 缺省 `off`
  （`s1_classify.py:579`）⇒ `s2_binary.py` 走 legacy `body_mask()`，**bgmodel 根本没被调用**。
  只删 crop、或只开 `auto`，`art` 都还是整幅 —— 这是上一段那句「板形是裁剪矩形」的真正机制。
- **修法只动配置**：`crop` 全幅 `0,0,880,1280` + `"imageMode": "auto"`（`tools/` 一个字节没动；
  `crop` 键不能删，`s1_classify.py:524` 是硬取）。图类必须判成 **`fullcolor`** —— 判成 `flat` 时
  `art_flat.py:123` 的 `frame_art=True` 会把 art 打回整幅、板形又变回矩形（原图直判是 `halftone`，
  上采样到设计帧才是 `fullcolor`）。
- **读数（`_reports/artpcb/SHAPE-FIX.md`，pcbart3 → pcbart4）**：art 占设计帧 **100% → 49.01%**；
  `GKO` **32 → 2327** 顶点（仍是 **1 个环** —— 剪影本来就该是 1 环，**环数不是判据**）；
  板面积/自身 bbox **1.0 → 0.78721**；四个 365² 角块 board 占比 99.92% → **3.7% / 11.8% / 0% / 0.24%**；
  板 **72.200 × 92.325 → 71.05 × 91.25 mm**；`edge.copper / maskopen / silk = 0.4507 / 0.5303 / 1.4773 mm`；
  `S6` 仍 **`PASS 15/17`**（2 `DECLARED-ABSENT`）。
- **`board IoU` 0.99996 → 0.78663 不是退化**：`s5_preview.py:253` 的 `src_board = src != BLACK`，
  深蓝全出血底判 NAVY（black 0.0%）⇒ `src_board` ≡ 整帧；板是裁切矩形时比值**定义上恒为 1**。
  现在渲染栅格 = 板自身 bbox ⇒ 它变成**板面积 / 板 bbox 面积**（0.78663）。**它仍不是「与源图轮廓的
  形状吻合度」**；真正的形状判据是 `GKO` 顶点数（32 → 2327）与 `art` 占帧比（深底插画应在 45–55%）。
  navy IoU 0.88137 → 0.53734 同理：`src_navy` 含整片深蓝背景，板缩成剪影后背景不再算铜。
- **交叉验证（强于任何单侧读数）**：另一条独立实现（skill `pcb-art-board`，直写嘉立创 EDA 专业版，
  与本仓无共享几何代码）出 **71.03 × 91.24 mm**（板面 5156.87 mm²，`_reports/artpcb/SPEC.md:74`），
  本仓修板形后 **71.05 × 91.25 mm**（5103.72 mm²）—— **板尺寸差 0.02 mm**，板面差 1.0%。
- **外框变了就是另一个件，面积 −23.4% 别跨件比**：`71.200 × 91.325`（修几何前）→
  `72.200 × 92.325`（上一段那些读数）→ **`71.05 × 91.25`（现在）**，是**三个不同的板**；
  −23.4% 是相对上一段的 72.2 × 92.325（6665.6 → 5103.72 mm²）算的，不是相对 71.2 × 91.325。
  报价 / 装配件 / 面板化都要按新外框重算；仍在 ≤100×100 mm 档内。
- **文档侧同步**：仓库根 `README.md`（案例节尺寸、板形行、board IoU 语义、逐层 IoU、`edge` 三值、
  交叉验证）与 `AGENTS.md`（三阶段表加阶段④、新增「阶段④：板形」小节、板形判据、两块板的读数分开标）
  改成修后读数；**「曾经是矩形」那一段作为历史原样保留**，那是本案例最值钱的教训之一。
  `examples/whale-lion/{config.json,EXPECTED.json,README.md}` 与 Gerber/预览由 pcbart4 那一笔重出。
- 依据：`_reports/artpcb/work/task26-shape-run.log`（`TIMING total=893.27s`、`exit 0`、`S6=PASS 15/17`）、
  `_reports/artpcb/work/pcbart4-work/{s2_report.json,s3_geo.json,s6_dfm.json}`、
  `pcbart4-out/preview/metrics.json`（`iou.board 0.78663`）、完整证据包 `_reports/artpcb/SHAPE-FIX.md`
  （**本机证据**，`_reports/` 不入库）；改前基线 `pcbart3-*` 保留对照。
  回归：`tests/run_tests.ps1` **11 组 / 836 条**、`repo_check` **GREEN 7/7**。

---

## 2026-12-09 晚 · 测试入口统一 + 仓库自检闸门 + CI 定义

**主题：把「clone 下来一分钟内知道仓库是好的」这件事变成一条命令，并给它加一个只管仓库自身健康的闸门。**

- **测试表只有一份**：`tests/run_tests.py` 是唯一测试表（9 组 / **786 条断言**），
  `tests/run_tests.ps1` 退化成薄包装（找 python → 交给 py runner）。原因写在两边文件头：
  本地 Windows 跑 ps1、CI ubuntu 跑 py，两处各写一份表迟早漂移，然后就会得到两个结论。
  实测：`pwsh -NoProfile -File tests\run_tests.ps1` → `TESTS GREEN 9 组 / 9 组通过 · 断言 786 条`、
  累计 **11.58 s**（第二次复跑 11.86 s，同一台机器）、exit 0（`invariants 6 / cache 7 / palette 9 /
  metrics 9 / silhouette 26 / smoothbuf 112 / specks 9 / geo 520 / gerber 88`）。**此前只跑 4 组**
  （invariants / cache / geo / gerber），另外 5 个测试存在但不在任何入口里 ——
  这类「有测试、没入口」比没有测试更危险。
- **退出码加到四档**：`0` 全绿 / `1` 有失败 / **`3` 有 SKIP（缺依赖或缺文件 ⇒ 没测全，不算通过）** /
  `2` 环境问题。并且「测试不该有副作用」也成了判据：跑前跑后对 `work/`、`out/gerber/` 做快照复检，
  变了就报红（CI 上加 `-StrictSideEffects`）。
- **新增 `tests/repo_check.py`（仓库自检闸门，纯标准库、只读、秒级）**，6 条判据各带反证（`--selftest`）：
  R1 大文件（>5 MiB 红，1–5 MiB 列观察项）、R2 该忽略没忽略、R3 密钥、R4 必需文件、R5 语料完整性
  （`01-source.jpg` 必须是 `source.jpg` 的逐字节副本）、**R6 `cache.py` 的 `code_deps` 覆盖率**
  （用 `ast` 解析每个 stage 的真实 import 闭包，含传递依赖 —— 这条把本仓库历史上真实漏过的三处
  一次性钉住：s3 漏 `gerber.py`、s5 漏 `gerber.py`、s1/s2 漏延迟 import 的 `modes`/`bgmodel`/`specks`）。
  实测：`python tests\repo_check.py` → `REPO_CHECK GREEN checks=6/6`、125 个待跟踪文件、exit 0。
- **`cache.py` 的 `code_deps` 与事实对齐**：补上延迟 import 的三个模块，并**移除** `s5_preview` 里
  多列的 `geo.py`（s5 里一个 `geo` 引用都没有）。多列不产生陈旧缓存，但会让「表 == 事实」失效；
  依赖表一旦允许猜，下一次真漏项就没人信了。
- **`.github/workflows/ci.yml`**：三道关（`repo_check` → 9 组测试 → Windows + Linux 两平台），
  **故意不跑全链**（16 分钟会让没人看 CI；且 `out/gerber`、`out/preview` 本来就不入库，重算也没有可提交的东西）。

依据：`tests/run_tests.py`、`tests/run_tests.ps1`、`tests/repo_check.py`、`.github/workflows/ci.yml`、
`tools/cache.py` 的 `STAGES` 表。日期出处：上述文件的 mtime（`2026-12-09 19:20`–`19:37`）。

---

## 2026-12-09 晚 · 入库策略与基线快照

**主题：把「哪些产物入库、哪些必须可重算」写成规则，并冻结一份源码 sha256 基线。**

- `.gitattributes`：文本一律 LF 入库（`text=auto eol=lf`），Gerber/钻孔/图片标 `binary`。
  理由写在文件头：本仓库的判据里有**逐字节 sha256 比对**，autocrlf 会在 checkout 时改字节，
  「同一个源文件」在不同机器上产生不同字节 —— 那不是判据错了，是版本控制偷偷改了输入。
- `.gitignore`：原则是**能由 `source.jpg` + `tools/` + `config.json` 重算出来的一律不入库**；
  交付物（`out/gerber/*`、`out/Gerber.zip`、`out/dxf/*`、`out/preview/render_front.png`、
  `out/preview/metrics.json`、`out/*.md`）与证据（`out/baseline-snapshot-*/SHA256.txt`）入库。
  被排除的是 `out/_cache/`（108 MB）、`out/_probe/`、`/work/`、`out/corpus/*/{work,gerber,preview}`、
  `out/PCB-ART-DUAL-PACKAGE.zip`、`config.json.bak-*`。
- `out/baseline-snapshot-20261209-180218/SHA256.txt`：**29** 个源文件（六个 stage + 四个库 +
  三个测试 + `run.ps1`/`run_tests.ps1` + 四份 `config*`）的 sha256 基线，
  用于事后核对「这份产物是用哪一版代码算出来的」。
- `.gitignore` 里对缓存价值的表述是「热跑 0.87 s」（`.gitignore:26`；`.github/workflows/ci.yml:18`
  也引了这个口径）；同一时期的日志实测 `TIMING total=0.96s`（`out/_probe/dfm-fix/run-final-cached.log:67`）。
  都是实测值，差在代码状态与机器负载 —— 引用时连文件一起引。

依据：`.gitattributes`、`.gitignore`、`out/baseline-snapshot-20261209-180218/SHA256.txt`。
日期出处：上述文件的 mtime（`2026-12-09`）。

---

## 2026-12-09 16:22–17:04 · 四图语料首跑 + 「无挂环」从崩溃改成可判定状态

**主题：第一次在**不是基准图**的图上跑全链；把「这张图没有挂环」变成一条显式的第三态。**

- 语料：4 张图（`tests/corpus/`）× 6 段 = **24 段**冷跑，每张图一个隔离镜像 root
  （本轮新增 `run.ps1 -Config / -OutDir / -WorkDir`，默认语义逐字节不变）。
- 结果：**0/4 全链绿**，但 **4/4 都有 s6 结论**（此前 `02/03/04` 是崩溃、无结论）：
  `01-source` FAIL 1/17、`02-lineart` FAIL 3/13、`03-saturated` FAIL 2/17、`04-halftone` FAIL 3/15。
- `02-lineart` 的 GTL **0 图元**、`04-halftone` 的 GTS **0 图元** —— 这两张是**真实不可制造**，
  与栅格无关、调参也不会变绿。
- `03-saturated` 的 `fabcheck` 退 **0**，但它的板是**整幅画面**（s1 前景 100.00%），板形不存在：
  **「通过了」≠「对了」** 这条被写进报告最显眼的位置。
- `tools/s6_dfm.py` 的 gate 状态从 `PASS/FAIL` 扩成 **`PASS/FAIL/DECLARED-ABSENT`**（日志打印 `n/a`）：
  `DECLARED-ABSENT` 留在分母里、永不计入通过；有 `n/a` 时汇总行永远不打印「17/17」。
  同时加崩溃守卫：任何异常 ⇒ `{"verdict":"UNMEASURED","exit":2}`，**「未知」不再借用「判红」的退出码 1**。
- 修前根因：`s3_geo.json` 里 `"lanyard": null`（键存在、值为 null），`s6_dfm.py:145` 的
  `geo_doc.get("lanyard", {})` 拿不到默认值 ⇒ `AttributeError` ⇒ 退 1 且**不写** `s6_dfm.json`。

依据：`out/CORPUS-REPORT.md`（as-of `2026-12-09T17:04:29+08:00`）、`out/_probe/lanyard/REPORT.md`
（含修前堆栈、修后逐门、声明探针）、`out/corpus/<图>/run.log`。
日期出处：`out/CORPUS-REPORT.md` 头部与文件 mtime（`2026-12-09 17:07:30`）。

---

## 2026-12-09 13:52–15:50 · 修掉 `width.maskopen` 红门：优化侧与审计侧统一到同一把尺

**主题：同一次运行里，s3 说「0.292 mm 合格」，s6 说「0.112 mm 不合格」——
两个数都对，因为它们量的是不同的量。这次修的是**尺子**，不是几何。**

- 反证（31 行脚本 `proof_two_rulers.py`）：一块 300×100 px 大铜区 + 一条 4 px（0.100 mm）细条，
  「全层 EDT 中位数」尺读 **1.0250 mm → PASS**，「逐连通域最窄」尺读 **0.1000 mm → FAIL**，
  分离 **10.2×**。真实板上同一张 GTS：中位数 **0.2915 mm** vs 逐连通域 **0.1118 mm**。
- 修法：`geo.component_widths` / `geo.narrowest_per_component` 成为**唯一一份量具**，s3 与 s6 都调它；
  s3 的补宽只加「真的低于目标的连通域」，`_need` **向上取整到 ≥1 px 并打印**
  （`geo.dilate` 的 `0<r<1` 是空操作，以前请求 0.5 px 会「以为补了但其实没补」）；
  s3 的成品多边形复测改用与 s6 同一个光栅器（`gerber.rasterize`），实测与真正写出的 `art.gts`
  **IoU 0.99999、仅 7 px 差异**。
- 结果：`width.maskopen` **0.1118 → 0.1581 mm**（下限 0.127），s6 **FAIL 1/17 → PASS 17/17**，
  s3 自报的 `final_width_mm` 与 s6 回读的 `width_maskopen_mm` **同为 0.1581** —— 同一个数、同一把尺。
- 一个阈值都没动：把 `min_feature_mm` 调到 0.5 的反证 config 得到 `S6=FAIL 3/17`、退 1；
  s6 换量具后在**修复前那套 Gerber** 上重跑，`facts` 15/15 个键逐值相同、仍然 `FAIL 1/17`
  —— 换实现没换来「松一档」。
- 全链非缓存复跑：`RUN_WALL_SEC=938.4`，六段绿，`S6=PASS 17/17`。
- 副作用（有意）：GTS 面积 859.284 → 902.236 mm²（+5.0%）、连通域 121 → 133，
  `gold IoU 0.82325 → 0.89449` —— 新增的 12 个连通域不是碎片（最小 0.0525 mm² ≥ 0.05 下限）。

依据：`out/_probe/dfm-fix/REPORT.md`（as-of `2026-12-09`，含 `facts_before.json` / `facts_after.json`、
`run-after.log`、`counterproof-min050.log` / `counterproof-min127.log`）。
日期出处：同文标题与文件 mtime（`2026-12-09 15:50:11`）。

---

## 2026-12-09 13:36–14:37 · 内容寻址增量缓存上线：冷跑 936.73 s → 热跑 0.96 s

**主题：把六个 stage 变成 `(源码字节 + 读到的配置子集 + 上游产物字节)` 的确定性函数，
于是「重跑」不再等于「重算」。**

- 键 = `sha256(协议版本 + 该段源码字节 + 它 import 的 geo/gerber 字节 + 它实际读到的配置子集
  (canonical JSON) + 每个上游产物的 sha256（缺失记 ABSENT）)`。
  命中 ⇒ 恢复产物字节 + 重放 stdout（打印 `CACHE=HIT <stage>`），**不启动**该段进程。
- 冷/热实测（同一批产物）：

  | | 合计 | s1 | s2 | s3 | s4 | s5 | s6 |
  |---|---|---|---|---|---|---|---|
  | 冷跑 CACHE=MISS | **936.73 s（15 min 37 s）** | 15.36 | **539.42** | **294.10** | 0.75 | 14.46 | 72.64 |
  | 热跑 CACHE=HIT | **0.96 s**（另一版读数 1.19 s） | — | — | — | — | — | — |

  > 分段与合计取自 `docs/IMAGE2PCB.md` §8 的表；原始日志 `out/_cache/_logs/cold-20261209-133652.log`
  > 的 `cold_run=` 值为 15.165 / 539.266 / 293.952 / 0.568 / 14.275 / 72.464 s，合计 935.69 s。
  > 两组数差在取整与是否计入进程启动开销 —— 引哪个都行，**带上出处就行**。

- **逐字节**：冷跑后给 21 个产物做 sha256 快照，热跑命中后再算一遍 ⇒ **21/21 完全相同**
  （含 `Gerber.zip`：它是从缓存恢复而不是重新打包）。另一轮把范围扩到 `out/gerber/*`+`Gerber.zip`+
  `out/preview/*`+`work/s*.*` 共 **31/31 逐文件一致、0 mismatch**。
- `exit=2`（缺文件/读不了层 = 这台机器此刻的环境问题）**永不入缓存**，
  只缓存 `exit ∈ {0,1}`，避免把瞬时故障冻成永久结论；命中前逐文件复核 `meta.json` 的 sha256。
- 隔离模式（`-Config/-OutDir/-WorkDir`）自带独立 `out/_cache`，**从不读写**共享缓存，
  所以语料跑批既不会被默认缓存污染、也不会污染默认缓存。默认跑对账：31/31 产物 sha256 不变。

依据：`out/_cache/_logs/cold-20261209-133652.log`、`hot-20261209-1415.log`、
`hot-20261209-final.log`、`cold-snapshot-20261209-134853/HASHES.txt`（21 行）、
`out/_probe/dfm-fix/run-final-cached.log`（6/6 `CACHE=HIT` / `TIMING total=0.96s`）、
`docs/IMAGE2PCB.md` §7–§8、`out/CORPUS-REPORT.md` §8。
日期出处：日志文件名（`20261209-133652` / `-1415`）与 `docs/IMAGE2PCB.md` §8 的 as-of（`2026-12-09 14:15`）。

---

## 2026-12-08 21:00 – 2026-12-09 02:12 · 双面板：立绘正反两面各成一层

**主题：把一张离屏立绘做成**双面板** —— 正面做顶层、背面（X 镜像后）做底层，翻过来看到的就是背面视图。**

- 板 **68.00 × 77.88 mm**，双层，3589 mm²，`s6b_dfm_dual` **22/22** 全过。
- 新增五段：`s0_dual`（裁切/去白底/分类/镜像/配准）→ `s2b_dual`（两面板框取**并集**成一条 GKO）→
  `s3_art`（逐面）→ `s4b_emit_dual`（正反各三层的 Gerber，板框断言逐字节相同）→
  `s5b_preview_dual`（正反预览）→ `s6b_dfm_dual`（22 门）。
- 修掉三个真实缺陷（都有前后读数）：
  ① **补宽逻辑错误**（最严重）：`percentile(edt, 1)` 恒 ≈1.0 px ⇒ `_need` 恒定 ⇒ 每次运行无条件把
  全部铜加粗 4.62 px = 0.1155 mm；改成按骨架局部宽度后补宽量 **+322,922 px → +1,709 px**，
  顶层铜环数 **195 → 229**（细节不再被糊在一起）。
  ② **开窗悬在裸基材上**（19 px 越界）：改「两遍法」—— 把成品 GTL 多边形栅格化回来裁剪 GTS 再重追踪。
  ③ **丝印间隙预算没算补宽**（实测 0.071 < 0.08）：`s2m = s2m_base + _cu_grow_total`。
- 效果：gold IoU 顶层 **0.372 → 0.643**（脸部配色统一后进一步到 **0.845**）、navy **0.659 → 0.865**、
  white **0.931 → 0.952**、midblue **0.686 → 0.816**。
- 同时产出 8 个 DXF（R12 AC1009，mm）：逐点 0 误差验证（不是栅格 IoU —— PIL 与 Gerber 的填充规则不同）。
- **必须保留的事实**：这块板**没有打样**；**没有吊绳孔**（该角色呆毛是弧线、不闭合，`find_lanyard`
  找不到环形孔位，这是设计结论不是缺陷）；那 22 条是按嘉立创公开规则写的**近似检查**，不等于其 DFM 系统。

依据：`out/DUAL-DELIVERY.md`（板尺寸与 22/22 在文首与 §DFM 闸门：22/22）、
`out/preview/dual_*.png`、`out/dxf/*.dxf`、`work/dual_*.json`。
日期出处：`out/DUAL-DELIVERY.md` 文件 mtime（`2026-12-09 02:12:15`）与 `work/dual_*` / `out/dxf/` 的 mtime
（`2026-12-08 21:00` – `2026-12-09 02:11`）；**文中没有写死日期**，故按 mtime 记。

---

## 2026-12-07 17:04–17:11 · 六段首次全绿：单面板 17/17

**主题：`source.jpg` → 可直接下单的异形艺术板，六段全 PASS，`s6_dfm` 17 门全过。**

- `S6=PASS 17/17 gates`，`run.ps1` 退出码 **0**（`out/_fullrun.log:41`）。
- 板 **88.40 × 95.975 mm**（落在嘉立创 ≤100×100 mm 最便宜档），板框 2 个闭环 = 外剪影 + 头顶挂环镂空，
  材料连通域 **1 个**（`out/_fullrun.log:24-27`）。
- 读数：铜最小线宽 **0.206 mm**、最窄铜间距闭运算 **29→29 连通域 0 粘连**、丝印 **0.180 mm**、
  丝印离开窗 **0.103 mm**、铜到板边 **3.606 mm**、挂环 ⌀7.10 mm / 环壁 **1.025 mm**、
  金线 143 个连通域最小 0.0569 mm²（`out/_fullrun.log:28-40`、`out/report.md` §1 表）。
- IoU：board **0.94786** / gold **0.83561** / white **0.72261** / navy **0.87892** / midblue **0.49950**
  （`out/_fullrun.log:21`）——这是 5 档分色的读数，**不要与 12/09 的 7 档读数混比**。
- 交叉验证：`pcb-auto/scripts/fabcheck.js` 对 Gerber 几何全 PASS（`gerber.outline` / `gerber.copper` /
  `gerber.mask.top` / `gerber.silk.top` / `drill.unique`），并顺手修掉一个真问题 ——
  它按「末个 D01 到 D02 起点」量闭合，而我们依赖 `G37` 自动闭合；已显式补一段回到起点的 D01
  （对合规解析器是冗余，对这类解析器才是闭合）（`out/report.md` §3）。
- 记录下四个「当初以为算法坏了、实测是量具错」的地方（铜间距不能用背景距离、线宽不能用分位、
  挂环壁厚不能用板框距离场、量具栅格必须 ≥ 设计栅格）与两个「算法对了但用法错了」
  （最小线宽保护不能用开运算：实测把 40 条干净的线变成约 1800 个碎片；水印判定必须在原图分辨率做）。

依据：`out/_fullrun.log`（六段 stdout）、`out/report.md`（交付报告）、
`tools/test_geo.py`（520 断言）、`tools/test_gerber.py`（88 断言）。
日期出处：`out/_fullrun.log` 的 mtime（`2026-12-07 17:11:17`）与 `out/report.md` 的 mtime（`2026-12-07 17:04:46`）。

---

## 尚未发生的（写在这里，防止被误读成「已完成」）

- **没有发版、没有打 tag。** 本仓库只有本地实测记录。
- **CI 只有工作流文件，从未跑过。** `.github/workflows/ci.yml` 已定义（`repo_check` + 9 组测试、
  Windows + Linux 两平台），但仓库**还没有第一次 push** —— 不要把这个文件读成绿灯，
  也不要给 README 挂 CI 徽章（它现在 Status 会显示「no runs」）。第一次 push 之后才有真实结论。
- **没有任何一块板被制造过。** 全部结论是文件层面 + 几何层面的判断。
- **泛化未证明。** 四图语料 0/4 全链绿，且语料是合成的（`out/CORPUS-REPORT.md` §11）。
- **没有电路。** 无器件、无网络、无焊盘，铜是装饰性导体（`docs/FABCHECK_NOTE.md` §电气语义）。
