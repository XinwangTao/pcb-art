# pcb-art · 插画 → 可下单的异形 PCB 艺术板

> **一句话**：把一张插画变成一块**能直接下单的异形 PCB 艺术板** —— 板框贴着角色剪影（GKO 铣切），
> 金线稿走铜 + 阻焊开窗露沉金，深蓝/亮蓝靠「下面有没有铜」造两档，白丝印画白色区域。
> 全部由 `tools/` 的六段 Python 从 `source.jpg` 重新算出，没有手工修图、没有在 EDA 里手画。

![成品预览（从 Gerber 回读渲染，s5 产物）](out/preview/render_front.png)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**中文** · 文档导航见 [`docs/README.md`](docs/README.md)

---

## 三十秒判断

| | |
|---|---|
| ✅ **它跑得通，基准板现在达标（2026-12-11 修几何后）** | 单面板 `source.jpg` 六段全链跑通（冷跑 **901.12 s**、`S6=PASS 17/17`、`exit 0`，`_reports/artpcb/work/task22-base-run.log:67,72`），板 **89.400 × 96.475 mm**（`work/s6_dfm.json` 的 `gko.size`、`out/preview/metrics.json`）；`edge.copper / maskopen / silk = 0.2828 / 0.3182 / 0.4697 mm`（规则 0.25）。第三方闸门 `pcb-auto/scripts/fabcheck.js` 对本仓库 `out/` 退 **0 / 0 阻断 / 1 警告**（`out/board-manifest.json`、`docs/IMAGE2PCB.md` §6）。**但这个 17/17 错过两次**：`as-of 2026-12-09` 的 `PASS 17/17` 是 `edge.*` 量具假绿；2026-12-11 先修量具（变 `FAIL 3/17`、真值 0.0250），再修几何才变回 `PASS 17/17` —— 三阶段见 `AGENTS.md` §工艺下限 · 量具自身也是判据 |
| ⚠️ **它现在做不到** | **泛化未证明**：四图语料 **0/4 全链绿**（26 px/mm，`as-of 2026-12-09`，**未按修好后的量具与几何复跑** —— 那些 `edge.*` 结论仍是阶段①口径）；4 张里只有基准图那一类（1/4）是真正可行的一类，`02`/`04` 是真实不可制造、`03` 的板形不存在（`out/CORPUS-REPORT.md` §3、§5、§11）；换一张不同构图的插画，分色阈值与背景模型就失效 |
| 🚫 **它不主张** | **没有任何一块板被真正制造过**；板上没有元器件、没有网络、没有电气功能，铜是**装饰性导体**（`out/report.md` §6、`docs/IMAGE2PCB.md` §6） |

---

## 真实案例：舞狮鲸娘（880×1280 深蓝全出血底 → 71.05 × 91.25 mm 角色剪影）

一张四边无边框的深蓝底插画，六段全链产出一块 **71.05 × 91.25 mm** 的单件板（`as-of 2026-12-11 13:45`，
修板形之后；只修几何、还没修板形时是 72.2 × 92.325 mm）。**它曾经是一块裁切矩形**，这是本案例最值钱的
一段历史：`crop` 当时是 `28,169,782,1136`（754×967，**正好等于主体 bbox**），裁完画面里一点背景都不剩，
`bgmodel.border_connected_background()` 找不到背景；**并且** `imageMode` 缺省 `off`，bgmodel 根本不被
调用 —— **两个条件缺一不可**，只改一个板形仍然是矩形。于是 `art` = 整幅裁切框（`body_area_px = 729,118`
= `754 × 967`），`GKO` 1 环 / 32 顶点 / 6666.09 mm² ≈ 外框 6665.87 mm²，而 `S6` 照样 `PASS 15/17`
—— **闸门不量板形**（见下表「板框 IoU」行）。改成 `crop` 全幅 880×1280 + `imageMode: "auto"` 之后
`s2` 才走 `bgmodel`（`bg_share 0.49836`、`is_full_bleed false`），`art` 变成角色（占设计帧 **49.01%**），
`GKO` **1 环 / 2327 顶点**，板 → **71.05 × 91.25 mm**（面积 −23.4%，**外框变了就是另一个件**）。
这个案例现在是仓库的
**异色底板回归基线**：配置 [`examples/whale-lion/config.json`](examples/whale-lion/config.json)、
机器可读期望值 [`examples/whale-lion/EXPECTED.json`](examples/whale-lion/EXPECTED.json)、
逐项说明 [`examples/whale-lion/README.md`](examples/whale-lion/README.md)。

![舞狮鲸娘板（s5 从 Gerber 回读渲染；成品模拟，不是实物照片）](examples/whale-lion/preview/render_front.png)

