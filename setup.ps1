$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
# Native interpreter/application exit codes are handled explicitly below.
$PSNativeCommandUseErrorActionPreference = $false

function Find-Python3 {
    $candidates = @(
        @{ command = 'python3'; arguments = @() },
        @{ command = 'py'; arguments = @('-3') }
    )

    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.command -ErrorAction SilentlyContinue)) {
            continue
        }
        try {
            $versionOutput = & $candidate.command @($candidate.arguments) --version 2>&1
            $versionExitCode = $LASTEXITCODE
        } catch {
            continue
        }
        $versionText = ($versionOutput | ForEach-Object { $_.ToString() }) -join "`n"
        $versionMatch = [regex]::Match($versionText, 'Python\s+(\d+)\.(\d+)(?:\.\d+)?')
        if ($versionExitCode -eq 0 -and $versionMatch.Success -and
            ([int]$versionMatch.Groups[1].Value -gt 3 -or
             ([int]$versionMatch.Groups[1].Value -eq 3 -and [int]$versionMatch.Groups[2].Value -ge 10))) {
            return $candidate
        }
    }
}

$python = Find-Python3
if (-not $python) {
    [Console]::Error.WriteLine('Python 3.10 or later is required to run setup.py.')
    exit 127
}

& $python.command @($python.arguments) (Join-Path $root 'setup.py') @args
exit $LASTEXITCODE
