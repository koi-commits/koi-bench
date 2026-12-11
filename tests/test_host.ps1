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
$loaded = @('InKbRc', 'HaltVerdict', 'RootAllowed', 'InvokeWsl', 'Wsl', 'InKb', 'InKbLog', 'G0Status', 'ExportG0Status', 'Export',
            'ClearG0Reports', 'RequireNewDistro', 'ExportThenCode', 'G0aFailure')
foreach ($f in $funcs) { if ($f.Name -in $loaded) { Invoke-Expression $f.Extent.Text } }
# The real Fail exits the process; here it throws so a test can see that the script would stop, and why.
function Fail([string]$m) { throw "KB-FAIL: $m" }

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
    # Exactly one $true passes: a block that also leaks other output must not count as a pass.
    try { $r = @(& $test); $ok = ($r.Count -eq 1) -and ($r[0] -is [bool]) -and $r[0] }
    catch { $ok = $false; $name = "$name (threw: $($_.Exception.Message))" }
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
Check 'ExportG0Status: exit 0 -> file written without BOM' {
    $null = ExportG0Status 2>$null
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

# CC-023 D02: wsl.exe that cannot start sets no exit code; an earlier 0 must not count as success.
Check 'InKbLog: no exit code set after an earlier 0 -> stops' {
    function wsl.exe { }
    $global:LASTEXITCODE = 0
    try { InKbLog 'x' (Join-Path $Reports 'log2.txt'); $false } catch { $_.Exception.Message -like 'KB-FAIL: command failed (exit -1)*' }
}

# The mock below prints $MockOut and exits with $MockCode; a command line matching $FailOn exits 3 instead, after
# printing the same output (a partial result of a failed command).
$script:FailOn = ''
function wsl.exe {
    & cmd.exe /d /c 'echo wsl: localhost proxy warning 1>&2'
    $script:MockOut
    $global:LASTEXITCODE = $(if ($script:FailOn -and (($args -join ' ') -match $script:FailOn)) { 3 } else { $script:MockCode })
}

# CC-023 D01: a failed distro listing stops G0a whatever it printed; only a successful listing is believed.
foreach ($c in @(
        @{ n = 'exit 1, no output';              code = 1;  out = @();                             want = 'cannot tell' },
        @{ n = 'exit -1, partial list';          code = -1; out = @('docker-desk');                want = 'cannot tell' },
        @{ n = 'exit 1, partial list with kb-lab'; code = 1; out = @('kb-lab');                    want = 'cannot tell' },
        @{ n = 'exit 0, empty list';             code = 0;  out = @();                             want = '' },
        @{ n = 'exit 0, other distros';          code = 0;  out = @('Ubuntu', 'docker-desktop');   want = '' },
        @{ n = 'exit 0, kb-lab listed';          code = 0;  out = @('Ubuntu', 'kb-lab ');          want = 'already exists' })) {
    $script:MockCode = $c.code
    $script:MockOut = $c.out
    $label = $(if ($c.want) { "stops ($($c.want))" } else { 'continues' })
    Check "RequireNewDistro: $($c.n) -> $label" {
        $said = ''
        try { RequireNewDistro 2>$null } catch { $said = $_.Exception.Message }
        if ($c.want) { ($said -like 'KB-FAIL: *') -and $said.Contains($c.want) } else { $said -eq '' }
    }
}

# CC-023 Export: a report is written only after exit 0; the two G0 reports are required, G1 and pilot are optional.
$all = @('g0-status.json', 'g0-summary.txt', 'g1-report.json', 'pilot-report.json')
$optional = @('g1-report.json', 'pilot-report.json')
function SetStale { foreach ($f in $all) { 'stale' | Out-File (Join-Path $Reports $f) } }
function IsStale([string]$f) { (Get-Content (Join-Path $Reports $f) -Raw).Trim() -eq 'stale' }
function IsFresh([string]$f) { (Test-Path (Join-Path $Reports $f)) -and -not (IsStale $f) }
function RunExport { $o = @(Export 2>$null 6>&1); @{ ok = @($o | Where-Object { $_ -is [bool] }); text = ($o | Out-String) } }
$script:MockCode = 0
$script:MockOut = '{"status":"G0A_PASS"}'
Check 'Export: all four succeed -> true, all written' {
    SetStale; $r = RunExport
    ($r.ok.Count -eq 1) -and $r.ok[0] -and @($all | Where-Object { IsFresh $_ }).Count -eq 4
}
foreach ($f in @('g0-status.json', 'g0-summary.txt')) {
    $script:FailOn = [regex]::Escape($f)
    Check "Export: required $f fails with partial output -> false, no file left, reported" {
        SetStale; $r = RunExport
        ($r.ok.Count -eq 1) -and (-not $r.ok[0]) -and (-not (Test-Path (Join-Path $Reports $f))) -and $r.text.Contains("EXPORT FAILED: $f")
    }
}
$script:FailOn = 'g1-report|pilot-report'
Check 'Export: only optional reports fail -> true, older copies left as they were and said so' {
    SetStale; $r = RunExport
    $r.ok[0] -and @($optional | Where-Object { IsStale $_ }).Count -eq 2 -and $r.text.Contains('from an earlier export')
}
Check 'Export: optional report fails and none existed -> nothing written' {
    SetStale; foreach ($f in $optional) { Remove-Item (Join-Path $Reports $f) }
    $null = RunExport
    @($optional | Where-Object { Test-Path (Join-Path $Reports $_) }).Count -eq 0
}
$script:FailOn = ''
$script:MockOut = ''
Check 'Export: exit 0 with no output -> false, no required file left' {
    SetStale; $r = RunExport
    ($r.ok.Count -eq 1) -and (-not $r.ok[0]) -and -not (Test-Path (Join-Path $Reports 'g0-status.json')) -and -not (Test-Path (Join-Path $Reports 'g0-summary.txt'))
}
$script:MockOut = '{"status":"G0A_PASS"}'
foreach ($c in @(@('', 0, 0), @('', 5, 5), @('g0-summary', 0, 1), @('g0-summary', 5, 5))) {
    $script:FailOn = $c[0]
    Check "ExportThenCode: failing=[$($c[0])] stage code $($c[1]) -> $($c[2])" { (ExportThenCode $c[1] 2>$null 6>$null) -eq $c[2] }
}
$script:FailOn = ''

# The Export, RunG1 and Halt statements of the script, run in a child process against a mock: the real process exit code.
function StageExit([string]$stageName, [string]$like, [int]$relayCode, [string]$failOn) {
    $stmt = @($ast.EndBlock.Statements | Where-Object { $_.Extent.Text -like $like })
    if ($stmt.Count -ne 1) { throw "stage statement not found: $like" }
    $quoted = $Reports -replace "'", "''"
    $harness = @(
        "`$ErrorActionPreference = 'Stop'; `$Stage = '$stageName'; `$Distro = 'kb-lab'; `$Reports = '$quoted'"
        ($funcs | Where-Object { $_.Name -in @('InvokeWsl', 'ExportG0Status', 'Export', 'ExportThenCode', 'HaltVerdict') } | ForEach-Object { $_.Extent.Text })
        "function wsl.exe { '{}'; `$line = `$args -join ' '; `$global:LASTEXITCODE = 0"
        "    if (`$line -match 'kb-relay') { `$global:LASTEXITCODE = $relayCode }"
        "    if (`$line -match 'kb-supervisor halt') { 'KB_HALT_COMPLETE' }"
        "    if ('$failOn' -and `$line -match '$failOn') { `$global:LASTEXITCODE = 3 } }"
        $stmt[0].Extent.Text
        'exit 99'
    )
    $file = Join-Path $Reports 'stage-harness.ps1'
    $harness | Out-File $file -Encoding utf8
    $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $file | Out-String
    return @{ code = $LASTEXITCODE; text = $out }
}
$exportStmt = "if (`$Stage -eq 'Export')*"
$runStmt = "if (`$Stage -in @('RunG1'*"
$haltStmt = "if (`$Stage -eq 'Halt')*"
foreach ($c in @(
        @{ n = 'Halt stage: sentinel and exit 0';              s = 'Halt';   like = $haltStmt;   relay = 0; fail = '';           code = 0; said = $false },
        @{ n = 'Export stage: required reports copied';        s = 'Export'; like = $exportStmt; relay = 0; fail = '';           code = 0; said = $false },
        @{ n = 'Export stage: required report fails';          s = 'Export'; like = $exportStmt; relay = 0; fail = 'g0-summary'; code = 1; said = $true },
        @{ n = 'RunG1 stage: relay 0, reports copied';         s = 'RunG1';  like = $runStmt;    relay = 0; fail = '';           code = 0; said = $false },
        @{ n = 'RunG1 stage: relay 0, required report fails';  s = 'RunG1';  like = $runStmt;    relay = 0; fail = 'g0-status';  code = 1; said = $true },
        @{ n = 'RunG1 stage: relay 5, required report fails';  s = 'RunG1';  like = $runStmt;    relay = 5; fail = 'g0-status';  code = 5; said = $true })) {
    Check "$($c.n) -> process exit $($c.code)" {
        $r = StageExit $c.s $c.like $c.relay $c.fail
        ($r.code -eq $c.code) -and ($r.text.Contains('EXPORT FAILED') -eq $c.said)
    }
}

# The failure text is checked too, because a crashing harness would also exit 1.
Check 'Halt stage: sentinel but exit 3 -> process exit 1' {
    $r = StageExit 'Halt' $haltStmt 0 'kb-supervisor'
    ($r.code -eq 1) -and $r.text.Contains('NOT verified')
}

# CC-023 item 4: the callers reject a failed command, not only keep its exit code.
Check 'Wsl via InKb: exit 3 -> stops' {
    $script:MockCode = 3
    try { InKb 'x' 2>$null; $false } catch { $_.Exception.Message -like 'KB-FAIL: *exit 3' } finally { $script:MockCode = 0 }
}
Check 'G0a: a failing offline probe run stops the stage' {
    $s = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and
           $n.Extent.Text -eq '$rc = InKbRc ''/usr/local/sbin/kb-probe offline''' }, $true))[0]
    $next = $s.Parent.Statements[$s.Parent.Statements.IndexOf($s) + 1]
    $script:MockCode = 3
    try { $null = Invoke-Expression ($s.Extent.Text + "`n" + $next.Extent.Text) 2>$null 6>$null; $false }
    catch { $_.Exception.Message -like 'KB-FAIL: offline probes did not all pass*' } finally { $script:MockCode = 0 }
}

