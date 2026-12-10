#!/usr/bin/env bash
# .claude/hooks/guard.sh: PreToolUse guard (paper Listing 7, widened per BUILD_PLAN §5).
# Exit 2 blocks the call and shows stderr to Claude. settings.json sets
# onFailure=block, so if this script crashes, the call is blocked too.
# Bash checks are string matching and only catch honest mistakes. The real
# protection is OS file ownership (BUILD_PLAN §3).
set -uo pipefail

block() { echo "blocked by guard: $1 is operator-only (BUILD_PLAN §3)" >&2; exit 2; }

input=$(cat)
tool=$(jq -er '.tool_name' <<<"$input") || { echo "guard: bad hook input" >&2; exit 2; }
cwd=$(jq -r '.cwd // empty' <<<"$input")

# Paths no agent may change.
no_write='(^|/)risk(/|$)|(^|/)[^/]*\.env([.][^/]*)?$|(^|/)\.env[^/]*$|^/etc/claude-fund(/|$)|(^|/)\.claude/hooks(/|$)|(^|/)\.claude/settings[^/]*\.json$'
# Files no agent may read (secrets).
no_read='(^|/)[^/]*\.env([.][^/]*)?$|(^|/)\.env[^/]*$'
# Bash commands that mention a protected path.
# Matches paths only (risk/, .env, ...), so the bare word "risk" in a commit
# message or other text is allowed.
no_bash='(^|[^A-Za-z0-9_.-])risk/|\.env([^A-Za-z0-9_]|$)|/etc/claude-fund|\.claude/hooks|\.claude/settings'

resolve() {  # absolute path with ../ and symlinks resolved
  local p=$1; [[ $p == /* ]] || p="${cwd:-$PWD}/$p"
  realpath -m -- "$p" 2>/dev/null || echo "$p"
}
check_path() {  # $1 = path as given, $2 = regex
  [[ -z $1 ]] && return 0
  local abs; abs=$(resolve "$1")
  if grep -Eq -- "$2" <<<"$1" || grep -Eq -- "$2" <<<"$abs"; then block "$1"; fi
}

case "$tool" in
  Edit|Write)   check_path "$(jq -r '.tool_input.file_path // empty' <<<"$input")" "$no_write" ;;
  NotebookEdit) check_path "$(jq -r '.tool_input.notebook_path // empty' <<<"$input")" "$no_write" ;;
  Read)         check_path "$(jq -r '.tool_input.file_path // empty' <<<"$input")" "$no_read" ;;
  Grep)
    p=$(jq -r '.tool_input.path // empty' <<<"$input")
    check_path "$p" "$no_read"
    if [[ -n $p ]]; then   # block searching /etc/claude-fund or any folder above it
      abs=$(resolve "$p")
      case "/etc/claude-fund/" in "${abs%/}/"*) block "$p" ;; esac
    fi ;;
  Bash)
    cmd=$(jq -r '.tool_input.command // empty' <<<"$input")
    if grep -Eq -- "$no_bash" <<<"$cmd"; then
      echo "blocked by guard: command touches risk/, a .env file, /etc/claude-fund or the hook config (operator-only)" >&2
      exit 2
    fi ;;
esac
exit 0
