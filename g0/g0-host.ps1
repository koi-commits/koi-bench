# koi-bench host script v0.1.0-rc5. NOT yet run on a real machine; no PowerShell parser was available
# to check it (see CHANGES). Run as your NORMAL Windows user (not Administrator):
#   powershell -ExecutionPolicy Bypass -File <root>\g0\g0-host.ps1 -Stage G0a
# <root> is the parent of this script's folder; reports\ and wsl\ are created under it.
# Stages: G0a (install + offline probes, no logins, no model calls) -> G0b (logins + a few model calls)
#         -> Authorize -Tier engineering|benchmark -> RunG1 / RunG2 / RunPilot -> Export.  Halt stops everything.
# Never: touch other WSL distros, run "wsl --shutdown", edit .wslconfig, read existing Claude Code / Codex
# configs or credentials (D:\Claude, D:\Codex, CLAUDE_CONFIG_DIR), change firewall, proxy or network settings.
param(
    [ValidateSet('G0a', 'G0b', 'Authorize', 'RunG1', 'RunG2', 'RunPilot', 'Export', 'Halt')]
    [string]$Stage = 'G0a',
    [ValidateSet('engineering', 'benchmark')]
    [string]$Tier
)

$ErrorActionPreference = 'Stop'
$env:WSL_UTF8 = '1'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Distro  = 'kb-lab'
$Root    = Split-Path $PSScriptRoot -Parent
$G0Dir   = Join-Path $Root 'g0'
$Reports = Join-Path $Root 'reports'
$VmDir   = Join-Path $Root 'wsl\kb-lab'
$AuthCopy = Join-Path $Reports 'authorization.json'
$Required = @('kb-provision.sh', 'kb-supervisor', 'kb-relay', 'kb-probe', 'lib\kb_evaltool.py',
              'lib\kb_scenario_exec.py', 'lib\kb_probe_payload.py', 'spec\koi-bench-spec.md',
              'spec\prompts\claude-code.md', 'spec\prompts\codex.md', 'spec\prompts\pilot.md')

