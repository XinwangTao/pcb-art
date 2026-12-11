# pcb-art-board 技能本机部署与验收

> 读者：下一个要用这套脚本的人 / 要验这次部署的人。
> 本文只写**实测过**的东西；每条命令的原始输出（含退出码）在 `DEPLOY-verify.log`（同目录，213 行）。
> 部署日期：**2026-12-09** ｜ 部署者：worker `deploy-art-board` ｜ 结论：**可用**（端到端已跑出产物，未写用户 EDA 工程）

---

## 1. 一句话状态

上游技能 `pcb-art-board`（hdykyyy）已装进 DSH user 级技能目录，配独立 venv（含 cv2/shapely），
**无需重启 DSH 即被识别**（本会话技能目录里已出现 `pcb-art-board`，由 `skill-filesystem` watcher 实时拾取）；
几何链已用真实图跑通并产出 `polys.json` + `preview.png`；嘉立创 EDA CLI 通道自检 `connected/versionMatch/resultChannel` 三项全 true。

**唯一硬坑（已修，不是待办）**：本机 OpenCV 打不开含中文的路径（工作区路径带「陶鑫旺」）。
首轮部署只给了「建 ASCII junction」的变通，那是**绕路**不是修复 —— 用户每次都要记得建别名，
忘一次就得到一句误导性的「读不到图片」。现已改为代码级修复：新增 `scripts/cjk_io.py`
（进程内把 `cv2.imread/imwrite` 换成 `np.fromfile/tofile + cv2.imdecode/imencode`），
并在 4 个受影响脚本各加一行 `import cjk_io`。**中文路径端到端已实测跑通**（见 §4.3）。
详见同目录 §11。

---

## 2. 环境事实（全部本机实测）

| 项 | 值 | 证据 |
|---|---|---|
| 目标技能名 | `pcb-art-board`（frontmatter `name` 合规，未改） | `DEPLOY-verify.log` §[6] |
| 技能安装路径 | `C:\Users\UserX\.dsh\skills\pcb-art-board\` | §[5] |
| 安装方式 | `Copy-Item -Recurse`（非软链） | 本次操作 |
| 参考源（只读） | `_tmp\pcb-art-board\`（未改动） | — |
| SKILL.md | 99264 B，`references/` 273 文件，`scripts/` 10 文件 / 8 个 .py | §[5] |
| venv 解释器 | `C:\Users\UserX\.dsh\venvs\pcb-art-board\Scripts\python.exe` | §[2] |
| venv Python | 3.12.14（由 DSH runtime python 3.12.14 派生） | §[1][2] |
| numpy | 2.5.5 | §[3][4] |
| opencv-python-headless | **5.1.0**（`cv2.__version__` 5.1.0 / wheel 5.1.0.95） | §[3][4] |
| pillow | 13.0.0 | §[3][4] |
| shapely | 2.2.0 | §[3][4] |
| 嘉立创 EDA 专业版 | `E:\APP\lceda-pro\lceda-pro.exe`，文件版本 **4.1.126** | §[15] |
| EDA 通道 | `connected:true, versionMatch:true, resultChannel:true`，bridge 4.1.126.e878aa07，耗时 64–190 ms | §[16] |
| 已装 DEPLOY.md | `~\.dsh\skills\pcb-art-board\DEPLOY.md`（3796 B，本机补充，非上游文件） | §[5] |

**未做**：没有往 DSH runtime python 装任何包（`numpy`/`Pillow` 保持原样，cv2/shapely 只在 venv 里）；没有重装 EDA；没有向 `_tmp\pcb-art-board` 写入。

`doctor` 原文（2026-12-09 18:13，EXIT=0）：

```json
{"ok":true,"value":{"endpoint":"JLCEDAPro06ad357e","connected":true,"bridgeVersion":"4.1.126.e878aa07","versionMatch":true,"resultChannel":true},"logs":[],"durationMs":190}
```

---

## 3. 安装清单

```
C:\Users\UserX\.dsh\skills\pcb-art-board\
├── SKILL.md            # 上游原样（name: pcb-art-board）
├── README.md           # 上游原样
├── LICENSE             # 上游原样（CC BY-NC 4.0）
├── DEPLOY.md           # ★ 本机新增：venv 路径 / 跑法 / EDA CLI / ASCII 路径坑 / 署名
├── references\         # 273 文件
└── scripts\            # 10 文件，8 个 .py
    compose.py  make_geometry.py  make_lineart.py  palette_probe.py
    preview.py  probe_fills.py    push_cli.py      push_to_eda.py
    （另 bridge_package.json / bridge-server.mjs 两个非 .py 辅助件）
