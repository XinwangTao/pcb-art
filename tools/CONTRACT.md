# CONTRACT · pcb-art 基础库接口（冻结版 v1）

本文件是并行开发的**唯一接口真源**。两个模块作者彼此看不到代码，只按本文件实现。

## 运行环境（硬约束）

- Python：`C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`
- **只允许依赖 `numpy`（2.3.5）与 `Pillow`（12.3.0）**。没有 opencv / scipy / skimage / shapely / svgwrite。所有算法自己实现。
- 源文件 UTF-8。运行前设 `$env:PYTHONIOENCODING='utf-8'`。
- 确定性：同一输入必须产出逐字节相同的输出；**禁止**写时间戳、随机数、`id()`、字典迭代顺序依赖。
- 工作目录（执行命令时）：`D:\Users\陶鑫旺\Documents\deepseek-harness\default-workspace`

## 通用坐标约定

- 像素坐标：`(col, row)` = `(x, y)`，**y 向下**（图像约定）。
- 毫米坐标（"art 坐标"）：原点在**左下角**，**y 向上**。板尺寸 `W_MM × H_MM`。
- 转换：`x_mm = x_px * s`，`y_mm = H_MM - y_px * s`（`s` = mm/px）。
- 多边形一律是 `numpy.ndarray`，shape `(N, 2)`，float64，列为 `(x, y)`。
- 外环逆时针（CCW / 正面积），洞顺时针（CW / 负面积）。用 shoelace 判向。

---

## 模块 1：`pcb-art/tools/geo.py`

```python
load_cfg(path: str) -> dict
    # json 读取；成功返回 dict

as_mask(arr) -> np.ndarray[bool]

edt(mask: bool[H,W]) -> np.float32[H,W]
    """精确欧氏距离变换。输出 dt 满足：mask 内像素 dt = 到最近 False 像素的距离（px）；
     mask 外像素 dt = 0。用 Felzenszwalb & Huttenlocher 可分离算法（沿行列各一次下包络）。
     必须精确到 1e-6（平方距离用 float64 累加）。"""

edt_outside(mask: bool[H,W]) -> np.float32[H,W]
    """mask 外像素 dt = 到最近 True 像素的距离；mask 内 0。"""

dilate(mask, r_px: float) -> bool[H,W]     # 圆盘结构元；r_px=0 原样返回
erode(mask, r_px: float) -> bool[H,W]
open_(mask, r_px) -> bool[H,W]             # erode 后 dilate
close(mask, r_px) -> bool[H,W]             # dilate 后 erode

label(mask, connectivity: int = 8) -> (labels: int32[H,W], n: int)
    """连通域标记。labels 从 1 开始，0 为背景。n = 域数。O(N) 行程+并查集实现。"""

fill_holes(mask) -> bool[H,W]
    """把不与图像边界连通的 False 区域填 True。等价于对 mask 外背景做 label，
     只保留触及边界的那个背景域为 False。"""

skeleton(mask) -> bool[H,W]
    """Zhang-Suen 细化（可换 Guo-Hall）。输出 1px 宽骨架；不改连通性与欧拉数。
     对全 True / 全 False 输入必须原样返回。"""

contours(mask) -> list[np.ndarray]
    """把 mask 的每个边界描成闭合折线（像素**角点**坐标，整数格点，shape (N,2) float64）。
     规则：外环 CCW、洞 CW；绕 mask 的边界走一圈，折线首尾**不重复**同一点（闭合由调用方隐含）。
     用 Moore 邻域/裂缝跟踪（crack following）而不是逐像素行走，保证洞与环都不重不漏。"""

simplify_closed(pts, tol: float) -> np.ndarray
    """Douglas-Peucker，闭合折线。tol 单位为**格点像素**。返回点数 ≥ 4。"""

round_trip_iou(mask_a, mask_b) -> float   # 便捷判据函数

refill(polys: list[np.ndarray], shape: (H, W)) -> bool[H,W]
    """把 contours() 的输出按奇偶规则（even-odd）重新光栅化回 mask。
     必须满足 refill(contours(m), m.shape) 与原 m 的 IoU ≥ 0.999（圆角格点除外）。"""
```

自测文件 `pcb-art/tools/test_geo.py` 必须覆盖（退出码 0 = 全过）：

1. `edt` 对 64×64 随机 mask 与 O(N²) 暴力解逐像素比对，最大误差 < 1e-5。
2. `dilate/erode` 对 r_px ∈ {0, 0.5, 1, 2.5, 4} 与逐像素暴力圆盘卷积比对（小图 ≤ 48×48）。
3. `fill_holes`：甜甜圈 → 实心；两洞只填内部那一个；贴边的洞不填。
4. `label`：8 连通 vs 4 连通在同一图案上域数不同且都正确；labels 从 1 连续编号。
5. `skeleton`：实心圆盘 → 骨架欧拉数 1 且连通域数 1；甜甜圈 → 欧拉数 0；细线不断。
6. `contours` + `refill`：对 8 个含洞/环/细线/角接触的固定图案，IoU ≥ 0.999。
7. 环向：外环 shoelace 面积 > 0，洞 < 0。

性能：`edt` 在 2000×2000 上 < 8 s；`skeleton` 在 2000×2000 上 < 25 s。超时算不通过。