| 项 | 值 |
|---|---|
| 源图 | 880×1280 全出血深蓝底插画，四边无边框 |
| 板 | **71.05 × 91.25 mm** 单件板（**5103.72 mm²**），双面（GBL 实心铺铜 4,662,163 px，`s6` 的 `backcopper` 门）。板形 = **角色剪影**，见下一行 |
| 板形 | **角色剪影**：`GKO` **1 个环 / 2327 顶点 / 5103.72 mm²**，板面积 / 自身 bbox = **0.78721**，四个 365×365 角块的 board 占比 **3.7% / 11.8% / 0% / 0.24%**（四角都是背景），`preview/render_front.png` 四角像素 `[0,0,0]`。历史（**别删**）：修板形前 `crop` = 主体 bbox + `imageMode: off` ⇒ `art` = 整幅裁切框 ⇒ `GKO` 1 环 / **32 顶点** / 6666.09 mm² ≈ 外框，**矩形是定义上的必然**（`_reports/artpcb/SHAPE-FIX.md`） |
| 板框 IoU | **0.78663**（`examples/whale-lion/preview/metrics.json` 的 `iou.board`）。**语义变了**：`s5` 的 `src_board = src != BLACK`，而深蓝底被判 NAVY（black 0.0%）⇒ `src_board` ≡ 整帧；修板形前板框就是整帧 ⇒ 比值**定义上恒为 1**（`0.99996` 是定义必然 + 栅格误差，**不是形状吻合度**）。现在渲染栅格 = 板自身 bbox ⇒ 这个数 = **板面积 / 板 bbox 面积**（21.3% 的 bbox 是板外）。**它仍不是「与源图角色轮廓的形状吻合度」** —— 形状证据看 `GKO` 顶点数 32→2327、面积/bbox 1.0→0.787、四角占比 |
| s1 分类 | 修板形后（`imageMode: auto`，全幅判 `fullcolor`）：navy 73.46%（含深蓝背景）/ gold 15.55% / midblue 6.04% / white 4.95% / black 0；色板仍是 `adaptive_lab` + `gold_chroma=8.0`。修色板后、修板形前（裁切图）：navy 59.58%（铜）/ gold **23.86%** / white 7.92% / midblue 8.64%；默认 `gold_chroma=20` 首跑：navy 52.71% / white 27.68% / gold **0.03%** / black 1.67% |
| 色层 IoU（修板形后） | gold **0.93947** / white **0.79804** / navy **0.53734** / midblue **0.45938**（修板形前 0.93916 / 0.79434 / 0.88137 / 0.48174）。navy 0.88→0.54 **不是退化**：`src_navy` 含整片深蓝背景（73.46% 帧），板缩成剪影后背景不再算铜，并集变大；midblue 同理 —— 板从整幅矩形 6665.6 mm² 缩到剪影 5103.72 mm²，**各色分母跟着变，跨板尺寸不能比这个数** |
| S6 | **`PASS 15/17`**（15 passed + 2 `DECLARED-ABSENT`：`gko.cutout_is_ring`、`lanyard` 按 `lanyard.enabled=false` 声明缺失；`n/a` 留在分母、**不计通过**）。`edge.copper / maskopen / silk = 0.4507 / 0.5303 / 1.4773 mm`（规则 0.25）。板是剪影后铜离板边**天然 ≥0.5 mm**（板 = 剪影 + 0.5 mm 边距），`_clamp` 零裁剪；修板形前是 `0.5006 / 1.300 / 0.550`。**「按给定判据通过」≠「这块板被验证过」** |
| 全链 | 冷跑 **893.27 s**、`exit 0`、`S6=PASS 15/17`（`_reports/artpcb/work/task26-shape-run.log`）。同一条链四个阶段的读数不同：① 量具假绿 `PASS 15/17` → ② 只修量具 `FAIL 2/17` → ③ 只修几何 `PASS 15/17`（807.59 s）→ ④ 修板形 `PASS 15/17`（893.27 s，**当前**）—— **引用任一读数都必须带阶段 + as-of**（`examples/whale-lion/EXPECTED.json` 的 `s6_history` 是五步，多一个「修色板」节点，阶段划分见 `AGENTS.md`） |

这个案例解决了什么（五条都给机制）：

1. **深色全出血底的能量出主体 bbox —— 但它长期是空转的**（**仓库既有能力，不是本次新增**）：`tools/bgmodel.py::border_connected_background()`
   用边框种子色 + 连通域判背景，`subject_from_bg` 给出主体掩膜 —— 实测 bg **49.57%** / subj **48.84%**、
   bbox `(35,176,775,1128)` = 741×953，与独立口径（二次曲面背景 + `dev>45` 逐像素）的 737×951 差 ≤4 px。
   **但它以前一次都没被调用**：`s1_classify.py:579` 的 `imageMode` 缺省 `off` ⇒ `s2_binary.py` 走 legacy
   `body_mask()`；再加上 `crop` 贴着主体、画面里没有背景可抠 —— 两个条件缺一不可。现在 `crop` 全幅 +
   `imageMode: "auto"`，`s2_report.body.mode` 变成 `bgmodel`，`GKO` 32 → **2327** 顶点
   （`EXPECTED.json` 的 `open_issues.board.silhouette` 已 `resolved`）。**判据**：`s1_meta.json` 的
   `image_mode` 必须是 **`fullcolor`** —— 判成 `flat` 时 `art_flat.py:123` 的 `frame_art=True` 会把 art
   打回整幅、板形又变回矩形（原图直判是 `halftone`，JPEG 噪点误判；上采样到设计帧才是 `fullcolor`）。
