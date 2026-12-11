# PADART · 沉金焊盘点阵 / 斜线段图类（交付报告）

> as-of 2026-12-11 05:05+08。所有读数都能指到出处（文件 + 键名）；没有分母的百分比一律不写。
> 判据来源：`tools/s6_dfm.py`（17 门）、`pcb-auto/scripts/fabcheck.js`、`tools/repo_check.py`（7 检）。

> ⚠ **as-of 2026-12-11 05:05（修 `edge.*` 量具之前）**：本文件里「baseline `s6_dfm.json` 仍 `17/17`」
> 这类读数都是**假绿**（像素当毫米 40× + 哨兵 `1e9` 恒真；`work/s6_dfm.json` 至今仍是修前的陈旧产物）。
> 修后基准板真值是 `edge.copper / edge.maskopen / edge.silk = 0.0250 mm`（规则 0.25）⇒ `S6=FAIL 3/17`。
> 见 `AGENTS.md` §工艺下限 · 量具自身也是判据。

## 0 结论

| 项 | 结果 | 出处 |
|---|---|---|
| `repo_check` | **GREEN 7/7** | `python pcb-art/tests/repo_check.py` exit 0 |
| `test_cache` | **8/8** | `python pcb-art/tests/test_cache.py` exit 0 |
| `test_modes` | **42/42**（13 组 padart 判别断言 + 8 组 suitable=false 退回断言） | `python pcb-art/tests/test_modes.py` exit 0 |
| 四图 self-test | **35/35**（4 图 + 4 条预算诊断；含 suitable 判定、密度分档、点径退化反证、确定性） | `python pcb-art/tools/art_padart.py --selftest` |
| baseline 未被弄坏 | `s6_dfm.json` 仍 **17/17、failed=0**；`config.json` sha256_12 仍 `d10b350a74e0` | §5 |
| padart 全链（第三轮，与当前代码一致） | **`S6=PASS 15/17`，2 门 `DECLARED-ABSENT`（不计通过），exit 0** | `pcb-art/work/padart/s6_dfm.json` |
| padart fabcheck | **exit 0 / 0 阻断 / 1 警告 / 12 说明**，`verdict: PASS`，`可打样（decorative：按声明缺失 …）` | `node pcb-auto/scripts/fabcheck.js pcb-art/out/padart` |
| 适用性判定 | 4 张里 **1 张 suitable=true**（渐变猫），3 张 false 且 `derive()` 返回 `art=None` 退回五类语义 | §3 |

**一句话**：padart 图类在「连续调 + 单色相 + 有细节」的图上成立（渐变猫：**5 304 个焊盘**
= 5 179 点 + 125 段斜线、pitch 0.55 mm、点径 **0.2523~0.4200 mm**、min_gap **0.12982 mm**、
min_size 0.25 mm、`eda_fills` 168/180、corr **0.7608**），在平涂撞色、多色相插画、近白图上
**主动拒绝**（退回五类语义，不硬画）。**不写 17/17**：那 2 门是声明缺失，不计通过。

第一轮（未修 white）是 **14/17，1 门真红**（`width.silk`）。修法与反证见 §4 —— 改的是几何，
**没有动任何阈值**（`silk_min_mm` 仍是 0.15、`min_feature_mm` 仍是 0.127）。

**入库归属**：`repo_check` 的 R1（大文件）曾因 `out/padart/prepatch/s1_classmap.npy`（13.33 MiB，
baseline 改动前快照）判红；**`.gitignore` 里 `out/*/prepatch/` 与 `out/*/_probe/` 两条通配是
Lead 补的，不是本报告作者修的**。那批快照作为"改前物证"保留在 `out/padart/prepatch/`，只是不入库。

---

## 1 为什么要它（不是换风格，是修一条真实的损失）

走线 < `rules.min_feature_mm` = 0.127 mm 做不出来，`s2` 的 `drop_unprintable` 会把它们
**丢掉**（不是加粗 —— 加粗会把排线糊成块）。猫的眼睛、嘴、指缝在 40 px/mm 下只有 1~2 px，
于是"判据全绿、细节全没"。焊盘这条路成立是因为：

* 焊盘的最小尺寸下限（本模块按 s2 的三条工艺算术取大，见 §2）比走线宽松；
* 点阵天然能做半调：**金点在深底上 ⇒ 点径 ∝ 亮度**（`_pcb/cat/` 的实测基线
  corr(填充率,亮度)=0.907）；
