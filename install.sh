#!/usr/bin/env bash
# Set up rmsend on macOS (with Homebrew) or Linux, from this repository:
#
#   ./install.sh              # asks before each optional step
#   ./install.sh --dry-run    # only shows what it would do
#   ./install.sh --yes        # the defaults, no questions (optional steps off)
#
# Safe to run again: it installs only what's missing or too old, and never
# changes an existing config or reMarkable login. On Linux everything goes in
# ~/.local (no sudo); downloads are pinned and checked against their SHA-256.
# rmapi is built from the reviewed commit (see README, Safety and privacy).

set -euo pipefail

# ---------------------------------------------------------------- pinned versions
PANDOC_MIN=3.1.2
TYPST_MIN=0.13.0
GO_MIN=1.23
PANDOC_VER=3.15
PANDOC_SHA_amd64=b1b952cf00581713d9141f571b1855bc40fc766061ea97e51bba6f48efa0ddac
PANDOC_SHA_arm64=715e5137b7594c243c4f5462ebae6d62d9d3f5bfa826f4ae833ade5e40a07052
TYPST_VER=v0.15.1
TYPST_SHA_x86_64=a6d077d0a95eed5a2eba715b2dae06be954f624ccbf85758a03f389ded33118c
TYPST_SHA_aarch64=5aa8d74a3d906e60ea12a66ac2f37f8eef1b14cbad7182a745e393a10c23dcee
GO_VER=1.27.5
GO_SHA_amd64=174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91
GO_SHA_arm64=6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb
UV_VER=0.14.0
UV_SHA_x86_64=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
UV_SHA_aarch64=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef
RMAPI_TAG=v0.0.35
RMAPI_COMMIT=74a8e2ec7f324655ef3a3890936ed78e6e13ee51
MODEL_REPO=https://huggingface.co/lmstudio-community/gemma-4-12B-it-QAT-GGUF/resolve/main
MODEL_FILE=gemma-4-12B-it-QAT-Q4_0.gguf
MODEL_SHA=f568ac5de71c8fcac5d5794494388ad94db9e18b4368ca897e21b30d2448eeec
MMPROJ_FILE=mmproj-gemma-4-12B-it-QAT-BF16.gguf
MMPROJ_SHA=d027f45ce5522f0e4dd2f777049c9a0cd3abbfddf7f4efe5ade22610d9b9ab54

# ---------------------------------------------------------------- options
YES=0; DRY=0; WANT_MODEL=ask; WANT_SCHEDULE=ask; WANT_PAIR=ask; REBUILD_RMAPI=0
usage() {
  sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
  cat <<'EOF'
Options:
  --yes              no questions: defaults, optional steps off unless asked for below
  --dry-run          show what would be done, change nothing
  --model            set up the local model (llama.cpp + Gemma 4 12B, ~7 GB)
  --no-model         skip the local model
  --schedule         install the schedule for papers (rmsend schedule install)
  --no-schedule      don't
  --no-pair          don't offer to pair with the reMarkable cloud
  --rebuild-rmapi    build rmapi again even if it's installed
  -h, --help         this help
EOF
}
for arg in "$@"; do
  case "$arg" in
    --yes|-y) YES=1 ;;
    --dry-run|-n) DRY=1 ;;
    --model) WANT_MODEL=yes ;;
    --no-model) WANT_MODEL=no ;;
    --schedule) WANT_SCHEDULE=yes ;;
    --no-schedule) WANT_SCHEDULE=no ;;
    --no-pair) WANT_PAIR=no ;;
    --rebuild-rmapi) REBUILD_RMAPI=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $arg (see --help)" >&2; exit 2 ;;
  esac
done

REPO=$(cd "$(dirname "$0")" && pwd)
BIN="$HOME/.local/bin"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/rmsend-install"
MODELS="${XDG_DATA_HOME:-$HOME/.local/share}/rmsend/models"
OS=$(uname -s)
ARCH=$(uname -m)
SHELL_PATH=$PATH                          # the PATH you have, before we add to it
export PATH="$BIN:$PATH"

