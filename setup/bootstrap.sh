#!/usr/bin/env bash
# claude-fund - Step 0: prepare a fresh Ubuntu 24.04 Linode for the fund.
#
# Run ONCE as root, interactively (it asks you to set a sudo password):
#     bash bootstrap.sh <your-username>
#
# Safe to re-run: every step checks before it changes anything.
set -euo pipefail

OPERATOR="${1:-}"
FUND_ROOT=/srv/claude-fund            # the Git repository (research user works here)
ETC_DIR=/etc/claude-fund              # secrets + operator-only limits/approvals
STATE_DIR=/var/lib/claude-fund        # shared runtime state (KILL switch lives here)
ENGINE_HOME=/var/lib/claude-fund-engine
# GitHub's published ed25519 host-key fingerprint
# (https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)
GITHUB_ED25519_FP="SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"

log()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m!!  %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31mXX  %s\033[0m\n' "$*" >&2; exit 1; }

# --- 0. Preconditions --------------------------------------------------------
[[ $EUID -eq 0 ]] || die "Run as root."
[[ -n "$OPERATOR" ]] || die "Usage: bash bootstrap.sh <your-username>"
[[ "$OPERATOR" =~ ^[a-z][a-z0-9_-]{1,30}$ ]] || die "Username must be lowercase letters/digits/-/_ ."
[[ "$OPERATOR" != research && "$OPERATOR" != engine ]] || die "'research' and 'engine' are reserved."
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == "24.04" ]] || die "Expected Ubuntu 24.04, found $PRETTY_NAME."

# --- 1. Packages -------------------------------------------------------------
log "1/11 Updating the system and installing base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get -y -q -o Dpkg::Options::=--force-confold full-upgrade
apt-get -y -q install \
  git jq curl ca-certificates build-essential pkg-config libssl-dev \
  python3 python3-venv python3-pip python3-dev \
  ufw fail2ban unattended-upgrades acl tmux htop sqlite3 unzip

# --- 2. Can this server reach Bybit? -----------------------------------------
# Bybit refuses some countries by IP. If this fails, delete the Linode and
# create it in another region before doing anything else.
log "2/11 Checking Bybit is reachable from this region"
for url in https://api.bybit.com/v5/market/time https://api-testnet.bybit.com/v5/market/time; do
  body=$(curl -s --max-time 15 "$url" || true)
  rc=$(jq -r '.retCode // empty' <<<"$body" 2>/dev/null || true)
  if [[ "$rc" == "0" ]]; then
    echo "OK   $url"
  else
    die "Bybit did not answer normally at $url (got: ${body:0:200}).
    This region is probably blocked. Recreate the Linode in another region (see the runbook)."
  fi
done

# --- 3. Clock ----------------------------------------------------------------
# Exchange API signatures are rejected if the clock drifts by a few seconds.
log "3/11 Setting the clock to UTC with network time sync"
timedatectl set-timezone UTC
timedatectl set-ntp true
systemctl enable --now systemd-timesyncd >/dev/null 2>&1 || true

# --- 4. Swap (Rust builds need headroom on small plans) ---------------------
log "4/11 Ensuring at least 2 GB of swap"
swap_kb=$(awk '/SwapTotal/ {print $2}' /proc/meminfo)
if (( swap_kb < 1500000 )) && [[ ! -f /swapfile ]]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  echo "Added /swapfile (2 GB)"
else
  echo "Swap already sufficient"
fi

# --- 5. Users ----------------------------------------------------------------
#   <operator>  you: sudo, the only user who can change limits, keys, approvals
#   research    runs Claude Code agents; no sudo, no exchange keys
#   engine      runs the execution plane; holds testnet keys; cannot log in
log "5/11 Creating users: $OPERATOR (you), research, engine"
groupadd -f fund
if ! id "$OPERATOR" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash "$OPERATOR"
  echo "Set a sudo password for $OPERATOR (you will need it for sudo):"
  passwd "$OPERATOR"
fi
usermod -aG sudo,fund "$OPERATOR"

if ! id research >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash research
  passwd -l research >/dev/null      # no password login; reach it with: sudo -iu research
fi
usermod -aG fund research

