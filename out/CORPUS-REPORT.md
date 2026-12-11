# 多图语料全链跑通报告（CORPUS-REPORT）

- **as-of**：`2026-12-09T17:04:29+08:00`（Asia/Shanghai）
- **窗口**：四次冷跑 `2026-12-09T16:22:50+08:00` → `2026-12-09T16:34:51+08:00`；诊断探针到 `2026-12-09T16:39:14+08:00`；**s6 缺陷修复 + 4 图 s6 复跑 `2026-12-09T16:47` → `17:02:55`（只跑 s6，未重跑整链）**
- **本轮改动**：`tools\s6_dfm.py`（「无挂环」从崩溃改成可判定状态，见 §10）。**4 图的 s6 结论已从「崩溃/无结论」更新为实际判定**（§3 主表、§5.2）
- **s6 修复的完整证据**：`out\_probe\lanyard\REPORT.md` + `readings.json` + `logs\`（修前堆栈、修后逐门、声明探针）
- **机器 / 解释器**：`C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`（3.11.7，numpy 2.4.6，Pillow 12.2.0）
- **跑法**：`run.ps1` 的隔离模式（本轮新增 `-Config / -OutDir / -WorkDir`），每张图一个独立 root，互不覆盖 `work\`、互不碰共享缓存
- **本文件里每个数字都能被 §7 的命令复算**

> ⚠ **as-of 2026-12-09**：本文件里所有 `edge.*` 读数（以及据此得出的 `S6=PASS 17/17`）都是**假绿** ——
> `tools/s6_dfm.py` 把 `geo.edt()` 的**像素**当**毫米**比规则（判据放宽 `px_per_mm`=40×），且板铺满栅格时
> `edt` 返回哨兵 `1e9` 而 `1e9 >= 0.25` 恒真。2026-12-11 修量具后基准板是 **`S6=FAIL 3/17`**（三边门 0.0250 mm）。
> 本文件的数字按当时口径保留，**不要当当前值引用**。见 `AGENTS.md` §工艺下限 · 量具自身也是判据。

---

## 1. 三件套：分母 / 窗口 / 复跑命令

**分母（写死，不许事后改）**

| 项 | 数 | 说明 |
|---|---|---|
| 语料图 | **4** | `01-source`（= `source.jpg` 字节级副本）、`02-lineart`、`03-saturated`、`04-halftone` |
| 每图段数 | **6** | s1_classify → s2_binary → s3_art → s4_emit → s5_preview → s6_dfm |
| 段运行总数 | **24** | 4 图 × 6 段 |
| 每图 DFM 门 | **17** | `s6_dfm.py` 的 gate 表（基线板 `S6=PASS 17/17` 即这 17 条） |
| DFM 门-图组合 | **68** | 4 × 17（**名义**；实际产出 **62**：`01`=17、`02`=**13**、`03`=17、`04`=**15**，差的 6 门是空层跳过的既有行为，见 §5.2/§10） |
| fabcheck 次数 | **4** | 每图一次 |

**复跑命令（逐图，绝对路径；复跑是冷的，见 §8）**

```powershell
# --- 01-source
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 `
  -Config  D:\dsh\ws\pcb-art\config-corpus-01-source.json `
  -WorkDir D:\dsh\ws\pcb-art\out\corpus\01-source\work `
  -OutDir  D:\dsh\ws\pcb-art\out\corpus\01-source
node D:\dsh\ws\pcb-auto\scripts\fabcheck.js D:\dsh\ws\pcb-art\out\corpus\01-source

# --- 02-lineart
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 `
  -Config  D:\dsh\ws\pcb-art\config-corpus-02-lineart.json `
  -WorkDir D:\dsh\ws\pcb-art\out\corpus\02-lineart\work `
  -OutDir  D:\dsh\ws\pcb-art\out\corpus\02-lineart
node D:\dsh\ws\pcb-auto\scripts\fabcheck.js D:\dsh\ws\pcb-art\out\corpus\02-lineart

# --- 03-saturated
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 `
  -Config  D:\dsh\ws\pcb-art\config-corpus-03-saturated.json `
  -WorkDir D:\dsh\ws\pcb-art\out\corpus\03-saturated\work `
  -OutDir  D:\dsh\ws\pcb-art\out\corpus\03-saturated
node D:\dsh\ws\pcb-auto\scripts\fabcheck.js D:\dsh\ws\pcb-art\out\corpus\03-saturated

# --- 04-halftone
pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1 `
  -Config  D:\dsh\ws\pcb-art\config-corpus-04-halftone.json `
  -WorkDir D:\dsh\ws\pcb-art\out\corpus\04-halftone\work `
  -OutDir  D:\dsh\ws\pcb-art\out\corpus\04-halftone
