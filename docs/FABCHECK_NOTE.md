# 和 pcb-auto `fabcheck` 的口径对照

`pcb-auto/scripts/fabcheck.js` 是这台机器上的独立第三方 DFM 闸门，退出码就是
「这个目录能不能直接下单」。对上交的 `out/Gerber.zip` 它**整体退 1**，
而这是**预期行为**，不是板子做坏了。逐条说明，避免把「闸门红了」误读成「板子废了」。

## 已经通过的部分（这部分结论对我们有效）

```
gerber.outline : GKO 闭合，2 个轮廓（12578 段 D01），尺寸 88.40×95.97mm
gerber.copper  : GTL 76286 线/0 焊盘, GBL 90896 线/0 焊盘
gerber.mask.top: GTS 顶层阻焊 96484 图元
gerber.silk.top: GTO 顶层丝印 63328 图元
drill.unique   : 钻孔无重复：0 孔 / 0 种孔径
```

也就是说：**板框形状、铜、阻焊、丝印、钻孔几何，第三方解析器都认。**
它没有报任何 `gerber.coord.outside`（图元出框）或 `gerber.layer.missing`。

## 剩余阻断项：全部源自「本板 0 器件」

| 阻断 | 本产品实况 | 为什么不补 |
|---|---|---|
| `BOM.xlsx` 缺 | 没有元器件 | 补一份假 BOM = 把空板描述成能贴片的板 |
| `PnP.csv` 缺 | 没有可贴的东西 | 同上 |
| `Netlist.json` 缺 | 铜没有网络归属 | 编一张网表等于宣称它有电路 |
| `Board.pdf` 缺 | 由生成器直出 Gerber，不经 EDA | 不是必需产物；预览图在 `preview/` |
| `TestPoints` 缺 | 没有测试点 | 同 BOM |
| `drill.empty` | 钻孔文件合法但 0 个孔 | 挂环孔是 **GKO 铣切镂空**（⌀7.1 mm），不是钻孔；7.1 mm 超出钻孔能力，本来就不能钻 |
| `run.missing`（警告） | 没有 `_run.json` | 我们不是 pcb-auto 的流水线产物 |

**不会为了让闸门变绿而伪造 BOM / PnP / Netlist。** 伪造它们会让闸门变绿，
但那正是这个仓库反复抓到的那类「产物齐全、设计是假的」缺陷。

## 电气语义：装饰性铜，不是电路

`GTL` / `GBL` 上的铜全部是**没有网络的孤岛**，在 Gerber 层面完全合法
（Gerber 只回答「哪里有铜」）。但任何电气判据在本板上都失去意义：
铜与铜之间的「短路」不存在，因为它们本来就不构成电路。

## 所以该怎么用这两套判据

- **本产品的 DFM 权威 = `tools/s6_dfm.py` 的退出码**（17 条；**当前基准板是 `S6=FAIL 3/17`** ——
  `edge.copper / edge.maskopen / edge.silk` 都是 **0.0250 mm**，低于 `edge_clear_mm=0.25`）。
  2026-12-11 修 `edge.*` 量具**之前**这三门是「像素当毫米 + 哨兵恒真」的假绿（当时写着 17/17），
  见 `AGENTS.md` §工艺下限 · 量具自身也是判据。
  它判的正是艺术板真会翻车的那些事：板框闭合、层齐、图元不出框、最小线宽线距、
  丝印不压开窗、金线连续、挂环不切铜不切金。
- **`fabcheck` 只用来看 `gerber.*` 与 `drill.*` 那几项**，其余按上表解释。

层映射道理见 [`LAYERS.md`](LAYERS.md)，下单参数见 [`ORDER.md`](ORDER.md)。
