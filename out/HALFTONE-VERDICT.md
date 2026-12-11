# 04-halftone 半调图：可制造性裁定书

> **as-of** 2026-12-10 11:05（本轮全链 `_probe/run.log`，总 1,633.91 s）
> 产物 `pcb-art/out/halftone/` · 代码 `pcb-art/tools/art_halftone.py`
> **这份文件回答一个问题：这张图该不该做成板。** 不是「怎么让它变绿」。
> 所有读数都带出处；本机证据（`_probe/`、`work/`）在仓库里被 `.gitignore` 排除，
> 要在本机重跑才能核对（§5 是可直接粘的命令）。

---

## 1. 结论

**不能按现在的 60.0 × 49.08 mm 尺寸直接下单** —— 缺的不是层、不是分色，是**尺寸**：
网点宽 0.0752–0.1091 mm（§2 三把尺），三把尺**都**低于 0.127 mm 的蚀刻下限，所以
**15068 / 15153 = 99.44% 的网点被最小线宽规则删掉**（`work/halftone/s2_report.json` →
`gold_unprintable`），最终板上只剩 **53 块 0.35 mm 的金斑**，不是网点屏。

唯一可行方向是**把成品放大 1.16×–1.69×（长边 69.8–101.4 mm）**；其中 1.69× 越过
100 mm 打样档 **1.4 mm**（101.4 vs 100），而按审计量具算只需要 **1.652×（99.1 mm，在档内）**
—— **「放大能不能救」正好卡在档口上**，必须先定档、再按 §3 第 ② 行重跑，
不能只看 `halftone_feasibility` 的一个 `impossible` 就结案。

> ⚠ **本轮 fabcheck 退 0、0 阻断 —— 这不等于是「这张图能做」。** 它变绿的唯一原因是：
> 把网点当 `gold`（露铜）交出去以后，**能蚀刻出来的那 53 块**生成了 53 个阻焊开窗
> （`art.gts` 27,539 B，旧跑是 188 B / 0 图元）。判据永远是 §3 第 ① 行那 **99.44%**，
> 以及 §3.2 的逐条说明，不是退出码。

---

## 2. 算术（每个数后面是出处）

| # | 读数 | 值 | 出处（文件 / 命令） |
|---|---|---|---|
| ① | 工艺下限（最小线宽） | **0.127 mm** | `pcb-art/config-corpus-04-halftone.json` → `rules.min_feature_mm`（本轮**没有**改它） |
| ② | 网点等径（`modes` 那把尺） | **0.07517 mm** = 下限的 **59.2%** | `modes.halftone_feasibility(s1_rgb.png, 26.0, 0.127, board_long_mm=60.0)` → `dot_px 1.954`；`_probe/probe_feasibility.out.json` |
| ③ | 网点宽（s6 同款量具 `geo.narrowest_per_component`） | **0.0769 mm** = **60.5%** | `_probe/probe_gold.out.json` → `ink_raw.narrowest_mm` |
| ④ | 网点物理半高宽（源图 FWHM） | **0.1091 mm** = **85.9%** | `_probe/probe_pitch.out.json` → `dot.side_mm`（2×2 源像素 × 0.05454545 mm/px） |
| ⑤ | 需要放大倍数 `required_scale` | **1.690 / 1.652 / 1.164** | 0.127 ÷ ②③④ |
| ⑥ | 网屏栅格（自相关实测） | **7 源像素 = 0.3818 mm**；设计栅格 **9.927 px** @ 26 px/mm | `_probe/probe_pitch.out.json` → `design_grid.pitch_mm`；列投影 `0,0,0.29,0.29,0,0,0,0,0,0.29,0.29…`（周期 7） |
| ⑦ | 板长边 | **60.0 mm** | `work/halftone/s1_meta.json` → `mm_size[0]` = 1560 px ÷ 26 px/mm；`s6_dfm.json.size_mm = [60.0, 49.077]` |
| ⑧ | 放大后长边 | **101.4 / 99.1 / 69.8 mm**（对 **100 mm** 档） | ⑦ × ⑤；100 mm 档是 `modes` 默认 `fab_max_mm=100.0`（config 里**没有**这个键） |
| ⑨ | 补宽到 0.127 后的网点间隙 | **0.3818 − 0.127 = 0.2548 mm** = 下限的 **2.0 倍** | 算术（⑥ − 0.127） |
| ⑩ | 覆盖率 | **8.17% → 11.06%**（+2.89 pp） | `_probe/probe_pitch.out.json` → `coverage`；分母 = 板面 60.0 × 49.077 = **2,944.6 mm²**（`s6_dfm.json.facts.board.area_mm2 = 2944.578`） |
| ⑪ | 墨连通域 → 金层 | **15153 个** → `drop_unprintable` 删 **15068**（**99.44%**）留 **85**（4.371 mm²）→ 补宽后 **53 块 / 27.92 mm² / 最窄 0.3536 mm** | `work/halftone/s2_report.json` → `gold_unprintable` / `gold_width`；`s6_dfm.json.facts.gold`；`_probe/probe_gold.out.json`（探针复刻同一步得 54 块 / 27.784 mm²，差 1 块来自 s3 的 despeck 与多边形重描） |

