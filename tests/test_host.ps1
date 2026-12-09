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
foreach ($f in $funcs) { if ($f.Name -in @('InKbRc', 'Fail', 'HaltVerdict')) { Invoke-Expression $f.Extent.Text } }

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

# S05: -Stage Halt succeeds only if wsl.exe exited 0 AND the supervisor JSON has complete = boolean true
$okJson  = '{"complete": true, "halt_marker": true, "remaining": [], "stop_failures": []}'
$badJson = '{"complete": false, "halt_marker": true, "remaining": ["kb-attempt-a.service"]}'
$cases = @(
    @{ n = 'exit 0 and complete true';            rc = 0; l = @($okJson);                          want = $true },
    @{ n = 'exit 0 and complete true (2 lines)';  rc = 0; l = @('{"halt_marker": true,', '"complete": true}'); want = $true },
    @{ n = 'exit 4 and complete false';           rc = 4; l = @($badJson);                         want = $false },
    @{ n = 'exit 0 but complete false';           rc = 0; l = @($badJson);                         want = $false },
    @{ n = 'exit 4 even if complete true';        rc = 4; l = @($okJson);                          want = $false },
    @{ n = 'exit 1 and no output';                rc = 1; l = @();                                 want = $false },
    @{ n = 'exit 0 and no output';                rc = 0; l = @();                                 want = $false },
    @{ n = 'exit 0 and unparsable output';        rc = 0; l = @('not json at all');                want = $false },
    @{ n = 'exit 0 and complete missing';         rc = 0; l = @('{"halt_marker": true}');          want = $false },
    @{ n = 'exit 0 and complete is the string true'; rc = 0; l = @('{"complete": "true"}');         want = $false },
    @{ n = 'exit 0 and complete is 1';            rc = 0; l = @('{"complete": 1}');                want = $false },
    @{ n = 'exit 0 and output is a JSON array';   rc = 0; l = @('[{"complete": true}]');           want = $false },
    @{ n = 'exit 0 and output is a bare true';    rc = 0; l = @('true');                           want = $false },
    @{ n = 'exit 0 and unquoted complete key';    rc = 0; l = @('{complete: true}');               want = $false },
    @{ n = 'exit 0 and complete appears twice';   rc = 0; l = @('{"complete": false, "complete": true}'); want = $false },
    @{ n = 'exit 0 and only Complete (case variant)'; rc = 0; l = @('{"Complete": true}');         want = $false }
)
foreach ($c in $cases) {
    $got = HaltVerdict $c.rc $c.l
    $ok = ($got -is [bool]) -and ($got -eq $c.want)
    Write-Host ("{0} HaltVerdict: {1} -> {2}" -f ($(if ($ok) {'PASS'} else {'FAIL'})), $c.n, $got)
    if (-not $ok) { $fails++ }
}
exit $fails