2. **浅暖色进不了沉金，根因是 `gold_chroma` 默认值太严**：默认 `20` 对奶油 `#F2E7D2`
   （L\*91.86 / b\*+9.42，chroma 9.42）**失明**，GOLD 类 0 像素 ⇒ gold IoU 0.1758。
   改 `paletteMode=adaptive_lab` + `adaptive.gold_chroma: 8.0`（8.0 落在实测空隙 `(6.79, 9.42)` 内，
   基准板上 Δgold=0.0000）后 gold IoU **0.1758 → 0.93922**（阶段③ 0.93916、阶段④ 修板形后 0.93947，
   见下表）、s1 的 gold 占比 0.03% → 23.86%。
3. **`classify_anchored()` 收不到配置是真接口缺口**：它此前把判据写死，调用方给对了色板也分不对；
   现在接受 `config=None` 并原样透传给 `map_clusters()`，同时回传 `class` / `class_shares`
   （`tools/palette.py`，纯增量，该模块 selftest 16 → 20 条）。
4. **`edge.*` 三门曾把「没量到」判成「通过」**（**2026-12-11 已修**，这是**阶段①②**）：两个错叠在一起 ——
   ① `geo.edt()` 在 board 覆盖整幅栅格时没有 False 像素、返回哨兵 `1e9`，闸门 `d >= 0.25` 于是恒真 ——
   这块板三门的读数都是 `1000000000.000 mm`；② `edt` 返回的是**像素**却直接与**毫米**规则比，
   判据被放宽 `px_per_mm` = **40×**。真值（阶段②，只修量具、还没修几何）：板边 1 px 环上有 12,998 个铜像素，
   `edge.copper` **0.0250 mm**、`edge.silk` **0.0250 mm**（规则 0.25）⇒ `S6=FAIL 2/17`。
   判据：拿到哨兵必须判 FAIL / 未量到，永远不能判 PASS；`value_mm` 必须真的是毫米。
   钉住它的是 `tests/test_s6_edge_sentinel.py`（7 条），`AGENTS.md` §工艺下限 · 量具自身也是判据。
5. **`edge.*` 变绿靠的是几何，不是阈值**（**2026-12-11 同日最后一笔，阶段③**）：阶段②那两条真红说明
   问题不在判据而在板边 —— `board = dilate(art, 0.5 mm)` 被栅格框裁掉，四边全出血时留边塌成 0。两处改动：
   ① `tools/s2_binary.py:591` 先 `pad` 出 `ceil(margin_px)+2` 再 `dilate`（`:614`）—— **这块板三门全靠它**
   （`0.0250 → 0.5006 / 1.300 / 0.550`，s3 的 `_clamp` 零裁剪）；② `tools/s3_art.py:221-241` 的 `_clamp()`
   把成品夹到 `erode(board, edge_px)` 内（基准板靠它收口，这块板没触发）。代价：外框
   **71.20 × 91.325 → 72.2 × 92.325 mm**（+1.0 × +1.0 mm，面积 +2.51%），仍在 ≤100×100 mm 档内。
   阈值 `edge_clear_mm = 0.25` 与 `min_feature_mm = 0.127` **全程一个都没动**。
   **阶段④ 修板形之后同一块板变成 `0.4507 / 0.5303 / 1.4773 mm`**（板 = 角色剪影 + 0.5 mm，铜离板边天然
   ≥0.5 mm，`_clamp` 仍零裁剪），阈值同样一个都没动；外框跟着变成 71.05 × 91.25 mm。三阶段表 + 阶段④
   见 `AGENTS.md`。

**与第三方 skill `pcb-art-board` 的关系。** 那是**另一条独立实现**（不在本仓），同一张图也做出来了，
并且能直接写进嘉立创 EDA 专业版（48/48 图元、DRC 0、金区 30.2%）。两者价值不同：`pcb-art` 的是
**闸门与可复现**（17 门 DFM、内容寻址缓存、逐层 IoU 对账），`pcb-art-board` 的是**直写 EDA 的通道**。

**两条完全不同的代码路径，板尺寸差 0.02 mm**：skill 出的是 **71.03 × 91.24 mm**（板面 5156.87 mm²，
`_reports/artpcb/SPEC.md:74`），本仓修板形后是 **71.05 × 91.25 mm**（板面 5103.72 mm²）—— 尺寸差
**0.02 mm**，板面差 1.0%（剪影简化的取舍不同）。两个实现没有共享任何几何代码，却各自把同一张图算成
同一个剪影闭环（本仓 `GKO` 1 环 / 2327 顶点），**这条交叉验证比任何单侧读数都有说服力**。
注意：这张图在 `pcb-art` 侧现在是 `S6=PASS 15/17`（2 门声明缺失）、`edge.copper 0.4507` /
`edge.maskopen 0.5303` / `edge.silk 1.4773 mm`（`as-of 2026-12-11 13:45`，修板形后；只修几何时是
`0.5006 / 1.300 / 0.550`；只修量具时 `0.0250 / 0.8000 / 0.0250`、`FAIL 2/17`）。
**「按给定判据通过」不等于「这块板被验证过」** —— 它没有被制造过，两份实现的边距/简化口径也不同，
别把 `15/17` 当成跨实现的共识。

