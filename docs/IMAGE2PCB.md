# 图 → PCB：这个问题的第一性原理表述

> 读者：下一个要动这条流水线的人。本文只写**能被读数证实**的东西，每个数字都标了
> 出处（`out/report.md`、`out/_fullrun.log`、`out/preview/metrics.json`、`out/preview/s6_dfm`）。
> 语料/泛化部分的量化读数以 `out/CORPUS-REPORT.md` 为准（由并行 worker 产出，本文不代言）。

---

## 1. 这不是"图像格式转换"，而是一个带工艺可行域的逆问题

输入是一张插画 `source.jpg`（裁切后 934×1044 px），输出是一组**能下单**的 PCB 层文件。
key 在这句话：**PCB 能"画"出的东西是一个极小的离散集合**。

| 我们想还原 | 工艺实际能给的自由度 |
|---|---|
| 剪影/外形 | 铣切轮廓：任意形状，但只有一种材料，且必须**单件连通** |
| 金色线稿 | 铜 + 阻焊开窗（裸铜 ENIG）：有/无铜、有/无开窗，二值 |
| 深蓝/亮蓝 | **一单只有一种阻焊油**：深浅只能靠"下面有没有铜"制造，最多 2–3 档 |
| 白丝印 | 单色白，且**不能印在开窗上**（附着力 + DRC），宽度有下限 |
| 下巴/皮肤等中间色 | 要么裸基材（开窗无铜，米色），要么铜上阻焊（深蓝），没有"浅肤色" |

所以问题是：

```
求 x = (板框 B, 顶铜 C, 阻焊开窗 M, 丝印 S)
    min  Σ_l  w_l · (1 − IoU(layer_l(x), ref_l(I)))
    s.t.  B 单连通；每层几何满足 DFM 下限（见 §4 表）
```

其中 `ref_l(I)` 是把插画按"每层语义"分类出来的参考掩膜（由 s1 定义，见 §2 的边界讨论）。
决策变量不是连续参数，而是**约 1400 万个二值像素 × 4 层**（40 px/mm 设计栅格，
约 3540×3840 px）。约束是形态学的（宽度、净空、连通性）、非凸、不可微。这就是为什么
工程上不能用求解器，只能用**贪心投影**：每一段做一个可解释的"往可行域投影"的动作，
再把剩下的误差交给下游。六段 Python 就是这条投影链。

---

## 2. 目标函数：为什么是逐层 IoU，以及它诚实的天花板

选 IoU 的理由是可测、可复现、可归因（每层一个数），不是因为它等于人的视觉判断。

必须承认它的三个失真，否则会对着数字调参：

1. **不是单调于视觉质量**。一根细线断掉，IoU 掉很多但眼睛可能不在意；一大片色偏，
   IoU 掉得少但很显眼。
2. **存在工艺决定的 IoU 上限**。白丝印必须让开每一根金线（金=开窗），所以白色区域
   一定被切碎 —— 实测 `white IoU 0.72261`（`out/_fullrun.log:21`）**不是算法没做好**，
   是这条约束的上界。板框同理：铜/开窗/丝印必须离铣切边 ≥0.25 mm，板框要在剪影外
   再扩 0.5 mm，所以 `board IoU 0.94786` 的上限 < 1 也是几何必然。
3. **权重 w_l 需要选**。面积加权（w_l ∝ 该层像素占比）是本文采用的口径，因为"每层错
   一样多的面积"更接近视觉感受。

结论：目标不是 IoU→1，而是**"在约束下达到可达上界"**。所以 §5 用"面积加权亏损"而不是
"IoU 最低的那层"来选下一步。

---

## 3. 六段启发式分别对应优化问题的哪一部分