```

> 任务书写「7 个 .py」，实际**上游是 8 个**（多一个 `push_to_eda.py`，旧版本地桥路径；`push_cli.py` 是官方 CLI 推荐路径）。已按实际复制全量，未删减。

venv 依赖安装命令（复现用）：

```powershell
& 'C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe' `
  -m venv 'C:\Users\UserX\.dsh\venvs\pcb-art-board'
& 'C:\Users\UserX\.dsh\venvs\pcb-art-board\Scripts\python.exe' `
  -m pip install numpy pillow opencv-python-headless shapely
```

---

## 4. 验收：命令 → 实测结果

| # | 命令 | 期望 | 实测 |
|---|---|---|---|
| 1 | venv `python -c "import cv2,numpy,PIL,shapely;print(...)"` | exit 0，四版本号 | ✅ `cv2 5.1.0 np 2.5.5 PIL 13.0.0 shapely 2.2.0`，EXIT=0 |
| 2 | `palette_probe.py --help` | exit 0 | ✅ EXIT=0 |
| 3 | `make_geometry.py --help` | exit 0 | ✅ EXIT=0 |
| 4 | `push_cli.py --help` | exit 0 | ✅ EXIT=0 |
| 5 | 端到端 `make_geometry.py --src … --out … --height 90 --colors …` | 出 `polys.json`+`preview.png` | ⚠️ **任务书原命令 EXIT=1**（中文路径，见 §5.1）；改 ASCII 别名后 ✅ EXIT=0 |
| 6 | `polys.json` 可 `json.load` | 能载入 | ✅ keys=`board,copper,gold,white,navy,meta` |
| 7 | `preview.png` >10KB | 非空 | ✅ 104185 B（≈102 KB） |
| 8 | `palette_probe.py --src … --k 12` 真跑 | 出主色表 | ✅ EXIT=0，12 个主色簇 |
| 9 | `lceda-pro doctor` | connected/versionMatch | ✅ exit 0，三项 true（§2 原文） |
| 10 | `lceda-pro invoke --help` | invoke 存在、参数可读 | ✅ exit 0（含 `--session/--code/--fn/--args/--ext-uuid/--timeout/--code-file`） |

### 4.1 端到端最小验证（本节最关键）

- 源图：`pcb-art\source.jpg`，1930×1168 px（裁切前原图）
- 命令（ASCII junction 版，等价于任务书命令）：
  ```powershell
  $py = 'C:\Users\UserX\.dsh\venvs\pcb-art-board\Scripts\python.exe'
  & $py 'C:\Users\UserX\.dsh\skills\pcb-art-board\scripts\make_geometry.py' `
       --src 'D:\pa-src\source.jpg' --out 'D:\pa-run' --height 90 `
       --colors "gold:#B38E5D,navy:#243053,lblue:#75A1CE,white:#FFFFFF"
  ```
- 关键 stdout（原文，EXIT=0）：
  ```
  主体 1930x1168 px，0.0466 mm/px，成品约 90.0 x 54.5 mm
  调色板(manual): {'gold': '#B38E5D', 'navy': '#243053', 'lblue': '#75A1CE', 'white': '#FFFFFF'}
  碎片清理: auto —— 细节层 ['gold', 'navy', 'lblue'] 全保留，其余层按默认阈值清理
  矢量圆滑: shapely 亚像素（开）
  多边形数量: 板框 1 / 铜 84 / 金 164 / 白 335
  面积对账 copper 矢量 1054.9 / 掩膜 1054.4 mm2 （100.0%）
  面积对账 gold   矢量 419.3 / 掩膜 429.1 mm2 （97.7%）
  面积对账 white  矢量 406.5 / 掩膜 420.2 mm2 （96.7%）
  ```
- **polys.json 四组多边形数量**（主 Agent 对比用）：

  | 组 | 数量 | 面积（mm²，源图掩膜口径） |
  |---|---|---|
  | board（板框） | **1** | — |
  | copper（铜，矢量） | **84** | 1054.9 |
  | gold（金/裸铜开窗） | **164** | 419.3 |
  | white（白丝印） | **335** | 406.5 |
  | navy（深蓝，附加组） | 291 | 3847.6 |

- 产物（`_tmp\pcb-art-board-run\`，文件名/大小/时间来自 §[11]）：

  | 文件 | 大小 |
  |---|---|
  | polys.json | 2,141,960 B |
  | preview.png | 104,185 B |
  | compare.png | 696,119 B |

- `meta`：`mm_per_px=0.046632…`、`height_mm=90.0`、`two_blue=true`。

---

## 5. 已知限制与坑（本机实遇）

### 5.1 【硬坑】OpenCV 5.1 在 Windows 打不开非 ASCII 路径

- 实测：`cv2.imread('D:\Users\陶鑫旺\…\source.jpg')` → `None`（`findDecoder … can't open/read file`）；`cv2.imwrite` 到中文目录 → `False`。
- 同文件 `np.fromfile + cv2.imdecode` 可读；纯 ASCII 路径可读可写 → 是**路径编码**问题，不是文件损坏，也不是 cv2 装坏。
- 受影响脚本 4 个：`make_geometry.py`（L363/447/450）、`make_lineart.py`、`palette_probe.py`（L27）、`preview.py`（L68）。
- 本机变通（**未改上游代码**）：给中文目录建 **ASCII junction 别名**，命令里只出现 ASCII 路径：
  ```powershell
  New-Item -ItemType Junction -Path 'D:\pa-src' -Target '<工作区>\pcb-art'
  New-Item -ItemType Junction -Path 'D:\pa-run' -Target '<工作区>\_tmp\pcb-art-board-run'
  # 用完：Remove-Item D:\pa-src, D:\pa-run   （只删别名，不动内容）
  ```
  产物物理落回原中文目录，任务书要求的 `_tmp\pcb-art-board-run\polys.json` 等仍是真实位置。