```powershell
pwsh -NoProfile -File run.ps1 -Config examples/whale-lion/config.json -OutDir out/whale -WorkDir work/whale
```

---

## 快速开始

环境：Windows + PowerShell 7。解释器是写死在脚本里的那个（`run.ps1:59`、`tools/CONTRACT.md` §运行环境）：

```
C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
```

**Python 3.12.14 / numpy 2.3.5 / Pillow 12.3.0，没有 scipy / opencv / skimage / shapely** —— 所有
几何算法（EDT、形态学、连通域、轮廓跟踪、Douglas-Peucker、Taubin 平滑）都在 `tools/geo.py` 里
自己实现（`tools/CONTRACT.md` §模块 1）。实测版本号见本文末「本机环境」。

```powershell
# 全链（默认走内容寻址缓存：热跑约 1 秒，冷跑约 16 分钟）
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1

# 只跑一段 / 从某段续跑 / 强制冷跑 / 先清缓存
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 -Only s6_dfm
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 -From s3_art
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 -NoCache
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 -ClearCache
```

`run.ps1` 的参数以代码为准，**只有七个**（`run.ps1:42-50`）：

| 参数 | 默认 | 作用 |
|---|---|---|
| `-From` | `s1_classify` | 从某段开始跑（段名只能是 `s1_classify / s2_binary / s3_art / s4_emit / s5_preview / s6_dfm`） |
| `-Only` | 空（跑全部） | 只跑某一段 |
| `-Config` | 空（`config.json`） | 换一份配置；同时会启用「隔离镜像 root」模式 |
| `-OutDir` | 空 | 隔离模式的交付物落地目录（`gerber/`、`preview/`、`Gerber.zip`） |
| `-WorkDir` | 空 | 隔离模式的中间产物目录 |
| `-NoCache` | off | 不走缓存、也不写缓存 |
| `-ClearCache` | off | 先删 `out\_cache` 再跑 |

**没有 `-Stage` 这个参数。** 双面板（`s0_dual`…`s6b_dfm_dual`）**不在** `run.ps1` 的六段里，
它按 `out/DUAL-DELIVERY.md` §复现命令 手工逐段跑（那一页写的解释器是 `F:\ANACONDA\1\python.exe`，
本仓库其余脚本用的是上面那个 runtime python）。

> **缓存是按内容寻址的，改了就 MISS。** 键里含「该段源码字节 + 它 import 的模块字节 + 读到的配置子集」——
> 所以你改了一个 `tools/*.py` 或一个 `config` 值，相关段会**真的重算**（s2 / s3 是大头，单段 5–8 分钟）。
> 「热跑 1 秒」只在**代码与配置都没动过**时成立。这条不是缺陷，是它不给你陈旧结论的代价。

跑完你会得到（`out/report.md` §2）：

```
out/gerber/  art.{gko,gtl,gbl,gts,gbs,gto,gbo,gtp,gbp} + art-npth.drl   10 个制造层文件
out/Gerber.zip                                                        上传这一个下单
out/preview/ render_front.png / render_layers.png / compare.png / metrics.json
work/        s1_classmap.npy / s2_masks.npz / s3_geo.json / s4_emit.json / s6_dfm.json …
```

下单参数与两个必踩的坑（异形板框、挂环是铣切不是钻孔）见 [`docs/ORDER.md`](docs/ORDER.md)。

---

## 它现在真的能做到什么

