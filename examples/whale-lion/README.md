# whale-lion · 舞狮鲸娘（深蓝全出血底）→ 双色系艺术板

本目录是 pcb-art 的**异色底回归基线 + 唯一一份 whale-lion 案例**：机器可读读数在 `EXPECTED.json`，
每行括注出处。as-of **2026-12-11 13:45**，**板形修成真剪影之后**那一版。

## ① 这个案例证明什么

- **深色全出血底也能出板，而且能出成角色剪影**：`bgmodel` 抠图 bbox 741×953（原图分辨率），
  与独立口径（737×951）差 ≤4 px（0.38 mm）。板框 = 剪影 + 0.5 mm 边距，**不是裁切矩形**。
- **浅暖色落 gold 是配置问题**：`gold_chroma` 8.0 把奶油 `#F2E7D2`（chroma 9.42）从白丝印改成沉金，
  gold IoU 0.1758 → 0.9392。
- **`edge.*` 现在真的量到了**：0.4507 / 0.5303 / 1.4773 mm（规则 0.25）。板是剪影之后铜离板边天然 ≥0.5 mm。
- **但「通过」≠「能下单」**：s6 是按公开规则写的近似检查，**没有任何一块板被制造过**。

## ② 这块板经历了什么（五步，中间三步最值钱）

| 步 | 判定 | 关键读数 / 事件 | 出处 |
|---|---|---|---|
| ① 首跑（legacy 色板） | **FAIL 1/17** | `gap.copper` 红：闭运算 87→85、2 处桥接 | `PCBART-RUN.md:174` |
| ② 修色板 `gold_chroma 8.0` | **PASS 15/17** | gold IoU 0.1758→0.93922；但 `edge.*` 三行读 `1000000000.000 mm` = 哨兵，**没量到却算通过** | `PCBART-FIX.md:230,241` |
| ③ 修量具（pad 1 px 造边界 + 哨兵判 FAIL + px→mm） | **FAIL 2/17** | 假绿被拆：铜/丝印离板边真值 **0.0250 mm**（规则 0.25）⇒ 当时真的不可打样 | `S6-EDGE-FIX.md:115,158` |
| ④ 修几何（s2 先 pad 22 px 再 `dilate` 0.5 mm；s3 出口 `_clamp`） | **PASS 15/17** | 板框真让出边距；edge 0.5006/1.300/0.550，**阈值一个没动**。⚠ 但板形仍是**裁切矩形**（art = 整幅 crop） | `EDGE-GEOMETRY-FIX.md:16` |
| ⑤ 修板形（config：`crop` 改全幅 + `imageMode=auto`） | **PASS 15/17** | GKO 32→**2327** 顶点；板面积/自身 bbox 1.0→**0.787**；四角变背景；板 72.2×92.325→**71.05×91.25 mm** | `SHAPE-FIX.md`（+ `task26-shape-run.log`） |

要点：② 的绿是**假的**（量具瞎了），③ 才暴露真违规，④ 只改几何不改阈值才变绿，⑤ 才把「板形是矩形」
这个**定义上的必然**拆掉 —— 跳过 ②③ 会把「哨兵假绿」当「已合格」，跳过 ⑤ 会把「板形是矩形」当「剪影很准」。

## ③ 当前读数（2026-12-11 13:30–13:45 隔离全链 **893.27 s / exit 0**）

| 项 | 值 | 出处 |
|---|---|---|
| 板 | **71.05 × 91.25 mm**，5103.72 mm²（角色剪影 + 各向 0.5 mm 边距） | `s6_dfm.json` `facts.board` |
| 板形 | GKO **1 个环 / 2327 顶点**；板面积 / 自身 bbox = **0.78721**；四角 365×365 块的 board 占比 3.7% / 11.8% / 0% / 0.24% | `s3_geo.json` `stats.GKO` + `art.gko` 重光栅化 |
| 剪影 | art bbox **2802×3610** 设计 px（`[132,665,2933,4274]`），占设计帧 **49.01%**（padded 帧 47.93%） | `s2_masks.npz` 的 `art` 掩膜 |
| s1 分类 | navy 73.46%（含深蓝背景）/ gold 15.55% / midblue 6.04% / white 4.95% / black 0 | `s1_meta.json` `frac`（**设计帧**占比） |
| s5 IoU | board **0.78663** / gold 0.93947 / navy 0.53734 / white 0.79804 / **midblue 0.45938** | `preview/metrics.json` |
| S6 | **PASS 15/17** = 15 passed + **2 `DECLARED-ABSENT`**（`gko.cutout_is_ring`、`lanyard`）；不是 17/17 | `s6_dfm.json` |
| `edge.*` | **0.4507 / 0.5303 / 1.4773 mm**（规则 0.25），`edge_boundary=raster` | `s6_dfm.json` |
| 其它 | 铜宽 0.200(30) / 开窗 0.180(100) / 丝印 0.180(257) mm；丝印离开窗 0.168；gap 30→30 0 bridged；沉金 1602.92 mm²(100，最小 0.07375)；背铜 4,662,163 px | `s6_dfm.json` `facts` |

## ④ 怎么复现

```powershell
pwsh -NoProfile -File pcb-art/run.ps1 -Config examples/whale-lion/config.json `
  -OutDir <ABS-out> -WorkDir <ABS-work>
