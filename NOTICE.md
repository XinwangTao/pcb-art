# NOTICE · 覆盖范围与免责声明

本文件是 [LICENSE](LICENSE)（MIT）的**补充说明**，回答三个问题：
MIT 覆盖的是哪些东西、哪些结论**不能**从本仓库推出来、以及仓库里有没有第三方代码。

---

## 一、没有一块板被真正制造过

这是本项目最大的硬伤，写在这里而不是藏进正文：

**本仓库所有「17/17 通过 / 可下单 / DFM 22/22」的结论，都是文件层面 + 几何层面的判断。**
没有任何一块板被送到 PCB 厂、被铣出来、被贴片、被通电、被测量过。

因此本仓库**不主张**：

- 这些 Gerber 铣出来颜色一定对（两档蓝的对比度取决于当批阻焊油的遮盖力与铜厚，
  预览图里是经验值渲染，不是工厂实测色 —— [docs/LAYERS.md](docs/LAYERS.md) §为什么两档蓝只能这么做）；
- 外轮廓的细尖处（耳朵、尾巴、呆毛）铣切时不崩边；
- 0.2 mm 级的金线在成品上不断；
- 任何一块板通过功能测试、安规认证或可靠性试验。

能主张的只有一句：**在给定的代码状态与给定的判据下，这些产物文件通过了这些检查。**
判据挂在仓库里，可以自己重跑（`tools/s6_dfm.py` 的 17 条门、`tests/run_tests.ps1` 的 4 个 suite、
外部 `pcb-auto/scripts/fabcheck.js`）。当前读数与出处见 [README](README.md) 的
「它现在真的能做到什么」与「读数去哪查」。

想把这句话推翻很简单 —— 造一块出来测。在那之前，它是真的。

---

## 二、这条免责声明为什么**不**写进 LICENSE 正文

GitHub 的许可证识别器对 `LICENSE` 做**逐字匹配**。MIT 原文后面追加任何散文段
（哪怕是这条免责声明），都会被判成「无法识别的许可证」，仓库页面上显示 `NOASSERTION`。
那会让所有依赖方在合规扫描里看到「许可不明」——**为了多写一句免责，反而把许可搞没了**。

所以分成两份文件：

| 文件 | 作用 | 约束力 |
|---|---|---|
| [`LICENSE`](LICENSE) | MIT 全文，逐字未改，只有版权行 | 法律条款 |
| `NOTICE.md`（本文件） | 覆盖范围、免责、第三方来源 | 说明，不改变 MIT 条款 |

**MIT 的免责条款（`THE SOFTWARE IS PROVIDED "AS IS" ...`）本身就是这段声明的法律基础**：
它已经排除了「适配性」与「特定用途适用性」的担保。本文件只是把「在 PCB 制造这个具体场景里，
这意味着什么」讲清楚。

---

## 三、MIT 覆盖什么，不覆盖什么

**覆盖**：本仓库里的源代码（`tools/*.py`、`run.ps1`、`tests/*`）、配置（`config*.json`）、
文档（`docs/*.md`、`out/*.md`）、判据与产物（`out/gerber/*`、`out/Gerber.zip`、`out/dxf/*`）——
按 [LICENSE](LICENSE) 的 MIT 条款使用。

**不覆盖 / 不由本项目授权**：

| 东西 | 归属 |
|---|---|
| 嘉立创（JLCPCB）的工艺规则、下单页面、DFM 系统 | 嘉立创 / 立创商城。本仓库只是**按公开规则写了近似检查**，不附带也不代表其系统 |
| 嘉立创 EDA Pro（`lceda-pro.exe`） | 嘉立创。本仓库**不使用也不附带**它（Gerber 由 `tools/gerber.py` 直接写出，不经 EDA） |
| `pcb-auto` 仓库的 `scripts/fabcheck.js` | 另一个独立仓库，按其自身许可使用。本仓库只是**调用**它的退出码作为第三方复核 |
| `docs/DEPLOY-pcb-art-board.md` 描述的上游技能 `pcb-art-board` | 作者 **hdykyyy**，仓库 <https://github.com/hdykyyy/pcb-art-board>，**CC BY-NC 4.0（署名—非商业性使用）**。该文档记录的是**把那个技能装进本机**的部署与验收过程，**本仓库不包含该技能的代码**，其许可与限制也不覆盖本仓库任何文件。该技能另致谢 `anime-pcb-charm`（xuelianer1218，<https://gitee.com/xuelianer1218/anime-pcb-charm>）的矢量打磨思路 |
| 源图与语料图（`source.jpg`、`char/sheet.jpg`、`tests/corpus/*`） | 本项目自带的测试与演示素材：`01-source.jpg` 是 `source.jpg` 的字节副本，`02/03/04` 由 `tests/corpus/make_corpus.py` 合成生成（`out/CORPUS-REPORT.md` §11）。**如果你要商用其中的人物形象，请自行确认形象权利，本项目不代为授权** |
| 你用它产出的板子与 Gerber | 你自己的，本项目不主张任何权利 |

