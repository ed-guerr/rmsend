# Installing rmsend

[← rmsend](../README.md)

## Quick install: `install.sh`

```
git clone <this repository> rmsend && cd rmsend
./install.sh
```

The script sets everything up on macOS (with [Homebrew](https://brew.sh)) or
Linux, and is safe to run again (after a `git pull`, say):

1. **Tools:** installs uv, pandoc and Typst if they're missing or too old:
   with Homebrew on macOS (without upgrading anything else you have), and on
   Linux into `~/.local/bin` from pinned releases checked against their
   SHA-256, so no `sudo` is needed. Linux needs `curl`, `tar`, `xz` and `git`
   (`sudo apt install curl tar xz-utils git`).
2. **rmapi:** builds the reviewed release, after checking it's the reviewed
   commit (see [Safety and privacy](../README.md#safety-and-privacy)). Go comes from
   Homebrew on macOS; on Linux a private copy is used only for this build.
3. **rmsend** itself (`uv tool install --editable .`), and the commented
   default config on first run. **An existing config is never changed**, except
   to add the model settings in step 5 if you ask for them and haven't set any.
4. **Pairing** with the reMarkable cloud, if you aren't paired: it runs
   `rmsend setup`, which asks for a one-time code from
   https://my.remarkable.com/device/browser/connect.
5. **Optional: the local model**, for translation, briefings and handwriting:
   llama.cpp (Homebrew on macOS; on Linux, install it yourself first) and
   Qwen3-VL-8B (about 10 GB, checked after downloading; LM Studio's copy is
   used if you have it), with `model_start = "llama-server"` in the config so
   it's [started when needed](pull.md#starting-the-model-automatically).
6. **Optional: the schedule** for papers (`rmsend schedule install`).
7. `rmsend doctor` to finish.

Options: `--dry-run` shows what it would do and changes nothing; `--yes` takes
the defaults without asking (the optional steps stay off); `--model`,
`--schedule` turn those steps on; `--no-pair`; `--rebuild-rmapi`.

The steps below do the same by hand.

## What you need

| | Needed for | macOS | Linux |
|---|---|---|---|
| [uv](https://docs.astral.sh/uv/) | installing rmsend (it also installs Python 3.11+ if missing) | `brew install uv` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| [pandoc](https://pandoc.org) 3.1.2+ | articles and notes → PDF | `brew install pandoc` | the release `.deb` / tarball (see below) |
| [Typst](https://typst.app) | articles and notes → PDF | `brew install typst` | the release tarball (see below) |
| [Go](https://go.dev) 1.23+ | building rmapi, once | `brew install go` | from [go.dev/dl](https://go.dev/dl/) |
| [rmapi](https://github.com/ddvk/rmapi) | cloud uploads and `rmsend pull` | built from source (step 2) | built from source (step 2) |
| a local vision model | handwriting in `pull`, translation in `paper` (optional) | [llama.cpp](https://github.com/ggml-org/llama.cpp): `brew install llama.cpp` | llama.cpp's release binaries ([see below](pull.md#the-local-vision-model)) |

USB uploads need none of rmapi or Go. Making papers on a schedule uses launchd
on macOS and a systemd user timer on Linux, both already part of the system.

## 1. Install the tools

**macOS** (with [Homebrew](https://brew.sh)):

```
brew install uv pandoc typst go
```

**Linux** (Debian/Ubuntu shown; other distributions alike). Distribution
packages of pandoc are often older than 3.1.2, the first with Typst output,
and their Go is often older than 1.23, so take the releases:

```
curl -LsSf https://astral.sh/uv/install.sh | sh
arch=$(dpkg --print-architecture)              # amd64 or arm64
curl -fLO https://github.com/jgm/pandoc/releases/download/3.15/pandoc-3.15-1-$arch.deb
sudo apt install ./pandoc-3.15-1-$arch.deb
t=$([ "$arch" = arm64 ] && echo aarch64 || echo x86_64)
curl -fL https://github.com/typst/typst/releases/download/v0.15.1/typst-$t-unknown-linux-musl.tar.xz | tar -xJ
mkdir -p ~/.local/bin && mv typst-*/typst ~/.local/bin/
# Go: download from https://go.dev/dl/ and follow its install steps
```

Make sure `~/.local/bin` is on your `PATH` (uv and rmsend install there).

**Then rmsend itself** (both systems):

```
git clone <this repository> rmsend && cd rmsend
uv tool install --editable .
```

`uv tool install --editable .` puts the `rmsend` command on your PATH. Code
changes take effect right away. New dependencies don't: after an update that
adds one, run `uv tool install --editable . --reinstall`.

## 2. Install rmapi (for cloud uploads)

[rmapi](https://github.com/ddvk/rmapi) talks to the reMarkable cloud. Build
the pinned, reviewed release (same on both systems):

```
git clone https://github.com/ddvk/rmapi.git vendor/rmapi   # inside the rmsend clone
cd vendor/rmapi && git checkout v0.0.35
go build -trimpath -ldflags "-s -w" -o ~/.local/bin/rmapi .
```

(See [Safety and privacy](../README.md#safety-and-privacy) for what was reviewed.) You can
skip this if you only ever upload over USB.

## 3. Check the setup

```
rmsend doctor
```

pandoc, typst and rmapi should say `ok`. It also reports whether you're paired
with the cloud, whether the device is reachable over USB, and whether a local
vision model is running (only needed by `rmsend pull`).

## 4. Pair with the reMarkable cloud (once)

```
rmsend setup
```

Get a one-time code at https://my.remarkable.com/device/browser/connect,
paste it, then type `exit` at the `[/]>` prompt.

## 5. Send something

```
rmsend https://example.com/some-article
```

It appears in `/Inbox` on the Move after its next sync.

## 6. Optional: change the defaults

The first run writes a commented settings file at
`~/.config/rmsend/config.toml`. See [Configuration](configuration.md#configuration).
