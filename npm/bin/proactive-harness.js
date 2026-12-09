#!/usr/bin/env node
// Thin launcher. The harness is one Python package with no dependencies; this script only finds a way to run it:
//   1. PROACTIVE_HARNESS_PYTHON, or a `proactive-harness` already on PATH (pipx/pip install): run it directly;
//   2. uv: `uvx --from <bundled wheel or source> proactive-harness ...` (uv fetches a Python if none is installed);
//   3. a system Python 3.9+: create ~/.proactive-harness/venv once, pip install the bundled source, run it;
//   4. none of these: print how to install uv or Python, and exit. Nothing is installed without the user running it.
"use strict";
const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const NAME = "proactive-harness";
const args = process.argv.slice(2);
const home = path.join(os.homedir(), "." + NAME);
const bundled = path.join(__dirname, "..", "python");            // the package source shipped inside the npm package
const repoRoot = path.join(__dirname, "..", "..");                // running from a git clone
const src = fs.existsSync(path.join(bundled, "pyproject.toml")) ? bundled : repoRoot;
const isWin = process.platform === "win32";

function which(cmd) {
  const r = spawnSync(isWin ? "where" : "which", [cmd], { encoding: "utf8" });
  return r.status === 0 ? r.stdout.split(/\r?\n/)[0].trim() : null;
}
function run(cmd, argv, opts) {
  const r = spawnSync(cmd, argv, Object.assign({ stdio: "inherit" }, opts || {}));
  if (r.error) { console.error(`${NAME}: could not start ${cmd}: ${r.error.message}`); return 1; }
  return r.status === null ? 1 : r.status;
}
function pythonOk(py) {
  const r = spawnSync(py, ["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"], { encoding: "utf8" });
  return r.status === 0;
}

function main() {
  if (process.env.PROACTIVE_HARNESS_PYTHON) {
    return run(process.env.PROACTIVE_HARNESS_PYTHON, ["-m", "proactive_harness.cli", ...args], { env: Object.assign({}, process.env, { PYTHONPATH: src }) });
  }
  const venvPy = path.join(home, "venv", isWin ? "Scripts" : "bin", isWin ? "python.exe" : "python");
  if (fs.existsSync(venvPy)) return run(venvPy, ["-m", "proactive_harness.cli", ...args]);
  const uvx = which("uvx");
  if (uvx) return run(uvx, ["--from", src, NAME, ...args]);
  for (const py of isWin ? ["py", "python"] : ["python3", "python"]) {
    const p = which(py);
    if (p && pythonOk(p)) {
      fs.mkdirSync(home, { recursive: true });
      if (run(p, ["-m", "venv", path.join(home, "venv")]) !== 0) break;
      if (run(venvPy, ["-m", "pip", "install", "--quiet", src]) !== 0) break;
      return run(venvPy, ["-m", "proactive_harness.cli", ...args]);
    }
  }
  console.error(`${NAME} needs Python 3.9+ or uv.\n` +
    "  Install uv (it brings its own Python): https://docs.astral.sh/uv/getting-started/installation/\n" +
    "  or install Python 3.9+, then run this command again.");
  return 1;
}

process.exit(main());