### 2.1 为什么同一个网点有三把尺、三个数

* **② 等径** = `2·sqrt(median(面积)/π)`。它把网点当圆，而本图网点是 **2×2 像素的方块**，
  等径会**低估**方块的实际边长（0.0752 < 0.1091）。
* **③ 逐连通域最窄** = s6 审计用的那把尺（`geo.narrowest_per_component`）。它读 **0.0769 mm
  = 2 px ÷ 26**，与 ② 只差 **2.3%** —— **两把独立的尺互相印证**，所以 0.075–0.077 不是幻觉。
* **④ 源图 FWHM** = 在**原分辨率**（18.33 px/mm）上过网点中心量半高宽 = 2 源像素 = **0.1091 mm**。
  它最接近「这块铜物理上有多宽」，但它**不是**流水线用的栅格（设计栅格 26 px/mm 下
  2 源像素 = 2.836 设计像素，量化后只占 2 px）。

**裁定用哪把尺**：用**流水线自己那把**（②③），因为能不能过闸门由它决定；④ 只用来说明
「同一个几何换个栅格可能就够宽」—— 这正是 §3 第 ② 行「放大」值得试的理由。

### 2.2 一条必须写下来的自我纠错

`_probe/probe_gold.out.json` 里的 `source_band.dot_center_pitch_px = 4.0` 是**错的**：
那是「一行像素按半高阈值切 run」的读数，阈值把每个 2 px 方块切成了两段。
正确的量法是**列投影 / 自相关**（⑥）：亮带里网点占第 2、3 列，第 9、10 列，第 16、17 列 ——
**周期 7 px**，与逐像素读 `x=402,403 / 409,410 / 416,417` 逐个验证一致。
**所以网屏间距是 0.3818 mm，不是 0.2182 mm**；⑨⑩ 都按 0.3818 算。

### 2.3 「补宽会把网点连成块、明暗全丢」在本图上**不成立**

`modes.halftone_feasibility` 的 `reason` 里有这句话，它是**对一般半调图**（网点大小即明暗）写的。
本图不是：本图的明暗在**地子**上（径向渐晕：中心区 gray p95 = 223，右下角 p95 = 59.5，
`_probe/probe_dots.out.json`），网点是**均匀栅格**（覆盖率 8.17%，每格 4/49 像素）。
所以补宽到 0.127 mm 的结果是：间隙 0.2548 mm（= 下限 2.0 倍，**不会连块**），
覆盖率 8.17% → 11.06%，**整幅均匀变暗 2.89 pp，渐变仍在**。

