$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if (Get-Command python3 -ErrorAction SilentlyContinue) {
    & python3 (Join-Path $root 'setup.py') @args
    exit $LASTEXITCODE
}
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 (Join-Path $root 'setup.py') @args
    exit $LASTEXITCODE
}
Write-Error 'Python 3 is required to run setup.py.'
exit 127