node D:\dsh\ws\pcb-auto\scripts\fabcheck.js D:\dsh\ws\pcb-art\out\corpus\04-halftone
```

**只重跑 s6（本轮更新 s6 结论用的就是这条，未重跑 s1–s5、未重跑 fabcheck）**

`s6_dfm.py` 里的路径写死为 `pcb-art\work\...` / `pcb-art\out\gerber\...`，所以 **cwd 不能是
`D:\dsh\ws\pcb-art`**（会变成 `pcb-art\pcb-art\work`，不存在），也不能是 `D:\dsh\ws`（那是默认
基准板的 work/gerber）。正确做法与 `run.ps1` 隔离模式一致：造一个镜像 root，让
`pcb-art\work`、`pcb-art\out\gerber` 指向该图产物 —— 本轮已建好在
`D:\dsh\ws\pcb-art\out\_probe\lanyard\_ws\<图>\`（`work`/`gerber` 是 junction 指向
`out\corpus\<图>\work`、`out\corpus\<图>\gerber`，`tools` 是本次修复后的副本）：

```powershell
$py = 'C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
Push-Location D:\dsh\ws\pcb-art\out\_probe\lanyard\_ws\02-lineart
& $py 'pcb-art\tools\s6_dfm.py' --config D:\dsh\ws\pcb-art\config-corpus-02-lineart.json
Pop-Location
# 其余图同理，把 02-lineart 换成 01-source / 03-saturated / 04-halftone
```

基准板（`config.json`，40 px/mm）的复跑在 `...\_ws\baseline40\` 里做（`work`+`gerber` 是**副本**，
所以**不会**写真实 `work\s6_dfm.json`），命令把 `--config` 换成 `D:\dsh\ws\pcb-art\config.json`。

---

## 2. 一句话结论

**0/4 全链绿，但现在 4/4 都有 s6 结论。** s1–s5 四张图全 PASS（20/20 段绿）；s6：`01-source` 是 `16/17`（唯一红门 `gap.copper`），`02/03/04` 从「崩溃、无结论」修成 **`3/13`、`2/17`、`3/15`** 的实际判定（exit 1）。没有任何阈值被改动、没有任何工艺下限被放宽；`gko.cutout_is_ring` 与 `lanyard` 两道门在 `02/03/04` 上因「**丢了挂环孔且未声明不需要**」判红，而不是再崩掉。

---

## 3. 主表

| 图 | 设计栅格 | s1–s5 | s6 官方结论 | fabcheck 退出码 / 阻断数 | 冷跑耗时 | IoU(board, gold, white, navy, midblue) |
|---|---|---|---|---|---|---|
| `01-source` | 26 px/mm（2569×2298） | 5/5 PASS | **FAIL 1/17**（16 通过 / 0 n-a） | **0** / 0 阻断（1 警告、12 说明） | **324.09 s**（5 m 24 s） | 0.94834, 0.89477, 0.83957, 0.76841, 0.38925 |
| `02-lineart` | 26 px/mm（1560×1276） | 5/5 PASS | **FAIL 3/13**（10 通过 / 0 n-a）——修前：**崩溃** | **1** / 3 阻断 | **33.70 s** | 0.94538, 1.00000, 0.99462, 1.00000, 0.00000 |
| `03-saturated` | 26 px/mm（1560×1560） | 5/5 PASS | **FAIL 2/17**（15 通过 / 0 n-a）——修前：**崩溃** | **0** / 0 阻断（1 警告、12 说明） | **224.29 s**（3 m 44 s） | 0.99775, 0.99220, 0.99444, 0.95184, 0.71214 |
| `04-halftone` | 26 px/mm（1276×1560） | 5/5 PASS | **FAIL 3/15**（12 通过 / 0 n-a）——修前：**崩溃** | **1** / 1 阻断 | **75.03 s**（1 m 15 s） | 0.99752, 1.00000, 0.35813, 0.20964, 0.00000 |

> s6 这一列是**本次重跑 s6** 的结果（`out\corpus\<图>\work\s6_dfm.json`，as-of `17:02`，只跑 s6 不重跑整链）。「N/13」「N/15」的分母不是被谁改小了：空层会跳过对应的宽度/间距门（`02` 的 GTL/GTS 为空、`04` 的 GTS 为空），见 §5.2。

补充读数（同一批产物，`work\*.json` / `preview\metrics.json`）：

| 图 | s3 产物（GKO/GTL/GTS/GTO/GBL 组件数） | s2 关键事实（= s6 的输入） | 阻断列表（fabcheck） |
|---|---|---|---|
| `01-source` | 2/473/199/259/187 | 挂环 ring 9.231 mm，hole 6.9 mm，wall 1.165 mm；丢小片 gold 8 / silk 804 | —（exit 0） |
| `02-lineart` | 1/**0**/**0**/8/1 | **无挂环**（`lanyard.enabled=false`-ish，实际 `s3_geo.lanyard=null`）；copper_grow 0.0 px | `gerber.copper.empty`（GTL 0 图元）、`gerber.copper.thin`（总铜图元 4 < 40）、`gerber.mask.top.empty`（GTS 0 图元） |
| `03-saturated` | 1/8/5/6/4 | **无挂环**；copper_grow 2.0 px | —（exit 0） |
| `04-halftone` | 1/58/**0**/162/1 | **无挂环**；copper_grow 2.0 px；丢 silk 小片 694 | `gerber.mask.top.empty`（GTS 0 图元） |

> 读主表必须同时读 §6：**`03`/`04` 的 board IoU ≈ 0.998 不是好消息** —— 它们的剪影是「整幅画面」，板框没有任何真实边界，IoU 高是定义上必然的（见 §6）。

---

## 4. 语料用低栅格，基准不是

**corpus 用 26 px/mm，`source.jpg` 基准用 40 px/mm，两者 IoU 不可混比。**

- 基准（`config.json`）：`work_px_per_mm=40`，s1 形状 `3952×3536`，`S6=PASS 17/17`，S5 IoU `board 0.9481 / gold 0.89449 / white 0.77336 / navy 0.80457 / midblue 0.37829`。
- 语料（`config-corpus-*.json`）：`work_px_per_mm=26`（配置里写明「设计栅格降到 26 px/mm（24–30 区间）」），同图同裁剪下 s1 形状变成 `2569×2298`。
- 所以 `01-source` 与基准虽然是**同一份图片字节**，IoU 却是 `0.94834`（语料 26）vs `0.9481`（基准 40）—— 数值接近纯属巧合，**不是同一测量**：设计栅格不同 ⇒ 铜/阻焊/丝印的边界落点不同 ⇒ IoU 的分母（板内像素）不同。同一张图在两种栅格下的 IoU 差值没有任何因果含义，**跨图比较 IoU 只在同一栅格下成立**。
- 26 px/mm 的物理含义：1 设计 px = 0.03846 mm。这比 `min_feature_mm=0.127`（=3.3 px）只有 3.3 个像素的余量，而 s3 的平滑（`trace_smooth_iters=6`）与简化（`simplify_tol_mm=0.0125`）都在**像素格**上工作。这就是 §5.1 里 `gap.copper` 变红的直接原因。

---

## 5. 哪些图没跑通 / 为什么（一张不绿就写在这里，不许粉饰）

### 5.1 `01-source`：16/17，唯一红门 = `gap.copper`（预期，栅格后果）

```
[FAIL] gap.copper  closing at 0.064 mm: 29 -> 28 component(s), 1 bridged
[ok  ] width.copper narrowest feature 0.158 mm over 29 component(s) (>= 0.127)
```

- **哪条工艺下限**：s6 的「铜间距闭运算」门——把铜层按 `min_feature_mm/2 = 0.0635 mm` 闭运算，若两个本该分离的铜组件被**桥接**，说明间距小于半个最小特征。语料板上 29 个铜组件里有 **1 个被桥接**（29 → 28）。
- **与基准的对照**：同一张 `source.jpg` 在基准 40 px/mm 下是 **43 个铜组件、0 桥接**（`work\s6_dfm.json` 基线 `gap_copper.components=[43,43]`，`S6=PASS 17/17`）。也就是说**不是图片画错了，是 26 px/mm 的设计栅格把两片铜放得太近**：0.03846 mm/px 的格子 + 6 次平滑 + 1 px 级 grow，足以让一对相邻边从 `≥0.064 mm` 掉到 `<0.064 mm`。
- **这是「预期」还是「缺陷」**：这是**降低设计栅格的已知代价**（不是代码缺陷，也不是把阈值调松的理由）。判定依据：宽度门在同一批几何上全部 PASS（铜 0.158 mm、阻焊开窗 0.158 mm、丝印 0.158 mm），只有「两片铜靠得太近」这一条变红。**结论：语料在 26 px/mm 下不能声称 17/17；要绿必须回到 ≥ 能分辨 0.127 mm 间距的栅格（基准 40 px/mm 已验证绿）。**
- 其它 16 门全部 PASS（含 `edge.*` 最小 0.25 mm、`silk.to_mask` 0.125 mm、`gold.fragments` 最小 0.05063 mm²、`lanyard` hole 6.9 mm wall 1.100 mm、`backcopper` 6000817 px）。

### 5.2 `02-lineart` / `03-saturated` / `04-halftone`：从「s6 崩溃」修成「实际判定红」

**修前（`16:22` 那四次冷跑）**：三张图在同一行崩，`exit 1`，而且**没有** `s6_dfm.json`。

```
File "...\tools\s6_dfm.py", line 145, in main
    cut_dia = float(lan.get("cut_dia_mm", 0.0))