if ! id engine >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "$ENGINE_HOME" --shell /usr/sbin/nologin engine
fi
usermod -aG fund engine
chmod 750 "$ENGINE_HOME"             # engine-private state (kill latch) lives here

# Copy root's SSH key to the operator so you can log in as yourself.
if [[ -s /root/.ssh/authorized_keys ]]; then
  install -d -m 700 -o "$OPERATOR" -g "$OPERATOR" "/home/$OPERATOR/.ssh"
  if [[ ! -s "/home/$OPERATOR/.ssh/authorized_keys" ]]; then
    install -m 600 -o "$OPERATOR" -g "$OPERATOR" /root/.ssh/authorized_keys "/home/$OPERATOR/.ssh/authorized_keys"
  fi
fi

# --- 6. Directories and permissions ------------------------------------------
log "6/11 Creating directories with the fund's permission layout"
install -d -o research -g fund -m 2775 "$FUND_ROOT"   # repo: research writes, fund group reads
install -d -o root     -g root -m 0755 "$ETC_DIR"
install -d -o root     -g fund -m 0755 "$ETC_DIR/approvals"   # your signatures; agents can read, not write
install -d -o root     -g fund -m 3775 "$STATE_DIR"           # sticky + setgid: shared runtime state

# Canonical risk limits: only root/you can edit. The engine will load THIS file (Step 4).
if [[ ! -f "$ETC_DIR/limits.toml" ]]; then
  printf '# Operator-only risk limits. Filled in at Step 4 (paper Listing 8).\n' > "$ETC_DIR/limits.toml"
fi
chown root:fund "$ETC_DIR/limits.toml"; chmod 0644 "$ETC_DIR/limits.toml"

# Secrets: research can read only its own Anthropic key; only engine can read exchange keys.
if [[ ! -f "$ETC_DIR/research.env" ]]; then
  printf '# Anthropic Console API key for this server (Step 0).\nANTHROPIC_API_KEY=\n' > "$ETC_DIR/research.env"
fi
chown root:research "$ETC_DIR/research.env"; chmod 0640 "$ETC_DIR/research.env"

if [[ ! -f "$ETC_DIR/engine.env" ]]; then
  printf '# Bybit TESTNET keys only (filled in at Step 3). Never mainnet keys.\nBYBIT_TESTNET_API_KEY=\nBYBIT_TESTNET_API_SECRET=\n' > "$ETC_DIR/engine.env"
fi
chown root:engine "$ETC_DIR/engine.env"; chmod 0640 "$ETC_DIR/engine.env"

# --- 7. Toolchains for the research user --------------------------------------
log "7/11 Installing Claude Code, uv (Python) and Rust for the research user"
as_research() { sudo -iu research bash -lc "$1"; }

if ! as_research 'command -v claude' >/dev/null 2>&1; then
  as_research 'curl -fsSL https://claude.ai/install.sh | bash'
fi
if ! as_research 'command -v uv' >/dev/null 2>&1; then
  as_research 'curl -LsSf https://astral.sh/uv/install.sh | sh'
fi
if ! as_research 'command -v cargo' >/dev/null 2>&1; then
  as_research "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --component clippy,rustfmt"
fi

# PATH + load the Anthropic key into research's interactive shells.
RB=/home/research/.bashrc
grep -q 'claude-fund: PATH' "$RB" || cat >> "$RB" <<'EOF'

# claude-fund: PATH
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
# claude-fund: Anthropic key (file is root-owned; research can read, not edit)
if [ -r /etc/claude-fund/research.env ]; then set -a; . /etc/claude-fund/research.env; set +a; fi
cd /srv/claude-fund 2>/dev/null || true
EOF
chown research:research "$RB"

# --- 8. GitHub deploy key for the research user -------------------------------
log "8/11 Creating a GitHub deploy key for the research user"
RSSH=/home/research/.ssh
install -d -m 700 -o research -g research "$RSSH"
if [[ ! -f "$RSSH/claude_fund_deploy" ]]; then
  sudo -u research ssh-keygen -q -t ed25519 -N "" -C "claude-fund@$(hostname)" -f "$RSSH/claude_fund_deploy"