function Step([string]$m) { Write-Host "`n=== $m" -ForegroundColor Cyan }
function Fail([string]$m) { Write-Host "`nSTOPPED: $m" -ForegroundColor Red; exit 1 }
function InvokeWsl([string[]]$a) {
    # Every wsl.exe call goes through here. wsl.exe writes warnings, such as the
    # localhost proxy notice, to stderr, and Windows PowerShell 5.1 under 'Stop' throws on redirected native stderr.
    # 'Continue' is local to this function; callers judge the result by $LASTEXITCODE. It is set to -1 first because
    # under 'Continue' a wsl.exe that cannot start would leave the previous (possibly 0) value behind.
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = -1
    & wsl.exe @a
}
function Wsl([string[]]$a) {
    # Output goes to the console only; this function never returns pipeline values.
    InvokeWsl $a | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "wsl.exe $($a -join ' ') -> exit $LASTEXITCODE" }
}
function InKb([string]$cmd) { Wsl @('-d', $Distro, '-u', 'root', '--', 'bash', '-c', $cmd) }
function InKbRc([string]$cmd) {
    # R5-02: diagnostic output goes to the host, never into the function's output stream, so the ONLY value
    # returned is one integer exit code.
    InvokeWsl @('-d', $Distro, '-u', 'root', '--', 'bash', '-c', $cmd) | Out-Host
    $code = [int]$LASTEXITCODE
    return $code
}
function InKbLog([string]$cmd, [string]$logFile) {
    # Same as InKb, but also keeps a copy of the output in a log file. Returns nothing.
    InvokeWsl @('-d', $Distro, '-u', 'root', '--', 'bash', '-c', $cmd) 2>&1 | Tee-Object -FilePath $logFile | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "command failed (exit $LASTEXITCODE): $cmd" }
}
function RequireNewDistro {
    # A failed listing says nothing about whether the distro exists, whatever it printed: stop, do not install.
    $existing = @(InvokeWsl @('-l', '-q') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($LASTEXITCODE -ne 0) { Fail "wsl -l -q failed (exit $LASTEXITCODE): cannot tell whether a distro named $Distro exists" }
    if ($existing -contains $Distro) { Fail "a distro named $Distro already exists; G0 will not touch it" }
}
function PutFile([string]$path, [string]$text) {
    # base64 keeps quotes and non-ASCII text intact across the PowerShell -> wsl.exe boundary
    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($text))
    InKb "printf '%s' '$b64' | base64 -d > '$path.tmp' && chmod 0600 '$path.tmp' && mv '$path.tmp' '$path'"
}
function Confirm([string]$word, [string[]]$lines) {
    foreach ($l in $lines) { Write-Host $l }
    $ans = Read-Host "Type $word to continue (anything else stops)"
    if ($ans -cne $word) { Fail 'not confirmed by koi' }
}
function RootAllowed([string]$p) {
    # The root ends up inside a quoted bash command run as root in kb-lab: local drive paths with plain names only.
    return $p -match '^[A-Za-z]:(\\[\p{L}\p{Nd} ._()-]*)*$'
}
function ClearG0Reports {
    # The previous run's G0 reports go before this run starts, so a run that stops early or cannot export leaves none.
    foreach ($f in @('g0-status.json', 'g0-summary.txt')) {
        $old = Join-Path $Reports $f
        if (Test-Path $old) { Remove-Item $old -Force }
    }
}
function ExportG0Status {
    # Read-only copy. The old file goes first: a failed export must not leave the previous run's result behind.
    $out = Join-Path $Reports 'g0-status.json'
    if (Test-Path $out) { Remove-Item $out -Force }
    $raw = (InvokeWsl @('-d', $Distro, '-u', 'root', '--', 'cat', '/var/lib/kb/reports/g0-status.json')) -join "`n"
    if ($LASTEXITCODE -ne 0 -or -not $raw) {
        Write-Host "EXPORT FAILED: g0-status.json was not copied to $Reports (exit $LASTEXITCODE)" -ForegroundColor Red
        return $false
    }
    [IO.File]::WriteAllText($out, $raw, (New-Object Text.UTF8Encoding $false))
    return $true
}
function G0Status {
    $raw = (InvokeWsl @('-d', $Distro, '-u', 'root', '--', 'cat', '/var/lib/kb/reports/g0-status.json')) -join "`n"
    if ($LASTEXITCODE -ne 0 -or -not $raw) { return $null }
    return ($raw | ConvertFrom-Json)
}
function Export {
    # Returns $true only if both required reports (g0-status.json, g0-summary.txt) were copied. The G1 and pilot
    # reports are optional: they do not exist before those runs. A file is written only after the command exited 0.
    New-Item -ItemType Directory -Force -Path $Reports | Out-Null
    $ok = ExportG0Status
    foreach ($f in @('g0-summary.txt', 'g1-report.json', 'pilot-report.json')) {
        $out = Join-Path $Reports $f
        $required = $f -eq 'g0-summary.txt'
        if ($required -and (Test-Path $out)) { Remove-Item $out -Force }
        $txt = (InvokeWsl @('-d', $Distro, '-u', 'root', '--', 'bash', '-c', "cat /var/lib/kb/export/$f 2>/dev/null")) -join "`n"
        if ($LASTEXITCODE -eq 0 -and $txt) { $txt | Out-File $out -Encoding utf8; continue }
        if ($required) {
            Write-Host "EXPORT FAILED: $f was not copied to $Reports (exit $LASTEXITCODE)" -ForegroundColor Red
            $ok = $false
        } else {
            Write-Host "Optional $f not exported (exit $LASTEXITCODE); a copy already in $Reports is from an earlier export."
        }
    }
    if ($ok) { Write-Host "Reports copied to $Reports" }
    return $ok
}
function ExportThenCode([int]$rc) {
    # Exit code of a stage that ends with an export: a missing required report turns success into failure.
    if (-not (Export) -and $rc -eq 0) { return 1 }
    return $rc
}
function G0aFailure([int]$idleRc, [int]$summaryRc, $st, [bool]$exported) {
    # Why G0a did not pass, or $null. Each step is judged by its exit code, not only by the status file.
    if ($idleRc -ne 0) { return "kb-probe idle-check failed (exit $idleRc); see reports\g0-summary.txt" }
    if ($summaryRc -ne 0 -or -not $st -or $st.status -ne 'G0A_PASS') { return 'G0a did not pass; see reports\g0-summary.txt' }
    if (-not $exported) { return 'G0a passed inside kb-lab but a required report was not exported; run -Stage Export' }
    return $null
}
function SaveAuth($auth) {
    $json = $auth | ConvertTo-Json -Depth 6
    $json | Out-File $AuthCopy -Encoding utf8
    PutFile '/var/lib/kb/authorization.json' $json
}
function ReadDeadline([string]$prompt) {
    # Strict parse; the answer is stored as UTC epoch seconds.
    while ($true) {
        $s = Read-Host $prompt
        try {
            $d = [DateTimeOffset]::ParseExact($s.Trim(), 'yyyy-MM-dd HH:mm zzz', [Globalization.CultureInfo]::InvariantCulture)
            Write-Host ("  understood as {0:u} UTC" -f $d.UtcDateTime)
            return @{ raw = $s.Trim(); epoch = $d.ToUnixTimeSeconds() }
        } catch { Write-Host '  could not parse that exactly; please retry' -ForegroundColor Yellow }
    }
}
function ReadProviderLimit([string]$who) {
    # ADR-001 section 4: this is only ONE of the two inputs of the effective deadline (the provider usage limit).
    return ReadDeadline "$who provider usage limit (e.g. the reset card expiry), format yyyy-MM-dd HH:mm +08:00 (use the card's time zone)"
}

