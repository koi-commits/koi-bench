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
foreach ($f in $funcs) { if ($f.Name -in @('InKbRc', 'Fail')) { Invoke-Expression $f.Extent.Text } }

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
exit $fails
