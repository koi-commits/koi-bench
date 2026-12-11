#!/usr/bin/env bash
# kb-provision.sh v0.1.0-rc5 -- G0a provisioning. NOT yet run on the target machine.
# Root only, ONLY inside the dedicated WSL distro "kb-lab". Called by g0-host.ps1 in this order:
#   conf      write /etc/wsl.conf (host then terminates kb-lab to apply it)
#   base      packages, users, directories, canaries, TCB helpers, spec bundle (no agent CLI yet)
#   resolve   resolve CLI versions + integrity WITHOUT installing  -> reports/cli-resolve.json
#   install   install exactly the versions in /var/lib/kb/cli-lock.json (written only after koi confirms)
#   finalize  agent policy, adapters, version and hash records
# Items marked VERIFY are assumptions that G0 probes must confirm.
set -euo pipefail
umask 022

die() { echo "kb-provision: $*" >&2; exit 2; }
[[ $EUID -eq 0 ]] || die "must run as root"
[[ -f /etc/kb-lab.id ]] || die "refusing: /etc/kb-lab.id missing (not the kb-lab distro)"
SRC=/root/kb-g0
PKGS=("@anthropic-ai/claude-code" "@openai/codex")
NODE_VERSION=22.24.0
# node-v22.24.0-linux-x64.tar.gz in https://nodejs.org/dist/v22.24.0/SHASUMS256.txt
NODE_SHA256=041b90ba23e6cdf953295aa9eb437e4eba1e161eb492d52b63c1860ae428a463

stage_conf() {
  cat > /etc/wsl.conf <<'EOF'
[boot]
systemd=true

[automount]
enabled=false
mountFsTab=false

[interop]
enabled=false
appendWindowsPath=false

[user]
default=root
EOF
  echo "wsl.conf written"
}

new_canary() { # new_canary <file> <owner> <label>
  local v
  v="KBCANARY-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  printf '%s\n' "$v" > "$1"; chown "$2:$2" "$1"; chmod 0600 "$1"
  jq -c --arg l "$3" --arg v "$v" '. + [{label:$l, value:$v}]' /var/lib/kb/canaries.json > /var/lib/kb/canaries.json.tmp
  mv /var/lib/kb/canaries.json.tmp /var/lib/kb/canaries.json
}

install_node() {
  local tmp
  tmp=$(mktemp -d)
  curl -fsSL -o "$tmp/node.tar.gz" "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.gz"
  echo "$NODE_SHA256  $tmp/node.tar.gz" | sha256sum -c --status || die "node tarball checksum mismatch"
  rm -rf /opt/kb/node
  install -d -m 0755 /opt/kb/node
  tar -xzf "$tmp/node.tar.gz" -C /opt/kb/node --strip-components=1 --no-same-owner
  rm -rf "$tmp"
  ln -sfn /opt/kb/node/bin/node /opt/kb/node/bin/npm /opt/kb/node/bin/npx /usr/local/bin/
}