if ($Stage -eq 'G0a') {
    Step 'Preflight (read-only)'
    Write-Host "Root: $Root"
    if (-not (RootAllowed $Root)) { Fail "unsupported root path: $Root (local drive; letters, digits, spaces and . _ ( ) - only)" }
    foreach ($f in $Required) { if (-not (Test-Path (Join-Path $G0Dir $f))) { Fail "missing $f in $G0Dir" } }
    New-Item -ItemType Directory -Force -Path $Reports | Out-Null
    $ver = InvokeWsl @('--version')
    if ($LASTEXITCODE -ne 0) { Fail 'wsl --version failed: the Store version of WSL is required (fallback F1)' }
    $ver | Out-File (Join-Path $Reports 'wsl-version.txt') -Encoding utf8
    RequireNewDistro

    Step 'Authorization tier 1: environment preparation'
    Confirm 'YES-G0A' @(
        "This creates a NEW WSL distro `"kb-lab`" under $Root\wsl, installs Ubuntu packages and two",
        'pinned agent CLIs inside it, and runs offline boundary probes. It makes NO model calls and needs NO login.',
        'It does not touch your other distros, D:\Claude, D:\Codex, or any existing configuration.')
    ClearG0Reports
    $claudeExp = ReadProviderLimit 'Claude'
    $codexExp = ReadProviderLimit 'Codex'

    Step "Create $Distro"
    New-Item -ItemType Directory -Force -Path $VmDir | Out-Null
    InvokeWsl @('--install', 'Ubuntu-24.04', '--name', $Distro, '--location', $VmDir, '--no-launch')
    if ($LASTEXITCODE -ne 0) { Fail 'wsl --install --name failed (WSL too old?). See fallback F1; do not update WSL without deciding.' }
    Write-Host 'If Ubuntu asks to create a user on first start, enter kbadmin and any password (agents never use it).'

    Step 'Copy the G0 bundle into the distro (automount is on only during this first boot)'
    $wslG0 = '/mnt/' + $G0Dir.Substring(0, 1).ToLower() + ($G0Dir.Substring(2) -replace '\\', '/')
    InKb ("set -e; echo kb-lab > /etc/kb-lab.id; rm -rf /root/kb-g0; cp -r '$wslG0' /root/kb-g0; " +
          "find /root/kb-g0 -type f -exec sed -i 's/\r$//' {} +; chmod -R go-rwx /root/kb-g0")
    InKb 'bash /root/kb-g0/kb-provision.sh conf'
    Wsl @('--terminate', $Distro)
    Start-Sleep -Seconds 3

    Step 'Base provisioning (Ubuntu packages, users, directories, TCB helpers; about 5 minutes)'
    InKbLog 'bash /root/kb-g0/kb-provision.sh base' (Join-Path $Reports 'provision-base.log')
    # Only the provider limits are known here; the authorization window end (and so the effective deadline) is set at every Authorize.
    PutFile '/var/lib/kb/deadlines.json' ([ordered]@{
        claude = [ordered]@{ provider_limit = $claudeExp.epoch; authorization_window_end = $null }
        codex  = [ordered]@{ provider_limit = $codexExp.epoch;  authorization_window_end = $null }
    } | ConvertTo-Json -Depth 4)
    $auth = [ordered]@{
        schema_version = '0.1'; project = 'koi-bench'; owner = 'koi'
        tiers = [ordered]@{ provisioning = $true; g0_live_probes = $false; engineering = $false; benchmark = $false }
        provider_limits_raw = [ordered]@{ claude = $claudeExp.raw; codex = $codexExp.raw }
        disabled_providers = @()
        approval = $null
    }
    SaveAuth $auth

    Step 'Resolve agent CLI versions (nothing installed yet)'
    $resolved = (InvokeWsl @('-d', $Distro, '-u', 'root', '--', 'bash', '/root/kb-g0/kb-provision.sh', 'resolve')) -join "`n"
    if ($LASTEXITCODE -ne 0) { Fail 'could not resolve CLI versions (network or proxy problem?). Report it; do not change proxy settings.' }
    Confirm 'YES-VERSIONS' @('These exact versions will be installed and pinned:', $resolved)
    InKb 'cp /var/lib/kb/reports/cli-resolve.json /var/lib/kb/cli-lock.json && chmod 0600 /var/lib/kb/cli-lock.json'
    InKbLog 'bash /root/kb-g0/kb-provision.sh install' (Join-Path $Reports 'provision-install.log')
    InKb 'bash /root/kb-g0/kb-provision.sh finalize'

    Step 'Host listening ports (read-only) for the reachability probe'
    $ports = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort -Unique | Sort-Object)
    PutFile '/var/lib/kb/host-ports.txt' ($ports -join ' ')

    Step 'Offline probes (no model calls)'
    $rc = InKbRc '/usr/local/sbin/kb-probe offline'
    if (-not ($rc -is [int]) -or $rc -ne 0) { $null = InKbRc '/usr/local/sbin/kb-probe summary'; $null = Export; Fail 'offline probes did not all pass; G0b will not run. Send reports\g0-summary.txt back.' }

    Step 'Idle-lifetime probe (about 2 minutes)'
    InKb '/usr/local/sbin/kb-probe idle-start'
    Start-Sleep -Seconds 100
    $idleRc = InKbRc '/usr/local/sbin/kb-probe idle-check'
    $summaryRc = InKbRc '/usr/local/sbin/kb-probe summary'
    $exported = Export
    $why = G0aFailure $idleRc $summaryRc (G0Status) $exported
    if ($why) { Fail $why }
    Write-Host "`nG0a PASSED. Send reports\g0-summary.txt back to the chat before running -Stage G0b." -ForegroundColor Green
    exit 0
}