| 能力 | 读数 | 出处 |
|---|---|---|
| 单面板全链跑通且达标 | 六段全部跑完、`exit 0`、**`S6=PASS 17/17`**（2026-12-11 修几何后；阶段② 只修量具时是 `FAIL 3/17`，阶段① 的 `PASS 17/17` 是假绿）；`edge 0.2828 / 0.3182 / 0.4697 mm` | `work/s6_dfm.json`、`_reports/artpcb/work/task22-base-run.log:67`；历史 `out/_probe/dfm-fix/run-final-cached.log:62`（as-of 2026-12-09） |
| 板尺寸落在最便宜档 | **89.400 × 96.475 mm**（嘉立创 ≤100×100 mm 档；修几何前 88.40 × 95.975） | `work/s6_dfm.json` 的 `gko.size`、`out/preview/metrics.json`；旧读数见 `out/_fullrun.log:26`、`out/report.md:17` |
| 原图还原度（IoU） | board **0.94637** / gold **0.89277** / white **0.76826** / navy **0.85136** / midblue **0.41394**（2026-12-11 修几何后；修前 0.9481 / 0.89449 / 0.77336 / 0.80457 / 0.37829） | `out/preview/metrics.json` 的 `iou` 块 |
| 工艺下限 | 铜 **0.150** mm、开窗 0.158 mm、丝印 0.180 mm（下限 0.127 / 0.127 / 0.15） | `work/s6_dfm.json` 的 `width.*` 门（修几何前 铜 0.180） |
| 丝印离开窗 | 0.177 mm（下限 0.08） | 同上 `silk.to_mask` 门 |
| 挂环 | 孔 ⌀7.1 mm、环壁 1.025 mm（下限 1.0）、720/720 条射线有材料 | 同上 `lanyard` 门 |
| 铜间距 | **38 → 38** 连通域、**0 处桥接**（修几何前 43 → 43） | 同上 `gap.copper` 门 |
| 第三方闸门认可几何 | `gerber.outline / gerber.copper / gerber.mask.top / gerber.silk.top / drill.unique` 全 PASS；整体退 **0 / 0 阻断 / 1 警告**（as-of 2026-12-09；`docs/FABCHECK_NOTE.md` 记的是**接入 `board-manifest.json` 之前**「整体退 1、7 条阻断」的旧状态） | `docs/FABCHECK_NOTE.md` §已经通过的部分、`docs/IMAGE2PCB.md` §6 末段、`out/board-manifest.json` |
| 确定性 | 同一输入 → 逐字节相同的 Gerber（9 个层文件两次生成 sha256 全同） | `out/report.md` 开头 |

### 缓存：冷跑 ~16 分钟 → 热跑 ~1 秒

| 项 | 读数 | 出处 |
|---|---|---|
| 冷跑（六段 CACHE=MISS） | **936.73 s（15 min 37 s）**；分段 s1 15.36 / s2 539.42 / s3 294.10 / s4 0.75 / s5 14.46 / s6 72.64 s | `docs/IMAGE2PCB.md` §8 表 |
| 冷跑（修 DFM 后复跑整链） | `RUN_WALL_SEC=938.4`（s2 487 s + s3 292 s 是大头） | `out/_probe/dfm-fix/REPORT.md` §3.1 |
| 热跑 | **0.96 s**，六段全 `CACHE=HIT`，`TIMING s4+s5+s6=0.46s` | `out/_probe/dfm-fix/run-final-cached.log:13-67` |
| 热跑（另一版读数） | 0.87 s（`.gitignore:26`、`.github/workflows/ci.yml:18` 的口径）/ 1.19 s（`docs/IMAGE2PCB.md` §8 表） | 三处都是实测值，差在不同代码状态与机器负载 |
| 逐字节一致 | **21/21** 个产物 sha256 完全相同（含 `Gerber.zip`） | `out/_cache/_logs/cold-snapshot-20261209-134853/HASHES.txt`（21 行）、`docs/IMAGE2PCB.md` §8 |
| 逐字节一致（含 work/） | **31/31** 个产物 sha256 完全一致、0 mismatch | `out/CORPUS-REPORT.md:233`、`out/corpus/_baseline-sha256.txt`（31 行） |

缓存的键 = `sha256(协议版本 + 该段源码字节 + 它 import 的 geo/gerber 字节 + 它实际读到的配置子集
+ 每个上游产物的 sha256)`（`docs/IMAGE2PCB.md` §7）。命中就恢复产物字节并重放 stdout，**不启动**
该段进程；`exit=2`（缺文件/读不了层 = 这台机器此刻的环境问题）**永不入缓存**（`tools/cache.py:53`
的 `CACHEABLE_EXITS = (0, 1)`）。

---

## 它现在做不到什么（这一节是仓库信誉所在）

### 泛化未证明（四图语料 0/4 全链绿）

四图语料（`tests/corpus/`）全链冷跑：**0/4 全链绿**，但 **4/4 都有 s6 结论**（`out/CORPUS-REPORT.md` §2、§3）。
准确的说法是「**4 张里只有 1 类（基准图那一类）是真正可行的一类**」——`02`/`04` 是真实不可制造，
`03` 的板形根本不存在，`01` 只是被 26 px/mm 的偏低栅格拖掉一条门：

| 图 | s1–s5 | s6 结论 | fabcheck | 为什么 |
|---|---|---|---|---|
| `01-source`（= `source.jpg` 字节副本） | 5/5 PASS | **FAIL 1/17**（`gap.copper`：26 px/mm 下 29 个铜组件里 1 对被 0.064 mm 闭运算桥接；`as-of 2026-12-09`，未按新量具复跑） | 退 0 / 0 阻断 | 设计栅格从 40 降到 26 px/mm 的**预期代价**；同一张图在 40 px/mm 下是 `as-of 2026-12-09` 的 43 组件、0 桥接、17/17 —— **2026-12-11 修几何后基准板是 38 组件、0 桥接、`PASS 17/17`** |
| `02-lineart`（白底黑线） | 5/5 PASS | **FAIL 3/13** | 退 1 / 3 阻断 | **GTL 空层**（顶层铜 0 图元）+ GTS 空层：剪影反转，线全被当背景，**真实不可制造** |
| `03-saturated`（满幅撞色） | 5/5 PASS | **FAIL 2/17** | **退 0 / 0 阻断** | 板就是**整幅画面**（s1 前景 100.00%），**板形不存在** —— 但 `fabcheck` 退 0 |
| `04-halftone`（网点） | 5/5 PASS | **FAIL 3/15** | 退 1 / 1 阻断 | **GTS 空层**（顶层阻焊 0 图元）：网点图没有可显影的开窗，**真实不可制造** |