| 段 | 在优化问题里的角色 | 具体做什么 | 代价（已知的局部最优陷阱） |
|---|---|---|---|
| `s1_classify` | **定义参考层**（决定变量取值域） | 规则/阈值把 RGB 分成 black/navy/midblue/white/gold(+deepblue/skin) | 阈值是拟合这一张图的；换图即失效 |
| `s2_binary` | **拓扑可行性投影**：单件、挂环 | 取剪影 → 外扩 0.5 mm 成板框；在原图分辨率找封闭孔 → 铣出挂环孔；删面积 <0.05 mm² 的碎屑 | 板框一旦确定，下游所有净空都被它锁死 |
| `s3_art` | **逐层约束投影**（本文的核心） | 每层用一次形态学算子把几何推进可行域：删不可制造的细线 → 只加不减地补宽 → 各层之间拉开净空 → 平滑/简化轮廓 | 各层顺序投影 ≠ 联合投影；s3 不知道 s1 的分档为什么在那里 |
| `s4_emit` | **纯编码**（无决策） | 多边形 → Gerber/Excellon + `Gerber.zip` | 无（唯一要求：显式闭合，见 `out/report.md` §3 的 G37 踩坑） |
| `s5_preview` | **目标函数求值** | 从 Gerber 回读渲染 → 与参考层比 IoU | 渲染栅格（30 px/mm）低于设计栅格，读数自带量化误差 |
| `s6_dfm` | **独立约束复核** | 不信计划，重新解析 Gerber/钻孔 → 17 条闸门 | 量具分辨率必须 ≥ 设计栅格（见 §4-4） |

一句话：**s1 是感知离散化，s2 是拓扑，s3 是约束投影，s4 是编码，s5 是目标求值，
s6 是外部审计**。启发式之所以够用，是因为约束可交换性尚可（都能写成
"先删后补、只加不减"的单调算子），而不是因为问题简单。

---

## 4. 每条工艺约束怎么进算法（含实测读数）

实测读数来自**两个代码状态**，必须分清（这是本文所有数字的口径声明）：

| 代码状态 | 出处 | s1 分档 | DFM | s5 IoU |
|---|---|---|---|---|
| A：12/07 落盘基线 | `out/_fullrun.log`、`out/report.md` | 5 档（无 DEEPBLUE/SKIN） | **17/17 PASS** | board .94786 / gold .83561 / white .72261 / navy .87892 / midblue .49950 |
| B：本次实跑 2026-12-09 14:15 | `out\_cache\_logs\cold-20261209-133652.log` | 6 档（含 DEEPBLUE/SKIN） | **16/17**，`width.maskopen 0.112 < 0.127` **红** | board .9481 / gold .82325 / white .77336 / navy .79043 / midblue .37829 |

A 是 brief 里"必须保住的基线"，但**磁盘上的代码已经不是 A**：本次冷跑（未改 s1/s2/s3 任何几何逻辑，
只加了缓存层）复现的是 B。B 的红色闸门是**既有缺陷**，不是缓存改动引入的（机制见 §5）。

板 88.40 × 95.975 mm。

| 约束 | 数值 | 进入点 | 实现 | 实测 |
|---|---|---|---|---|
| 板框外扩 | 0.5 mm | s2 | `board = dilate(art, board_margin_mm·px)` | 板 88.40×95.975 mm，单件 1 个材料连通域 |
| 板必须单件 | 1 个连通域 | s2/s6 | 删碎屑；s6 用 `label(GKO)` 复核 | `gko.one_piece 1` |
| 最小线宽/开窗 | ≥0.127 mm | s3 | 先按 `gold_thin_max_halfwidth_px` **删掉**工艺做不出的线（不是吹粗），再 `widen_to_min_width` **只加不减** | 铜 0.206 mm、开窗 0.212 mm |
| 小碎片会丢 | ≥0.05 mm² | s2/s3/s6 | 删连通域；s6 复核金碎片最小面积 | 143 个金连通域，最小 0.05688 mm²，0 个低于下限 |
| 丝印最小宽 | 0.15 mm | s3 | `open_(silk, (0.15/2 + 0.5/px)·px)` | 0.180 mm |
| 丝印附着力/离开窗 | 0.08 mm | s3 | `silk &= ~dilate(gts, s2m_base + copper_grow)`；铜补宽多少，丝印就退多少 | 0.103 mm（下限 0.08） |
| 铜/开窗离板边 | 0.25 mm | s2/s3/s6 | 靠 0.5 mm 外扩留余量；`gts &= cotton`、`silk &= erode(board, sedge)` | 铜 3.606 mm、开窗 7.211 mm、丝印 8.062 mm（远大于下限：剪影内缩所致） |
| 铜-铜间距 | ≥0.127 mm | s6 | **闭合判据**：把间距下限做成闭运算，若两处铜被并成同一连通域即违规 | 29 → 29 连通域，0 bridged |
| 单种阻焊油 | 只有一档油 | s1/s3 | 用铜的存在与否造 2–3 档深浅：DEEPBLUE(厚铜)/NAVY(铜)/MIDBLUE(无铜直盖 FR-4) | 蓝三档 IoU 0.879 / 0.500 / （deepblue 未单列） |
| 挂环孔是铣切不是钻孔 | 环壁 ≥1.0 mm | s2 | 保留原画外径，把内侧**切小**到环壁 1.0 mm；孔写成 GKO 镂空，不是钻孔 | 外径 9.295 mm、孔 ⌀7.10 mm、壁 1.025 mm、`art-npth.drl` 0 孔 |

