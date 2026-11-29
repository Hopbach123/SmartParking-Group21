param([Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z0-9_]+$')][string]$RunId)
$ErrorActionPreference = 'Stop'
# Stop only Python demo-driver processes with this explicit run ID and their
# direct Uvicorn child. Never enumerate/stop unrelated database or Docker apps.
$drivers = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
 $_.CommandLine -like '*demo_v3_check.py*' -and $_.CommandLine -match ('--run\s+' + [regex]::Escape($RunId) + '(\s|$)')
})
foreach ($driver in $drivers) {
 $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($driver.ProcessId)" | Where-Object {
  $_.Name -eq 'python.exe' -and $_.CommandLine -like '*uvicorn*app.v3.server:factory*'
 })
 foreach ($child in $children) { Stop-Process -Id $child.ProcessId -ErrorAction SilentlyContinue }
 Stop-Process -Id $driver.ProcessId -ErrorAction SilentlyContinue
}
& docker rm -f ('spv3-demo-' + $RunId)
Write-Host 'Stopped only the named demo processes/container. Test DB and evidence were preserved. Stop Vite separately with Ctrl+C if needed.'