* 一排 45° 短段视觉上仍读作"一条线"，但每段本身都是可制造焊盘。

## 2 工艺算术（这些数字决定了模块的每一处结构选择）

三层下限，`derive()` 取最大值作为**点径地板**（`evidence.dot_floor`）：

| 约束 | 来源 | 数值 |
|---|---|---|
| 碎点最小面积 | `s2.drop_specks(min_area_mm2=0.05)` ⇒ 直径 ≥ 2√(A/π) | **0.2523 mm** |
| 铜/开窗最小宽 | `rules.min_feature_mm` / `copper_widen_target_mm` | 0.127 / 0.190 mm |
| 点阵最小尺寸 | `padart.min_size_mm`（brief 指定，不许放宽） | 0.200 mm |
| 点-点最小间隙 | `padart.min_gap_mm` / `min_feature_mm` | **0.127 mm** |
| EDA 图元预算 | 客户端 240~320 个 Fill 崩 ⇒ 取 180 安全线 | `ceil(pads/80)×2 ≤ 180` |

于是 `r_max = min(dot_max/2, (pitch − min_gap)/2)`、`r_floor = 0.2523/2`；
**点径地板被抬到 0.2523 mm 是实测的，不是审美** —— 0.20 mm 的点会被 s2 当碎点删掉。

预算按**板面积**算，不是死数字：

```
pads_budget = min(max_pads, floor(subject_area_mm2 / (pitch² × 0.9)))
eda_fills   = ceil(pads_budget / merge_pads) × layers   ≤ eda_safe_fills(180)
装不下 ⇒ pitch *= 1.06 重算（最多 16 轮），并记 capped=True + cap_reason
```

实测自适应（self-test 两条）：03-saturated 主体 477.5 mm² ⇒ 预算 1 753 个、pitch 0.550 仍够、
`capped=False`；合成 60×60 mm 满幅（3 600 mm²）⇒ 必须抬 pitch 才装进 7 200 个，
`capped=True`。**这就是"换一张大板/小板能不能自适应"的答案**：按面积，不按图。

## 3 四图适应性（本任务的重点）

| 图 | 尺寸/板长 | suitable | 决定性读数 | `derive()` 行为 |
|---|---|---|---|---|
| `_pcb/cat/src.jpg` | 275×468 / 80 mm | **true** | 熵 4.144 bit、色相主导 0.9849、hf 0.05587、std 43.926、块 5 926 | 出 5 600 焊盘 |
| `tests/corpus/03-saturated.png` | 1000² / 60 mm | false | **熵 1.156 bit**（只有 2 个色） | `art=None` 退回 `flat` |
| `pcb-art/source.jpg`（基准板原图） | 1000×1100 / 80 mm | false | **色相主导 0.5363**（深蓝/金黄/青三分天下） | `art=None` 退回 `fullcolor` |
| 纯白 64×64（合成） | 64² / 20 mm | false | 熵 0.0、hf 0.0、std 0.0 | `art=None` |

判据（`art_padart._suitability`，全部写进 `evidence.suitability.metrics`）：
`tone_entropy ≥ 2.5 bit` ∧ `hue_dominance ≥ 0.80` ∧ `0.01 ≤ hf_share ≤ 0.70` ∧
`luma_std ≥ 15` ∧ `cells ≥ 10`。

**为什么用「块均值直方图熵」而不是「明度量化层级」**：两色平涂图的**边缘抗锯齿**
会横跨整个明度区间，`unique(L//8)` 在 03-saturated 上读到 23 级（看起来"层次丰富"），
而它只有 `#00c0a0` 84% + `#200040` 11% 两个色。按 `pitch` 取块均值后，
"每个点位该多亮"这个量的直方图才是点阵真正要复现的东西：熵 1.156 vs 4.144。

**安全退回**：`suitable=false` ⇒ `derive()` 返回 `{"art": None, "evidence": {...}}`。
`s2_binary` 的接缝对 `art is None` 与角色键缺失走同一条路：`_art_override.get(name)`
取到 `None` ⇒ 用默认五类语义（`s2_binary.py:485-489`），并在 stderr 打
`S2=WARN padart: ...；退回默认五类语义（不硬画点阵）`。**没有硬画、没有静默降级**。

## 4 padart 全链（真实读数）

第二轮（`pcb-art/work/padart/`，`s2_report.json` 记录
`art class module=art_padart roles=evidence,gold,midblue,navy,white` —— **接缝真的走到了**）：