# G0a verdict: each step's exit code counts, not only the status file.
$pass = [pscustomobject]@{ status = 'G0A_PASS' }
foreach ($c in @(
        @{ n = 'everything succeeded';        idle = 0; sum = 0; st = $pass;                                   ok = $true;  want = '' },
        @{ n = 'idle-check failed';           idle = 1; sum = 0; st = $pass;                                   ok = $true;  want = 'idle-check failed (exit 1)' },
        @{ n = 'idle-check did not start';    idle = -1; sum = 0; st = $pass;                                  ok = $true;  want = 'idle-check failed (exit -1)' },
        @{ n = 'summary failed, status PASS'; idle = 0; sum = 1; st = $pass;                                   ok = $true;  want = 'did not pass' },
        @{ n = 'no status';                   idle = 0; sum = 0; st = $null;                                   ok = $true;  want = 'did not pass' },
        @{ n = 'status G0_FAIL';              idle = 0; sum = 0; st = [pscustomobject]@{ status = 'G0_FAIL' }; ok = $true;  want = 'did not pass' },
        @{ n = 'required report not copied';  idle = 0; sum = 0; st = $pass;                                   ok = $false; want = 'was not exported' })) {
    $label = $(if ($c.want) { $c.want } else { 'no failure' })
    Check "G0aFailure: $($c.n) -> $label" {
        $why = G0aFailure $c.idle $c.sum $c.st $c.ok
        if ($c.want) { $why.Contains($c.want) } else { $null -eq $why }
    }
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
    # The statement of the stage block itself, not the one inside an @( ) wrapper.
    $s = $c
    while (-not ($s.Parent -is [System.Management.Automation.Language.StatementBlockAst] -and
                 $s.Parent.Parent -isnot [System.Management.Automation.Language.ArrayExpressionAst])) { $s = $s.Parent }
    $next = $s.Parent.Statements[$s.Parent.Statements.IndexOf($s) + 1]
    Check "stage call at line $($c.Extent.StartLineNumber): warning -> no error, exit code kept" {
        $global:LASTEXITCODE = 0
        $null = Invoke-Expression $s.Extent.Text 2>$null
        $LASTEXITCODE -eq 3
    }
    # kb-relay and halt hand the code on instead (RunG1 and Halt stage tests above); every other call stops here.
    if ($next.Extent.Text -notmatch '^\$(rc|haltRc) = \[int\]\$LASTEXITCODE$') {
        Check "stage call at line $($c.Extent.StartLineNumber): exit 3 -> stops" {
            try { $null = Invoke-Expression ($s.Extent.Text + "`n" + $next.Extent.Text) 2>$null 6>$null; $false }
            catch { $_.Exception.Message -like 'KB-FAIL: *' }
        }
    }
}
Check '7 stage calls found' { $stageCalls.Count -eq 7 }
Check 'G0a clears old reports once, between YES-G0A and the distro install' {
    function Offset([string]$like) {
        @($commands | Where-Object { -not (Get-FunctionName $_) -and $_.Extent.Text -like $like } | ForEach-Object { $_.Extent.StartOffset })
    }
    $clear = Offset 'ClearG0Reports'
    $clear.Count -eq 1 -and (Offset "Confirm 'YES-G0A'*")[0] -lt $clear[0] -and $clear[0] -lt (Offset "InvokeWsl @('--install'*")[0]
}
Check 'G0a checks for the distro once, before the confirmation and the install' {
    function Offset([string]$like) {
        @($commands | Where-Object { -not (Get-FunctionName $_) -and $_.Extent.Text -like $like } | ForEach-Object { $_.Extent.StartOffset })
    }
    $req = Offset 'RequireNewDistro'
    $req.Count -eq 1 -and $req[0] -lt (Offset "Confirm 'YES-G0A'*")[0] -and $req[0] -lt (Offset "InvokeWsl @('--install'*")[0]
}
Check 'wsl.exe is invoked directly only by InvokeWsl' {
    $direct = $commands | Where-Object { $_.GetCommandName() -eq 'wsl.exe' } | ForEach-Object { Get-FunctionName $_ }
    (@($direct) -join ',') -eq 'InvokeWsl'
}
Check 'wsl.exe is the only native command the script runs' {
    $names = @($commands | ForEach-Object { $_.GetCommandName() })
    $defined = @($funcs | ForEach-Object { $_.Name })
    $other = $names | Sort-Object -Unique | Where-Object {
        $_ -eq 'wsl.exe' -or ($_ -notin $defined -and -not (Get-Command $_ -CommandType Cmdlet, Function, Alias -ErrorAction SilentlyContinue))
    }
    (@($names | Where-Object { -not $_ }).Count -eq 0) -and ((@($other) -join ',') -eq 'wsl.exe')
}
Check 'G0a judges idle-check, summary and export through G0aFailure' {
    $text = $ast.Extent.Text
    $want = @('$idleRc = InKbRc ''/usr/local/sbin/kb-probe idle-check''', '$summaryRc = InKbRc ''/usr/local/sbin/kb-probe summary''',
              '$exported = Export', '$why = G0aFailure $idleRc $summaryRc (G0Status) $exported', 'if ($why) { Fail $why }')
    $at = @($want | ForEach-Object { $text.IndexOf($_) })
    (@($at | Where-Object { $_ -lt 0 }).Count -eq 0) -and (($at -join ',') -eq (@($at | Sort-Object) -join ','))
}
Check 'G0b, RunG and Export stages end with the code from ExportThenCode' {
    $calls = @($commands | Where-Object { $_.GetCommandName() -eq 'ExportThenCode' -and -not (Get-FunctionName $_) } |
               ForEach-Object { $_.Extent.Text })
    ($calls -join ';') -eq 'ExportThenCode $rc;ExportThenCode $rc;ExportThenCode 0'
}
Check 'the only discarded InKbRc result is the summary right before an unconditional Fail' {
    $dropped = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and
                 $n.Left.Extent.Text -eq '$null' -and $n.Right.Extent.Text -like 'InKbRc*' }, $true))
    ($dropped.Count -eq 1) -and ($dropped[0].Right.Extent.Text -like '*kb-probe summary*') -and
        ($dropped[0].Parent.Extent.Text -match "Fail 'offline probes did not all pass")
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