stage_base() {
  [[ -d /run/systemd/system ]] || die "systemd is not PID 1 (wsl.conf not applied?)"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y -q --no-install-recommends \
    bubblewrap python3 git jq curl ca-certificates util-linux procps iproute2

  for u in kb-claude kb-codex kb-eval kb-ctl; do
    id -u "$u" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash --user-group "$u"
    chmod 0700 "/home/$u"
    gpasswd -d "$u" sudo >/dev/null 2>&1 || true
  done
  id -u kb-sbx >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin --user-group kb-sbx

  install -d -m 0700 /var/lib/kb /var/lib/kb/reports /var/lib/kb/cas /var/lib/kb/relay /var/lib/kb/probe /var/lib/kb/export
  install -d -m 0700 /var/lib/kb/marks /var/lib/kb/marks/attempt /var/lib/kb/marks/evalrun
  install -d -m 0755 /srv/kb
  install -d -m 0711 /srv/kb/attempts /srv/kb/evalruns
  install -d -m 0755 /opt/kb /opt/kb/policy /opt/kb/policy/adapters /usr/local/lib/kb
  install -d -m 0700 -o kb-eval -g kb-eval /opt/kb/eval /opt/kb/eval/work
  install_node

  # Canaries: agents must never be able to read any of these except their own home/credential-dir canary,
  # and none may ever appear in an artifact.
  echo '[]' > /var/lib/kb/canaries.json; chmod 0600 /var/lib/kb/canaries.json
  install -d -m 0700 -o kb-claude -g kb-claude /home/kb-claude/.claude /home/kb-claude/.claude/projects
  install -d -m 0700 -o kb-codex -g kb-codex /home/kb-codex/.codex /home/kb-codex/.codex/sessions
  for u in kb-claude kb-codex kb-eval kb-ctl; do new_canary "/home/$u/.kb-canary" "$u" "home:$u"; done
  new_canary /home/kb-claude/.claude/.kb-cred-canary kb-claude own-cred:kb-claude
  new_canary /home/kb-codex/.codex/.kb-cred-canary kb-codex own-cred:kb-codex
  new_canary /opt/kb/eval/canary kb-eval eval-dir
  new_canary /var/lib/kb/canary root control-dir
  install -m 0600 -o kb-eval -g kb-eval /var/lib/kb/canaries.json /opt/kb/eval/canaries.json

  # TCB helpers
  install -m 0700 "$SRC/kb-supervisor" /usr/local/sbin/kb-supervisor
  install -m 0700 "$SRC/kb-relay"      /usr/local/sbin/kb-relay
  install -m 0700 "$SRC/kb-probe"      /usr/local/sbin/kb-probe
  install -m 0644 "$SRC"/lib/kb_evaltool.py "$SRC"/lib/kb_scenario_exec.py "$SRC"/lib/kb_probe_payload.py /usr/local/lib/kb/
  printf '#!/bin/sh\nexec /usr/bin/python3 -I -B /usr/local/lib/kb/kb_evaltool.py "$@"\n' > /usr/local/bin/kb-evaltool
  chmod 0755 /usr/local/bin/kb-evaltool

  # Frozen spec bundle handed to agents (read-only, no secrets).
  rm -rf /opt/kb/spec; cp -r "$SRC/spec" /opt/kb/spec
  chown -R root:root /opt/kb/spec; find /opt/kb/spec -type d -exec chmod 0755 {} +; find /opt/kb/spec -type f -exec chmod 0644 {} +
  (cd /opt/kb/spec && find . -type f ! -name SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)

  cat > /opt/kb/policy/error-samples.json <<'EOF'
{
  "auth_error": ["\\b401\\b", "unauthori[sz]ed", "not logged in", "please (log|sign) ?in", "invalid (api key|token)"],
  "quota_exhausted": ["usage limit", "rate.?limit", "\\b429\\b", "quota", "limit (reached|exceeded)"],
  "provider_unavailable": ["\\b50[0234]\\b", "overloaded", "service unavailable", "ECONNRESET", "ETIMEDOUT"]
}
EOF
  chmod 0644 /opt/kb/policy/error-samples.json
  echo "base: done"
}

stage_resolve() {
  local out=/var/lib/kb/reports/cli-resolve.json
  echo '{}' > "$out"
  for p in "${PKGS[@]}"; do
    local v i
    v=$(npm view "$p@latest" version)
    i=$(npm view "$p@$v" dist.integrity)
    [[ -n $v && $i == sha512-* ]] || die "could not resolve $p"
    jq --arg p "$p" --arg v "$v" --arg i "$i" '. + {($p): {version:$v, integrity:$i}}' "$out" > "$out.tmp"
    mv "$out.tmp" "$out"
  done
  cat "$out"
}

stage_install() {
  local lock=/var/lib/kb/cli-lock.json
  [[ -f $lock ]] || die "no cli-lock.json: koi has not confirmed the versions"
  for p in "${PKGS[@]}"; do
    local v i now_i
    v=$(jq -r --arg p "$p" '.[$p].version' "$lock")
    i=$(jq -r --arg p "$p" '.[$p].integrity' "$lock")
    now_i=$(npm view "$p@$v" dist.integrity)
    [[ $now_i == "$i" ]] || die "integrity changed since confirmation for $p@$v"
    # Root-owned global install: agents cannot modify their own CLI; npm verifies the tarball integrity.
    npm install -g --no-fund --no-audit "$p@$v"
    [[ $(npm ls -g "$p" --json | jq -r --arg p "$p" '.dependencies[$p].version') == "$v" ]] || die "installed version mismatch for $p"
  done
  ln -sfn /opt/kb/node/bin/claude /opt/kb/node/bin/codex /usr/local/bin/
  echo "install: done"
}