fi
if ! grep -q 'claude_fund_deploy' "$RSSH/config" 2>/dev/null; then
  cat >> "$RSSH/config" <<'EOF'
Host github.com
  IdentityFile ~/.ssh/claude_fund_deploy
  IdentitiesOnly yes
EOF
fi
chown research:research "$RSSH/config"; chmod 600 "$RSSH/config"

# Pin GitHub's host key, verified against GitHub's published fingerprint.
if ! sudo -u research ssh-keygen -F github.com -f "$RSSH/known_hosts" >/dev/null 2>&1; then
  tmp=$(mktemp)
  ssh-keyscan -t ed25519 github.com 2>/dev/null > "$tmp"
  fp=$(ssh-keygen -lf "$tmp" | awk '{print $2}')
  [[ "$fp" == "$GITHUB_ED25519_FP" ]] || die "GitHub host key fingerprint mismatch ($fp). Check GitHub's docs page before continuing."
  cat "$tmp" >> "$RSSH/known_hosts"; rm -f "$tmp"
  chown research:research "$RSSH/known_hosts"; chmod 644 "$RSSH/known_hosts"
fi
sudo -u research git config --global user.name  "claude-fund research"
sudo -u research git config --global user.email "research@claude-fund.invalid"
sudo -u research git config --global init.defaultBranch main

# --- 9. SSH hardening ----------------------------------------------------------
log "9/11 Hardening SSH (keys only, no root login, only $OPERATOR may log in)"
if [[ -s "/home/$OPERATOR/.ssh/authorized_keys" ]]; then
  cat > /etc/ssh/sshd_config.d/10-claude-fund.conf <<EOF
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AllowUsers $OPERATOR
EOF
  sshd -t || die "sshd config test failed; not reloading."
  systemctl reload ssh || systemctl restart ssh
else
  warn "No SSH key found for $OPERATOR, so SSH hardening was SKIPPED to avoid locking you out."
  warn "Add your public key to /home/$OPERATOR/.ssh/authorized_keys and re-run this script."
fi

# --- 10. Firewall, brute-force protection, security updates -------------------
log "10/11 Firewall (SSH only), fail2ban, automatic security updates"
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw limit OpenSSH >/dev/null
ufw --force enable >/dev/null
systemctl enable --now fail2ban >/dev/null
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
# No automatic reboots: the engine will be running. Reboot by hand when
# /var/run/reboot-required exists.

# --- 11. Self-check ------------------------------------------------------------
log "11/11 Self-check"
ok=1
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; else echo "FAIL  $1"; ok=0; fi; }
check "claude installed for research"           "sudo -iu research bash -lc 'claude --version'"
check "uv installed for research"               "sudo -iu research bash -lc 'uv --version'"
check "cargo installed for research"            "sudo -iu research bash -lc 'cargo --version'"
check "research CANNOT read engine keys"        "! sudo -u research cat $ETC_DIR/engine.env"
check "research CANNOT edit limits.toml"        "! sudo -u research test -w $ETC_DIR/limits.toml"
check "research CANNOT write approvals"         "! sudo -u research test -w $ETC_DIR/approvals"
check "research CAN read limits.toml"           "sudo -u research test -r $ETC_DIR/limits.toml"
check "research CAN write the repo dir"         "sudo -u research test -w $FUND_ROOT"
check "engine CANNOT read the Anthropic key"    "! sudo -u engine cat $ETC_DIR/research.env"
check "clock synchronised"                      "timedatectl show -p NTPSynchronized --value | grep -q yes"
check "firewall active"                         "ufw status | grep -q 'Status: active'"
(( ok )) || warn "Some checks failed. Read the lines above before continuing."

cat <<EOF

------------------------------------------------------------------------------
Done. NEXT (see STEP0_RUNBOOK.md):

1) In a NEW terminal, confirm you can log in:   ssh $OPERATOR@<server-ip>
   Keep this root session open until that works.

2) Add this deploy key to GitHub -> your claude-fund repo -> Settings ->
   Deploy keys -> Add deploy key -> tick "Allow write access":

$(cat "$RSSH/claude_fund_deploy.pub")

3) Put your Anthropic API key in:   sudo nano $ETC_DIR/research.env
------------------------------------------------------------------------------
EOF