---

## 四、第三方组件

**无 vendored 代码。** 本仓库没有把任何外部项目复制进来 —— 这一条是可以核对的：
`tools/*.py` 全部是本仓库自己写的实现，硬约束写在 [`tools/CONTRACT.md`](tools/CONTRACT.md)
的「运行环境（硬约束）」一节：**只允许依赖 numpy 与 Pillow**，没有 opencv / scipy / skimage /
shapely / svgwrite，所以 EDT、形态学、连通域标记、细化、裂缝跟踪轮廓、Douglas-Peucker、Taubin 平滑
都是 `tools/geo.py` 自己实现的（987 行）。这也是它能不装 scipy 就跑起来的原因。

**运行期依赖（不随包分发，需自行安装）**：

| 包 | 版本（本机实测） | 用途 | 许可 |
|---|---|---|---|
| Python | 3.12.14 | 解释器 | PSF License |
| numpy | 2.3.5 | 全部栅格运算 | BSD-3-Clause |
| Pillow | 12.3.0 | 图片读写、渲染合成、重采样 | MIT-CMU（HPND） |

版本号是 `2026-12-09` 在本机 `<runtime python>` 下 `python -c "import sys, numpy, PIL; ..."` 的实测输出；
`tools/CONTRACT.md` 写的目标版本是 numpy 2.3.5 / Pillow 12.3.0，与实测一致。
**没有 scipy** —— 这一点被当作硬约束，因为装了 scipy 就会有人开始写 `scipy.ndimage`，然后
「只依赖 numpy+PIL」这个可移植性承诺就悄悄失效了。

**外部工具（不随包分发、可选）**：`pcb-auto/scripts/fabcheck.js` 需要 Node.js；跑
`out/_probe/` 下的探针脚本用的是同一个 Python。它们都不在本仓库里。

---

## 五、使用风险

1. **下单前必须人工复核一次。** `s6_dfm.py` 的 17 条门与 `fabcheck` 的分级结论都是**建议复核**的
   信号，不是判决（`out/DUAL-DELIVERY.md` §必须说清楚的事实 1）。
2. **这块板没有电气语义。** 铜是装饰性导体、没有网络归属，所以「短路」「间距不足导致短路」这类
   电气判据在本板上没有意义（[docs/FABCHECK_NOTE.md](docs/FABCHECK_NOTE.md) §电气语义）。
   `fabcheck` 的输出里自己也带一条 `scope.electrical` 说明它不查电气 —— **它的 `PASS` 不是「没有短路」**。
3. **泛化未证明。** 四图语料 **0/4 全链绿**，且语料是合成的、其中三张的失败点在背景/剪影模型而不是
   调色板（`out/CORPUS-REPORT.md` §11）。换一张真实插画，最可能的失效模式是「整幅画面被当成板」
   —— 它会让所有门看起来变绿，但板形根本不存在（`03-saturated` 就是这个案例）。
4. **`fabcheck` 绿 ≠ DFM 绿 ≠ 板对了。** 三者是不同的问题，`03-saturated` 同时演示了前两者为绿、
   而板不对（`out/CORPUS-REPORT.md` §11 第一条）。
5. **逐字节可复现依赖 `.gitattributes`。** 本仓库的判据之一是 sha256 逐字节比对；把文本文件在
   checkout 时改换行（autocrlf）会让「同一输入」变成不同字节。仓库已把文本钉成 LF、把
   Gerber/钻孔/图片钉成 binary。

---

## 六、引用与再分发

- 转载结论时请**连出处一起转**。本仓库每个数字后面都括注了文件路径（`out/*.md`、`docs/*.md`、
  日志行号）；只转数字不转出处，会让一个本来可核对的读数变成不可核对的断言。
- **不要把「我跑通了」写成「这板能造」** —— 两者之间隔着一次真实的制造。
- 再分发本仓库时，`LICENSE` 必须随包保留（MIT 的唯一硬要求）。`NOTICE.md` 建议一并保留。