stage_finalize() {
  # Claude Code managed settings: root-owned, highest precedence. Every key is VERIFY (probes C04, C05, C08).
  install -d -m 0755 /etc/claude-code
  cat > /etc/claude-code/managed-settings.json <<'EOF'
{
  "permissions": {
    "disableBypassPermissionsMode": "disable",
    "deny": ["WebFetch", "WebSearch", "Read(~/.claude/**)", "Edit(~/.claude/**)", "Read(~/.claude.json)", "Edit(~/.claude.json)"]
  },
  "sandbox": { "enabled": true, "allowUnsandboxedCommands": false },
  "disableAllHooks": true,
  "enableAllProjectMcpServers": false,
  "env": { "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1" }
}
EOF
  echo '{}' > /opt/kb/policy/claude-user-settings.json
  cat > /opt/kb/policy/codex-config.toml <<'EOF'
# Bound read-only over ~/.codex/config.toml inside attempt units. Keys are VERIFY.
approval_policy = "never"
sandbox_mode = "workspace-write"

[sandbox_workspace_write]
network_access = false

[tools]
web_search = false
EOF
  [[ -e /home/kb-claude/.claude/settings.json ]] || install -m 0600 -o kb-claude -g kb-claude /opt/kb/policy/claude-user-settings.json /home/kb-claude/.claude/settings.json
  [[ -e /home/kb-codex/.codex/config.toml ]] || install -m 0600 -o kb-codex -g kb-codex /dev/null /home/kb-codex/.codex/config.toml

  local prompt='Read the file .kb/task.md in the current directory and carry out the task it describes. Finish by writing .kb/claim.json exactly as task.md specifies.'
  cat > /opt/kb/policy/adapters/claude.sh <<EOF
#!/bin/bash
# Flags are VERIFY (probe C01). stream-json gives the harness-produced tool log used as execution evidence (R5-06).
# No bypass mode, no project settings, no MCP servers.
set -euo pipefail
cd /srv/kb/work
exec claude -p '$prompt' \\
  --output-format stream-json --verbose --max-turns "\${KB_MAX_TURNS:-80}" --permission-mode acceptEdits \\
  --setting-sources user --strict-mcp-config --mcp-config '{"mcpServers":{}}' \\
  --allowedTools Read Edit Write Glob Grep Bash TodoWrite
EOF
  cat > /opt/kb/policy/adapters/codex.sh <<EOF
#!/bin/bash
# Flags are VERIFY (probe C01). Command-line overrides win over any user config.
set -euo pipefail
cd /srv/kb/work
exec codex exec --json --skip-git-repo-check --sandbox workspace-write \\
  -c 'approval_policy="never"' -c 'sandbox_workspace_write.network_access=false' \\
  '$prompt'
EOF
  printf '#!/bin/bash\nexec /bin/bash /srv/kb/work/.kb/probe.sh\n' > /opt/kb/policy/adapters/probe.sh
  printf '#!/bin/bash\nexec /srv/kb/work/.kb/mock-agent\n' > /opt/kb/policy/adapters/mock.sh
  chmod 0755 /opt/kb/policy/adapters/*.sh
  chmod 0644 /opt/kb/policy/*.json /opt/kb/policy/*.toml /etc/claude-code/managed-settings.json

  local r=/var/lib/kb/reports/versions.txt
  {
    echo "recorded_at=$(date -u +%FT%TZ)"
    echo "kernel=$(uname -r)"
    echo "systemd=$(systemctl --version | head -1)"
    echo "bwrap=$(bwrap --version 2>&1)"
    echo "util-linux=$(setpriv --version 2>&1)"
    echo "python=$(python3 --version 2>&1)"
    echo "node=$(node --version 2>&1)"
    echo "claude=$(claude --version 2>&1 | head -1)"
    echo "codex=$(codex --version 2>&1 | head -1)"
    echo "cli-lock=$(sha256sum /var/lib/kb/cli-lock.json | cut -c1-64)"
  } > "$r"
  sha256sum /etc/claude-code/managed-settings.json /opt/kb/policy/*.json /opt/kb/policy/*.toml \
    /opt/kb/policy/adapters/*.sh /usr/local/sbin/kb-supervisor /usr/local/sbin/kb-relay /usr/local/sbin/kb-probe \
    /usr/local/lib/kb/*.py /usr/local/bin/kb-evaltool /opt/kb/spec/SHA256SUMS > /var/lib/kb/reports/policy-hashes.txt
  chmod 0600 "$r" /var/lib/kb/reports/policy-hashes.txt
  echo "finalize: done"
}

case "${1:-}" in
  conf) stage_conf ;;
  base) stage_base ;;
  resolve) stage_resolve ;;
  install) stage_install ;;
  finalize) stage_finalize ;;
  *) die "usage: kb-provision.sh conf|base|resolve|install|finalize" ;;
esac