> 上表"实测"列取状态 A（`out/_fullrun.log`）。状态 B 复跑的同名读数：铜 0.180 mm、
> 开窗 **0.112 mm（红，见 §5.1）**、丝印 0.180 mm、丝印离开窗 0.168 mm、金碎片 121 个
> 最小 0.05125 mm²、铜到板边 7.211 mm、闭合 43→43 连通域 0 粘连。

三条**量具级**的坑（不是算法坑，但会伪装成算法坑，`out/report.md` §4 有原始记录）：
1. 铜间距不能用"背景像素到铜的最近距离×2"——恒等于 1 px；必须用**闭合后连通域是否合并**。
2. 线宽不能取距离场分位——4 px 线会读成抗锯齿边缘；必须取连通域内最大内切半径。
3. 挂环壁厚不能取板框距离场最小值——孔缘本身也是板边，恒为 1 px；必须**径向**扫 720 条射线。
4. **量具栅格必须 ≥ 设计栅格**：20 vs 40 px/mm 会把 1–2 px 细颈判成断开，表现为
   "4 处间距不足"怎么调参数都不消失。这条已固化成
   `tests/test_invariants.py::test_measure_gauge_must_match_design_grid`。
5. **水印/连通域判定必须在原图分辨率做再投影回去**：截图里水印和鞋之间的一线黑缝，
   放大到 40 px/mm 后会被双线性插值填平，两者并成一个连通域，水印就进了铜层和板框。
   固化为 `test_connectivity_decided_at_source_resolution`。

---

## 5. 下一个该被优化的量（从读数算出来的，不是猜的）

### 5.1 最硬的读数：**目标函数与验收判据测量的是不同的东西**

同一次运行里，两段代码对"阻焊开窗最小宽度"给出互相矛盾的结论：

```
s3_art（优化侧，自己说合格）:  GTS width 0.304 mm (ok, min 0.127)
                               final width 0.292 mm (ok)
s6_dfm（验收侧，从 Gerber 回读）: [FAIL] width.maskopen narrowest feature 0.112 mm
                               over 121 component(s) (>= 0.127)
```

差 2.6 倍，**两个数都是对的，因为它们量的是不同的量**：

- `s3_art.py` 的收敛判据是 `0.5 · percentile(edt(gts)[gts], 50)` —— **全层所有开窗像素的
  中位半宽**。121 个连通域里最大的那几个决定了这个数，于是它读到 0.29 mm 就宣布收敛。
- `s6_dfm.py` 的判据是**每个连通域自己的最大内切半径，再取最小值** —— 即"最窄的那个
  开窗有多窄"。它读到 0.112 mm。

这和本文 §4 记的第 1、3 条量具坑是同一类错误（用全局分位代替逐连通域量），只是这次发生在
**优化侧**，而且它把验收侧判成了红。更糟的是收敛循环本身还踩了 §4 第 6 条：