| 读数 | 值 | 出处（`work/padart/s2_padart_evidence.json`） |
|---|---|---|
| 板尺寸 | 47.0 × 79.975 mm（38.15 × 75.425 mm 为板框内缩后成品） | `board_mm` / `s3_art` 日志 |
| 主体面积 | 1 809.616 mm² | `subject_area_mm2` |
| 焊盘总数 | **5 304**（点 5 179 + 斜线段 125） | `n_pads`/`n_dots`/`n_dashes` |
| pitch | **0.5500 mm**（请求 0.55，未抬） | `pitch_mm` / `pitch_requested_mm` |
| 点径 | **0.2523 ~ 0.4200 mm**（地板 0.25231 被三条工艺算术抬起） | `dot_min_mm`/`dot_max_mm`/`dot_floor` |
| min_gap（几何精确） | **0.12982 mm ≥ 0.127**，`ok_gap=True`，审计 17 689 对、违规 0 | `min_gap_actual`/`gap_audit` |
| min_size | **0.25 mm ≥ 0.20**，`ok_size=True` | `min_size_actual` |
| corr(填充率,亮度) | **0.7608**（373 格里 359 格参与，14 格是丝印保留区） | `corr`/`corr_stat` |
| 密度分档 | `density_hist`（[0,1] 口径）`[48,220,91,0,0]`；`density_hist_achievable`（几何可达区间口径）**`[66,42,82,76,93]`** ⇒ `levels_achievable=5` | `corr_stat` |
| 预算 | `pads_budget` 6 646、`eda_fills` **168/180**（按 n_pads 算 134） | `pads_budget`/`eda_fills` |
| capped | **False**（这张板装得下，无需抬 pitch） | `capped` |
| 层占比（占主体） | gold 0.32131 / navy 0.67869 / white 0.03699 / midblue 0 | `shares` |
| 让位 | 丝印保留区挡掉 515 个点、160 段斜线 | `dots_dropped_beside_silk`/`dashes.dropped_beside_silk` |
| 掩膜 vs 矢量 | 掩膜 581.453 mm²、矢量和 582.809 mm²、比值 0.9977 | `mask_vs_vector` |

`s6_dfm.json` = `verdict PASS, {failed:0, passed:15, not_applicable:2, total:17}`（**15/17，带分母**）：

```
[ok  ] width.maskopen  narrowest 0.200 mm over 76 comp(s) (>= 0.127); opening 2425295->2423221 px
[ok  ] width.silk      narrowest 0.381 mm over 52 comp(s) (>= 0.15);  opening 104863->104063 px   ← 修后
[n/a ] gko.cutout_is_ring / lanyard   declared: lanyard.enabled=false（声明缺失，不计通过）
```

**第一轮的失败与修法（不改阈值）**：第一轮 `width.silk` 红 ——
`narrowest 0.212 mm over 7 comp(s) (>= 0.15); opening 1035->979 px`：宽度过线，
栽在开运算保持率 **94.6% < 98.5%**（工艺判据，不是误报）。根因两条：
1. 我的 white 层太碎（7 个连通域共 1 035 px = 0.65 mm²）；
2. **s3 会剪掉压在点阵上的丝印**：`silk = white & ~dilate(gts, s2m)`，而 padart 的 GTS 就是整片点阵。

修法（几何，不是阈值）：
1. 丝印做成**实块**：白顶帽 → 膨胀到 `silk_min/2 + 0.10 mm` → 丢 < 0.30 mm² 的碎块；
   实测 `107 098 px / 57 comps / 最小块 531 px / 平均 1 879 px / 最窄 0.40 mm / open_keep 0.9885`；
2. **点阵与斜线让开丝印**（保留区外扩 0.08 mm + 半个点径作禁入区）；
3. 落盘前用 s6 同一把尺自证（`narrowest_per_component` + open 保持率 ≥ 98.5%）。

修后同一张真实图、复现 s3 的丝印管线：`111 168 px / 62 comps / 0.35 mm / keep 0.9905` ⇒ 绿；
实跑全链 GTO `104 863 → 104 063 px（keep 0.9924）/ 0.381 mm` ⇒ `width.silk` 绿。

**反证（同一把尺，读数全列，不挑好看的）**：

