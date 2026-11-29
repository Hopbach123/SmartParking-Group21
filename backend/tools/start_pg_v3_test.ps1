param(
  [string]$PgBin = 'C:\Program Files\PostgreSQL\18\bin',
  [string]$WorkRoot = (Join-Path $env:LOCALAPPDATA 'SmartParking\P02Test'),
  [int]$Port = 55432
)
$ErrorActionPreference = 'Stop'
$taskRoot = [IO.Path]::GetFullPath($WorkRoot)
$clusterPath = Join-Path $taskRoot 'host-pgdata'
$credentialPath = Join-Path $taskRoot 'host-pg.secret.json'
New-Item -ItemType Directory -Path $taskRoot -Force | Out-Null
if (!(Test-Path -LiteralPath (Join-Path $PgBin 'initdb.exe'))) { throw 'PostgreSQL binaries not found.' }
if (!(Test-Path -LiteralPath (Join-Path $clusterPath 'PG_VERSION'))) {
  $bytes = New-Object byte[] 32
  $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
  try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
  $taskPassword = [Convert]::ToBase64String($bytes)
  $passwordPath = Join-Path $taskRoot 'initdb.secret'
  [IO.File]::WriteAllText($passwordPath, $taskPassword, [Text.UTF8Encoding]::new($false))
  try {
    & (Join-Path $PgBin 'initdb.exe') -D $clusterPath -U p02_owner -A scram-sha-256 --pwfile=$passwordPath --encoding=UTF8 --locale=C
    if ($LASTEXITCODE -ne 0) { throw 'initdb failed; no operational cluster was changed.' }
  } finally { Remove-Item -LiteralPath $passwordPath -ErrorAction SilentlyContinue }
  $taskCredentials = @{host='127.0.0.1'; port=$Port; user='p02_owner'; password=$taskPassword; dbname='spv3_test_p02'}
  [IO.File]::WriteAllText($credentialPath, ($taskCredentials | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
}
if (!(Test-Path -LiteralPath $credentialPath)) { throw 'Credential file missing; do not reuse an unknown cluster.' }
& (Join-Path $PgBin 'pg_ctl.exe') -D $clusterPath status
if ($LASTEXITCODE -ne 0) {
  $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
  if ($listener) { throw "Port $Port already in use. Nothing was stopped." }
  & (Join-Path $PgBin 'pg_ctl.exe') -D $clusterPath -l (Join-Path $taskRoot 'host-postgres.log') -o "-h 127.0.0.1 -p $Port" -w start
  if ($LASTEXITCODE -ne 0) { throw 'Test PostgreSQL failed to start.' }
}
Write-Host "Isolated PostgreSQL test cluster ready on 127.0.0.1:$Port. Credentials stored outside Git; no password printed."