AttributeError: 'NoneType' object has no attribute 'get'
```

- **根因（已定位并修复，见 §10）**：`s2_binary` 对这三张图报 `S2=WARN no lanyard ring found`，于是 `s3_geo.json` 里 `"lanyard": null`（**键存在、值为 null**）；`s6_dfm.py:145` 读的是 `lan = geo_doc.get("lanyard", {})` —— **`null` 不会触发默认值 `{}`**，于是 `lan is None`，下一行 `.get()` 立刻崩。崩溃 = 没量成 = **未知**，而它借用的退出码 **1** 与「判定为红」完全相同、还不写文档 ⇒ 「未知」在下游既不可见、也不可与「不合格」区分。
- **修后（`17:02` 只重跑 s6）**：三张图**都有结论**了。

| 图 | s6 结论（修后） | 红门与原因 | `lanyard.status` |
|---|---|---|---|
| `02-lineart` | **FAIL 3/13**（10 通过 / 0 n-a） | `gko.cutout_is_ring`、`lanyard`：「`s3_geo` 里 `lanyard=null` 且 `lanyard.enabled` 未声明 false —— 缺孔且未声明不需要」；`layers.present`：GTL 0 图元 | `absent-undeclared` |
| `03-saturated` | **FAIL 2/17**（15 通过 / 0 n-a） | `gko.cutout_is_ring`、`lanyard`（同上） | `absent-undeclared` |
| `04-halftone` | **FAIL 3/15**（12 通过 / 0 n-a） | `gko.cutout_is_ring`、`lanyard`（同上）+ `layers.present`：GTS 0 图元 | `absent-undeclared` |

- **分母为什么是 13 / 17 / 15**：`s6` 的 gate 表按可用层裁剪 —— 空层会跳过对应的宽度/间距门（`02` 的 GTL/GTS 全空 ⇒ 跳过 `width.copper`/`width.maskopen`/`gap.copper`/`silk.to_mask`；`04` 的 GTS 空 ⇒ 跳过 `width.maskopen`/`silk.to_mask`）。这是**既有行为，本轮没有改**（写域也不许动别的门）；4 图 × 17 = 68 扇名义门里实际产出 62 扇。**这不是「我们调了分母」**，但它是同一类缺陷（缺失不可见）的下一个候选，见 §10.5。
- **为什么这三张图没有挂环**（这是图片性质，不是 bug）：
  - `02-lineart`：白底黑线，s2 找不到闭合环；更重要的是**剪影反转** —— s1 把 94.29% 的像素判成 `white`（前景），黑线判成 `black`（背景），所以「板」= 白底，「黑线」= 板上的洞。GTL/GTS 因此是 **0 图元**（没有铜、没有阻焊开窗），fabcheck 也独立给出 `gerber.copper.empty` / `gerber.mask.top.empty`。
  - `03-saturated` / `04-halftone`：图片**没有平坦背景**（palette-eval 测得 `bg_like` 只有 55.64% / 17.30%），s1 的「暗=板外」背景模型失效，前景占比 100% ⇒ 剪影铺满整幅画面，自然也没有内环。
- **修后退出码**：三张图仍是 `exit 1`（有红门），但与修前的区别是 —— **现在有 `s6_dfm.json`、有 N/门、有逐条红门原因**；而「没量成」现在走 `exit 2` + `verdict=UNMEASURED`（§10.4），不再与 `exit 1` 混淆。

### 5.3 汇总：4 张图里究竟有几张「全链绿」

**0 张。** 更准确地说：
- s1–s5：**4/4 全 PASS**（20/20 段）。
- s6：**4/4 都有结论** —— `01` 红（1/17，`gap.copper`）、`02` 红（3/13）、`03` 红（2/17）、`04` 红（3/15）。**没有一张是 17/17，也没有一张再因为崩溃而「无结论」。**
- fabcheck：`01`、`03` 退 **0**（但 `03` 现在的 s6 结论是 **FAIL** —— fabcheck 的 PASS 只表示「产物本身可制造」，它自己也在 `scope.electrical` 里声明不查电气/网表，**fabcheck 绿 ≠ DFM 绿**；本轮也未重跑 fabcheck，写域不含它）；`02`、`04` 各退 **1**。

---

## 6. 诊断探针（历史；已被 §10 的正式实现取代）

修前为了回答「除了崩溃还红哪些门」，曾把 `tools\s6_dfm.py` **复制**到 `out\corpus\_probe\<图>\pcb-art\tools\`，只改一行 `geo_doc.get("lanyard", {})` → `geo_doc.get("lanyard") or {}`（**不改任何阈值、不改工艺下限**），配同一份 `s3_geo.json` + 同一批 Gerber 重跑。两档：

| 图 | 探针 A：仅绕过崩溃 | 探针 B：A + 配置声明 `lanyard.enabled=false` | **正式实现（§10）** |
|---|---|---|---|
| `02-lineart` | **10/13**（红：`gko.cutout_is_ring`、`lanyard`、`layers.present`） | **12/13**（红：`layers.present` —— GTL 0 图元，真实缺陷） | **10/13**（同 A）；声明档 = 10 通过 + 2 n-a + 1 红 |
| `03-saturated` | **15/17**（红：`gko.cutout_is_ring`、`lanyard`） | **17/17，exit 0** | **15/17**（同 A）；声明档 = 15 通过 + 2 n-a，exit 0（**措辞不再出现 17/17**） |
| `04-halftone` | **12/15**（红：`gko.cutout_is_ring`、`lanyard`、`layers.present`） | **14/15**（红：`layers.present` —— GTS 0 图元，真实缺陷） | **12/15**（同 A）；声明档 = 12 通过 + 2 n-a + 1 红 |

**正式实现与探针 A 逐门一致**（`02`=10/13、`03`=15/17、`04`=12/15）—— 这是「修复没有偷偷改动任何测量」的交叉证据。差别只有两处：① 措辞写明了「缺孔且未声明不需要」；② 声明档里那两道环门**不再计入通过**（变成 `n/a`），所以 `03` 的声明档从「17/17」变成「15/17 + 2 n-a」。

怎么读这张表（三条，都很重要）：

1. **分母变了（13/15/17）不是我们调了分母**：`s6` 的门表按可用层裁剪 —— 空层会跳过对应的宽度/间距门。所以 `02` 只有 13 门、`04` 只有 15 门。引用这些分数必须带上分母。
2. **`02`/`04` 即使把挂环意图声明清楚，仍然红在 `layers.present`**：`02` 的 GTL（顶层铜）是 0 图元、`04` 的 GTS（顶层阻焊）是 0 图元 —— 这是**图本身不可制造**（线稿没有铜、半调图没有阻焊开窗），与栅格无关，也不会因为调参而变绿。
3. **`03` 的「声明后 exit 0」绝不等于 03 是绿的**（详见 §11 第一条）：`03` 的板是「整幅画面」（s1 前景 100.00%、`inflate +55.63 pp`），板框没有任何真实边界，`board IoU 0.99775` 是定义上必然的结果。**把「整幅画面当板」判成绿，正是这套流水线在小红书/抖音类插画上最危险的失效模式**（看起来全绿、实际没有板形）。这一条必须留在报告最显眼的位置，不能被「声明后 exit 0」掩盖。

> 探针产物：`out\corpus\<图>\work\s6_dfm.crash-bypass-probe.json`、`...-lanyard-off.json`；探针工作区 `out\corpus\_probe\`（历史，保留不动）。**正式证据在 `out\_probe\lanyard\`。**

---

## 7. s1 层 / `paletteMode` 读数（引用 `out\corpus\palette-eval.md`）

- `config-corpus-*.json` **没有**设置 `paletteMode`，所以本轮 4 图全链跑的是 **legacy** 调色板；`palette-eval.md` 里的 `adaptive_lab` 列是**上一轮只跑 s1** 的对照（as-of `2026-12-09T15:33:16+08:00`，命令 `python tests/eval_palette.py`），不是本轮全链产物。
- 本轮 s1 的逐态像素占比与 `palette-eval.md` 的 legacy 行**逐项吻合**（这就是隔离镜像忠实复现了基线 s1 的证据）：
  - `01-source`：black 40.709%（对照 40.71）、white 16.579%（16.58）、navy 21.938%（21.94）、gold 10.223%（10.22）、midblue 8.572%（8.57）、deepblue 1.813%（1.81）
  - `02-lineart`：black 5.71%、white 94.29%（对照 5.71 / 94.29）
  - `03-saturated`：white 70.004%、gold 25.640%、navy 3.256%、midblue 1.096%（对照 70.00 / 25.64 / 3.26 / 1.10）
  - `04-halftone`：navy 20.066%、midblue 64.504%、deepblue 12.773%、white 2.656%（对照 20.07 / 64.50 / 12.77 / 2.66）
- legacy vs adaptive_lab 的 s1 层差异（仅 s1 层，来自 `palette-eval.md`，**不代表全链**）：

| 图 | 关键差异（legacy → adaptive_lab） |
|---|---|
| `01-source` | gold 10.22% → 15.85%（冷色/暖色归属被重排）、midblue 8.57% → 0.18%、deepblue 1.81% → 0.00%、blue gap +0 → +2；**ENIG 金线层是这块板的主体，adaptive 在 26 px/mm 下把它划到 gold 是对的（修复后），但同时压掉了 blue 两级** |
| `02-lineart` | 两模式都 `fg 94.29%` / `bg_like 93.25%` / `mis_fg 100.00%` / `inflate +87.5 pp` —— **调色板模式救不了线稿（背景模型失效）** |
| `03-saturated` | 两模式都 `fg 100.00%` / `mis_fg 100.00%` / `inflate +55.6 pp`；差异仅在 gold 25.64% → 25.65% |
| `04-halftone` | 两模式都 `fg 100.00%` / `inflate +17.30 pp`；blue gap 都 +5（图里有 8 个蓝色调，3 级分类器最多输出 3 级） |

**结论**：`paletteMode` 在 4 图上只对「有真实暗背景」的 `01-source` 有实质影响（gold/blue 归属重排）；`02/03/04` 的失效点在**背景/剪影模型**，换 paletteMode 不改变任何一张的剪影结论。

---

## 8. 本轮 `run.ps1` 参数化：默认语义逐字节不变的证据

改动：`run.ps1` 新增 `-Config / -OutDir / -WorkDir`（三个都不给 = 原来的行为，argv 与 cwd 完全相同）。六段 Python 的产物路径是写死的 `pcb-art\work\...` / `pcb-art\out\...`，所以隔离模式的做法是：在 `<OutDir>\_ws` 建一个**一次性镜像 root**（逐字节复制 `tools\*.py` + 选中 config + config 的 `source` 文件），以镜像 root 为 cwd 跑同样六段，跑完把 `gerber\ / preview\ / Gerber.zip` 与六个中间产物搬到 `-OutDir` / `-WorkDir`，再删镜像。镜像自带 `out\_cache`，**从不读写** `pcb-art\out\_cache`（所以隔离跑既不会被默认缓存污染，也不会污染默认缓存）。

**默认跑对账（31 个产物，`out\gerber\*` + `Gerber.zip` + `out\preview\*` + `work\s*.*`）**：

| 产物 | 改前 sha256[0:12] | 改后 sha256[0:12] |
|---|---|---|
| `art.gko` | `e6cc85036739` | `e6cc85036739` |
| `art.gtl` | `d4caf44380c6` | `d4caf44380c6` |
| `art.gbl` | `c86e5ba14ec2` | `c86e5ba14ec2` |
| `art.gts` | `5418a2f1e8a8` | `5418a2f1e8a8` |
| `art.gbs` | `cc4a7afe8a97` | `cc4a7afe8a97` |
| `art.gto` | `6ed353340573` | `6ed353340573` |
| `art.gbo` | `d54a86ccd1b4` | `d54a86ccd1b4` |
| `art.gtp` | `a937919d4734` | `a937919d4734` |
| `art.gbp` | `2deed77b1a30` | `2deed77b1a30` |
| `art-npth.drl` | `13886ebabb95` | `13886ebabb95` |
| `Gerber.zip` | `4ed5bbd2393f` | `4ed5bbd2393f` |
| `preview\metrics.json` | `856a67f37073` | `856a67f37073` |

- 默认跑 `pwsh -NoProfile -File D:\dsh\ws\pcb-art\run.ps1` → **exit 0**，6 段全 `CACHE=HIT`，`S6=PASS 17/17`，`TIMING total=0.91s`；31/31 产物 sha256 **完全一致**（逐文件比对，0 mismatch），原始快照留在 `out\corpus\_baseline-sha256.txt`。
- 镜像忠实性的独立验证：镜像内 `tools\*.py`（17 个）、`config.json`、`source.jpg` 与真实文件 **sha 全等**；且四张语料的 s1 逐态占比与上一轮独立跑的 `palette-eval.md` legacy 行逐项吻合（§7）。

---

## 9. 产物清单（每图一份，均可复算）

```
out\corpus\<图>\
  gerber\art.{gko,gtl,gbl,gts,gbs,gto,gbo,gtp,gbp}, art-npth.drl   # s4 真产物
  Gerber.zip                                                        # s4 真产物
  preview\{render_front,render_layers,compare}.png, metrics.json    # s5 真产物（IoU 出处）
  work\s1_*.{npy,png,json}, s2_*.{npz,json}, s3_geo.json, s4_emit.json, s6_dfm.json（4 图都有）
  run.log                # 六段完整 stdout + STAGE_WALL/TIMING
  fabcheck.log           # fabcheck 的 JSON 全文 + 退出码
  board-manifest.json    # 七项 declaredAbsent + rationale（照 out\board-manifest.json 原样，rationale 改写）