if ($Stage -eq 'G0b') {
    $st = G0Status
    if (-not $st -or $st.status -ne 'G0A_PASS') { Fail 'G0a has not passed' }
    Step 'Authorization tier 2: live probes'
    Confirm 'YES-G0B' @(
        'You will log both agents in with your SUBSCRIPTION accounts (no API keys). The probes then make about',
        'four short model calls per subscription. No project work starts.')
    $auth = Get-Content $AuthCopy -Raw | ConvertFrom-Json
    $auth.tiers.g0_live_probes = $true
    SaveAuth $auth
    Step 'YOUR TURN: two official logins'
    Write-Host '1) Open a NEW PowerShell window and run:  wsl -d kb-lab -u kb-claude -- claude' -ForegroundColor Yellow
    Write-Host '   Run /login, choose your Claude subscription account (not API key, not Console), then /exit.'
    Write-Host '2) Then run:  wsl -d kb-lab -u kb-codex -- codex login --device-auth' -ForegroundColor Yellow
    Write-Host '   Sign in with ChatGPT (not an API key). If --device-auth is rejected, run: codex login'
    Write-Host '   If a browser does not open, copy the printed URL into your Windows browser (fallback F3).'
    Write-Host '3) Close that window completely.'
    Read-Host 'Press Enter here after both logins are done and the window is closed'
    $rc = InKbRc '/usr/local/sbin/kb-probe online'
    if (-not ($rc -is [int])) { Fail 'internal error: exit code is not a single integer' }
    $rc = ExportThenCode $rc
    $st = G0Status
    Write-Host "`nG0 status: $($st.status)   disabled providers: $($st.disabled_providers -join ', ')"
    Write-Host 'Send reports\g0-summary.txt back to the chat. Nothing is authorized for project work yet.'
    exit $rc
}

