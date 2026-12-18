#!/bin/sh
# Install or upgrade Sutra VSM on macOS or Linux (docs/packaging.md):
#
#   curl -fsSL https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/install.sh | sh
#
# It installs uv if it is missing (astral's official installer), finds the latest sutra-vsm-v* release, installs its
# wheel as the `sutra-vsm` command with `uv tool install --force` (so running it again upgrades), and checks for the
# Claude Code CLI. Environment, for testing:
#   SUTRA_VSM_REPO=owner/repo   where the releases are (default sankalpasawa/sutra)
#   SUTRA_VSM_TAG=sutra-vsm-vX.Y.Z  install this release instead of the latest
#   SUTRA_VSM_PRERELEASE=1      prereleases count as "latest" too
#   GITHUB_TOKEN                sent to the GitHub API if set (rate limits)
set -eu

REPO="${SUTRA_VSM_REPO:-sankalpasawa/sutra}"
TAG="${SUTRA_VSM_TAG:-}"
PRE="${SUTRA_VSM_PRERELEASE:-0}"

say() { printf '%s\n' "$*"; }
fail() { printf 'Sutra VSM install failed: %s\n' "$*" >&2; exit 1; }

command -v curl >/dev/null 2>&1 || fail "curl is needed"

# 1. uv
if ! command -v uv >/dev/null 2>&1; then
  for d in "$HOME/.local/bin" "$HOME/.cargo/bin"; do
    [ -x "$d/uv" ] && PATH="$d:$PATH"
  done
fi
if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv (https://docs.astral.sh/uv/)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  command -v uv >/dev/null 2>&1 || fail "uv was installed but is not on PATH; open a new terminal and run this again"
fi
export PATH

# 2. the release
say "Looking for the latest Sutra VSM release in $REPO..."
if [ -n "${GITHUB_TOKEN:-}" ]; then
  releases="$(curl -fsSL -H "Accept: application/vnd.github+json" -H "Authorization: Bearer $GITHUB_TOKEN" \
    "https://api.github.com/repos/$REPO/releases?per_page=100")" || fail "could not reach the GitHub API"
else
  releases="$(curl -fsSL -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/$REPO/releases?per_page=100")" || fail "could not reach the GitHub API"
fi
found="$(printf '%s' "$releases" | TAG="$TAG" PRE="$PRE" uv run --quiet --no-project --python 3.12 -- python -c '
import json, os, re, sys
tag, pre = os.environ["TAG"], os.environ["PRE"] == "1"
for r in json.load(sys.stdin):
    name = r.get("tag_name") or ""
    if not name.startswith("sutra-vsm-v") or r.get("draft"):
        continue
    if tag and name != tag:
        continue
    if not tag and r.get("prerelease") and not pre:
        continue
    for a in r.get("assets") or []:
        if re.fullmatch(r"sutra_vsm-[0-9][^/]*-py3-none-any\.whl", a.get("name") or ""):
            print(name, a["browser_download_url"])
            sys.exit(0)
')" || true
[ -n "$found" ] || fail "no sutra-vsm release with a wheel found in $REPO${TAG:+ (tag $TAG)}"
tag="${found%% *}"
url="${found#* }"

# 3. install (or upgrade)
say "Installing $tag..."
uv tool install --force --python 3.12 "$url"
uv tool update-shell >/dev/null 2>&1 || true

# 4. Claude Code
say ""
if command -v claude >/dev/null 2>&1; then
  say "Claude Code: $(claude --version 2>/dev/null || echo found)"
else
  say "Sutra VSM needs Claude Code, which isn't installed yet:"
  say "  1. Install it:  curl -fsSL https://claude.ai/install.sh | bash"
  say "  2. Log in: run  claude  once and follow the sign-in, then type /exit"
fi

say ""
say "Sutra VSM $tag is installed. Start it with:"
say ""
say "  sutra-vsm"
say ""
command -v sutra-vsm >/dev/null 2>&1 || say "(open a new terminal first, so your PATH includes ~/.local/bin)"