本图真正的不可制造点是**网点本身太窄**（②③④ 都 < 0.127），不是「补宽会毁掉明暗」。
把这句话照抄进结论会误导下一个人 —— 这一节就是为此留的。

---

## 3. 三种处置的对比（每行都给数字）

| 处置 | 会得到什么（数字） | 判定 |
|---|---|---|
| **① 直接做（现状 60.0 × 49.08 mm）** | 网点 0.0752–0.1091 mm < 0.127 → `drop_unprintable` 删 **15068/15153 = 99.44%** 的墨连通域，留 85 块（4.371 mm²）；补宽后 **53 块 / 27.92 mm² / 最窄 0.3536 mm**。`art.gts` 从旧跑的 **188 B / 0 图元** 变成 **27,539 B / 53 图元**；s6 **15/17**（红：`gko.cutout_is_ring`、`lanyard`，两条都是「图里没有挂环」，与本图半调无关）；fabcheck **exit 0 / 0 阻断 / 1 警告**。明暗只剩 **4 档**（s1 类占比：navy 20.07% + deepblue 12.77% = 铜 / midblue 64.50% = 无铜 / white 2.66% = 丝印 / gold 0.00%，`work/halftone/s1_meta.json`）。**板上剩下的是 53 块金斑 + 整幅蓝色渐晕，不是网点屏。** | **不做**：做出来的东西不是这张图 |
| **② 放大 N 倍再做** | `required_scale` = **1.690**（②）/ **1.652**（③）/ **1.164**（④）。放大后长边 **101.4 / 99.1 / 69.8 mm**，对 **100 mm** 档：**1.690× 超档 1.4 mm**、1.652× 在档内（99.09 mm）、1.164× 富余 30.2 mm。放大 1.652× 后网点宽 0.127 mm、间隙 0.3818×1.652 − 0.127 = **0.5037 mm**（仍是下限的 3.97 倍，不会连块）。 | **唯一可行方向，但必须重跑复核**：放大是重采样，暗掩膜 `gray<160 & sat<0.35` 的边界会跟着变（② 的 0.0752 本身就是重采样读出来的），**算出来的 1.652× 不能当结论** —— 要按 1.652× 重出一条 99.1 mm 的板，再跑 s1–s6 看 `width.maskopen` / `gold.fragments` 是否仍绿。 |
| **③ 只声明不可制造（本轮选这条）** | 结论在**四处**可见：<br>① `work/halftone/s2_report.json` → `art_class = {"module":"art_halftone","roles":["evidence","gold","infeasible"]}`、`gold_unprintable = {components:15153, dropped:15068}`<br>② `work/halftone/s6_dfm.json` → `counts = {total:17, passed:15, failed:2, not_applicable:0}`、`verdict:FAIL`、逐条 `gates`<br>③ `_probe/fabcheck.log` → `exit 0`、`blockers: []`、`warnings: ["run.missing"]`<br>④ `_probe/run.log` → `S2=HALFTONE infeasible=True verdict=impossible dot_mm=0.0752 … required_scale=1.690 board_long=60.0->101.4mm` | **本轮交付**：产物完整、结论可查、没有一条产物被伪造，也没有一条阈值被改 |

### 3.1 本轮实跑读数（这一节是「产物里能看到什么」的清单）