| 破坏方式 | min_width | open keep | 判定 |
|---|---|---|---|
| pre-fix 细丝 tophat（修前形态） | 0.1803 mm | **0.9669** | **红** |
| 修后 white `erode 2 px` | 0.25 mm | 0.9892 | 绿（**这条没翻红**，如实记） |
| 修后 white `erode 4 px` | 0.1803 mm | **0.9831** | **红** |
| 修后 white `erode 5 px` | 0.1803 mm | **0.9773** | **红** |

`erode 2px` 不翻红的原因是算术：修后丝印实测 0.40 mm 宽，2 px（0.05 mm/边）腐蚀后仍有 0.30 mm；
到 4 px 才跌到 0.18 mm 附近、并让保持率跌破 98.5%。**所以"修法在起作用"是由 pre-fix 形态
（0.9669 红）+ 4/5 px（红）三条共同支持的，不是靠一条。**

### 4.1 自证清单（每条都**能失败**，不是只报绿）

| # | 断言 | 实测 | 失败方式（反证） |
|---|---|---|---|
| 1 | 丝印开运算保持率 ≥ 98.5% | 全链 GTO `104 863 → 104 063 px` = **0.9924** | pre-fix 形态 0.9669 → 红（§4 表） |
| 2 | 丝印连通域/面积改前改后对照 | 改前 `7 comps / 1 035 px`（链上实测）；改后 white `57 comps / 107 098 px / min 531 px / avg 1 879 px`，GTO `52 comps / 104 063 px` | `erode 4px` → keep 0.9831 红 |
| 3 | `silk_min_mm` 未被改动 | `config.json` 与 `config-corpus-padart.json` 都是 **0.15** | `grep silk_min_mm` 两处均为 0.15 |
| 4 | 密度非零档数 ≥ 4（按几何可达区间） | `levels_achievable` **5**（`[66,42,82,76,93]`） | `dot_max=0.19`（点径退化成常数）⇒ `corr` 掉到 None/低值、档数 ≤2，self-test 断言失败 |
| 5 | 适合性判据能拒绝 | 3/4 张图 `suitable=false` 且 `art=None` | `force=True` 时同图**必须**不再返回 None（test_modes 14 组） |
| 6 | 确定性 | 同一输入两次 `derive`，四层 `np.array_equal` 全 True | 引入随机/时间戳就会红 |

## 5 baseline 逐位不变的证据（改 4 行路由 + 2 个缓存登记之后）

| 检查 | 读数 |
|---|---|
| `config.json` sha256_12 | `d10b350a74e0`（改前 = 改后） |
| `work/s2_masks.npz` | 10/10 数组 `np.array_equal=True`（art/board/copper/deepblue/gold/lanyard_cut/midblue/navy/skin/white，均为 3952×3536） |
| `work/s2_masks.npz` sha256_12 | `67ad14cac5ee49df`（改前快照 = 最后一次冷跑后） |
| `work/s2_report.json` | JSON 相等（`True`），sha256_12 `854c2ad1184adaa6` |
| `work/s1_classmap.npy` | sha256_12 `8bf89c4fb74e7a07`（改前 = 改后） |
| `work/s1_meta.json` | 逐字节相等（723 B） |
| `work/s6_dfm.json` | `verdict PASS, {failed:0, passed:17, not_applicable:0, total:17}` |

**为什么"默认路径不变"是可证的，不只是"看起来没变"**：`imageMode` 缺省 ⇒
`s1_classify.py:579` 的 `_im="off"` 不进任何分支 ⇒ `meta["image_mode"]` 不写；
`s2_binary.py:432` 的 `if` 对 `"off"` 为假 ⇒ 不 import 任何 art_* 模块。
整条链只在 `imageMode ∈ {auto,tonal,padart}` 时才分叉。

⚠ **`git status` 里 `config.json` 是 `M`，但不是我改的**：它的 mtime 是 **2026-12-09 21:21**
（早于本任务），diff 只有 `"midblueThinDemote": "pixel"` 一行追加 —— 那是之前会话留下的未提交改动。
本次会话前后它的 sha256_12 **恒为 `d10b350a74e0`**，我没有写过这个文件。

本次改动的文件（sha256_12）：
`tools/art_padart.py`（新增）、`tools/cache.py` `8c90e3666f24`、`tools/s1_classify.py` `2664c07d6d2d`、
`tools/s2_binary.py` `89a88ff3b19f`、`tools/modes.py` `337a349c3b72`、`tests/test_modes.py`、
`config-corpus-padart.json`（新增）、`out/PADART-REPORT.md`（新增）、`out/padart/**`、`work/padart/**`。

