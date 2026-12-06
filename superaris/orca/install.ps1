[CmdletBinding()]
param(
    [string]$Python,
    [switch]$InstallIdeaSkill,
    [switch]$PrepareOnly
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $repo '.venv'
$interpreter = Join-Path $venv 'Scripts\python.exe'

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed ($LASTEXITCODE): $Executable $($Arguments -join ' ')"
    }
}

if (-not (Test-Path -LiteralPath $interpreter)) {
    if ($Python) {
        Invoke-Checked $Python @('-m', 'venv', $venv)
    } elseif (Get-Command -Name py.exe -ErrorAction SilentlyContinue) {
        Invoke-Checked 'py.exe' @('-3', '-m', 'venv', $venv)
    } else {
        Invoke-Checked 'python.exe' @('-m', 'venv', $venv)
    }
}
Invoke-Checked $interpreter @('-c', 'import sys; assert sys.version_info >= (3, 11), "Use Python 3.11 or newer"')
Invoke-Checked $interpreter @('-m', 'pip', 'install', '--no-deps', '--force-reinstall', $repo)

if ($InstallIdeaSkill) {
    $source = Join-Path $PSScriptRoot 'aris-idea-proposal'
    foreach ($folder in '.agents\skills', '.claude\skills') {
        $root = Join-Path $env:USERPROFILE $folder
        $target = Join-Path $root 'aris-idea-proposal'
        if (Test-Path -LiteralPath $target) {
            Write-Host "Existing workflow skill: $target"
            continue
        }
        New-Item -ItemType Directory -Path $root -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $target -Recurse
    }
}

if (-not $PrepareOnly) {
    Invoke-Checked $interpreter @('-X', 'utf8', '-B', (Join-Path $PSScriptRoot 'install.py'))
    Write-Host 'Open SuperARIS from the Orca status bar.'
}
