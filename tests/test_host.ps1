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
foreach ($f in $funcs) { if ($f.Name -in @('InKbRc', 'Fail', 'HaltVerdict', 'RootAllowed')) { Invoke-Expression $f.Extent.Text } }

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

exit $fails
