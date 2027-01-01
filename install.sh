#!/usr/bin/env bash
# Zero-dependency installer for the code-wiki Agent Skill.
# Supports local clone execution and remote `curl -fsSL .../install.sh | bash -s -- --global`.

set -euo pipefail
unset CDPATH

REPO_SLUG="${CODE_WIKI_REPO:-changxiaoyangbrain/code-wiki}"
REPO_REF="${CODE_WIKI_REF:-main}"

usage() {
  cat <<'EOF'
Usage:
  bash install.sh --global                  Install to ~/.agents/skills/code-wiki and ~/.gemini/config/skills/code-wiki
  bash install.sh --project <repo_dir>      Install to <repo_dir>/.agents/skills/code-wiki
  bash install.sh --target <dest_dir>       Install directly into <dest_dir>
  bash install.sh --claude                  Also install to .claude/skills/code-wiki (combinable with --global or --project)
  bash install.sh --help                    Show this help message
EOF
}

MODE=""
PROJECT_DIR=""
TARGET_DIR=""
INSTALL_CLAUDE="false"

if [ $# -eq 0 ]; then
  MODE="global"
fi

while [ $# -gt 0 ]; do
  case "$1" in
    -g|--global)
      MODE="global"
      shift
      ;;
    -p|--project)
      if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
        echo "❌ Error: --project requires a directory argument" >&2
        exit 2
      fi
      MODE="project"
      PROJECT_DIR="$2"
      shift 2
      ;;
    -t|--target)
      if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
        echo "❌ Error: --target requires a directory argument" >&2
        exit 2
      fi
      MODE="target"
      TARGET_DIR="$2"
      shift 2
      ;;
    --claude)
      INSTALL_CLAUDE="true"
      if [ -z "$MODE" ]; then
        MODE="claude-only"
      fi
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "❌ Error: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
LOCAL_SKILL_SRC=""
if [ -n "$SCRIPT_SOURCE" ] && [ -f "$SCRIPT_SOURCE" ]; then
  SCRIPT_DIR="$(cd -P -- "$(dirname -- "$SCRIPT_SOURCE")" >/dev/null && pwd -P)"
  if [ -f "$SCRIPT_DIR/skills/code-wiki/SKILL.md" ]; then
    LOCAL_SKILL_SRC="$SCRIPT_DIR/skills/code-wiki"
  fi
fi

TMP_DOWNLOAD=""
cleanup() {
  if [ -n "$TMP_DOWNLOAD" ] && [ -d "$TMP_DOWNLOAD" ]; then
    rm -rf "$TMP_DOWNLOAD"
  fi
}
trap cleanup EXIT

if [ -z "$LOCAL_SKILL_SRC" ]; then
  TMP_DOWNLOAD="$(mktemp -d)"
  ARCHIVE_URL="https://codeload.github.com/${REPO_SLUG}/tar.gz/${REPO_REF}"
  echo "⬇️  Downloading ${REPO_SLUG}@${REPO_REF}..."
  curl -fsSL "$ARCHIVE_URL" | tar -xz -C "$TMP_DOWNLOAD"
  EXTRACTED_ROOT=""
  for candidate in "$TMP_DOWNLOAD"/*; do
    if [ -d "$candidate" ]; then
      EXTRACTED_ROOT="$candidate"
      break
    fi
  done
  if [ -z "$EXTRACTED_ROOT" ] || [ ! -f "$EXTRACTED_ROOT/skills/code-wiki/SKILL.md" ]; then
    echo "❌ Error: Failed to locate skills/code-wiki/SKILL.md in downloaded archive" >&2
    exit 1
  fi
  LOCAL_SKILL_SRC="$EXTRACTED_ROOT/skills/code-wiki"
fi

copy_skill_to() {
  local dest="$1"
  mkdir -p "$dest/scripts"
  cp "$LOCAL_SKILL_SRC/SKILL.md" "$dest/SKILL.md"
  for py_script in "$LOCAL_SKILL_SRC"/scripts/*.py; do
    if [ -f "$py_script" ]; then
      cp "$py_script" "$dest/scripts/$(basename "$py_script")"
    fi
  done
  for cli_entry in code_wiki.py verify_code_wiki_links.py repo_scanner.py wiki_portal.py anchor_sync.py; do
    if [ -f "$dest/scripts/$cli_entry" ]; then
      chmod +x "$dest/scripts/$cli_entry"
    fi
  done
  echo "✅ Installed code-wiki skill -> $dest"
}

case "$MODE" in
  global)
    copy_skill_to "${HOME}/.agents/skills/code-wiki"
    copy_skill_to "${HOME}/.gemini/config/skills/code-wiki"
    if [ "$INSTALL_CLAUDE" = "true" ]; then
      copy_skill_to "${HOME}/.claude/skills/code-wiki"
    fi
    ;;
  claude-only)
    copy_skill_to "${HOME}/.claude/skills/code-wiki"
    ;;
  project)
    if [ ! -d "$PROJECT_DIR" ]; then
      echo "❌ Error: Project directory does not exist: $PROJECT_DIR" >&2
      exit 1
    fi
    ABS_PROJ="$(cd -P -- "$PROJECT_DIR" >/dev/null && pwd -P)"
    copy_skill_to "${ABS_PROJ}/.agents/skills/code-wiki"
    if [ "$INSTALL_CLAUDE" = "true" ]; then
      copy_skill_to "${ABS_PROJ}/.claude/skills/code-wiki"
    fi
    ;;
  target)
    copy_skill_to "$TARGET_DIR"
    ;;
  *)
    echo "❌ Error: Invalid install mode" >&2
    exit 2
    ;;
esac
