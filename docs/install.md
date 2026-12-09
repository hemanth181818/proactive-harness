# Install

Proactive Harness is one Python package with no dependencies. It needs Python 3.9 or newer.

**It is not published yet.** Nothing is on npm or PyPI. Until it is, use a local clone (the last two options below). The npx, uvx and pipx commands describe how it will install after publishing.

## npx (after publishing)

```
npx proactive-harness init
```

The npm package is a thin Node launcher (Node 18+). It runs the Python CLI in the first way that works:

1. `PROACTIVE_HARNESS_PYTHON`, or a `proactive-harness` already on your PATH;
2. `uv`, through `uvx`, which fetches a Python if none is installed;
3. a system Python 3.9+: it creates `~/.proactive-harness/venv` once and installs the bundled package there;
4. none of these: it prints how to install uv or Python and exits. It installs nothing without you running it.

## uvx (after publishing)

```
uvx proactive-harness init
```

## pipx (after publishing)

```
pipx install proactive-harness
proactive-harness init
```

## From a clone (works today)

```
git clone <this repo>
cd proactive-harness
pip install -e .
proactive-harness version
```

Use a virtual environment if your system Python does not allow installs. You can also run it without installing, from the repo root: `python3 -m proactive_harness.cli <command>`.

The repo also has `install.sh` (macOS, Linux) and `install.ps1` (Windows). They install from the clone into `~/.proactive-harness/venv`, or with `uv tool install` when uv is present.

## The `ph` alias

The package installs two commands, `proactive-harness` and `ph`. They are the same. If another tool already owns `ph` on your machine, use the long name.

## Windows

Time zone names such as `America/New_York` need the `tzdata` package on Windows (`pip install tzdata`). Without it, write fixed offsets in `team.json` and `harness.json` instead, for example `"tz": "-05:00"`. A name that cannot be read falls back to UTC.

## Check the install

```
proactive-harness init
proactive-harness selftest
python3 -m unittest discover -s tests     # from a clone
```
