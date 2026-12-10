import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const pluginRoot = process.env.CLAUDE_PLUGIN_ROOT || path.resolve(here, "..");
const srcDir = path.join(pluginRoot, "src");

function resolveOnPath(exeName) {
  const pathEnv = process.env.PATH || "";
  const dirs = pathEnv.split(path.delimiter).filter(Boolean);
  const exts = process.platform === "win32" ? ["", ".exe", ".cmd", ".bat"] : [""];
  for (const dir of dirs) {
    if (process.platform === "win32" && dir.toLowerCase().includes("\\microsoft\\windowsapps")) {
      continue;
    }
    for (const ext of exts) {
      const candidate = path.join(dir, exeName.endsWith(ext) ? exeName : exeName + ext);
      if (fs.existsSync(candidate)) {
        return candidate;
      }
    }
  }
  return null;
}

function findPython() {
  const candidates = [];
  if (process.env.CLAIMPROOF_PYTHON) {
    candidates.push([process.env.CLAIMPROOF_PYTHON, []]);
  }
  const order =
    process.platform === "win32"
      ? [["python", []], ["py", ["-3"]], ["python3", []]]
      : [["python3", []], ["python", []], ["py", ["-3"]]];

  for (const [name, prefixArgs] of order) {
    const resolved = resolveOnPath(name);
    if (resolved) {
      candidates.push([resolved, prefixArgs]);
    }
  }

  for (const [cmd, prefixArgs] of candidates) {
    const probe = spawnSync(cmd, [...prefixArgs, "-c", "import sys"], {
      shell: false,
      stdio: "ignore",
      windowsHide: true,
      timeout: 3000,
    });
    if (probe.status === 0) {
      return { cmd, prefixArgs };
    }
  }
  return null;
}

const py = findPython();
if (!py) {
  process.stderr.write("ClaimProof MCP launcher error: Python 3.11+ interpreter not found.\n");
  process.exit(1);
}

const env = { ...process.env };
env.PYTHONPATH = env.PYTHONPATH ? `${srcDir}${path.delimiter}${env.PYTHONPATH}` : srcDir;

const child = spawn(
  py.cmd,
  [...py.prefixArgs, "-m", "claimproof.mcp_server", ...process.argv.slice(2)],
  {
    env,
    stdio: "inherit",
    shell: false,
    windowsHide: true,
  }
);

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    if (!child.killed) {
      child.kill(sig);
    }
  });
}

child.on("error", (err) => {
  process.stderr.write(`ClaimProof MCP launcher error: ${err.message}\n`);
  process.exit(1);
});

child.on("exit", (code, signal) => {
  if (signal) {
    process.exit(1);
  }
  process.exit(code ?? 0);
});