| 项 | 读数 | 出处 |
|---|---|---|
| s2 的裁定行 | `S2=HALFTONE infeasible=True verdict=impossible dot_mm=0.0752 min_mm=0.127 pct=59.2% required_scale=1.690 board_long=60.0->101.4mm fab_max=100mm ink_comps=15153 rgb=pcb-art\work\s1_rgb.png` | `_probe/run.log:20` |
| s2 接缝日志 | `art class module=art_halftone roles=evidence,gold,infeasible` | `_probe/run.log:22` |
| `art_class` | `{"module": "art_halftone", "roles": ["evidence", "gold", "infeasible"]}` | `work/halftone/s2_report.json` |
| `gold_unprintable` | `{"components": 15153, "dropped": 15068, "min_mm": 0.127}` → **15068/15153 = 99.44%** | `work/halftone/s2_report.json` |
| `gold_width` | `area_before 2955 → area_after 18782 px`、`width_mm 0.2176`、`grow_px 2.0`、`fallback_passes 4` | `work/halftone/s2_report.json` |
| s3 层规模 | `GKO=1r/15v GTL=80r/2108v GTS=53r/1117v GTO=163r/4047v GBL=33r/1190v GBS=0r/0v`（旧跑 GTS 是 `0r/0v`） | `_probe/run.log:33` |
| s4 层字节 | `art.gts=27539B`（旧跑 **188B**）、`art.gtl=49839B`、`Gerber.zip=66492B`、`art-npth.drl=76B`、`holes: []` | `work/halftone/s4_emit.json` |
| s5 预览 IoU | `{'board': 0.99804, 'gold': 0.0, 'white': 0.35611, 'navy': 0.20936, 'midblue': 0.0011}`；`gold 0.0` 是因为 s1 没有 `gold` 类（0.00%），不是金层为空 | `_probe/run.log:45` |
| s6 门数 | `counts = {total: 17, passed: 15, failed: 2, not_applicable: 0}`、`verdict=FAIL`、`exit=1`、`measured=true` | `work/halftone/s6_dfm.json` |
| s6 红门 id | **`gko.cutout_is_ring`**、**`lanyard`**（两条同因：`s3_geo.lanyard=null` 且 config 未声明 `lanyard.enabled=false` → `status: absent-undeclared`） | `s6_dfm.json.lanyard` |
| s6 关键绿门 | `width.maskopen 0.3536 mm (>=0.127)`、`gold.fragments 53 块 / 最小 0.12437 mm² (>=0.05)`、`layers.present` PASS | `work/halftone/s6_dfm.json` |
| fabcheck | `exit 0`、`verdict PASS`、`blockers: []`、`warnings: ["run.missing"]`、`notes: 12`（其中 2 条 `gerber.layer.empty` 是 GBS/GBO，属正常） | `_probe/fabcheck.log` |
| 全链耗时 | `TIMING total=1,633.91s`（s2 894.78 / s3 549.16 / s6 171.84）—— 本机当时有别的全链在跑，**这不是常态耗时** | `_probe/run.log` 末行 |

### 3.2 「exit 1 / exit 0 各是哪几条」——逐条交代（本任务硬要求）

**fabcheck 本轮是 `exit 0`，不是 `exit 1`。** 变化必须写清楚，不能只报结果：

| 层 | id | 是什么 | 真实缺陷？ | 正确判定的不可制造？ |
|---|---|---|---|---|
| 旧跑 fabcheck（`out/corpus/04-halftone/fabcheck.log`，文件 mtime 2026-12-09 16:36） | `gerber.mask.top.empty` | `GTS` 0 图元（188 B）：当时 sh `gold` 掩膜为空（s1 把网点判成 `navy`，一个 `gold` 都没有），所以一个阻焊开窗都没有 | **不是**（不是导出漏层） | **是**：它是「网点 0.0752 mm 做不出来」的表现 |
| 本轮 fabcheck | （无阻断） | 上面那条消失了 | — | 它消失的原因是 `gold` **有内容了**（53 块 0.35 mm 的金斑真的过了 `width.maskopen` / `gold.fragments`），不是判据放宽 |
| 本轮 s6 | `gko.cutout_is_ring` | 板框里没有环状内孔 | **是**（真实设计缺陷，但源自「这张图本来就没有挂环」） | 否 |
| 本轮 s6 | `lanyard` | 同上，且 config 未声明不需要挂环（`absent-undeclared`） | **是** | 否 |