```

注意：`board-manifest.json` 只是「声明产物里缺什么」的元数据，**没有伪造任何 BOM/PnP/Netlist/TestPoints**；`02/03/04` 的 rationale 里写的是「s6 崩溃、未给出 17 门结论」—— 那是**修前**的快照，本轮只重跑了 s6，**没有重写 board-manifest**（写域不含它），所以这三份 rationale 现在**落后于** s6 的实际结论（§3 主表为准）。

---

## 10. 无挂环状态的实现（本轮修复）

**一句话**：「这张图没有挂环」是一条**合法状态**，现在在下游是一个**显式的、可判定的第三态** —— 不再是崩溃，也不再被算成通过。

### 10.1 三个状态，而不是两个

`s6_dfm.py` 的 gate 状态从 `PASS / FAIL` 扩成 `PASS / FAIL / DECLARED-ABSENT`（日志打印 `n/a`）：

| 情形 | 判定 | `s6_dfm.json` 的 `lanyard.status` |
|---|---|---|
| 配置声明 `lanyard.enabled=false`，且 GKO 里确实没有内孔 | `DECLARED-ABSENT`（留在分母，**不计入通过**） | `declared-absent` |
| 配置**没有**声明不需要、几何里 `lanyard` 是 `null`/缺键 | **`FAIL`**（理由：挂环孔缺失且未声明不需要） | `absent-undeclared` |
| 几何里有环 | 照旧量 | `measured` |

`gko.cutout_is_ring` 与 `lanyard` 两道门同进同退（环是同一个物理事实，不能一道说 n/a、一道说 red）；另加一条自相矛盾检查：声明 `enabled=false` 但 GKO 真有内孔 ⇒ `FAIL`。

### 10.2 「声明」只认配置，不认 s2 的自动测量

`s2_report.json` 里也有 `"enabled": false`，但那是**测量结果**（「我没找到闭合环」），不是**意图声明**。若把测量当声明，这道门就变成恒真（永远 n/a）—— 正是本项目禁止的「沉默的缺失 = 声明的缺失」。所以判据是 **config 里显式 `lanyard.enabled=false`**；默认 config 没有这个键 ⇒ 默认要环 ⇒ `01-source` 照旧必须真量。

### 10.3 分母不缩、也不计入通过

输出新增 `counts={"total","passed","failed","not_applicable"}`，**17 门仍是 17 门**（`DECLARED-ABSENT` 留在 `total` 里、单独计数、永不计入 `passed`）。汇总行措辞随之改变 —— 有 n/a 时**永远不会**打印「17/17」：

```
S6=PASS 17/17 gates                                                                    # 全通过（基准板原样）
S6=PASS 15/17 gates, 2 not-applicable (declared absent: gko.cutout_is_ring, lanyard)   # 03 声明档（反事实）
S6=FAIL 2/17 gates failed (15 passed)                                                  # 03 官方档
```

`s6_dfm.json` 另加 `lanyard` 块（`status / gate_state / detail / geo_lanyard / config_enabled / declared_absent_in_config / measurement`）与 `measured: true`，读结论不必解析 gate 表。

### 10.4 崩溃不再冒充「判定为红」（附加硬化）

`__main__` 接住任何异常 → 打印堆栈 → 写 `{"verdict":"UNMEASURED","exit":2,"measured":false,"error":...,"gates_decided_before_abort":[...]}` → 退出码 **2**（该文件 docstring 的既有约定：「2 could not measure」）。实测（故意喂坏 `s3_geo.json`）：`S6=UNMEASURED JSONDecodeError: ...`，`EXITCODE=2`，文档已写出。**这一条是附加硬化**，删掉不影响挂环修复。

### 10.5 阈值一根没动 / 本轮没做什么

- 逐行比对修前修后源码：`rules[...]` 的所有读取行与 `0.127 / 0.15 / 0.08 / 0.064 mm` 全部原样（`width.*`、`gap.copper` 的判据只来自 config，未加任何 fallback）。
- **没有动**空层跳过逻辑（`02` 13 门、`04` 15 门的来源）—— 那是同一类「缺失不可见」缺陷的下一个候选，但本轮写域不许动别的门；**也没有动** `run.ps1`，所以 `run.ps1` 层仍把 exit 1 与 exit 2 同罚，只是在日志里能看见 `S6=UNMEASURED`。
- 基准板复跑：**17/17 PASS**，17 门 `(gate,state,detail)` 与修前**逐条相同**；`01-source` 同样 16 门逐条相同。
- 单元测试：`tools\test_geo.py` → `TEST_GEO=PASS n=520`（exit 0）；`tests\run_tests.ps1` → `TESTS GREEN (4/4 suites)`（exit 0）。
- 完整证据：`out\_probe\lanyard\REPORT.md`（含修前堆栈、修后逐门、声明探针、`readings.json`）。

---

## 11. 这不证明什么

- **语料是合成的**（`tests\corpus\make_corpus.py` 生成 `02/03/04`；`01` 是 `source.jpg` 的字节副本），**不是真实插画**。真实插画的笔触、渐变、噪点、扫描摩尔纹一项都没覆盖。
- **4 张图不足以证明泛化**：4 图里只有 1 张（`01-source`，而且它就是基准图本身）是「有真实挂环、17 门全量可判」的；真正的泛化证据需要**同类但不同图**的样本，本轮一张都没有。
- **没有一块板被真正下单**。fabcheck 只回答「产物本身可制造」（它自己不查电气间距/短路/网表，也不读 `s6_dfm.json`），s6 只回答「这 17 条光刻/铣切门」，两者都**不等于可制造、更不等于能出成品**。
- **`03-saturated` 即使能到「17/17」也不代表成功，这一条本轮更硬了**：实测反事实 —— 给 `03` 的配置声明 `lanyard.enabled=false` 后，它变成 **`S6=PASS 15/17 + 2 n-a`，exit 0**（一个**绿**的 exit 0）。但它的板就是**整幅画面**（s1 前景 100.00%、剪影铺满全幅），**板形根本不存在**；`board IoU 0.99775` 是「剪影=画面」定义上的必然结果。**把这个 exit 0 记成「通过」，正是「背景模型失效却仍被判合格」这一失效模式的教科书案例。s6 变绿 ≠ 板对；本次修复只让「挂环缺失」变得可判定，并没有、也不可能给「板形不存在」补一道门。**
- **「声明不需要挂环」这条路只被合成 config 走过**：`lanyard.enabled=false` 的探针配置是临时副本，4 张语料图的**真实配置没有一张**这么声明过；所以「真实项目里会有人正确声明」没有被验证，而且声明是**被信任**的（除「声明无孔但 GKO 有孔」这一条自相矛盾检查）。
- **只修了「无挂环」这一条缺失路径**：空层仍会让 `width.*` / `gap.copper` / `silk.to_mask` **从 gate 表里消失**（`02` 13 门、`04` 15 门）—— 同一类「缺失不可见」问题仍然存在于别处，本轮按写域要求没有碰。
- **没有验证仓库外的 `s6_dfm.json` 消费者**：新增了 `counts` / `lanyard` / `measured` 三个键；仓库内已核对无代码解析该文件（`docs\*` 只是引用），仓库外（看板/脚本）未知。
- 26 px/mm 的语料栅格比基准低，**本报告的 IoU 与基准 `out\preview\metrics.json` 的 IoU 不可混比**；本报告内部的 IoU 只在 26 px/mm 这一档内互相可比。