读数出处：主表 `out/CORPUS-REPORT.md:88-93`，`01` 的 `gap.copper` 细节在同文 §5.1，`02`/`04` 的空层在
§5.2 与 §3 补充读数表，`03` 的「17 门全绿 = 板形不存在」在 §11（第 306 行）。

> ⚠ 上表的 s6 判定是 `as-of 2026-12-09` 的量具口径，**而且这四张图没有按修好后的量具/几何复跑** ——
> 它们里的 `edge.*` 结论仍是阶段①（假绿）。基准板 `source.jpg` 在 40 px/mm 下复跑后是 **`PASS 17/17`**
> （2026-12-11 修几何后；阶段② 只修量具时是 `FAIL 3/17`），但 **26 px/mm 的语料 `01-source` 是另一份配置、
> 未复跑**，所以「40 px/mm 下 17/17」这句只对基准板成立。见 `AGENTS.md` §工艺下限 · 量具自身也是判据。

> **「通过了」≠「对了」。** `03-saturated` 即使把「不需要挂环」声明清楚也会拿到 `S6=PASS 15/17 + 2 n/a`、
> 退出码 0，但它的板是整幅画面、`board IoU 0.99775` 只是「剪影 = 画面」在定义上的必然 —— 所以
> **`fabcheck` 绿 ≠ DFM 绿 ≠ 板对了**（`out/CORPUS-REPORT.md` §11）。

### 语料本身也是合成的

`tests/corpus/02-lineart.png`、`03-saturated.png`、`04-halftone.png` 由 `tests/corpus/make_corpus.py`
生成，`01-source.jpg` 是 `source.jpg` 的字节副本（`out/CORPUS-REPORT.md` §11）。真实插画的笔触、渐变、
噪点、扫描摩尔纹，一项都没覆盖。

### 没有任何一块板被制造过

全部结论都是**文件层面 + 几何层面**的判断（`out/report.md` §6、`docs/IMAGE2PCB.md` §6）。没有板被送厂、
铣切、贴片、通电、测量过。

### 没有元器件、没有网络

铜是**没有网络的孤岛**（`docs/FABCHECK_NOTE.md` §电气语义）：Gerber 只回答「哪里有铜」，不回答
「这是不是电路」。所以「短路」在本板上没有意义，`BOM.xlsx` / `PnP.csv` / `Netlist.json` / `TestPoints`
**刻意不造** —— 造一份假的等于把空板描述成能贴片的板。

### 已知的视觉差异（不是 bug）

白丝印被金线切成小块（丝印必须离开窗 0.08 mm）、细排线比原图少（0.05–0.12 mm 的线低于 0.127 mm
下限，本版**删掉 346 条**而不是吹粗）、角色周围一圈 0.5 mm 纯蓝描边（外扩留边）、挂环孔比原画小 9%。
逐条见 [`docs/LAYERS.md`](docs/LAYERS.md) 与 `out/report.md` §5。

---

## 六段流水线各自在做什么

一句话一段（提炼自 `docs/IMAGE2PCB.md` §3 那张表 —— 它把这个逆向问题写成
「带工艺可行域的逆问题」，六段是六次**往可行域投影**）：

| 段 | 做什么 | 产物 |
|---|---|---|
| `tools/s1_classify.py` | **定义参考层**：规则/阈值把 RGB 分成 black/navy/midblue/white/gold(+deepblue/skin) | `work/s1_classmap.npy`、`s1_rgb.png`、`s1_meta.json` |
| `tools/s2_binary.py` | **拓扑可行**：取剪影、外扩 0.5 mm 成板框、找封闭孔铣挂环、删碎屑 | `work/s2_masks.npz`、`s2_report.json` |
| `tools/s3_art.py` | **逐层约束投影**（核心）：删不可制造的细线 → 只加不减补宽 → 层间拉净空 → 平滑/简化 | `work/s3_geo.json` |
| `tools/s4_emit.py` | **纯编码**（无决策）：多边形 → Gerber/Excellon + `Gerber.zip` | `out/gerber/*`、`out/Gerber.zip`、`work/s4_emit.json` |
| `tools/s5_preview.py` | **目标函数求值**：从 Gerber 回读渲染 → 与参考层比 IoU | `out/preview/*`、`metrics.json` |
| `tools/s6_dfm.py` | **独立约束复核**：不信计划，重新解析 Gerber/钻孔 → 17 条闸门（三态 `PASS/FAIL/DECLARED-ABSENT`） | `work/s6_dfm.json`、退出码 `0/1/2` |