**怎么读**：`exit 0` 说明「这份产物本身能打样」，**不**说明「这张图该做成板」。
判据是 §3 第 ① 行：**99.44% 的网点被删掉**，板上剩下的是金斑不是屏幕。
`run.ps1` 本轮退出码是 **1**，因为 s6 判了 `FAIL 2/17`（两条挂环门），
**不是**崩溃、**不是**没量成（`measured: true`、`s6_dfm.json` 已写）。

---

## 4. 不许做的事

1. **不许为了让 fabcheck 变绿而造 GTS 图元**。凭空补一圈开窗、或把网点掩膜人为放大/造环，
   就是铁律③的伪造 —— 本图的问题恰恰是「网点做不出来」，造出来的开窗只会让结论更假。
   本轮 GTS 从 0 到 53 图元**不是**造的：那 53 块是墨掩膜过 `drop_unprintable` /
   `enforce_min_width` / `drop_specks` 之后真的活下来的几何（`s2_report.json` 里
   `dropped: 15068` 与 `area_after: 18782` 一对数能对上）。
2. **不许把 `rules.min_feature_mm`（0.127）/ `rules.silk_min_mm`（0.15）/
   `rules.min_area_mm2`（0.05）调小**。反证在仓库里：`min_feature_mm` 调到 0.5 会让基准板
   从 17/17 变 3/17（`out/_probe/dfm-fix/REPORT.md` §3.4）—— 说明这套判据不是恒真的；
   （⚠ 这里「17/17」是 `edge.*` 量具修前的**假绿口径**，修后基准板本身是 `FAIL 3/17`；
   反证结论不受影响，因为变红的门是 `width.*` / `gap.copper`，见 `AGENTS.md` §工艺下限）；
   反过来调小同理：阈值一松，任何图都能「通过」。
3. **不许在 `board-manifest.json` 里声称「空 GTS 可接受」**。manifest 只能声明
   `boardClass: decorative` + `declaredAbsent`（本板 0 器件：无 BOM/PnP/Netlist/…），
   这是**声明**；「空层合法」不是它可以声明的东西（`AGENTS.md` 铁律②③）。
   本轮的 `out/halftone/board-manifest.json` 只声明了这七项。
4. **不许改 `s1_classify.py` / `s2_binary.py` / `s3_art.py` / `modes.py` 去让这张图变绿**。
   本轮只新增 `tools/art_halftone.py`（走 s2 已留好的按图类接缝
   `__import__("art_halftone")`），并在 `config-corpus-04-halftone.json` **加了一个键**
   `"imageMode": "auto"`（其余键逐字节未动）。
5. **不许只报 `impossible` 就结案**。§1 已写明这条链的余量只有 **1.4 mm**（101.4 vs 100），
   换个量具（③ 0.0769 → 1.652× → 99.09 mm）就落回档内 —— 报结论必须带上这个边界。

---

## 5. 复现命令（绝对路径，可直接粘）

