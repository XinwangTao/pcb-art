# whale-lion · 舞狮鲸娘（深蓝全出血底）→ 双色系艺术板

本目录是 pcb-art 的**异色底回归基线 + 唯一一份 whale-lion 案例**：机器可读读数在 `EXPECTED.json`，
每行括注出处。as-of **2026-12-11 12:50**，几何修好之后那一版。

## ① 这个案例证明什么

- **深色全出血底也能出板**：`bgmodel` 抠图 bbox 741×953，与独立口径（737×951）差 ≤4 px（0.38 mm）。
- **浅暖色落 gold 是配置问题**：`gold_chroma` 8.0 把奶油 `#F2E7D2`（chroma 9.42）从白丝印改成沉金，gold IoU 0.1758 → 0.9392。
- **`edge.*` 现在真的量到了**：0.5006 / 1.300 / 0.550 mm（规则 0.25），板边余量真的让出来了。
- **但「通过」≠「能下单」**：s6 是按公开规则写的近似检查，**没有任何一块板被制造过**。

## ② 这块板经历了什么（四步，中间两步最值钱）

| 步 | 判定 | 关键读数 / 事件 | 出处 |
|---|---|---|---|
| ① 首跑（legacy 色板） | **FAIL 1/17** | `gap.copper` 红：闭运算 87→85、2 处桥接 | `PCBART-RUN.md:174` |
| ② 修色板 `gold_chroma 8.0` | **PASS 15/17** | gold IoU 0.1758→0.93922；但 `edge.*` 三行读 `1000000000.000 mm` = 哨兵，**没量到却算通过** | `PCBART-FIX.md:230,241` |
| ③ 修量具（pad 1 px 造边界 + 哨兵判 FAIL + px→mm） | **FAIL 2/17** | 假绿被拆：铜/丝印离板边真值 **0.0250 mm**（规则 0.25）⇒ 当时真的不可打样 | `S6-EDGE-FIX.md:115,158` |
| ④ 修几何（s2 先 pad 22 px 再 `dilate` 0.5 mm；s3 出口 `_clamp` 到 `erode(board,0.2875)`） | **PASS 15/17** | 板框真让出边距 72.2×92.325；edge 0.5006/1.300/0.550，**阈值一个没动** | `EDGE-GEOMETRY-FIX.md:16` |

要点：② 的绿是**假的**（量具瞎了），③ 才暴露真违规，④ 只改几何不改阈值才变绿 —— 跳过 ②③ 会把「哨兵假绿」当「已合格」，这是本案例最值钱的部分。

## ③ 当前读数（2026-12-11 12:37–12:50 隔离全链 **807.6 s / exit 0**）

| 项 | 值 | 出处 |
|---|---|---|
| 板 | **72.2 × 92.325 mm**，6665.6 mm²（crop 71.2×91.325 + 各向 0.5 mm 边距） | `s6_dfm.json` `facts.board` |
| s1 分类 | navy 59.58%（铜）/ gold 23.86% / midblue 8.64% / white 7.92% / black 0 | `s1_meta.json` `frac` |
| s5 IoU | board 0.99996 / gold 0.93916 / navy 0.88137 / white 0.79434 / **midblue 0.48174** | `preview/metrics.json` |
| S6 | **PASS 15/17** = 15 passed + **2 `DECLARED-ABSENT`**（`gko.cutout_is_ring`、`lanyard`）；不是 17/17 | `s6_dfm.json` |
| `edge.*` | **0.5006 / 1.300 / 0.550 mm**（规则 0.25），`edge_boundary=raster` | `s6_dfm.json` |
| 其它 | 铜宽 0.200(26) / 开窗 0.180(103) / 丝印 0.180(245) mm；丝印离开窗 0.168；gap 26→26 0 bridged；沉金 1604.56 mm²(103，最小 0.06438)；背铜 7,158,557 px | `s6_dfm.json` `facts` |

## ④ 怎么复现

```powershell
pwsh -NoProfile -File pcb-art/run.ps1 -Config examples/whale-lion/config.json `
  -OutDir <ABS-out> -WorkDir <ABS-work>
```

`-OutDir/-WorkDir` **必须绝对路径**（`run.ps1:117` 相对 `pcb-art\` 解析，否则写进仓库并触发 repo_check R1）。
冷跑 807.6 s、exit 0。只验配置与源图：加 `-Only s1_classify`（约 13 s；打印的 `mm=71.2x91.325`
是 **crop** 尺寸，不是成品板）。`source` 是 run root 相对（`run.ps1:139`），值写
`pcb-art/examples/whale-lion/source.jpg`，仓库目录须名为 `pcb-art` 且在 run root 下一层。

## ⑤ 四个必须知道的口径

1. **board IoU 0.99996 不是剪影精度**：深蓝底 chroma 23.5 > `neutral_chroma` 14 ⇒ 永不判成 BLACK
   （black 0.0%），`src_board = src != BLACK` 恒等于整幅 ⇒ IoU 定义上必然接近 1。板形来自 `bgmodel`。
2. **midblue 0.48174 是本板最弱一色**（修前 0.61518）：一半是板面长大 2.53% 的**度量副作用**
   （s5 把新增裸板边环 `np.clip` 到源图边界行），一半是真的碎。跨板尺寸不能比这个数。
3. **`edge.maskopen` 1.300 是铜 0.5006 的 2.3 倍**：GTS 从铜边界再内缩、本图铜离边远 —— 几何差异，不是量具松。
4. **单面**：`run.ps1` 的 `$stages` 里没有双面板段；背面是 GBL 实心铺铜。

## ⑥ `preview/compare.png` 为什么不在

6.46 MiB（6,774,094 B）> repo_check R1 的 5 MiB，且可由 s5 重出 ⇒ 不入库（`.gitignore` 只挑这条路径）。
入库的是 `render_front.png`（2166×2770）、`metrics.json` 与 `board-manifest.json`
（decorative：让本目录单独过 fabcheck，**不伪造任何产物**）。

## ⑦ 与 skill `pcb-art-board` 的差异

同图两条独立实现：本仓板形是矩形（crop + 0.5 mm 边距），skill 用角色剪影闭环；奶油 1604.56 vs 1556.2 mm²；
深蓝/浅蓝谁在铜下**相反**且证据不足，只能靠首样 A/B 定。

## 相关

- 层语义 `docs/LAYERS.md`；配置键 `docs/IMAGE2PCB.md`；仓库自检 `tests/repo_check.py`
