# Regression test for R5-02 (NOT RUN by Claude: no PowerShell available in its environment).
# Run on Windows:  powershell -ExecutionPolicy Bypass -File tests\test_host.ps1
# 1) Parses g0-host.ps1 with the real PowerShell parser (static syntax check).
# 2) Loads only the helper functions and calls InKbRc against a mocked wsl.exe that prints many lines.
$ErrorActionPreference = 'Stop'
$path = Join-Path $PSScriptRoot '..\g0\g0-host.ps1'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $path), [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Host "PARSE ERROR: $($_.Message) at line $($_.Extent.StartLineNumber)" }; exit 1 }
Write-Host 'PASS parse g0-host.ps1'

$Distro = 'kb-lab'
$funcs = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)
foreach ($f in $funcs) { if ($f.Name -in @('InKbRc', 'Fail', 'HaltVerdict', 'RootAllowed', 'InvokeWsl', 'Wsl', 'InKb', 'InKbLog', 'G0Status', 'ExportG0Status', 'Export', 'ClearG0Reports')) { Invoke-Expression $f.Extent.Text } }

$script:MockCode = 0
function wsl.exe { 'line one'; 'line two'; 'PASS something'; '{"json":1}'; $global:LASTEXITCODE = $script:MockCode }

$fails = 0
foreach ($code in @(0, 1, 3)) {
    $script:MockCode = $code
    $rc = InKbRc 'echo anything'
    $ok = ($rc -is [int]) -and ($rc -eq $code) -and (@($rc).Count -eq 1)
    Write-Host ("{0} InKbRc returns a single int for exit {1} (got type {2}, value {3})" -f ($(if ($ok) {'PASS'} else {'FAIL'})), $code, $rc.GetType().Name, ($rc -join ','))
    if (-not $ok) { $fails++ }
}

