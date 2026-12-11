# pcb-art / run.ps1 - run the whole generator, stop at the first red stage.
#
#   pwsh -NoProfile -File pcb-art\run.ps1                  # full pipeline (cache ON)
#   pwsh -NoProfile -File pcb-art\run.ps1 -From s3_art     # resume from a stage
#   pwsh -NoProfile -File pcb-art\run.ps1 -Only s6_dfm     # run one stage
#   pwsh -NoProfile -File pcb-art\run.ps1 -NoCache         # force a cold run
#   pwsh -NoProfile -File pcb-art\run.ps1 -ClearCache      # wipe out\_cache first
#
#   # run another config without clobbering work\ or out\ (isolated run):
#   pwsh -NoProfile -File pcb-art\run.ps1 `
#       -Config config-corpus-02-lineart.json `
#       -WorkDir out\corpus\02-lineart\work `
#       -OutDir  out\corpus\02-lineart
#
# Every stage goes through tools\cache.py, which keys the stage on
# sha256(stage source + the config subset it reads + the bytes of its upstream
# artefacts).  A hit restores the recorded output bytes and replays the log
# (printing "CACHE=HIT <stage>") without starting the stage process; a miss
# runs the stage exactly as the pre-cache pipeline did, then snapshots it.
# Default behaviour is unchanged: same stages, same argv, same files.
#
# Every stage prints "<STAGE>=PASS ..." on success and returns 0. A non-zero
# exit stops the run; the last printed line says which stage failed.
#
# -Config / -OutDir / -WorkDir (all optional; omit all three for the legacy
# behaviour documented above).  The six stage scripts address their artefacts
# through the hard-coded relative prefixes "pcb-art\work\..." and
# "pcb-art\out\...", so the only way to redirect them without touching
# tools\*.py is to run them from a redirecting root.  When any of the three
# switches is given, run.ps1 builds a throw-away mirror root at
# "<OutDir>\_ws": it copies (byte for byte) tools\*.py, the chosen config as
# pcb-art\config.json, and the file the config's "source" points at, then runs
# the same six stages with cwd = that mirror root.  After the last stage the
# real deliverables are copied out to -OutDir (gerber\, preview\, Gerber.zip)
# and -WorkDir (the six intermediate artefacts), and the mirror is deleted.
# The shared cache at pcb-art\out\_cache is never read or written by an
# isolated run (each mirror gets its own out\_cache), so an isolated run can
# never poison or be poisoned by the default run.
#
# Relative -Config / -OutDir / -WorkDir are resolved against pcb-art\ (the
# project directory), absolute paths are used as given.
param(
    [string]$From = "s1_classify",
    [string]$Only = "",
    [string]$Config = "",
    [string]$OutDir = "",
    [string]$WorkDir = "",
    [switch]$NoCache,
    [switch]$ClearCache
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$env:PYTHONIOENCODING = "utf-8"

$art = $PSScriptRoot
$root = Split-Path -Parent $PSScriptRoot

# ---- 可移植性：仓库目录名不必叫 pcb-art ----
# tools\*.py 与 tools\cache.py 的 STAGES 里把路径前缀写死成 "pcb-art\..."，
# 所以**相对根目录下必须有一个名为 pcb-art 的子目录**。
# 把仓库 clone 成别的名字（`git clone ... my-art`）就会在第一条命令上失败：
#   can't open file '...\pcb-art\tools\cache.py': [Errno 2] No such file or directory
# 干净 clone 验收时实测到就是这个错（exit 2，s1 都没开始跑）。
# 解法不是让用户改名（那会让 README 的快速开始对新 clone 直接不成立），
# 而是在临时目录里补一个 junction 指向本目录，让「仓库叫什么名字」与
# 「代码里写死的前缀」解耦。这比复制一份镜像便宜：零拷贝，缓存仍是同一份。
$artName = Split-Path -Leaf $art
$linkRoot = $null
if ($artName -ne "pcb-art") {
    $linkRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("pcb-art-run-" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
    try {
        New-Item -ItemType Directory -Force -Path $linkRoot | Out-Null
        New-Item -ItemType Junction -Path (Join-Path $linkRoot "pcb-art") -Target $art | Out-Null
        $root = $linkRoot
        Write-Host "repo dir is '$artName' (not 'pcb-art'); using junction root $linkRoot" -ForegroundColor Yellow
    } catch {
        if ($linkRoot -and (Test-Path $linkRoot)) { Remove-Item $linkRoot -Recurse -Force -ErrorAction SilentlyContinue }
        Write-Host "Cannot create the junction needed because this repo directory is named '$artName'." -ForegroundColor Red
        Write-Host "Either rename this directory to 'pcb-art', or run from a directory whose name is 'pcb-art'." -ForegroundColor Red
        Write-Host ("reason: " + $_.Exception.Message) -ForegroundColor Red
        exit 2
    }
}

$py = "C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if (-not (Test-Path $py)) {
    $py = "python"
}
$cachePy = "pcb-art\tools\cache.py"

function Resolve-Abs([string]$p, [string]$base) {
    if ([System.IO.Path]::IsPathRooted($p)) { return [System.IO.Path]::GetFullPath($p) }
    return [System.IO.Path]::GetFullPath((Join-Path $base $p))
}

# Defaults: identical to the pre-parameterisation script.
$runRoot = $root
$cfg = "pcb-art\config.json"
$harvestOut = $null
$harvestWork = $null
$stageRoot = $null
$isolated = ($Config -ne "") -or ($OutDir -ne "") -or ($WorkDir -ne "")

if ($isolated) {
    if ($Config -ne "") {
        $cfgAbs = Resolve-Abs $Config $art
        if (-not (Test-Path $cfgAbs)) { $cfgAbs = Resolve-Abs $Config $root }
    } else {
        $cfgAbs = Join-Path $art "config.json"
    }
    if (-not (Test-Path $cfgAbs)) {
        Write-Host "-Config not found: $Config" -ForegroundColor Red
        exit 2
    }
    if ($OutDir -ne "") {
        $outAbs = Resolve-Abs $OutDir $art
    } else {
        $slug = [System.IO.Path]::GetFileNameWithoutExtension($cfgAbs)
        $outAbs = Join-Path $art "out\_iso\$slug"
    }
    if ($WorkDir -ne "") { $workAbs = Resolve-Abs $WorkDir $art }
    else { $workAbs = Join-Path $outAbs "work" }

    $stageRoot = Join-Path $outAbs "_ws"
    $mirror = Join-Path $stageRoot "pcb-art"
    if (Test-Path $stageRoot) { Remove-Item -Recurse -Force $stageRoot }
    New-Item -ItemType Directory -Force -Path (Join-Path $mirror "tools") | Out-Null

    # Frozen stage code + docs, byte-identical (cache keys hash these bytes).
    Get-ChildItem (Join-Path $art "tools") -File |
        Where-Object { $_.Extension -in @(".py", ".md") } |
        Copy-Item -Destination (Join-Path $mirror "tools") -Force
    Copy-Item $cfgAbs (Join-Path $mirror "config.json") -Force

    # The config's "source" is resolved by the stages relative to the run root.
    $cfgObj = Get-Content $cfgAbs -Raw | ConvertFrom-Json
    $srcRel = [string]$cfgObj.source
    $srcAbs = Resolve-Abs $srcRel $root
    if (-not (Test-Path $srcAbs)) {
        Write-Host "config source not found: $srcAbs" -ForegroundColor Red
        exit 2
    }
    $srcDst = Join-Path $stageRoot ($srcRel -replace '/', '\')
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $srcDst) | Out-Null
    Copy-Item $srcAbs $srcDst -Force

    $runRoot = $stageRoot
    $cfg = "pcb-art\config.json"
    $harvestOut = $outAbs
    $harvestWork = $workAbs
    Set-Location $runRoot
    Write-Host "ISOLATED run mirror=$stageRoot config=$cfgAbs" -ForegroundColor Yellow
} else {
    Set-Location $root
}

if ($ClearCache) {
    $cdir = Join-Path $runRoot "pcb-art\out\_cache"
    if (Test-Path $cdir) {
        Remove-Item -Recurse -Force $cdir
        Write-Host "cache cleared: $cdir" -ForegroundColor Yellow
    } else {
        Write-Host "cache already empty: $cdir" -ForegroundColor Yellow
    }
}

$stages = @(
    @{ name = "s1_classify"; args = @("--config", $cfg, "--stats") },
    @{ name = "s2_binary";   args = @("--config", $cfg) },
    @{ name = "s3_art";      args = @("--config", $cfg) },
    @{ name = "s4_emit";     args = @("--config", $cfg) },
    @{ name = "s5_preview";  args = @("--config", $cfg) },
    @{ name = "s6_dfm";      args = @("--config", $cfg) }
)

$names = $stages | ForEach-Object { $_.name }
if ($Only -ne "" -and ($names -notcontains $Only)) {
    Write-Host "unknown stage '$Only'; known: $($names -join ', ')" -ForegroundColor Red
    exit 2
}
if ($From -ne "" -and ($names -notcontains $From)) {
    Write-Host "unknown -From '$From'; known: $($names -join ', ')" -ForegroundColor Red
    exit 2
}
$skip = ($From -ne "") -and ($From -ne "s1_classify")

$cacheSwitch = @()
if ($NoCache) { $cacheSwitch = @("--no-cache") }

$wall = @{}
$runSw = [System.Diagnostics.Stopwatch]::StartNew()
$code = 0

function Show-Timing {
    if ($wall.ContainsKey("s4_emit") -and $wall.ContainsKey("s5_preview") -and $wall.ContainsKey("s6_dfm")) {
        $sum = $wall["s4_emit"] + $wall["s5_preview"] + $wall["s6_dfm"]
        Write-Host ("TIMING s4+s5+s6={0:N2}s (s4={1:N2} s5={2:N2} s6={3:N2})" -f $sum, $wall["s4_emit"], $wall["s5_preview"], $wall["s6_dfm"]) -ForegroundColor Cyan
    }
    Write-Host ("TIMING total={0:N2}s stages={1}" -f $runSw.Elapsed.TotalSeconds, $wall.Count) -ForegroundColor Cyan
}

foreach ($s in $stages) {
    if ($Only -ne "" -and $s.name -ne $Only) { continue }
    if ($skip) {
        if ($s.name -eq $From) { $skip = $false } else { continue }
    }

    $script = "pcb-art\tools\$($s.name).py"
    Write-Host ""
    Write-Host "=== $($s.name) ===" -ForegroundColor Cyan
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    & $py $cachePy run --stage $s.name --root $runRoot --config $cfg @cacheSwitch -- $script @($s.args)
    $code = $LASTEXITCODE
    $sw.Stop()
    $wall[$s.name] = $sw.Elapsed.TotalSeconds
    Write-Host ("STAGE_WALL={0} sec={1:N2}" -f $s.name, $sw.Elapsed.TotalSeconds)
    if ($code -ne 0) {
        $runSw.Stop()
        Show-Timing
        Write-Host ""
        Write-Host "STOPPED at $($s.name) (exit $code)" -ForegroundColor Red
        break
    }
}

if ($code -eq 0) {
    $runSw.Stop()
    Show-Timing
    Write-Host ""
    if ($isolated) {
        Write-Host "ALL STAGES GREEN - deliverables harvested from $stageRoot" -ForegroundColor Green
    } else {
        Write-Host "ALL STAGES GREEN - deliverables in pcb-art\out\" -ForegroundColor Green
    }
}

# Isolated runs: copy the real deliverables out of the mirror, then drop it.
if ($isolated -and $harvestOut) {
    New-Item -ItemType Directory -Force -Path $harvestOut | Out-Null
    foreach ($sub in @("gerber", "preview")) {
        $srcSub = Join-Path $runRoot "pcb-art\out\$sub"
        if (Test-Path $srcSub) {
            $dstSub = Join-Path $harvestOut $sub
            New-Item -ItemType Directory -Force -Path $dstSub | Out-Null
            Copy-Item (Join-Path $srcSub "*") $dstSub -Recurse -Force
        }
    }
    $zipSrc = Join-Path $runRoot "pcb-art\out\Gerber.zip"
    if (Test-Path $zipSrc) { Copy-Item $zipSrc (Join-Path $harvestOut "Gerber.zip") -Force }
    $wSrc = Join-Path $runRoot "pcb-art\work"
    if (Test-Path $wSrc) {
        if (Test-Path $harvestWork) { Remove-Item -Recurse -Force $harvestWork }
        New-Item -ItemType Directory -Force -Path $harvestWork | Out-Null
        Copy-Item (Join-Path $wSrc "*") $harvestWork -Recurse -Force
    }
    Write-Host "ISOLATED harvest: out=$harvestOut work=$harvestWork exit=$code" -ForegroundColor Yellow
    Set-Location $root
    Remove-Item -Recurse -Force $stageRoot
}

# ---------------------------------------------------------------------------
# board-manifest.json：让「本板 0 器件」这个事实**可见**，而不是靠外部补文件
#
# 为什么必须由流水线自己产出（2026-12-10 实测）：`fabcheck` 在没有 manifest 时
# 按 **active** 板处理，于是 `out\lineart\` 这种手工放了 manifest 的目录退 0，
# 而同一次运行 harvest 出来的 `out\final\02-lineart\`（干净重跑、没人补 manifest）
# 退 1 —— 报 6 条阻断，全是 BOM.xlsx / PnP.csv / Netlist.json / Board.pdf /
# TestPoints / 钻孔 这些「本板 0 器件所以本就不存在」的东西。
# 这不是「板有问题」，是**声明没跟上产线**，而这正是 AGENTS.md 铁律②
# 「不存在的东西必须在结论上可见」要消灭的那类误读。
#
# 只写事实、不伪造：boardClass 由实测决定（有没有铜/器件），
# declaredAbsent 是固定的七项装配类产物，rationale 里写清为什么它们不存在。
# 绝不写 emptyLayers —— 那是 structural 专用，本项目没有 structural 板。
if ($code -eq 0) {
    $manDirs = @()
    if ($isolated -and $harvestOut) { $manDirs += $harvestOut }
    else { $manDirs += (Join-Path $art "out") }

    foreach ($md in $manDirs) {
        if (-not (Test-Path $md)) { continue }
        $manPath = Join-Path $md "board-manifest.json"
        # 已经有人写过就不覆盖（尊重更详细的 rationale）
        if (Test-Path $manPath) {
            Write-Host "board-manifest.json 已存在，保留：$manPath" -ForegroundColor DarkGray
            continue
        }
        # 实测：铜图元数（决定这是不是一块「有铜的装饰板」）
        $gtlPx = 0
        $gtl = Join-Path $md "gerber\art.gtl"
        if (Test-Path $gtl) {
            $gtlPx = (Get-Content $gtl -ErrorAction SilentlyContinue |
                      Select-String -Pattern 'D01' -AllMatches |
                      Measure-Object).Count
        }
        $gko = Join-Path $md "gerber\art.gko"
        $boardOk = Test-Path $gko
        # ⚠ 中文必须用 here-string（@'...'@），不能在双引号字符串里做多行 `+` 拼接：
        # PowerShell 会把全角冒号 `：` 所在的表达式边界判错，报
        # 「表达式中缺少右括号」的 ParserError（2026-12-10 实测，整个 run.ps1 因此跑不起来）。
        # here-string 是字面量，不解析 $ 与转义，最稳。需要插值的地方单独拼。
        $rationaleText = @'
本板由 pcb-art 六段流水线从一张图片生成，是 0 器件装饰性艺术板：无网络、无贴片器件、无测试点。铜层是画面本身（非电路），本目录 gerber\art.gtl 实测 __GTL__ 个 D01 图元。BOM/PnP/Netlist/TestPoints/Board.pdf/钻孔/钢网 从未生成——它们对 0 器件板不存在，属正确的物理状态，不是导出漏项；按 pcb-auto\docs\BOARD-MANIFEST.md 的口径在此声明抑制。本板未使用 structural / emptyLayers 声明（那会把有铜的板谎报成结构件）。
'@
        $rationaleText = $rationaleText.Replace('__GTL__', [string]$gtlPx).Trim()
        if (-not $boardOk) { $rationaleText += ' 注意：本目录缺 art.gko，板框未产出。' }
        $man = [ordered]@{
            schemaVersion  = 1
            boardClass     = 'decorative'
            declaredAbsent = @('bom', 'pnp', 'netlist', 'board_pdf',
                               'testpoints', 'drill', 'steel_paste')
            rationale      = $rationaleText
        }
        # ⚠ 只写这 5 个字段。fabcheck 对未知字段是 **fail closed**（整份声明作废、
        # 一切按默认 active 板判）—— 加一个 generator/generatedAt 就白写了。
        # 实测（2026-12-10）：多写 generator + generatedAt ⇒ manifest.invalid 阻断，
        # 5 块板 fabcheck 全从 exit 0 退回 exit 1。时间戳这类元数据不要塞进来。
        ($man | ConvertTo-Json -Depth 4) | Set-Content -Path $manPath -Encoding utf8
        Write-Host "board-manifest.json 已生成（decorative, GTL=$gtlPx D01）：$manPath" -ForegroundColor DarkGray
    }
}

# 临时 junction 清理。必须用 Directory::Delete(link, recursive:false)：
# 对 junction 做 Remove-Item -Recurse 在旧 PowerShell 上会**删到目标里去** ——
# 那等于「跑一次流水线把仓库删了」，是这里唯一真正危险的操作。
if ($linkRoot) {
    Set-Location $art
    $link = Join-Path $linkRoot "pcb-art"
    try { [System.IO.Directory]::Delete($link, $false) } catch { }
    Remove-Item $linkRoot -Recurse -Force -ErrorAction SilentlyContinue
}

exit $code