```python
_w_half = 0.5 * percentile(edt(gts)[gts], 50)
_need   = _target_half - _w_half        # 实测可以落进 (0.05, 1.0) 区间
gts     = geo.dilate(gts, _need)        # 整数形态学：0<r<1 px 是空操作 ⇒ 循环白转 6 次
```

`geo.dilate(r<1)` 是空操作这一点已实测固化：`tests/test_invariants.py::
test_dilate_subpixel_is_noop_and_can_raise` 证明 100 次 0.4 px 膨胀后掩膜**一个像素都没变**。
所以 s3 的"补宽到 0.127 mm"在细开窗上从来没有真正执行过。

**结论（这就是下一个该被优化的量）**：不是再调平滑/阈值，而是把 s3 的开窗收敛判据换成
**与 s6 同一把尺**——逐连通域最窄宽度（`min over components of 2·max(edt)`），
并把 `_need` 向上取整到 ≥1 px（或直接用新的 `on_subpixel="raise"` 逼调用方暴露空操作）。
预期效果：`width.maskopen` 从 0.112 → ≥0.127，DFM 回到 17/17，同时 s5 的 gold/midblue
IoU 略升（补宽发生在被漏掉的那 121 个细开窗上，面积占比很小，不会破坏 §2 的约束上限）。

### 5.2 面积加权亏损：为什么"继续磨白丝印"是无效优化

口径：IoU 用状态 B（本次实跑）；层占比用 s1 在同一 40 px/mm 设计栅格上的分类占比
（`out/_cache/_logs/cold-20261209-133652.log` 的 s1 段，非 black = 59.29%）。
亏损 = 1−IoU，面积加权亏损 = 亏损 × 占比：

| 层 | IoU (B) | 占比 | 亏损 | 面积加权亏损 | 亏损的可优化性 |
|---|---|---|---|---|---|
| board | 0.9481 | 59.29% | 0.0519 | 0.0308 | 部分：0.5 mm 外扩是约束 |
| white | 0.77336 | 17.90% | 0.2266 | 0.0406 | **基本不可**：丝印必须让开窗（0.08 mm） |
| navy | 0.79043 | 21.94% | 0.2096 | **0.0460** | 部分：与开窗边界耦合 |
| gold | 0.82325 | 10.22% | 0.1768 | 0.0181 | 部分：0.127 mm 下限决定 |
| midblue | 0.37829 | 7.25% | 0.6217 | **0.0451** | **是**：唯一没有物理量纲的硬阈值 |

三条读数支撑的排序（不是偏好）：

1. **navy / midblue 的加权亏损最大（0.0460 / 0.0451）**，white 次之（0.0406）——但 white 的
   亏损被"丝印离开窗 0.08 mm"锁死，换不来。
2. **midblue 的 IoU 只有 0.378**，是所有层里最差，且它的亏损在可行方向上**没有被任何工艺
   约束解释**：三档蓝的边界是 `s1` 里两个手调常数（`BLUE_DEEP_V=70`、`BLUE_MID_V=132`），
   不是工艺值。
3. **有跨版本实测证据说明这条边界的影响量级**：同一张 `source.jpg`，把蓝区从 2/3 档改成
   6 档（引入 DEEPBLUE+SKIN）之后，`navy 0.87892 → 0.79043`、`midblue 0.49950 → 0.37829`
   （状态 A → B，两版都是实跑读数）。**分档一动，midblue 的 IoU 掉 0.12、navy 掉 0.09**；
   而平滑参数的影响小两个量级（`geo.py` 注释里的实测：tol 0.5→0.8 px 只让往返 IoU
   0.9997→0.9990）。

所以**第二优先**的优化是：把"蓝档划分"从亮度阈值改成可制造性驱动的两阶段决策——先决定
"这块有没有铜"（阻焊色阶唯一的物理自由度），再由油厚/遮盖力反推亮度档，即在 `s1` 的分档与
`s3` 的补宽/开窗之间做联合优化，而不是现在这样串联。