## 6 缓存（这条最容易静默出错，且**实测有代价**）

`cache.py` 的改动只有两处追加：
* `s2_binary.code_deps` 追加 `art_padart.py`（它是 `__import__` 动态导入，
  `ast` 解析不到 —— 不登记就是"改点径后静默命中陈旧 `s2_masks.npz`"）；
* `s2_binary.config_keys` 追加 `padart` 子对象。

**实测 HIT/MISS（baseline，不带任何 padart 配置）**：

```
第 1 次  CACHE=MISS s2_binary key=791a77a6b750d22a cold_run=1267.035s stored=2 file(s)
第 2 次  CACHE=HIT  s2_binary key=791a77a6b750d22a 2 file(s) restored exit=0 (hits=1)
         STAGE_WALL=s2_binary sec=0.16
```

结论与代价（必须记账，不是 bug）：
1. **新增一个 `config_key` 会改变 `cache_key()` 的 subset ⇒ 所有配置的 s2 缓存条目一次性失效**
   （实测 key `eef5475cf62cabec` → `5fb9b88d5796bd1a`；`out/_cache/s2_binary` 9.9 MB /
   全缓存 246 MB）。这是一次性的。
2. **更隐蔽的代价**：`art_padart.py` 进了 `code_deps`，所以**每次改这个模块**，
   所有配置（包括从不用 padart 的 baseline）的 s2 缓存都会失效一次 ——
   实测就是一次 1 267 s 的冷跑。`art_tonal.py` 早就有同样的性质，这是
   「code_deps 表 == 事实」的必然结果，不是选择。
3. 修好之后 baseline 连跑是 `CACHE=HIT`（0.16 s），**没有出现"永远 MISS"的退化**。

## 7 踩坑（下一个用 bash 调 run.ps1 的人会踩同一条）1. **bash 会吃掉反斜杠**：`-OutDir out\padart` 传进 pwsh 变成 `outpadart`
   ⇒ 产物落到 `pcb-art\outpadart`（出写范围）。**bash 里要用正斜杠或单引号
   `-OutDir 'out\padart'`**。我第一轮就是这样把 1.5 MB + 7.7 MB 落到了范围外，
   已**移动**（不是删除）到 `out/padart/run1/` 与 `work/padart/run1/`。
2. **`json.dump` 流式写 + numpy 标量 = 半截文件**：`np.float32` 不能序列化，
   `json.dump` 写到一半抛 `TypeError`，异常被兜底吞掉 ⇒ `s2_padart_evidence.json`
   只剩 1 136 B，而 s2 日志一切正常。**半截 JSON 比没有 JSON 更坏**。
   通用做法：**先 `json.dumps()` 成字符串，成功后 `os.replace` 原子写**；
   并递归 `_jsonable()` 把 numpy 标量转原生类型。
3. **`round(np.float32)` 返回 `np.float32`**（不是 Python float）——这就是上面那条的源头。
4. **点阵掩膜表达不了"点径 ∝ 亮度"**：`gold` 只能是 (H,W) 掩膜，点径差异在掩膜里必然退化。
   所以矢量几何（圆心/半径 20 边形、段的四角）写在 `evidence.pads`；
   超过 2 MB 自动退化成"直方图 + 抽样 200 个"，并置 `pads_truncated=True`。

## 8 已知缺口（不修，但必须可见）

1. **掩膜 ≠ 矢量**：`gold` 掩膜只表示"点覆盖到的像素"。真出 Gerber 时若要还原点径差异，
   必须用 `evidence.pads` 的矢量，而不是从掩膜反推。实测两者比值 `mask_over_sum` 0.9977
   （掩膜 581.453 mm² vs 矢量和 582.809 mm²），**差 0.43%** —— 差异不大但存在。
