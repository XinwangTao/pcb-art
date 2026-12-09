# 文档导航与信息归属

按当前问题选入口，不必先读完所有文档。两条规矩：**同一件事只有一个维护位置**；
规范、实现与历史报告冲突时，以维护位置为准 —— 历史材料只说明当时发生过什么。

## 按任务阅读

| 当前任务 | 先读 | 需要更多时 |
|---|---|---|
| 第一次打开这个仓库 | [根 README](../README.md) | 本页下面的「信息只有一个维护位置」 |
| 想知道它到底能做到什么、做不到什么 | [根 README](../README.md) 的「它现在真的能做到什么 / 做不到什么」 | [四图语料报告](../out/CORPUS-REPORT.md) §5.3（0/4 全绿）、§11（这不证明什么） |
| 想跑一条命令试试 | [根 README](../README.md) 的「快速开始」 | [单面板交付报告](../out/report.md) §2（会产出什么） |
| 要下单 / 送厂打样 | [下单说明](ORDER.md) | [层映射](LAYERS.md)、[和 fabcheck 的口径](FABCHECK_NOTE.md) |
| 想知道某个颜色怎么变成物理层 | [层映射](LAYERS.md) | [原理](IMAGE2PCB.md) §1（工艺能给的自由度） |
| 想知道为什么 IoU 只有 0.95 / 0.77 | [原理](IMAGE2PCB.md) §2（IoU 的三个失真与工艺上限） | [单面板交付报告](../out/report.md) §5（已知的视觉差异） |
| 想知道下一步该优化什么（有读数支撑） | [原理](IMAGE2PCB.md) §5（面积加权亏损、两把尺子的口径事故） | [`out/_probe/dfm-fix/REPORT.md`](../out/_probe/dfm-fix/REPORT.md)（那次的修法与反证） |
| 要改流水线代码 | [AGENTS.md](../AGENTS.md)（三条铁律 + 6 个几何不变量 + 缓存纪律） | [`tools/CONTRACT.md`](../tools/CONTRACT.md)（geo/gerber 的冻结接口）、[原理](IMAGE2PCB.md) §3（六段各在解哪一部分） |
| 要加一种新图类（线稿/满幅/网点） | [原理](IMAGE2PCB.md) 的多图语料一节、[四图语料报告](../out/CORPUS-REPORT.md) §5.2 | `tools/modes.py`、`tools/bgmodel.py` 的文件头（各自记录了「为什么不能靠调阈值」） |
| 要查缓存为什么没命中 / 怀疑命中陈旧产物 | [AGENTS.md](../AGENTS.md) §缓存纪律 | [原理](IMAGE2PCB.md) §7（键的构造）、`tools/cache.py` 的 `STAGES` 表 |
| 要跑双面板 | [双面板交付报告](../out/DUAL-DELIVERY.md) §复现命令 | [双面板交付报告](../out/DUAL-DELIVERY.md) §必须说清楚的事实（没打样、没吊绳孔） |
| 要查与第三方闸门的结论分歧 | [和 fabcheck 的口径](FABCHECK_NOTE.md) | [原理](IMAGE2PCB.md) §6 末段（`board-manifest.json` 的 `declaredAbsent` 机制） |
| 要查测试覆盖什么、不覆盖什么 | [AGENTS.md](../AGENTS.md) §提交前 | `tests/run_tests.py` 的 `SUITES`（9 组 / 786 条断言）、`tests/test_invariants.py` 文件头（6 条不变量） |
| 想知道「别人 clone 下来能不能跑」 | `python tests/repo_check.py`（6 条判据，纯标准库秒级） | `tests/repo_check.py` 文件头逐条判据、`--selftest`（反证） |
| 想知道 CI 跑什么、为什么不全链 | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) 文件头 | [AGENTS.md](../AGENTS.md) §提交前最后一条 |
| 要发版 / 写变更记录 | [CHANGELOG](../CHANGELOG.md) | [AGENTS.md](../AGENTS.md) §提交前（两个必须 exit 0 的门） |
| 查许可证与免责 | [NOTICE](../NOTICE.md) | [LICENSE](../LICENSE) |

## 信息只有一个维护位置