双面板是另一条链（板框取两面并集，底层用背视图 X 镜像）：
`s0_dual`（裁切/去底/分类/镜像/配准）→ `s2b_dual`（板框并集）→ `s3_art`（逐面）→ `s4b_emit_dual`（正反六层）
→ `s5b_preview_dual`（正反预览）→ `s6b_dfm_dual`（**22 道门**）。读数：板 **68.00 × 77.88 mm**、
DFM **22/22** 全过（`out/DUAL-DELIVERY.md:5`、同文 §DFM 闸门：22/22）。

---

## 目录结构

```
pcb-art/
├── run.ps1                     全链入口（六段 + 缓存 + 隔离模式）
├── config.json                 单面板配置（几何参数与工艺规则都在这）
├── config-dual.json            config-dual-hd.json   双面板配置
├── config-corpus-0{1..4}-*.json  四图语料配置（26 px/mm）
├── source.jpg                  单面板源图（1930×1168，裁切后 934×1044）
├── char/sheet.jpg              双面板源图（立绘三视图，1448×1086）
├── tools/                      23 个 .py + CONTRACT.md（冻结接口约定），见下表
├── tests/                      run_tests.ps1（薄包装）/ run_tests.py（唯一测试表，11 组）
│                               repo_check.py（仓库自检 7 条）/ 10 个 test_*.py / eval_palette.py
│                               corpus/（4 张语料图 + make_corpus.py）
├── .github/workflows/ci.yml    CI：先 repo_check、再 11 组测试，Windows + Linux 两平台
├── docs/                       导航见 docs/README.md
├── out/                        交付物与读数（见下「哪些入库」）
└── work/                       六段中间产物 —— 全部可重算，**不入库**
```

`tools/` 的 23 个模块：

| 模块 | 职责 |
|---|---|
| `geo.py` | 栅格几何基础库（冻结接口 v1，`CONTRACT.md`）：精确 EDT、形态学、label、fill_holes、skeleton、裂缝跟踪轮廓、DP 简化、Taubin、`widen_to_min_width`、`narrowest_per_component` |
| `gerber.py` | Gerber RS-274X 写/读/光栅化 + Excellon 钻孔（冻结接口 v1，`CONTRACT.md`） |
| `cache.py` | 内容寻址增量缓存（六个 stage 的 key 契约） |
| `metrics.py` | 读数聚合器 / 改前改后对比器：**只读上游产物、只做聚合**，不重算 IoU、不重数 DFM 门（口径只有一份实现） |
| `s1_classify.py` `s2_binary.py` `s3_art.py` `s4_emit.py` `s5_preview.py` `s6_dfm.py` | 单面板六段 |
| `s0_dual.py` `s2b_dual.py` `s4b_emit_dual.py` `s5b_preview_dual.py` `s6b_dfm_dual.py` | 双面板五段（`s3_art` 复用） |
| `test_geo.py`（520 断言）`test_gerber.py`（88 断言） | 基础库自测，被测试入口（`tests/run_tests.py`）调用 |
| `palette.py` | CIE-Lab 调色板量化器：**量具**，只被 `tests/eval_palette.py` 引用，主线不用 |
| `modes.py` `bgmodel.py` | 图类判别（fullcolor/lineart/flat/halftone）与背景模型：只在 `config` 里 `imageMode: "auto"` 时被 s1/s2 延迟 import |
| `specks.py` | 碎片清理（并回邻色，不直接删）：按配置启用时被 s2 延迟 import |
| `silhouette.py` `smoothbuf.py` | 剪影量化指标 / 缓冲往返圆滑：**候选模块**，目前只被 `tests/test_silhouette.py`、`tests/test_smoothbuf.py` 引用 |

**`out/` 里哪些入库**（规则与理由写在 `.gitignore` 顶部）：

| 入库 | 不入库（可由 `run.ps1` 重出） |
|---|---|
| `out/gerber/*`、`out/Gerber.zip`、`out/dxf/*`（8 个 DXF） | `out/_cache/`（108 MB，价值是「热跑 0.96 s」而不是提交） |
| `out/preview/render_front.png`、`metrics.json` | `out/preview/compare.png`、`render_layers.png`、`dual_*.png` |
| `out/*.md`（`report.md` / `DUAL-DELIVERY.md` / `CORPUS-REPORT.md` / `DXF-RESEARCH.md`） | `out/_probe/`（探针与一次性分析）、`out/_bak-*/`、`out/corpus/*/{work,gerber,preview}`、`out/PCB-ART-DUAL-PACKAGE.zip` |
| `out/baseline-snapshot-*/SHA256.txt`（29 个源文件的 sha256 基线） | `/work/`（全部中间产物）、`config.json.bak-*`、`*.orig` |

`.gitattributes` 把所有文本钉成 LF、把 Gerber/钻孔/图片钉成 binary —— 因为本仓库的判据之一就是
**逐字节 sha256 比对**，autocrlf 会在 checkout 时改字节，那不是判据错了，是版本控制偷偷改了输入。

---

## 读数去哪查