**不建议**：继续调平滑/简化（已接近上限）、继续磨白丝印（被约束锁死）、把 midblue 阈值往
IoU 好看的方向挪（那是凑数，还会破坏 navy/gold 的耦合）。

> 语料/泛化（多张异构图上的 `paletteMode=adaptive_lab`）的量化读数以
> `out/CORPUS-REPORT.md` 为准；本文只记录单图基线，不引用未实测的泛化数字。

---

## 6. 这个表述的边界（明确不是什么）

- **IoU 是代理指标**，不是视觉目标；见 §2 的三个失真。
- **参考层由 s1 定义，不是客观真值**。换一张图，`ref_l` 的定义就要重来 ——
  这是本流水线"只对一张图成立"的根源，与 §1 的表述无关，是数据问题不是模型问题。
  多图泛化（`paletteMode=adaptive_lab`）是并行的另一条工作线，其读数写在
  `out/CORPUS-REPORT.md`，本文不引用未实测的数字。
- **本板没有任何电气语义**：无网络、无焊盘、无器件，铜是装饰性导体；
  铜与铜"短路"在本板上无意义。
- **没有任何一块被制造出来过**：全部结论是文件层面 + 几何层面的判断，不是工厂实测。
- `out/board-manifest.json` 是"这块板 0 器件"的**声明**（`boardClass: decorative` +
  7 项 `declaredAbsent` + rationale），供 `pcb-auto/scripts/fabcheck.js` 抑制
  "缺 BOM/PnP/Netlist/Board.pdf/TestPoints/钻孔/钢网"这类**恰好是正确物理状态**的阻断。
  绝不许为了让闸门变绿去伪造 BOM —— 那等于把空板描述成能贴片的板。

  **实测（as-of 2026-12-09 14:36）**：`node D:\dsh\ws\pcb-auto\scripts\fabcheck.js
  D:\dsh\ws\pcb-art\out` → **退出码 0，verdict=PASS，0 阻断 / 1 警告 / 12 说明**
  （警告是 `run.missing`：缺 `_run.json`，无法核对"本次实际生效的板框"；这是说明性警告，
  不阻断下单）。在此之前同一目录曾有 7 条阻断（5 条 `file.missing` + `drill.empty` +
  `netlist.parse`），其中 6 条是"0 器件装饰板的正确物理状态"被当成缺陷 —— 七项都在
  `declaredAbsent` 里声明并由 manifest 机制抑制，**没有伪造任何一个产物**。

---

## 7. 复现与增量缓存（s4–s6 秒级重跑）

```powershell
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1                   # 全链，默认用缓存
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 -From s3_art       # 从某段续跑
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 -NoCache           # 强制冷跑
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 -ClearCache        # 先清空 out\_cache
pwsh -NoProfile -File D:\dsh\ws\pcb-art\tests\run_tests.ps1        # 全部测试，退出码即判据
```

缓存是**内容寻址**的（`tools/cache.py`），键 =

```
sha256( 缓存协议版本
      + 该 stage 的源码字节 + 它 import 的 geo.py/gerber.py 字节
      + 该 stage 实际读到的配置子集（canonical JSON, sort_keys）
      + 每个上游产物的 sha256（缺失记为 ABSENT） )
```

语义：命中 → 从 `out/_cache/<stage>/<key16>/files/` 恢复产物字节 + 重放该 stage 的
stdout（打印 `CACHE=HIT <stage>`），**不启动**该 stage 进程；未命中 → 用与冷跑**完全相同
的 argv** 起子进程，跑完把产物快照进缓存。所以"冷跑逐字节不变"是构造性保证，不是靠比对。

三条不能用陈旧缓存的情形都已固化为测试（`tests/test_cache.py`，6 条全绿）：
上游产物任何一个字节变化（s2 键变）、改了某段读的配置只让该段失效（`work_px_per_mm`
让 s1/s2/s3 失效而 s4 不动；`paletteMode` 只动 s1；`render_px_per_mm` 只动 s5）、
改 `geo.py` 让五个 importer 全部失效而只依赖 `gerber.py` 的 s4 不动。
冷/热实测读数见 §8。