```

`-OutDir/-WorkDir` **必须绝对路径**（`run.ps1:117` 相对 `pcb-art\` 解析，否则写进仓库并触发 repo_check R1）。
冷跑 893.27 s、exit 0。只验配置与源图：加 `-Only s1_classify`（约 24 s；打印的 `mm=83.1x120.875`
是**设计帧**尺寸，不是成品板）。`source` 是 run root 相对（`run.ps1:139`），值写
`pcb-art/examples/whale-lion/source.jpg`，仓库目录须名为 `pcb-art` 且在 run root 下一层。

## ⑤ 五个必须知道的口径

1. **board IoU 0.78663 不是「与源图的形状吻合度」**：深蓝底 chroma 23.5 > `neutral_chroma` 14 ⇒ 永不判成
   BLACK（black 0.0%），`src_board = src != BLACK` 恒等于整帧。修前板框就是整帧 ⇒ 比值定义上恒为 1
   （0.99996 是栅格误差）；修成剪影后渲染栅格 = 板自身 bbox ⇒ 这个数变成「板面积 / 板 bbox 面积」
   （21.3% 的 bbox 是板外）。**它不再恒真，但仍不是形状吻合度** —— 形状证据看 GKO 顶点数（32→2327）、
   面积/bbox（1.0→0.787）和 `render_front.png` 四角。
2. **midblue 0.45938 是本板最弱一色**（修前 0.48174）：板从整幅裁切矩形（6665.6 mm²）缩成角色剪影
   （5103.72 mm²），各色的分母跟着变，跨板尺寸不能比这个数。
3. **navy 0.88137 → 0.53734 是板形修好后的必然**：`src_navy` 含整片深蓝背景（73.46% 帧），板缩成剪影后
   背景不再算铜，并集变大 ⇒ IoU 降。**不是渲染退化**（铜/开窗/丝印面积逐值同量级）。
4. **`edge.maskopen` 0.5303 是铜 0.4507 的 1.2 倍**：GTS 从铜边界再内缩、本图铜离边远 —— 几何差异，不是量具松。
5. **单面**：`run.ps1` 的 `$stages` 里没有双面板段；背面是 GBL 实心铺铜。

## ⑥ 改前 / 改后对比（`pcbart3` → `pcbart4`，同一份 `tools/`）

| 项 | 改前（裁切矩形） | 改后（角色剪影） |
|---|---|---|
| `config.crop` | `28,169,782,1136`（754×967，**= 主体 bbox**） | `0,0,880,1280`（全幅 880×1280） |
| `config.imageMode` | 缺省 `off`（legacy `body_mask`） | **`auto`**（s1 判 `fullcolor` ⇒ s2 走 `bgmodel`） |
| `s2_report.body.mode` | `body_mask`（无此键；art = 整幅 crop） | `bgmodel`，`bg_share 0.49836`、`is_full_bleed false` |
| art bbox（设计 px） | `[0,0,753,966]` = 整帧 | `[132,665,2933,4274]` = 角色 |
| art 占设计帧 | **100%** | **49.01%** |
| GKO 环 / 顶点 | 1 / **32** | 1 / **2327** |
| 板面积 / 板 bbox | **1.0**（矩形） | **0.78721** |
| 板尺寸 / 面积 | 72.2 × 92.325 mm / 6665.6 mm² | **71.05 × 91.25 mm / 5103.72 mm²** |
| `edge.*` mm | 0.5006 / 1.300 / 0.550 | 0.4507 / 0.5303 / 1.4773 |
| S6 | PASS 15/17 | PASS 15/17 |
| s5 board / gold / navy / white / midblue | 0.99996 / 0.93916 / 0.88137 / 0.79434 / 0.48174 | 0.78663 / 0.93947 / 0.53734 / 0.79804 / 0.45938 |
| 冷跑 | 807.6 s | 893.27 s |

> 外框变了就是另一张板：71.05 × 91.25 与 72.2 × 92.325 不是同一个件，报价/装配件要重算。

## ⑦ `preview/compare.png` 为什么不在

5,725,494 B（5.46 MiB）> repo_check R1 的 5 MiB，且可由 s5 重出 ⇒ 不入库（`.gitignore` 只挑这条路径）。
入库的是 `render_front.png`（2132×2738）、`metrics.json` 与 `board-manifest.json`
（decorative：让本目录单独过 fabcheck，**不伪造任何产物**）。

## ⑧ 与 skill `pcb-art-board` 的差异

同图两条独立实现：本仓板形现在是**角色剪影闭环**（1 环 / 2327 顶点 / 板 71.05×91.25 mm，
面积 5103.72 mm²），skill 用角色剪影闭环；奶油 gold 1602.92 vs 1556.2 mm²；
深蓝/浅蓝谁在铜下**相反**且证据不足，只能靠首样 A/B 定。

## 相关

- 层语义 `docs/LAYERS.md`；配置键 `docs/IMAGE2PCB.md`；仓库自检 `tests/repo_check.py`
- 板形修复的根因与改前改后：`_reports/artpcb/SHAPE-FIX.md`（`_reports/` 在工作区根、**不入库**，属本机证据）