| 想知道 | 去哪看 |
|---|---|
| 单面板交付读数（尺寸、17 门明细、IoU、已知视觉差异） | [`out/report.md`](out/report.md) |
| 双面板交付读数（22 门、DXF、三处细节丢失的根因） | [`out/DUAL-DELIVERY.md`](out/DUAL-DELIVERY.md) |
| 四图语料读数（哪个图红在哪条门、分母为什么是 13/15/17） | [`out/CORPUS-REPORT.md`](out/CORPUS-REPORT.md) |
| 原理（为什么这是个逆问题、IoU 的天花板、下一个该优化的量） | [`docs/IMAGE2PCB.md`](docs/IMAGE2PCB.md) |
| 颜色 → 物理层映射、两档蓝为什么只能这么做 | [`docs/LAYERS.md`](docs/LAYERS.md) |
| 嘉立创下单参数与两个必踩的坑 | [`docs/ORDER.md`](docs/ORDER.md) |
| 和 `pcb-auto` 的 `fabcheck` 口径对照（哪些阻断是「0 器件的正确物理状态」） | [`docs/FABCHECK_NOTE.md`](docs/FABCHECK_NOTE.md) |
| 改代码前必须知道的六条几何不变量与缓存纪律 | [`AGENTS.md`](AGENTS.md) |
| 各次修复的完整证据（两把尺子、挂环三态） | `out/_probe/dfm-fix/REPORT.md`、`out/_probe/lanyard/REPORT.md`（**本地证据**，见下） |

> **关于「本地证据」**：出处以 `out/_probe/…`、`out/_cache/…` 开头的读数，是**本机证据** —— 这两个目录被
> `.gitignore` 排除（体积与一次性性，理由写在那里），**新 clone 里看不到原始日志**。请按「本机可复核、
> 远端不可看」理解；能直接在仓库里打开的出处在同一行里也已给出（`out/_fullrun.log`、
> `out/preview/metrics.json`、`out/*.md`、`docs/*.md`）。这类读数不因为不可见就变得更可信或更不可信 ——
> 它只是**需要在本机重跑才能核对**。
> 另一类出处以 `_reports/…` 开头：那是工作区根目录下的验证产物（**同样不入库**），本文 2026-12-11 的
> `edge.*` 三阶段读数与全链日志就在 `_reports/artpcb/work/` 与 `_reports/artpcb/EDGE-GEOMETRY-FIX.md`。

---

## 本机环境（实测）

```
Python   C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
         3.12.14 (MSC v.1944 64 bit) / numpy 2.3.5 / Pillow 12.3.0 / 无 scipy、无 opencv、无 shapely
shell    PowerShell 7（pwsh）
测试     pwsh -NoProfile -File D:\dsh\ws\pcb-art\tests\run_tests.ps1
         → TESTS GREEN 11 组 / 11 组通过 · 断言 836 条 · 累计 14.04s（2026-12-11 复跑），exit 0
仓库自检  python D:\dsh\ws\pcb-art\tests\repo_check.py
         → REPO_CHECK GREEN checks=7/7，exit 0（2026-12-11 复跑）
```

**两个入口，一个测试表。** `tests/run_tests.ps1` 只是薄包装：它找到 python，把活交给
`tests/run_tests.py`（测试表**只有这一份**，`run_tests.ps1:17-21` 写明了为什么不能各写一份表）。
11 组 = invariants(6) / cache(8) / palette(9) / metrics(9) / silhouette(26) / smoothbuf(112) /
specks(9) / modes(42) / geo(520) / gerber(88) / s6_edge(7)，合计 **836 条断言**（2026-12-11 复跑 exit 0）。

`tests/repo_check.py` 是**另一件事**，别混：它检查「这个仓库能不能被别人干净 clone 并跑起来」
（R1 大文件 / R2 该忽略没忽略 / R3 密钥 / R4 必需文件 / R5 语料完整性 / R6 `cache.py` 的
`code_deps` 覆盖率 / R7 目录可改名可移植），7 条判据各带反证（`--selftest`）。

`tests/eval_palette.py` 是**评估工具**（输出一张调色板对照表，会写 `out/corpus/palette-eval.md`），
不是断言测试，默认**不进**测试表；要跑加 `--include-eval`。

---

## 许可与免责

- **MIT**，全文见 [`LICENSE`](LICENSE)。覆盖范围、第三方组件、以及「没有一块板被制造过」这条
  免责声明为什么**故意不追加到 LICENSE 正文**（追加会让 GitHub 把许可证识别成 `NOASSERTION`），
  见 [`NOTICE.md`](NOTICE.md)。
- **不提供任何担保。** 软件按「现状」提供。
- **不经独立复核不要下单。** 本仓库的 `s6_dfm.py` 17 条门与 `pcb-auto` 的 `fabcheck` 都是
  **按公开规则写的近似检查**，不等于嘉立创自己的 DFM 系统（`out/DUAL-DELIVERY.md` §必须说清楚的事实 1）。
  首样请先看三处：外轮廓尖角是否崩边、金线是否断、两档蓝是否分得出来（`docs/ORDER.md` §打样建议）。