# ---------------------------------------------------------------- helpers
bold() { if [ -t 1 ]; then printf '\033[1m%s\033[0m\n' "$*"; else printf '%s\n' "$*"; fi; }
step() { echo; bold "== $*"; }
ok()   { echo "  ok    $*"; }
note() { echo "  ..    $*"; }
warn() { echo "  !     $*" >&2; }
die()  { echo "  error: $*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
run() {                                   # run, or only show in --dry-run
  if [ "$DRY" = 1 ]; then echo "  would run: $*"; else echo "  \$ $*"; "$@"; fi
}
ask() {                                   # ask "question" default(y|n) -> 0 for yes
  local q=$1 def=$2 reply
  if [ "$YES" = 1 ] || [ "$DRY" = 1 ] || [ ! -t 0 ]; then
    [ "$DRY" = 1 ] && echo "  would ask: $q [default: $def]"
    [ "$def" = y ]; return
  fi
  while true; do
    if [ "$def" = y ]; then printf '  %s [Y/n] ' "$q"; else printf '  %s [y/N] ' "$q"; fi
    read -r reply || reply=""
    case "${reply:-$def}" in [Yy]*) return 0 ;; [Nn]*) return 1 ;; esac
  done
}
ver() { "$@" 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -1; }
ver_ge() {                                # ver_ge 3.15 3.1.2 -> true
  awk -v a="$1" -v b="$2" 'BEGIN {
    n = split(a, x, "."); m = split(b, y, ".")
    for (i = 1; i <= 3; i++) { p = (i <= n) ? x[i] + 0 : 0; q = (i <= m) ? y[i] + 0 : 0
      if (p > q) exit 0; if (p < q) exit 1 }
    exit 0 }'
}
sha256() { if have sha256sum; then sha256sum "$1" | cut -c1-64; else shasum -a 256 "$1" | cut -c1-64; fi; }
fetch() {                                 # fetch URL FILE SHA256: download once, verify
  local url=$1 out=$2 want=$3
  if [ -f "$out" ] && [ "$(sha256 "$out")" = "$want" ]; then return 0; fi
  if [ "$DRY" = 1 ]; then echo "  would download: $url (sha256 checked)"; return 0; fi
  mkdir -p "$(dirname "$out")"
  echo "  downloading $(basename "$out")..."
  curl -fL --retry 3 --progress-bar -o "$out.part" "$url"
  local got; got=$(sha256 "$out.part")
  if [ "$got" != "$want" ]; then
    rm -f "$out.part"
    die "$(basename "$out"): checksum mismatch (got $got, expected $want); nothing installed"
  fi
  mv "$out.part" "$out"
}

# ---------------------------------------------------------------- platform
step "System"
case "$OS" in
  Darwin)
    have brew || die "Homebrew is needed on macOS: install it from https://brew.sh, then run this again"
    # Install what's missing without upgrading anything else that's installed.
    export HOMEBREW_NO_INSTALL_UPGRADE=1 HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK=1
    ok "macOS ($ARCH), Homebrew at $(command -v brew)" ;;
  Linux)
    case "$ARCH" in
      x86_64|amd64) DEB=amd64; GNU=x86_64 ;;
      aarch64|arm64) DEB=arm64; GNU=aarch64 ;;
      *) die "unsupported processor $ARCH (x86_64 and arm64 are)" ;;
    esac
    missing=""
    for t in curl tar xz git; do have "$t" || missing="$missing $t"; done
    [ -z "$missing" ] || die "needs:$missing. On Debian/Ubuntu: sudo apt install curl tar xz-utils git"
    ok "Linux ($ARCH)" ;;
  *) die "unsupported system $OS: rmsend runs on macOS and Linux" ;;
esac
[ "$DRY" = 1 ] && note "dry run: nothing will be changed"
mkdir -p "$BIN" 2>/dev/null || true

# ---------------------------------------------------------------- tools
step "Tools"
brew_get() {                              # brew_get formula: install if missing
  if brew list --formula "$1" >/dev/null 2>&1; then ok "$1 (Homebrew)"; else run brew install "$1"; fi
}

# uv
if have uv; then ok "uv $(ver uv --version)"
elif [ "$OS" = Darwin ]; then brew_get uv
else
  t=uv-$GNU-unknown-linux-gnu
  fetch "https://github.com/astral-sh/uv/releases/download/$UV_VER/$t.tar.gz" "$CACHE/$t-$UV_VER.tar.gz" "$(eval echo \$UV_SHA_$GNU)"
  run tar -xzf "$CACHE/$t-$UV_VER.tar.gz" -C "$CACHE"
  run install -m 755 "$CACHE/$t/uv" "$CACHE/$t/uvx" "$BIN/"
fi

# pandoc
v=$(have pandoc && ver pandoc --version || true)
if [ -n "$v" ] && ver_ge "$v" "$PANDOC_MIN"; then ok "pandoc $v"
elif [ "$OS" = Darwin ]; then
  if [ -n "$v" ]; then warn "pandoc $v is older than $PANDOC_MIN (the first with Typst output)"
    ask "Upgrade pandoc with Homebrew?" y && run brew upgrade pandoc
  else brew_get pandoc; fi