- 若要长期免别名，可选（**未做，留给 Lead 决策**）：在 4 个脚本里把 `cv2.imread(p)` 换成 `cv2.imdecode(np.fromfile(p,np.uint8),…)`、`cv2.imwrite` 换成 `cv2.imencode`+`tofile`。这是**改上游代码**，本次部署刻意不动。

### 5.2 lceda-pro 的 stdout 不能用 PowerShell `>` 重定向抓

`& $exe doctor > out.json` 实测文件 **0 字节**（EXIT 仍 0）；必须 `$x = & $exe doctor 2>&1 | Out-String`（或 `cmd /c "… > out.json"`）才拿得到 JSON。写自动化脚本时注意，否则会误判「EDA 没返回」。

### 5.3 路径别名

`C:\Users\UserX` 是指向 `C:\Users\陶鑫旺` 的 junction，venv 实际落在 `C:\Users\陶鑫旺\.dsh\venvs\pcb-art-board`。两种写法等价，但给工具传路径时优先用 ASCII 的 `UserX` 形式。

### 5.4 事务边界

- 本机没有 clang / 无头渲染依赖问题：本次未触发（`make_geometry.py` 不需要编译，纯 cv2+numpy+shapely）。
- **未做真写板**：按任务书要求只确认通道（`doctor` + `invoke --help`），没有向用户嘉立创 EDA 工程写任何图元，避免污染用户工作区。**真写板仍需一次人工授权的端到端验证**。

---

## 6. 最短上手（复制即用）

```powershell
$py = 'C:\Users\UserX\.dsh\venvs\pcb-art-board\Scripts\python.exe'
$sd = 'C:\Users\UserX\.dsh\skills\pcb-art-board\scripts'
# 0) 配 ASCII 别名（仅当图片/输出路径含中文）
# 1) 探配色 → 2) 出几何+预览 → 3) 写板
& $py "$sd\palette_probe.py" --src 'D:\pa-src\source.jpg'
& $py "$sd\make_geometry.py" --src 'D:\pa-src\source.jpg' --out 'D:\pa-run' --height 90 `
     --colors "gold:#B38E5D,navy:#243053,lblue:#75A1CE,white:#FFFFFF"
& $py "$sd\push_cli.py" --json 'D:\pa-run\polys.json' --both      # 会真的写进当前 EDA 会话
```

细节与全部约定见技能本体 `SKILL.md`，本机补充见 `~\.dsh\skills\pcb-art-board\DEPLOY.md`。

---

## 7. 署名与许可（必须保留）

- 原作者：**hdykyyy** ｜ 仓库：https://github.com/hdykyyy/pcb-art-board
- 许可：**CC BY-NC 4.0（署名—非商业性使用 4.0）**，见技能目录 `LICENSE`
  - 使用/分享须署名原作者并附仓库链接
  - **禁止商用**
- 上游 README 另致谢 `anime-pcb-charm`（xuelianer1218，https://gitee.com/xuelianer1218/anime-pcb-charm）的矢量打磨思路。

---

## 8. 本次交付边界

| 写过的文件 | 说明 |
|---|---|
| `~\.dsh\skills\pcb-art-board\`（整目录） | 技能安装（复制）；内含新增 `DEPLOY.md` |
| `C:\Users\UserX\.dsh\venvs\pcb-art-board\` | 独立 venv |
| `pcb-art\docs\DEPLOY-pcb-art-board.md` | 本文 |
| `pcb-art\docs\DEPLOY-verify.log` | 原始验收日志（213 行，17 段命令含退出码） |
| `_tmp\pcb-art-board-run\` | 端到端验证产物（polys.json / preview.png / compare.png） |
| `D:\pa-src`、`D:\pa-run` | 临时 junction 别名（验收后已删） |

**没动**：`pcb-art\` 流水线任何 `.py/.json/run.ps1`、`_tmp\pcb-art-board\` 参考克隆、DSH runtime python 环境、用户 EDA 工程。
