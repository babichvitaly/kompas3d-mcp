<#
.SYNOPSIS
    One-step Windows workstation installer for KOMPAS-3D MCP + OpenClaw guardrails.
.DESCRIPTION
    Creates an isolated Python venv, installs kompas3d-mcp wheel, generates a locked
    workstation-policy.json (workspace sandbox, compact ESKD/CAD profile, call budget,
    loop guard, no raw COM escape hatch), checks KOMPAS-3D SDK & Standard Parts library,
    and prints the ready-to-paste OpenClaw MCP configuration.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "C:\Work\KOMPAS_Agent",
    [string]$WorkspaceRoot = "C:\Work\KOMPAS_Projects",
    [ValidateSet("cad", "eskd", "electrical", "full")]
    [string]$Profile = "eskd",
    [int]$MaxCalls = 150,
    [int]$MaxPreviewPx = 1024,
    [string]$WheelPath = ""
)

$ErrorActionPreference = "Stop"

Write-Host "=== KOMPAS-3D MCP Workstation Setup ===" -ForegroundColor Cyan

# 1. Check KOMPAS-3D SDK & Standard Parts
$sdkDirs = Get-ChildItem "C:\Program Files\ASCON" -Directory -ErrorAction SilentlyContinue |
    ForEach-Object { Join-Path $_.FullName "SDK" } |
    Where-Object { Test-Path (Join-Path $_ "lib\kAPI5.tlb") }

if (-not $sdkDirs) {
    Write-Warning "KOMPAS-3D SDK (kAPI5.tlb) not found under C:\Program Files\ASCON. Install KOMPAS-3D or set KOMPAS_SDK_PATH."
} else {
    Write-Host "[OK] KOMPAS-3D SDK: $($sdkDirs[0])" -ForegroundColor Green
}

$stdLib = @(
    "C:\Program Files\ASCON\StandardParts",
    "C:\Program Files\ASCON\POLYNOM",
    "C:\Program Files\ASCON\KOMPAS-3D v25\Libs\StandardParts"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($stdLib) {
    Write-Host "[OK] Standard Parts library detected: $stdLib" -ForegroundColor Green
} else {
    Write-Host "[INFO] Standard Parts library not found — insert_fastener will use built-in solid DIN/PEM generator." -ForegroundColor Yellow
}

# 2. Prepare directories
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
New-Item -ItemType Directory -Force -Path $WorkspaceRoot | Out-Null

# 3. Create isolated venv & install wheel
$venvDir = Join-Path $InstallDir ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"
$venvMcp = Join-Path $venvDir "Scripts\kompas3d-mcp.exe"

if (-not (Test-Path $venvPy)) {
    Write-Host "Creating Python virtual environment at $venvDir..."
    python -m venv $venvDir
}

if (-not $WheelPath) {
    $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
    $distDir = Join-Path (Split-Path -Parent $scriptDir) "dist"
    $whl = Get-ChildItem $distDir -Filter "kompas3d_mcp-*.whl" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($whl) { $WheelPath = $whl.FullName }
}

if ($WheelPath -and (Test-Path $WheelPath)) {
    Write-Host "Installing wheel: $WheelPath"
    & $venvPy -m pip install --upgrade --force-reinstall $WheelPath
} else {
    $repoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
    Write-Host "Installing package from source: $repoRoot"
    & $venvPy -m pip install --upgrade $repoRoot
}

# 4. Write locked workstation-policy.json
$policyPath = Join-Path $InstallDir "workstation-policy.json"
$policyObj = [ordered]@{
    profile = $Profile
    workspace_roots = @($WorkspaceRoot)
    disable_escape_hatch = $true
    allow_overwrite = $false
    max_calls_per_session = $MaxCalls
    max_consecutive_same_errors = 3
    max_consecutive_identical_calls = 3
    max_preview_px = $MaxPreviewPx
}
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText($policyPath, ($policyObj | ConvertTo-Json -Depth 4), $utf8NoBom)
Write-Host "[OK] Policy written: $policyPath" -ForegroundColor Green

# 5. Write ready-to-use OpenClaw MCP config
$openclawCfgPath = Join-Path $InstallDir "openclaw-kompas-mcp.json"
$openclawObj = [ordered]@{
    mcpServers = [ordered]@{
        kompas3d = [ordered]@{
            command = $venvMcp
            args = @("--policy", $policyPath)
            env = [ordered]@{ PYTHONUTF8 = "1" }
        }
    }
}
[System.IO.File]::WriteAllText($openclawCfgPath, ($openclawObj | ConvertTo-Json -Depth 5), $utf8NoBom)
Write-Host "[OK] OpenClaw MCP snippet written: $openclawCfgPath" -ForegroundColor Green
Write-Host ""
Write-Host "Next step: copy $openclawCfgPath into OpenClaw MCP config and add skills\kompas-openclaw-constructor\SKILL.md." -ForegroundColor Cyan