else
  [ -n "$v" ] && warn "pandoc $v is older than $PANDOC_MIN: installing $PANDOC_VER in $BIN (first on your PATH)"
  f=pandoc-$PANDOC_VER-linux-$DEB.tar.gz
  fetch "https://github.com/jgm/pandoc/releases/download/$PANDOC_VER/$f" "$CACHE/$f" "$(eval echo \$PANDOC_SHA_$DEB)"
  run tar -xzf "$CACHE/$f" -C "$CACHE"
  run install -m 755 "$CACHE/pandoc-$PANDOC_VER/bin/pandoc" "$BIN/pandoc"
fi

# typst
v=$(have typst && ver typst --version || true)
if [ -n "$v" ] && ver_ge "$v" "$TYPST_MIN"; then ok "typst $v"
elif [ "$OS" = Darwin ]; then
  if [ -n "$v" ]; then ask "typst $v is older than $TYPST_MIN: upgrade it with Homebrew?" y && run brew upgrade typst
  else brew_get typst; fi
else
  t=typst-$GNU-unknown-linux-musl
  fetch "https://github.com/typst/typst/releases/download/$TYPST_VER/$t.tar.xz" "$CACHE/$t-$TYPST_VER.tar.xz" "$(eval echo \$TYPST_SHA_$GNU)"
  run tar -xJf "$CACHE/$t-$TYPST_VER.tar.xz" -C "$CACHE"
  run install -m 755 "$CACHE/$t/typst" "$BIN/typst"
fi

# ---------------------------------------------------------------- rmapi
step "rmapi (reMarkable cloud)"
if have rmapi && [ "$REBUILD_RMAPI" = 0 ]; then
  ok "rmapi at $(command -v rmapi) (--rebuild-rmapi to build it again)"
else
  GO=""
  v=$(have go && ver go version || true)
  if [ -n "$v" ] && ver_ge "$v" "$GO_MIN"; then GO=go; ok "go $v"
  elif [ "$OS" = Darwin ]; then brew_get go; GO=go
  else                                    # a private Go, only to build rmapi
    f=go$GO_VER.linux-$DEB.tar.gz
    fetch "https://go.dev/dl/$f" "$CACHE/$f" "$(eval echo \$GO_SHA_$DEB)"
    run rm -rf "$CACHE/go"
    run tar -xzf "$CACHE/$f" -C "$CACHE"
    GO="$CACHE/go/bin/go"
  fi
  src="$REPO/vendor/rmapi"
  if [ -d "$src/.git" ]; then run git -C "$src" fetch --quiet --tags origin
  else run git clone --quiet https://github.com/ddvk/rmapi.git "$src"; fi
  run git -C "$src" -c advice.detachedHead=false checkout --quiet "$RMAPI_TAG"
  if [ "$DRY" = 0 ]; then
    got=$(git -C "$src" rev-parse HEAD)
    [ "$got" = "$RMAPI_COMMIT" ] || die "rmapi $RMAPI_TAG is commit $got, not the reviewed $RMAPI_COMMIT: stopping"
    ok "rmapi $RMAPI_TAG is the reviewed commit"
  fi
  if [ "$DRY" = 1 ]; then echo "  would run: (cd $src && $GO build -trimpath -ldflags '-s -w' -o $BIN/rmapi .)"
  else echo "  \$ go build rmapi"; (cd "$src" && "$GO" build -trimpath -ldflags "-s -w" -o "$BIN/rmapi" .); fi
fi

# ---------------------------------------------------------------- rmsend
step "rmsend"
run uv tool install --quiet --editable "$REPO" --reinstall
case ":$SHELL_PATH:" in
  *":$BIN:"*) ;;
  *) warn "$BIN isn't on this shell's PATH (rmsend, rmapi and uv live there; if you just added it, open a new terminal)"
     ask "Add it to your shell's startup file (uv tool update-shell)?" y && run uv tool update-shell ;;
esac
if [ "$DRY" = 0 ]; then
  have rmsend || die "rmsend didn't install"
  ok "rmsend at $(command -v rmsend)"
  rmsend paper --list >/dev/null    # writes the commented default config on first run
fi
CONFIG="${RMSEND_CONFIG:-$HOME/.config/rmsend/config.toml}"
[ -f "$CONFIG" ] && ok "config at $CONFIG (left as it is)"

# ---------------------------------------------------------------- pairing
step "reMarkable cloud"
token="${RMAPI_CONFIG:-}"
if [ -z "$token" ]; then
  for t in "$HOME/.rmapi" "$HOME/Library/Application Support/rmapi/rmapi.conf" \
           "${XDG_CONFIG_HOME:-$HOME/.config}/rmapi/rmapi.conf"; do [ -s "$t" ] && token=$t && break; done
