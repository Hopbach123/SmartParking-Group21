param(
 [Parameter(Mandatory=$true)][string]$OwnerFile,
 [string]$RuntimeFile = (Join-Path $env:TEMP 'spv3-fix02-runtime-20261108-r01.secret.json'),
 [string]$RunId = ('local_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$pythonPath = Join-Path $repoRoot 'backend\.venv-v3\Scripts\python.exe'
$outputPath = Join-Path $repoRoot ('docs\v3\local-demo\' + $RunId)
if (!(Test-Path -LiteralPath $OwnerFile)) { throw 'Owner test credential file not found. Do not use an operational database.' }
if (!(Test-Path -LiteralPath $RuntimeFile)) { throw 'Runtime test credential file not found. Use the isolated test LOGIN provisioned for v3.' }
Push-Location -LiteralPath $repoRoot
try {
 & $pythonPath -B 'backend/tools/demo_v3_check.py' --run $RunId --owner-file $OwnerFile --runtime-file $RuntimeFile --evidence $outputPath --keep-running
 if ($LASTEXITCODE -ne 0) { throw "Demo stopped, exit $LASTEXITCODE. See $outputPath" }
} finally { Pop-Location }