```powershell
$py = 'C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
cd D:\dsh\ws

# 0) 探针（秒级~分钟级；把 §2 的每个数重算一遍）
& $py pcb-art\out\halftone\_probe\probe_img.py
& $py pcb-art\out\halftone\_probe\probe_dots.py
& $py pcb-art\out\halftone\_probe\probe_pitch.py
& $py pcb-art\out\halftone\_probe\probe_gold.py
& $py pcb-art\out\halftone\_probe\probe_feasibility.py    # §2 的 ②

# 1) 全链（冷跑 5~20 min；-OutDir/-WorkDir 是相对 pcb-art 的路径）
#    ⚠ 在 bash 里写 out\halftone 会被吃掉反斜杠变成 outhalftone —— 用正斜杠，
#      或干脆在 pwsh 里跑。
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 `
  -Config D:\dsh\ws\pcb-art\config-corpus-04-halftone.json `
  -OutDir out/halftone -WorkDir work/halftone
#    本轮退出码是 1：s6 判 FAIL 2/17（两条挂环门），不是崩溃。看 work\halftone\s6_dfm.json 的 verdict。

# 2) 离线 DFM 闸门（退出码 0 可打样 / 1 有门判红 / 2 调用错误）
node D:\dsh\ws\pcb-auto\scripts\fabcheck.js D:\dsh\ws\pcb-art\out\halftone
#    本轮 = 0，但请连同 §3 第 ① 行的 99.44% 一起读。

# 3) art_halftone 的接口自测（不跑流水线；cls 全 0 是合成输入，evidence 会标 input_degenerate）
& $py -c "
import sys; sys.path.insert(0,'pcb-art/tools')
from PIL import Image; import numpy as np, modes as M, art_halftone as A
a=np.asarray(Image.open('pcb-art/tests/corpus/04-halftone.png').convert('RGB'))
f=M.halftone_feasibility(a, 26.0, 0.127, board_long_mm=42.0)
print('feasibility',f)
r=A.derive(np.zeros(a.shape[:2],np.uint8), (a.min(axis=2)<250).astype(np.uint8), {}, 26.0)
print('infeasible',r.get('infeasible')); print('roles',sorted(k for k in r if k not in ('evidence','infeasible')))
"

# 4) 本轮交付的一键复核（23 条判据，只读；本轮 = GREEN 23/23 / exit 0）
& $py pcb-art\out\halftone\_probe\verify_delivery.py
```

只重跑 s6（不重跑 s1–s5、不动 `work\`，按 `out/CORPUS-REPORT.md` §1 的镜像 root 做法）—— 全链跑完时
`out\halftone\_ws` 镜像会被删除，要单跑就自己搭一个同构 root（`pcb-art\work` + `pcb-art\out\gerber`
指向 `out\halftone\work` 与 `out\halftone\gerber` 的副本），再把 cwd 放进去。

---

## 6. 边界（这份裁定书不证明什么）

* **没有一块板被制造过**。s6 的 17 门与 fabcheck 都是按公开规则写的**近似检查**，
  不等于嘉立创的 DFM 系统（`AGENTS.md` 末节）。
* 本裁定书判的是**网点能不能蚀刻出来**。它**不**判「这张图做成板好不好看」，
  也**不**判 4 档量化后的渐晕够不够 —— 后者属分色评估（`out/corpus/palette-eval.md`，
  本轮 s5 读数为 `white 0.35611 / navy 0.20936 / midblue 0.0011`）。
* 本轮只改了 1 个已有文件的 1 个键（`config-corpus-04-halftone.json` 加 `"imageMode": "auto"`），
  其余全部是新增文件：`tools/art_halftone.py`、本文件、`out/halftone/**`、`work/halftone/**`。
* **并发说明**：本轮跑的时候同一台机器上还有别的全链在跑（`AGENTS.md` §缓存纪律记了并发 OOM
  事故）。本轮 `TIMING total=1,633.91s`（s2 一段就 894.78 s）明显慢于 2026-12-09 那轮的 75.03 s，
  就是这个原因；**但本轮没有出现 `MemoryError`、没有 `CACHE=SKIP … 程序异常退出`**，
  六段全部真实跑完（`s6_dfm.json.measured = true`）。
* 本轮的 `work/halftone/` 与 `out/halftone/_probe/` 被 `.gitignore` 排除：它们是**本机证据**，
  换台机器要按 §5 重跑才能核对；入库可直接打开的是本文件。
* 入库口径：`out/halftone/` 下只留 `.gitignore` + `board-manifest.json`，
  `gerber/` `preview/` `_probe/` `*.zip` 都按根 `.gitignore` 对 `out/corpus/*/` 的**同一条口径**
  排除（可重算的中间产物），见 `out/halftone/.gitignore`。这样 `tests/repo_check.py`
  才是 7/7 绿（未加这条时 R1 会因 `out/halftone/preview/compare.png` 5.42 MiB > 5 MiB 判红）。