# S05: -Stage Halt succeeds only if wsl.exe exited 0 AND the last non-empty output line (CR removed) is exactly KB_HALT_COMPLETE
$S = 'KB_HALT_COMPLETE'
$okJson  = '{"complete": true, "halt_marker": true, "remaining": [], "stop_failures": []}'
$badJson = '{"complete": false, "halt_marker": true, "remaining": ["kb-attempt-a.service"]}'
$cases = @(
    @{ n = 'exit 0, JSON then sentinel';                   rc = 0; l = @($okJson, $S);                          want = $true },
    @{ n = 'exit 0, JSON then sentinel (CRLF lines)';      rc = 0; l = @(($okJson + "`r"), ($S + "`r"));        want = $true },
    @{ n = 'exit 0, sentinel then blank lines';            rc = 0; l = @($okJson, $S, '', '   ');               want = $true },
    @{ n = 'exit 0, sentinel only';                        rc = 0; l = @($S);                                   want = $true },
    @{ n = 'exit 0 but no sentinel (complete true JSON)';  rc = 0; l = @($okJson);                              want = $false },
    @{ n = 'exit 0 but no sentinel (complete false JSON)'; rc = 0; l = @($badJson);                             want = $false },
    @{ n = 'exit 4 with sentinel';                         rc = 4; l = @($okJson, $S);                          want = $false },
    @{ n = 'exit 1 with sentinel';                         rc = 1; l = @($S);                                   want = $false },
    @{ n = 'sentinel with leading space';                  rc = 0; l = @($okJson, (' ' + $S));                  want = $false },
    @{ n = 'sentinel with trailing space';                 rc = 0; l = @($okJson, ($S + ' '));                  want = $false },
    @{ n = 'sentinel lower case';                          rc = 0; l = @($okJson, $S.ToLower());                want = $false },
    @{ n = 'sentinel mixed case';                          rc = 0; l = @($okJson, 'Kb_Halt_Complete');          want = $false },
    @{ n = 'sentinel inside a JSON string, not its own line'; rc = 0; l = @('{"note": "KB_HALT_COMPLETE"}');    want = $false },
    @{ n = 'sentinel at the end of a longer line';         rc = 0; l = @(($okJson + ' ' + $S));                 want = $false },
    @{ n = 'sentinel followed by another non-empty line';  rc = 0; l = @($okJson, $S, 'junk');                  want = $false },
    @{ n = 'sentinel followed by a JSON line';             rc = 0; l = @($S, $okJson);                          want = $false },
    @{ n = 'truncated JSON object, no sentinel';           rc = 0; l = @('{"halt_marker": true, "complete": tr'); want = $false },
    @{ n = 'only a nested complete, no sentinel';          rc = 0; l = @('{"x": {"complete": true}}');          want = $false },
    @{ n = 'exit 0 and no output';                         rc = 0; l = @();                                     want = $false },
    @{ n = 'exit 0 and only blank lines';                  rc = 0; l = @('', '  ');                             want = $false },
    @{ n = 'exit 1 and no output';                         rc = 1; l = @();                                     want = $false }
)
foreach ($c in $cases) {
    $got = HaltVerdict $c.rc $c.l
    $ok = ($got -is [bool]) -and ($got -eq $c.want)
    Write-Host ("{0} HaltVerdict: {1} -> {2}" -f ($(if ($ok) {'PASS'} else {'FAIL'})), $c.n, $got)
    if (-not $ok) { $fails++ }
}
# S06: the root is derived from the script location and must be safe to place inside a bash command
foreach ($c in @(@('D:\koi-bench', $true), @('D:\', $true), @('D:\Claude\koi-bench (2)', $true),
                 @("C:\Users\o'x\koi-bench", $false), @('D:\a$(id)', $false), @('D:\a`id`', $false),
                 @('D:\a;b', $false), @('\\server\share\koi-bench', $false))) {
    $got = RootAllowed $c[0]
    $ok = $got -eq $c[1]
    Write-Host ("{0} RootAllowed {1} -> {2}" -f ($(if ($ok) {'PASS'} else {'FAIL'})), $c[0], $got)
    if (-not $ok) { $fails++ }
}

# S06: a wsl.exe warning on stderr must not become an error, and the exit code decides. The mock writes that warning
# with a real native command, so Windows PowerShell treats it like wsl.exe's own. Every call runs under 2>$null, which
# throws under 'Stop' unless the call sets 'Continue' locally.
$script:MockOut = '{"status":"G0A_PASS"}'
function wsl.exe {
    & cmd.exe /d /c 'echo wsl: localhost proxy warning 1>&2'
    $script:MockOut
    $global:LASTEXITCODE = $script:MockCode
}
function Check([string]$name, [scriptblock]$test) {
    try { $ok = [bool](& $test) } catch { $ok = $false; $name = "$name (threw: $($_.Exception.Message))" }
    Write-Host ("{0} {1}" -f ($(if ($ok) {'PASS'} else {'FAIL'})), $name)
    if (-not $ok) { $script:fails++ }
}
$Reports = Join-Path ([IO.Path]::GetTempPath()) "kb-host-test-$PID"
New-Item -ItemType Directory -Force -Path $Reports | Out-Null
$status = Join-Path $Reports 'g0-status.json'

$script:MockCode = 0
Check 'Wsl via InKb: exit 0 with a warning -> no error' { InKb 'x' 2>$null; $true }
Check 'InKbRc: warning -> returns exit code 0' { (InKbRc 'x' 2>$null) -eq 0 }
Check 'InKbLog: warning is logged, no error' {
    $log = Join-Path $Reports 'log.txt'
    InKbLog 'x' $log 2>$null
    (Get-Content $log -Raw) -match 'proxy warning'
}
Check 'G0Status: exit 0 with a warning -> parsed status' { (G0Status 2>$null).status -eq 'G0A_PASS' }
Check 'Export: warning -> the three reports are written' {
    Export 2>$null
    @('g0-summary.txt', 'g1-report.json', 'pilot-report.json' | Where-Object { Test-Path (Join-Path $Reports $_) }).Count -eq 3
}
Check 'ExportG0Status: exit 0 -> file written without BOM' {
    ExportG0Status 2>$null
    [IO.File]::ReadAllBytes($status)[0] -eq [byte][char]'{'
}
$script:MockCode = 3
Check 'InKbRc: warning -> returns exit code 3' { (InKbRc 'x' 2>$null) -eq 3 }
Check 'G0Status: exit code 3 -> null even with JSON output' { $null -eq (G0Status 2>$null) }
Check 'ExportG0Status: exit code 3 -> old file removed and failure reported' {
    'stale' | Out-File $status
    $said = ExportG0Status 2>$null 6>&1 | Out-String
    (-not (Test-Path $status)) -and ($said -match 'EXPORT FAILED')
}
$script:MockCode = 0
$script:MockOut = ''
Check 'ExportG0Status: no output -> old file removed and failure reported' {
    'stale' | Out-File $status
    $said = ExportG0Status 2>$null 6>&1 | Out-String
    (-not (Test-Path $status)) -and ($said -match 'EXPORT FAILED')
}

Check 'ClearG0Reports: old G0 reports removed, other files kept, no error when absent' {
    $summary = Join-Path $Reports 'g0-summary.txt'
    $keep = Join-Path $Reports 'authorization.json'
    'old' | Out-File $status; 'old' | Out-File $summary; 'x' | Out-File $keep
    ClearG0Reports
    ClearG0Reports
    (-not (Test-Path $status)) -and (-not (Test-Path $summary)) -and (Test-Path $keep)
}

# Calls a stage makes itself: run each of those statements against the mock.
$script:MockOut = '{"status":"G0A_PASS"}'
$script:MockCode = 3
$VmDir = 'D:\x\wsl\kb-lab'
$mode = 'g1'
function Get-FunctionName($node) {
    while ($node -and $node -isnot [System.Management.Automation.Language.FunctionDefinitionAst]) { $node = $node.Parent }
    if ($node) { $node.Name } else { '' }
}
$commands = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)
$stageCalls = @($commands | Where-Object { $_.GetCommandName() -eq 'InvokeWsl' -and -not (Get-FunctionName $_) })
foreach ($c in $stageCalls) {
    $s = $c
    while ($s.Parent -isnot [System.Management.Automation.Language.StatementBlockAst]) { $s = $s.Parent }
    Check "stage call at line $($c.Extent.StartLineNumber): warning -> no error, exit code kept" {
        $global:LASTEXITCODE = 0
        $null = Invoke-Expression $s.Extent.Text 2>$null
        $LASTEXITCODE -eq 3
    }
}
Check '8 stage calls found' { $stageCalls.Count -eq 8 }
Check 'G0a clears old reports once, between YES-G0A and the distro install' {
    function Offset([string]$like) {
        @($commands | Where-Object { -not (Get-FunctionName $_) -and $_.Extent.Text -like $like } | ForEach-Object { $_.Extent.StartOffset })
    }
    $clear = Offset 'ClearG0Reports'
    $clear.Count -eq 1 -and (Offset "Confirm 'YES-G0A'*")[0] -lt $clear[0] -and $clear[0] -lt (Offset "InvokeWsl @('--install'*")[0]
}
Check 'wsl.exe is invoked directly only by InvokeWsl and InKbLog' {
    $direct = $commands | Where-Object { $_.GetCommandName() -eq 'wsl.exe' } | ForEach-Object { Get-FunctionName $_ }
    (@($direct) -join ',') -eq 'InvokeWsl,InKbLog'
}
Check "ErrorActionPreference is still 'Stop' after the calls" { $ErrorActionPreference -eq 'Stop' }
Check 'InvokeWsl: a call that sets no exit code does not keep an earlier 0' {
    function wsl.exe { }
    $global:LASTEXITCODE = 0
    InvokeWsl @('x')
    $LASTEXITCODE -ne 0
}
Remove-Item -Recurse -Force $Reports

exit $fails