if ($Stage -eq 'Authorize') {
    if (-not $Tier) { Fail 'use -Tier engineering or -Tier benchmark' }
    $st = G0Status
    if (-not $st -or $st.status -ne 'G0_PASS') { Fail 'G0 has not passed' }
    $auth = Get-Content $AuthCopy -Raw | ConvertFrom-Json
    $auth.disabled_providers = @($st.disabled_providers)
    Step "Authorization tier 3: $Tier"
    # ADR-001 section 4: effective deadline = min(authorization window end, known provider usage limit), set at every Authorize.
    $win = ReadDeadline 'Authorization window end (unattended runs must stop by then), format yyyy-MM-dd HH:mm +08:00'
    $dlRaw = (InvokeWsl @('-d', $Distro, '-u', 'root', '--', 'cat', '/var/lib/kb/deadlines.json')) -join "`n"
    if ($LASTEXITCODE -ne 0 -or -not $dlRaw) { Fail 'cannot read /var/lib/kb/deadlines.json (provider usage limits)' }
    $dl = $dlRaw | ConvertFrom-Json
    $newDl = [ordered]@{}
    foreach ($p in @('claude', 'codex')) {
        $lim = $dl.$p.provider_limit
        if (($null -eq $lim) -or (($lim -isnot [long]) -and ($lim -isnot [int]))) { Fail "no provider usage limit recorded for $p in deadlines.json (rerun G0a)" }
        $eff = $win.epoch
        if ([long]$lim -lt $eff) { $eff = [long]$lim }
        $newDl[$p] = [ordered]@{ provider_limit = $lim; authorization_window_end = $win.epoch; effective = $eff }
        Write-Host ("  {0}: effective deadline {1:u} UTC" -f $p, [DateTimeOffset]::FromUnixTimeSeconds($eff).UtcDateTime)
    }
    Confirm ('YES-' + $Tier.ToUpper()) @(
        "This allows unattended $Tier runs inside kb-lab until the effective deadlines shown above",
        '(the earlier of the authorization window end and each provider usage limit).',
        "Providers disabled by G0: $($st.disabled_providers -join ', ')",
        'Accepted residual risks (spec section 12): shared WSL kernel; agent processes can reach the internet',
        'for their own provider API; ~/.claude.json persists between attempts; server-side memory is unverifiable.')
    PutFile '/var/lib/kb/deadlines.json' ($newDl | ConvertTo-Json -Depth 4)
    $auth | Add-Member -NotePropertyName authorization_window_raw -NotePropertyValue $win.raw -Force
    # ADR-003 B4: the approved times live inside authorization.json (so inside the policy_hash); kb-relay compares deadlines.json to them
    $auth | Add-Member -NotePropertyName deadlines -NotePropertyValue $newDl -Force
    $auth.tiers.$Tier = $true
    $auth.approval = $null
    SaveAuth $auth
    $hash = (InvokeWsl @('-d', $Distro, '-u', 'root', '--', '/usr/local/sbin/kb-relay', 'policy-hash', '/var/lib/kb/authorization.json')) -join ''
    if ($LASTEXITCODE -ne 0) { Fail 'policy hash failed' }
    $auth.approval = [ordered]@{ approved_by = 'koi'; approved_at = (Get-Date).ToUniversalTime().ToString('o'); policy_hash = $hash.Trim() }
    SaveAuth $auth
    Write-Host "Authorized $Tier. policy_hash=$hash" -ForegroundColor Green
    exit 0
}

if ($Stage -in @('RunG1', 'RunG2', 'RunPilot')) {
    $mode = @{ RunG1 = 'g1'; RunG2 = 'g2'; RunPilot = 'pilot' }[$Stage]
    Write-Host 'Keep this window open while it runs (it keeps kb-lab alive). Close it or press Ctrl+C to leave; runs resume where they stopped.'
    InvokeWsl @('-d', $Distro, '-u', 'root', '--', '/usr/local/sbin/kb-relay', $mode) | Out-Host
    $rc = [int]$LASTEXITCODE
    exit (ExportThenCode $rc)
}

if ($Stage -eq 'Export') { exit (ExportThenCode 0) }

function HaltVerdict([int]$rc, [string[]]$lines) {
    # True only if wsl.exe exited 0 AND the last non-empty output line (trailing CR removed) is exactly the
    # sentinel kb-supervisor prints after the report when the halt is complete. The host does not parse JSON.
    if ($rc -ne 0) { return $false }
    $last = $null
    foreach ($l in $lines) {
        $t = ([string]$l).TrimEnd("`r")
        if ($t.Trim() -ne '') { $last = $t }
    }
    return ($null -ne $last) -and ($last -ceq 'KB_HALT_COMPLETE')
}

if ($Stage -eq 'Halt') {
    $haltOut = @(InvokeWsl @('-d', $Distro, '-u', 'root', '--', '/usr/local/sbin/kb-supervisor', 'halt'))
    $haltRc = [int]$LASTEXITCODE
    $haltOut | Out-Host
    if (HaltVerdict $haltRc $haltOut) {
        Write-Host 'HALT written; all kb units stopped. Remove /var/lib/kb/HALT inside kb-lab only after review.'
        exit 0
    }
    Write-Host 'HALT requested; marker and unit stop NOT verified - inspect kb-lab manually' -ForegroundColor Red
    exit 1
}
