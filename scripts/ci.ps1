<#
.SYNOPSIS
    本地持续集成（CI）校验脚本，替代 GitHub Actions 自动触发流程。

.DESCRIPTION
    依次执行后端依赖同步（可选）、Ruff 静态检查、pytest 测试、Wiki 严格检查，
    以及前端依赖安装（可选）、类型检查与生产构建。

.PARAMETER SkipInstall
    跳过依赖安装步骤（uv sync 与 npm ci），直接使用本地已安装依赖。

.PARAMETER SkipFrontend
    跳过前端类型检查与构建步骤。

.PARAMETER SkipBuild
    仅执行前端类型检查，跳过生产构建。
#>
param(
    [switch]$SkipInstall,
    [switch]$SkipFrontend,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $RepoRoot "frontend"
$Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

function Invoke-Step {
    param(
        [string]$Title,
        [scriptblock]$Action
    )
    Write-Host ""
    Write-Host "==> $Title" -ForegroundColor Cyan
    & $Action
    if ($LASTEXITCODE -ne 0) {
        throw "步骤失败：$Title（退出码：$LASTEXITCODE）"
    }
}

Push-Location $RepoRoot
try {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw "未找到 uv 命令，请先安装 uv。"
    }

    if (-not $SkipInstall) {
        Invoke-Step "同步 Python 开发依赖（uv sync --locked --dev）" {
            uv sync --locked --dev
        }
    }

    Invoke-Step "执行 Ruff 代码检查" {
        uv run ruff check src tests
    }

    Invoke-Step "运行后端测试套件（pytest）" {
        uv run pytest -q
    }

    Invoke-Step "执行 LLM Wiki 严格检查" {
        uv run doc-tor wiki lint --strict
    }

    if (-not $SkipFrontend) {
        if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
            throw "未找到 npm 命令，请先安装 Node.js 或使用 -SkipFrontend 跳过前端检查。"
        }

        Push-Location $FrontendDir
        try {
            if (-not $SkipInstall -or -not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
                Invoke-Step "安装前端依赖（npm ci --ignore-scripts）" {
                    npm ci --ignore-scripts
                }
            }

            Invoke-Step "执行前端类型检查（npm run typecheck）" {
                npm run typecheck
            }

            if (-not $SkipBuild) {
                Invoke-Step "执行前端生产构建（npm run build）" {
                    npm run build
                }
            }
        }
        finally {
            Pop-Location
        }
    }

    $Stopwatch.Stop()
    Write-Host ""
    Write-Host ("本地 CI 全部通过，总耗时：{0:N1} 秒。" -f $Stopwatch.Elapsed.TotalSeconds) -ForegroundColor Green
}
catch {
    $Stopwatch.Stop()
    Write-Host ""
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
finally {
    Pop-Location
}
