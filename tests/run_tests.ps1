# pcb-art / tests\run_tests.ps1 —— 一条命令跑完全部测试，退出码就是结论。
#
#   pwsh -NoProfile -File pcb-art\tests\run_tests.ps1
#   pwsh -NoProfile -File pcb-art\tests\run_tests.ps1 -List
#   pwsh -NoProfile -File pcb-art\tests\run_tests.ps1 -Only invariants,geo
#   pwsh -NoProfile -File pcb-art\tests\run_tests.ps1 -IncludeEval
#   pwsh -NoProfile -File pcb-art\tests\run_tests.ps1 -Python C:\path\python.exe
#   pwsh -NoProfile -File pcb-art\tests\run_tests.ps1 -StrictSideEffects   # CI 用
#   pwsh -NoProfile -File pcb-art\tests\run_tests.ps1 -Restore             # 真脏了就还原
#
# 退出码（这是**结论**，不是异常）：
#   0 = 全绿（每个 suite 都跑了且都通过，没有 SKIP）
#   1 = 至少一个 suite 失败（或测试有副作用且无法还原）
#   3 = 没有失败，但有 SKIP（缺依赖/缺文件）—— 不算通过，因为真的没测到
#   2 = 环境问题：**找不到可用的 python**、python 版本太低、脚本缺失。
#       这种情况下本脚本会明说「没测到」，绝不当成 PASS。
#
# 为什么这里是薄包装而不是第二份测试表：
#   测试表（每组的名字/路径/断言数提取正则/依赖）只有 `tests\run_tests.py` 一份，
#   本脚本负责**找到 python** 并把它交过去。两处各写一份表迟早会漂移，而
#   「本地 Windows 跑 ps1 / CI ubuntu 跑 py」本来就必须得到同一个结论。
#   逐组的「名字 / 断言数 / 耗时 / PASS|FAIL」「SKIP 单独计数」「汇总」都由
#   run_tests.py 打印，输出在两种入口下完全一致。
#
# 副作用：零。不联网、不写 work\、不写 out\gerber\（run_tests.py 会设置
#   PYTHONDONTWRITEBYTECODE=1，并在跑前跑后对这两个目录做快照复检）。
#
# 全链（run.ps1）**不在**这里跑：它要 16 分钟且依赖 EDA 之外的大量栅格计算，
#   只适合本地手动跑。测试必须是「clone 下来一分钟内知道仓库是好的」。
param(
    [switch]$List,
    [string]$Only = "",
    [switch]$IncludeEval,
    [string]$Python = "",
    # CI 用：runner 上没有并发写者，「测试碰了 work\ / out\gerber\」必然为真。
    # 本地共享工作区里可能有别人在跑全链，所以默认只告警不判红。
    [switch]$StrictSideEffects,
    # 显式要求：检测到 work\ / out\gerber\ 被改就按跑前备份还原（会覆盖别人的流水线产物）
    [switch]$Restore,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest = @()
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONDONTWRITEBYTECODE = "1"

$here = $PSScriptRoot
$art = Split-Path -Parent $here
$runner = Join-Path $here "run_tests.py"

function Write-NoPy([string]$why) {
    Write-Host ""
    Write-Host "TESTS NOT-RUN —— $why" -ForegroundColor Red
    Write-Host "没有可用 python 就什么都没测到；这不是通过。" -ForegroundColor Red
    Write-Host "设置解释器：`$env:PCB_ART_PYTHON='C:\path\to\python.exe'，或用 -Python 参数。" -ForegroundColor Yellow
    Write-Host "依赖：python >= 3.9 + numpy + pillow（pip install numpy pillow）。" -ForegroundColor Yellow
    exit 2
}

# ---------------------------------------------------------------- 找 python
# 顺序：-Python 参数 → $env:PCB_ART_PYTHON → 已知绝对路径 → PATH 上的 python/py。
# 每个候选都要真的能跑起来并被 python 报出自己的版本才算数（存在但坏掉的
# 解释器比没有更坑：它会伪装成「测试失败」）。
$candidates = New-Object System.Collections.ArrayList
if ($Python -ne "") { [void]$candidates.Add($Python) }
if ($env:PCB_ART_PYTHON) { [void]$candidates.Add($env:PCB_ART_PYTHON) }
foreach ($p in @(
        "C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe",
        "C:\Users\$env:USERNAME\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe",
        "C:\Program Files\Python313\python.exe",
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files\Python311\python.exe"
    )) { [void]$candidates.Add($p) }
foreach ($cmd in @("python", "python3", "py")) {
    $found = Get-Command $cmd -ErrorAction SilentlyContinue
    if ($found) { [void]$candidates.Add($found.Source) }
}

$py = $null
$pyVer = $null
$tried = New-Object System.Collections.ArrayList
foreach ($c in ($candidates | Select-Object -Unique)) {
    if (-not $c) { continue }
    if ($c -match '[\\/]' -and -not (Test-Path -LiteralPath $c)) {
        [void]$tried.Add("$c (不存在)")
        continue
    }
    try {
        $ver = & $c -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
        $code = $LASTEXITCODE
    } catch {
        $ver = $null
        $code = 1
    }
    if ($code -eq 0 -and $ver) {
        $py = $c
        $pyVer = ("$ver").Trim()
        break
    }
    [void]$tried.Add("$c (跑不起来)")
}

if (-not $py) {
    $detail = if ($tried.Count -gt 0) { "试过：" + ($tried -join "；") } else { "一个候选都没有" }
    Write-NoPy "找不到可用的 python（$detail）"
}
if ([int]($pyVer.Split(".")[0]) -lt 3 -or
    ([int]($pyVer.Split(".")[0]) -eq 3 -and [int]($pyVer.Split(".")[1]) -lt 9)) {
    Write-NoPy "python $pyVer 太旧（需要 >= 3.9）：$py"
}
if (-not (Test-Path -LiteralPath $runner)) {
    Write-NoPy "缺 $runner —— 测试表不在，无法跑任何一组"
}

# ---------------------------------------------------------------- 交给 py
$pyArgs = @($runner, "--python", $py)
if ($List) { $pyArgs += "--list" }
if ($Only -ne "") { $pyArgs += @("--only", $Only) }
if ($IncludeEval) { $pyArgs += "--include-eval" }
if ($StrictSideEffects) { $pyArgs += "--strict-side-effects" }
if ($Restore) { $pyArgs += "--restore" }
foreach ($r in $Rest) { if ($r) { $pyArgs += $r } }

Write-Host "python : $py ($pyVer)" -ForegroundColor DarkGray
Write-Host "runner : $runner" -ForegroundColor DarkGray
Write-Host ""

$cwd = Get-Location
try {
    Set-Location -LiteralPath $art
    & $py @pyArgs
    $exit = $LASTEXITCODE
} finally {
    Set-Location -LiteralPath $cwd
}
exit $exit