---

## 8. 缓存实测（冷 vs 热，逐字节）

as-of 2026-12-09 14:15（本机 Windows，Python 3.12.14 / numpy 2.3.5 / 无 scipy；
冷跑全程独占性无保证，机器上还有别的 agent 在跑，所以冷跑比 `out/report.md` 记的
12–13 分钟更慢，见下表）。命令：

```
冷跑：pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1              (out\_cache\_logs\cold-20261209-133652.log)
热跑：pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1              (out\_cache\_logs\hot-20261209-1415.log)
比对：out\_cache\_logs\cold-snapshot-20261209-134853\HASHES.txt （21 个冷跑产物的 sha256 快照）
```

| stage | 冷跑 (CACHE=MISS) | 热跑 (CACHE=HIT) | 热跑/冷跑 |
|---|---|---|---|
| s1_classify | 15.36 s | 0.21 s | 73× |
| s2_binary | **539.42 s** | 0.17 s | 3173× |
| s3_art | **294.10 s** | 0.18 s | 1634× |
| s4_emit | 0.75 s | 0.20 s | 3.8× |
| s5_preview | 14.46 s | 0.22 s | 66× |
| s6_dfm | 72.64 s | 0.16 s | 454× |
| **合计** | **936.73 s（15 min 37 s）** | **1.19 s** | 787× |
| **s4+s5+s6** | **87.85 s** | **0.58 s** | 硬判据要求 ≤20 s，实测 **0.58 s** |

热跑日志里六个 stage 全部 `CACHE=HIT`（`hot-20261209-1415.log`）：

```
CACHE=HIT s1_classify key=a6287e29e0208138 exit=0 (hits=1)
CACHE=HIT s2_binary   key=2f461f5f2875ea2c exit=0 (hits=1)
CACHE=HIT s3_art      key=b780f05160504118 exit=0 (hits=1)
CACHE=HIT s4_emit     key=1aa1667e93c5059b exit=0 (hits=1)
CACHE=HIT s5_preview  key=6f1aba9f1fa72260 exit=0 (hits=1)
CACHE=HIT s6_dfm      key=f29cafcc065686c3 exit=1 (hits=1)   ← 见下
TIMING s4+s5+s6=0.58s (s4=0.20 s5=0.22 s6=0.16)
```

**逐字节**：冷跑后把 21 个产物（10 个 Gerber/钻孔 + `Gerber.zip` + 4 个 preview + 6 个
`work/*.json|npy`）做了 sha256 快照，热跑命中后再算一遍 —— **21/21 完全相同**，没有一个是
"内容对但编码不同"（zip 也是逐字节相同，因为它是从缓存恢复而不是重新打包）。抽样前 12 位：

```
art.gko   冷 E6CC85036739 / 热 E6CC85036739      art.gtl  冷 D4CAF44380C6 / 热 D4CAF44380C6
art.gts   冷 49F9AF7D378A / 热 49F9AF7D378A      art.gto  冷 6ED353340573 / 热 6ED353340573
metrics.json 冷 C3F62440BDAF / 热 C3F62440BDAF   Gerber.zip 冷 6326E332A48D / 热 6326E332A48D
```

`exit=1` 的那条是刻意设计：s6 现在有一个**既有**的 DFM 红门（§5.1），所以 `cache.py`
把 `exit=1`（"确定性地判定这批几何不可制造"）也当作可重放的结果，把 `exit=2`
（缺文件/读不了层 = 这台机器此刻的环境问题）排除在外，避免把瞬时故障冻进缓存。
命中时原样重放 stdout/stderr 并返回同一个退出码 —— 所以热跑仍然如实停在这个红门上，
**不会把红门伪装成绿的**。