| 信息 | 维护位置 | 其他入口怎么引用 |
|---|---|---|
| **实测读数**（尺寸、17/22 门、IoU、耗时、逐字节比对） | 单面板 → [`out/report.md`](../out/report.md)；双面板 → [`out/DUAL-DELIVERY.md`](../out/DUAL-DELIVERY.md)；语料 → [`out/CORPUS-REPORT.md`](../out/CORPUS-REPORT.md) | 引用时**连文件与 as-of 一起引**，不抄成「最新读数」 |
| **原理与第一性原理表述**（为什么是逆问题、IoU 的天花板、下一个该优化的量） | [`IMAGE2PCB.md`](IMAGE2PCB.md) | 只说「见原理 §N」，不复述推导 |
| **判据 / 口径**（DFM 权威是哪个退出码、fabcheck 的阻断怎么解释） | [`FABCHECK_NOTE.md`](FABCHECK_NOTE.md)（另：`tools/s6_dfm.py` 文件头定义退出码三档） | 引用「判据见 FABCHECK_NOTE」，不另写一套口径 |
| **颜色 → 物理层映射**（两档蓝为什么只能这么做、金线为什么用区域不用描边） | [`LAYERS.md`](LAYERS.md) | 指向本页，不重画映射表 |
| **下单参数** | [`ORDER.md`](ORDER.md) | 指向本页，不复述参数 |
| **作业契约**（铁律、几何不变量、缓存纪律、工艺下限） | [`../AGENTS.md`](../AGENTS.md) | 指向条目号，不改写结论 |
| **库接口**（geo / gerber 的函数签名与不变量） | [`../tools/CONTRACT.md`](../tools/CONTRACT.md) | 代码注释指向本文件，不复制签名 |
| **变更历史**（什么时候变成这样、依据是什么） | [`../CHANGELOG.md`](../CHANGELOG.md) | 历史数字只说明当时，不作当前值 |
| **测试与仓库自检**（跑什么、几组、什么不算通过） | `tests/run_tests.py` 的 `SUITES`（唯一测试表）+ `tests/repo_check.py` 文件头 | 引用「9 组 / 786 条」时连 `run_tests.py:47-58` 一起引；`3`（SKIP）不是通过 |
| **CI 行为**（两平台跑什么、为什么不全链） | [`../.github/workflows/ci.yml`](../.github/workflows/ci.yml) 文件头 | 只说「CI 覆盖 repo_check + 9 组测试」，不承诺全链 |
| **一次性证据**（探针、反证脚本、修前备份） | `out/_probe/`（不入库） | 结论已进 `out/*.md` 与本目录，引用时指向结论页 |
| **文档入口本身** | 本页 | 新增文档必须在这里补一行 |

## 新增文档前先判断

写它服务于**当前用法 / 长期设计 / 自动复现**三者之一吗？

- 是 → 写进 `docs/`，并在「按任务阅读」补一行入口。
- 不是（一次性证据、临时探针、单次运行日志）→ 放 `out/_probe/`，不进 `docs/`，`_probe/` 不入库。
- 已有同主题的旧页 → **更新旧页优先**；再写一份综合指南必然与旧页漂移，然后就会出现
  「文档说 A、代码做 B」。
- 新增数字 → 只写进对应的读数页（`out/*.md`），别在本页复制 —— 本页只维护**入口**。
- 新增判据 → 写进 `AGENTS.md` 或 `FABCHECK_NOTE.md`，并在 `tests/` 里给一条**能失败**的测试；
  钉不住判据的文档，下一次改动就会自腐。

## 已并入本页的旧入口

| 曾想写的东西 | 现在在哪 |
|---|---|
| 「快速开始」单独一页 | 根 README 的「快速开始」（命令只有那一处维护） |
| 「已知限制」单独一页 | 根 README 的「它现在做不到什么」+ `out/CORPUS-REPORT.md` §11 |
| 「架构图」 | `IMAGE2PCB.md` §3 的六段表（职责比框图更少歧义） |
| 「部署记录」 | [`DEPLOY-pcb-art-board.md`](DEPLOY-pcb-art-board.md) —— 记录的是**外部技能 `pcb-art-board` 装进本机**的过程（CC BY-NC 4.0，不属本仓库），与本仓库流水线无关，仅作本机环境备查 |
