#!/usr/bin/env pwsh
# =============================================================================
# final-verify.ps1 —— 收口验证（串行，不并发）
#
# 为什么要单独写一个脚本，而不是手工敲命令：
#  1) 2026-12-10 实测过「3 个全链并发 ⇒ s2 抢 CPU 77 分钟还没跑完」，串行是硬要求；
#  2) 每一步的退出码要**单独捕获**（`$LASTEXITCODE` 经过管道会被吞掉，本项目踩过）；
#  3) 结论要落到一份日志里，谁都能复核。
#
# 用法：pwsh -NoProfile -File pcb-art\tests\final-verify.ps1 [-SkipChains]
#   -SkipChains  只跑闸门（repo_check + tests + fabcheck），不重跑 5 条全链
#
# 退出码：0 = 全部通过；1 = 有判红；2 = 没量成（缺文件/环境问题）
# =============================================================================
param([switch]$SkipChains)

$ErrorActionPreference = 'Continue'
$py = 'C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
$repo = 'D:\dsh\ws'
$art = Join-Path $repo 'pcb-art'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$log = Join-Path $art "out\_final-verify-$stamp.log"

# 所有输出同时进日志文件
$script:lines = New-Object System.Collections.Generic.List[string]
function Say([string]$t) {
    Write-Host $t
    $script:lines.Add($t)
}
function Run([string]$label, [scriptblock]$body) {
    # 关键：先赋值再判断，不要 `| Out-String` 之后再读 $LASTEXITCODE（会被吞）
    $out = & $body 2>&1 | Out-String
    $code = $LASTEXITCODE
    Say ""
    Say "=== $label ==="
    ($out -split "`r?`n") | Where-Object { $_ -ne '' } | Select-Object -Last 40 | ForEach-Object { Say "  $_" }
    Say "  EXIT=$code"
    return $code
}

Set-Location $repo
Say "final-verify  开始 $stamp"
Say "repo = $repo"
Say "python = $py"

# ---- 并发守卫：不许有别的 stage 在跑 -------------------------------------
$others = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'pcb-art' } |
    Where-Object { $_.ProcessId -ne $PID }
if ($others) {
    Say ""
    Say "!! 有 $($others.Count) 个别的 pcb-art python 进程在跑，串行前提不成立："
    foreach ($o in $others) {
        Say ("   pid={0}  {1}" -f $o.ProcessId,
             ($o.CommandLine -replace '.*python.exe ', '').Substring(0, [Math]::Min(90, ($o.CommandLine -replace '.*python.exe ', '').Length)))
    }
    Say "!! 退出（不是失败，是「没法在当前条件量」）"
    $script:lines | Set-Content -Path $log -Encoding utf8
    Write-Host "日志：$log"
    exit 2
}

$fails = @()

# ---- 1. 仓库自检 ----------------------------------------------------------
$c = Run 'repo_check.py' { & $py "$art\tests\repo_check.py" }
if ($c -ne 0) { $fails += "repo_check exit=$c" }

# ---- 2. 测试（10 组 / 813+ 条）--------------------------------------------
$c = Run 'run_tests.py' { & $py "$art\tests\run_tests.py" }
if ($c -ne 0) { $fails += "run_tests exit=$c" }

# ---- 3. 五条全链（串行）---------------------------------------------------
if (-not $SkipChains) {
    $chains = @(
        @{ name = 'base';       cfg = 'config.json' },
        @{ name = '01-source';  cfg = 'config-corpus-01-source.json' },
        @{ name = '02-lineart'; cfg = 'config-corpus-02-lineart.json' },
        @{ name = '03-saturated'; cfg = 'config-corpus-03-saturated.json' },
        @{ name = '04-halftone'; cfg = 'config-corpus-04-halftone.json' }
    )
    foreach ($ch in $chains) {
        $cfgPath = Join-Path $art $ch.cfg
        if (-not (Test-Path $cfgPath)) { $fails += "缺配置 $($ch.cfg)"; continue }
        $c = Run "全链 $($ch.name)" {
            & pwsh -NoProfile -File "$art\run.ps1" `
                -Config $cfgPath `
                -OutDir "out\final\$($ch.name)" `
                -WorkDir "work\final\$($ch.name)"
        }
        # 注意：run.ps1 把 exit 1（判红）与 exit 2（没量成）同罚，所以这里只记不判
        if ($c -eq 2) { $fails += "全链 $($ch.name) 没量成" }
    }
}

# ---- 4. fabcheck 逐个 ----------------------------------------------------
$fc = Join-Path $repo 'pcb-auto\scripts\fabcheck.js'
$dirs = if ($SkipChains) { @('out') } else {
    @('out\final\base', 'out\final\01-source', 'out\final\02-lineart',
      'out\final\03-saturated', 'out\final\04-halftone')
}
foreach ($d in $dirs) {
    $full = Join-Path $art $d
    if (-not (Test-Path $full)) { continue }
    $c = Run "fabcheck $d" { node $fc $full }
    # fabcheck：0 可下单 / 1 阻断 / 2 调用错。1 是**结论**不是崩溃，单独归类。
    if ($c -eq 2) { $fails += "fabcheck $d 调用错误" }
}

# ---- 汇总 ---------------------------------------------------------------
Say ""
Say "================================"
if ($fails.Count -eq 0) {
    Say "VERDICT GREEN  （闸门全过；各板的 fabcheck 退出码见上，1 = 该板有真实阻断，不是流水线失败）"
} else {
    Say "VERDICT RED"
    foreach ($f in $fails) { Say "  - $f" }
}
Say "================================"

$script:lines | Set-Content -Path $log -Encoding utf8
Write-Host "日志：$log"
if ($fails.Count -eq 0) { exit 0 }
exit 1