缓存**不会**用陈旧内容：`out/_cache/<stage>/<key16>/meta.json` 里存了键与每个产物的
sha256，命中前先逐文件复核（不符即当未命中重跑）。键的失效语义由
`tests/test_cache.py` 6 条测试覆盖（见 §7），`tests/run_tests.ps1` 全绿 4/4 suites
（6 几何不变量 + 6 缓存键 + 520 geo + 88 gerber，合计 4.23 s）。

**最终复核（as-of 2026-12-09 14:36，把缓存目录备份-测试-还原之后又跑了一遍）**：
六个 stage 仍全部 `CACHE=HIT`（hits 计数已到 2），`TIMING s4+s5+s6=0.48s`，
`TIMING total=0.96s`，产物仍是上面那 21 个 sha256（未变）。两个开关各实测一次：

```
pwsh -NoProfile -File pcb-art\run.ps1 -Only s4_emit -ClearCache
  -> "cache cleared: ...\out\_cache" 然后 CACHE=MISS s4_emit ... cold_run=0.481s
pwsh -NoProfile -File pcb-art\run.ps1 -Only s4_emit -NoCache
  -> 直接重跑（STAGE_TIME=s4_emit sec=0.522），日志里没有 CACHE=HIT，也不写缓存
```


## 多图语料：首个泛化读数

- as-of `2026-12-09T16:39:27+08:00`（Asia/Shanghai）。证据：`out\CORPUS-REPORT.md`（全链数字）、`out\corpus\palette-eval.md`（s1 层对照）。
- **全链绿：0 / 4。** s1–s5 四张全 PASS（20/20 段），s6 四张全红，所以**只有 `01-source` 一张产出了 17 门结论**。
- **`01-source`：16/17**，唯一红门 `gap.copper` —— 26 px/mm 设计栅格下 29 个铜组件里 1 对被 0.064 mm 闭运算桥接（`min_feature_mm/2 = 0.0635 mm`）；同一张图在基准 40 px/mm 下是 43 组件、0 桥接、`S6=PASS 17/17`。这是**降低设计栅格的预期代价**，不是阈值问题。
- **`02-lineart` / `03-saturated` / `04-halftone`：s6 崩溃**，不是判定为红。三张都撞 `tools\s6_dfm.py:145` 的 `AttributeError: 'NoneType' object has no attribute 'get'`：`s2_binary` 报「no lanyard ring found」→ `s3_geo.json` 里 `lanyard: null` → `geo_doc.get("lanyard", {})` 对 `null` 不生效 → `lan is None`。**「板上没有挂环」这条状态在下游从未实现**（tools 只读，本轮未改）。
- **失败卡在哪条工艺下限**：`01` = 铜间距（`gap.copper` 闭运算桥接）；`02` = 顶层铜 0 图元（白底黑线导致剪影反转）+ 顶层阻焊 0 图元；`04` = 顶层阻焊 0 图元。绕过崩溃后 `02`/`04` 仍红在 `layers.present`（见 `CORPUS-REPORT.md` §6），与栅格无关。
- **`paletteMode` 在 4 图上的 s1 层差异**（本轮语料全链跑的是 legacy：`config-corpus-*.json` 未设 `paletteMode`）：`01-source` legacy gold 10.22% → adaptive_lab 15.85%、midblue 8.57% → 0.18%、deepblue 1.81% → 0.00%，blue gap +0 → +2（ENIG 金线层归属被重排）；`02/03/04` 两模式几乎无差（`fg 94.29 / 100 / 100%`，`mis_fg ≈ 100%`，`inflate +87.5 / +55.6 / +17.3 pp`）——它们的失效点在**背景/剪影模型**，换 `paletteMode` 不改结论。
- **`03-saturated` 的探针 17/17 不算成功**：它的板是整幅画面（s1 前景 100.00%），板形不存在；这个 17/17 恰好是「背景模型失效仍被判合格」的证据（`CORPUS-REPORT.md` §6、§10）。
- 语料用 **26 px/mm**，`source.jpg` 基准用 **40 px/mm**，**两者 IoU 不可混比**；跨图 IoU 只在同一栅格下成立。