---

## 模块 2：`pcb-art/tools/gerber.py`

功能 A：写 Gerber。**必须通过 JLCPCB（嘉立创）Gerber 解析**，格式取 KiCad 的 Gerber X2 兼容子集。

```python
class Gerber:
    def __init__(self, size_mm: (w, h), file_function: str = None)
        # file_function 例："Copper,L1,Top" / "Soldermask,Top" / "Legend,Top" / "Profile,NP"
    def region(self, poly: ndarray[(N,2)], polarity: str = 'D') -> None
        # 一个 G36/G37 块；polarity 'D'=LPD（加）'C'=LPC（挖）
    def stroke(self, path: ndarray[(M,2)], width_mm: float) -> None
        # 折线用圆头画笔描边：D02 移到起点，逐点 D01
    def flash(self, xy: (x, y), dia_mm: float) -> None
    def save(self, path: str) -> None
```

输出格式细节（读写两侧必须一致）：

```
%TF.GenerationSoftware,pcb-art,artgen,1*%
%TF.FileFunction,<file_function>*%
%TF.FilePolarity,Positive*%
%FSLAX46Y46*%
%MOMM*%
%LPD*%
G01*
%ADD10C,0.250000*%
D10*
X1000000Y2000000D02*
X1100000Y2000000D01*
G36*
X...Y...D02*
X...Y...D01*
...
G37*
M02*
```

- 坐标整数 = `round(mm * 1_000_000)`（4.6 格式）。
- Y 向上；**不做**翻转（调用方给的是 art 坐标）。
- 多个 `stroke` 用不同线宽 → 各自分配独立 D 码（D10 起，按首次出现顺序）。
- `region` 内坐标也走 `X…Y…D01*`；闭合由 `G37` 完成（**最后一个点不要重复第一点**）。
- `LPC` 区段：在 `G36` 前插入 `%LPC*%`，`G37` 后插回 `%LPD*%`。
- 结尾必须有 `M02*`，且文件末尾换行。
- 空层（无任何图元）也要写完整头部 + `M02*`（合法空 Gerber）。
- 浮点格式化必须**去掉尾随零但保留至少 1 位小数**（`0.25` → `0.250000` 这种固定 6 位也可以，二选一定死并在 reader 里兼容两种）。

功能 B：读 Gerber 并光栅化（用于回读核验，**不许复用写入侧的内存对象**，必须真的解析文件）。

```python
parse(path: str) -> dict
    # {"size_mm": (w,h), "file_function": str,
    #  "apertures": {code:int -> dia_mm:float},
    #  "strokes": [{"path": ndarray[(M,2) mm], "width_mm": float}],
    #  "regions": [{"poly": ndarray[(N,2) mm], "polarity": "D"|"C"}],
    #  "xmin,xmax,ymin,ymax": float}          # 所有图元的实际 bbox

rasterize(doc: dict, px_per_mm: float, origin_mm=(0,0), shape=None) -> bool[H,W]
    """y 向上 → 图像 y 向下。返回布尔"有图元"掩膜。
     区域按 even-odd 填充；描边按"到折线的距离 ≤ width/2"填充（要有圆头）。
     polarity='C' 的区域从结果中减去。
     shape 默认 ceil(H_mm*px) × ceil(W_mm*px)。"""
```

功能 C：钻孔文件（Excellon），同样由本模块提供：

```python
def save_excellon(path, holes, size_mm): ...
    # holes: [{"xy": (x,y) mm, "dia_mm": float}]，全部 NPTH
def parse_excellon(path) -> list[{"xy": (x,y), "dia_mm": float}]
```

Excellon 输出（KiCad 风格，嘉立创可解析）：

```
M48
; #@! TF.FileFunction,NonPlated,1,2,NPTH
FMAT,2
METRIC,TZ
T1C2.500
%
G90
G05
T1
X12.345Y67.890
M30
```

必须逐条 `TF.FileFunction` 注明 `NonPlated`，否则嘉立创会当 PTH 处理。

自测文件 `pcb-art/tools/test_gerber.py`（退出码 0 = 全过）：

1. **往返**：构造 100×80 mm 文档 —— 外轮廓区域 + 一个 LPC 洞 + 3 种线宽折线 + 圆点 flash → `save` → `parse` → `rasterize(50 px/mm)`，与解析前自己按同一规则算的预期掩膜 IoU ≥ 0.995。
2. 确认 `parse()` 读回的 `xmin/xmax/ymin/ymax` 与构造值差 < 1e-5 mm。
3. 空层文件能 `parse` 且 `rasterize` 全 False、不抛异常。
4. Excellon 往返：孔位与孔径误差 < 1e-5 mm。
5. 生成的 `.gtl` 文本：必须含 `%FSLAX46Y46*%`、`%MOMM*%`、`M02*`，且**不含**任何时间/日期字符串。

---

## 交付与回执

两个 worker 各自只写自己的两个文件，**不得修改其他任何路径**（含 `config.json`、`CONTRACT.md`）。

完成后最后一行必须是单行 JSON 回执：

```
STATUS={"status":"ok|blocked|failed","changed":["pcb-art/tools/geo.py", "..."],"verify":{"cmd":"<你实际跑的自测命令>","exit":0},"reason":"..."}
```