fi
if [ -n "$token" ] && grep -q devicetoken "$token" 2>/dev/null; then ok "paired ($token)"
elif [ "$WANT_PAIR" = no ] || [ "$YES" = 1 ] || [ ! -t 0 ]; then
  note "not paired: run 'rmsend setup' (it asks for a code from https://my.remarkable.com/device/browser/connect)"
elif ask "Pair with the reMarkable cloud now? (needs a one-time code from my.remarkable.com)" y; then
  run rmsend setup
fi

# ---------------------------------------------------------------- local model
step "Local model (optional: translation, briefings, handwriting)"
config_has() { [ -f "$CONFIG" ] && grep -Eq "^[[:space:]]*$1[[:space:]]*=" "$CONFIG"; }
if config_has model_start; then
  ok "model_start already set in the config (left as it is)"
elif { [ "$WANT_MODEL" = yes ] || { [ "$WANT_MODEL" = ask ] && ask "Set up llama.cpp with Gemma 4 12B (~7 GB download unless you have it)?" n; }; }; then
  if have llama-server; then ok "llama-server at $(command -v llama-server) (left as it is)"
  elif [ "$OS" = Darwin ]; then brew_get llama.cpp
  else
    warn "llama-server not found: install llama.cpp from https://github.com/ggml-org/llama.cpp/releases"
    warn "(or build it), then run this again. Skipping the model."
    WANT_MODEL=no
  fi
  if [ "$WANT_MODEL" != no ]; then
    lms="$HOME/.lmstudio/models/lmstudio-community/gemma-4-12B-it-QAT-GGUF"
    if [ -f "$lms/$MODEL_FILE" ] && [ -f "$lms/$MMPROJ_FILE" ]; then dir=$lms; ok "using LM Studio's copy in $lms"
    else
      dir=$MODELS
      fetch "$MODEL_REPO/$MMPROJ_FILE" "$dir/$MMPROJ_FILE" "$MMPROJ_SHA"
      fetch "$MODEL_REPO/$MODEL_FILE" "$dir/$MODEL_FILE" "$MODEL_SHA"
    fi
    settings="# Local model: llama.cpp's llama-server, started when needed (added by install.sh).
ocr_url = \"http://127.0.0.1:8080/v1\"
model_start = \"llama-server\"
llama_model = \"$dir/$MODEL_FILE\"
llama_mmproj = \"$dir/$MMPROJ_FILE\"
"
    if [ "$DRY" = 1 ]; then echo "  would add to $CONFIG (before its first [section]):"; printf '%s' "$settings" | sed 's/^/      /'
    elif config_has ocr_url; then
      warn "your config already sets ocr_url: add these yourself to keep your choice:"
      printf '%s' "$settings" | sed 's/^/      /'
    else
      # Top-level settings must come before the first [section] in TOML.
      tmp="$CONFIG.install-tmp"
      BLOCK="$settings" awk 'BEGIN { block = ENVIRON["BLOCK"]; done = 0 }
        !done && /^[[:space:]]*\[/ { printf "%s\n", block; done = 1 }
        { print }
        END { if (!done) printf "\n%s", block }' "$CONFIG" > "$tmp"
      mv "$tmp" "$CONFIG"
      rmsend paper --list >/dev/null && ok "model settings added to $CONFIG"
    fi
  fi
else
  note "skipped (later: ./install.sh --model, or see 'The local vision model' in the README)"
fi

# ---------------------------------------------------------------- schedule
step "Schedule (optional: make papers by themselves)"
if [ "$DRY" = 0 ] && rmsend schedule status 2>/dev/null | head -1 | grep -q "installed" \
   && ! rmsend schedule status 2>/dev/null | head -1 | grep -q "not installed"; then
  ok "already installed (rmsend schedule status)"
elif [ "$WANT_SCHEDULE" = yes ] || { [ "$WANT_SCHEDULE" = ask ] && ask "Install the schedule now (rmsend schedule install)?" n; }; then
  run rmsend schedule install
else
  note "skipped (later: rmsend schedule install)"
fi

# ---------------------------------------------------------------- check
step "Check"
if [ "$DRY" = 1 ]; then echo "  would run: rmsend doctor"; else rmsend doctor || true; fi
echo
bold "Done. Next:"
echo "  rmsend https://example.com/some-article     # send an article"
echo "  rmsend paper                                 # make and send today's paper"
echo "  rmsend --help, and the README, for the rest"