2. **`corr` 必须连着「密度可达区间」一起读**（这一条此前归因错过一次，写清）：
   * **样本减少**与**相关变差**是两件事：排除 14 格丝印保留区影响的是**样本**
     （359/373），**不影响 corr 的值**（把这 14 格算回去只会把 corr 弄脏，不会改变机制）。
   * corr 的**真正上限**由**密度可达区间**决定。单点覆盖率 = `πr²/pitch²`，
     `r` 被工艺地板夹住：`r∈[0.12615, 0.21] mm`、`pitch=0.55 mm` ⇒
     覆盖率只能落在 **0.1653 ~ 0.4580**。所以按 `[0,1]` 五等分时，后两档**结构性恒 0**
     （实测 `[48,220,91,0,0]`），**这不是公式错**：`t` 本身铺满 [0,1]
     （`evidence.tone.mean_after/std_after` 可查）。
   * 按几何可达区间归一后是 `[66,42,82,76,93]` ⇒ **5 档全用满**（`levels_achievable=5`）。
     也就是说"点径在**它够得着的范围里**把亮度表达满了"，但**够不着的暗部**永远表达不了。
   * 与 `_pcb/cat/` 的 0.935/0.907 **不可直接相减**：那条链 `dot_min=0.202`（覆盖率下限
     0.1062，比本模块的 0.1653 低）、且没有丝印层抢最亮的部分、格尺度也不同。
3. **保守 vs 表现的 trade-off（明确写着，不是默认选择）**：
   | | padart（本模块） | `_pcb/cat/` 基线 |
   |---|---|---|
   | 点径下限 | **0.2523 mm** | 0.2020 mm |
   | 点数 | 5 304 | 6 035（**−12.1%**） |
   | corr | 0.7608 | 0.935（Lead 复核）/ 0.907（brief 记录） |
   多出的 0.0523 mm 地板来自 `s2.drop_specks` 的 0.05 mm² 碎点下限 ——
   **换来的是没有一个点会被 s2 当碎点删掉**；代价是暗部覆盖率下限从 0.1062 抬到 0.1653，
   可用的明度调制区间少了约一半，corr 因此掉了一截。**这是有意的保守，不是调参失误。**
4. **点阵在主体边界会被剪**：`gold &= art_in` 让边界上的点变成月牙（实测 derive 输出的
   gold 最窄 0.1118 mm < 0.127）。s3 的 `enforce_min_width` 把最终 GTS 拉到 0.200 mm，
   所以 s6 是绿的 —— 但这是**下游补救**，不是本模块自证。想根治要在点阵阶段就丢弃
   "落在主体边界上、会被剪成月牙"的点（会减少边界处的明度保真）。
   同源读数：`fill_min_observed=0.0479 < fill_lo_geom=0.1653`，就是这些**被剪残的格子**。
5. **斜线段的"道"在这个题材上不成立**：`_pcb/cat/` 基线 `lanes_used=3`，本图实测
   `lanes_used=101`（125 段），因为线状细节散落全图、每段自成一"道"。
   所以 `lanes_used` 在本模块里**不是质量指标**，只是记账；真正要看的是
   `coverage`(0.9159) 与 `dashes.dropped_beside_silk`(160)。
6. **不适合的图**只能退回五类语义，不会自动换一种更好的语义（例如 03-saturated 该走 `flat`，
   但要人工在 config 里写 `imageMode` 或用 `auto`）。
7. **s5 的 white IoU 只有 0.01143**：丝印层占画面 3.7%、位置又是"最亮的窄块"，
   与源图白色区域几乎不重叠 —— 这不是 bug，但说明**别拿 IoU 判这块板好不好**。

## 9 复现命令

```bash
cd /d/dsh/ws                       # 必须在 WS 根，不是 pcb-art\（见 pcb-art/AGENTS.md §0）
PY=C:/Users/UserX/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/python/python.exe

# 1) 单文件自测（4 图 + 4 条预算诊断 = 35 条，含 suitable 判定 / 密度分档 / 反证 / 确定性）
"$PY" pcb-art/tools/art_padart.py --selftest

# 2) 仓库自检 + 缓存契约 + 图类契约
"$PY" pcb-art/tests/repo_check.py      # 期望 REPO_CHECK GREEN checks=7/7
"$PY" pcb-art/tests/test_cache.py      # 期望 TESTS PASS 8/8
"$PY" pcb-art/tests/test_modes.py      # 期望 TESTS PASS 42/42

# 3) baseline 全链（热跑；确认 s6 仍 17/17）
pwsh -NoProfile -File pcb-art/run.ps1

# 4) padart 全链（冷跑 10~16 分钟；⚠ 相对路径要用单引号，bash 会吃反斜杠）
pwsh -NoProfile -File pcb-art/run.ps1 \
  -Config D:\dsh\ws\pcb-art\config-corpus-padart.json \
  -OutDir 'out\padart' -WorkDir 'work\padart'

# 5) DFM 闸门（对 harvest 出来的目录）
node pcb-auto/scripts/fabcheck.js pcb-art/out/padart
```
