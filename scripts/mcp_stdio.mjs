import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const pluginRoot = process.env.CLAUDE_PLUGIN_ROOT || path.resolve(here, "..");
const srcDir = path.join(pluginRoot, "src");

function resolveAllOnPath(exeName) {
  const pathEnv = process.env.PATH || "";
  const dirs = pathEnv.split(path.delimiter).filter(Boolean);
  const exts = process.platform === "win32" ? [".exe", ".cmd", ".bat", ""] : [""];
  const matches = [];
  for (const dir of dirs) {
    if (process.platform === "win32" && dir.toLowerCase().includes("windowsapps")) {
      continue;
    }
    for (const ext of exts) {
      const candidate = path.join(dir, exeName.endsWith(ext) ? exeName : exeName + ext);
      try {
        if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
          matches.push(candidate);
          break;
        }
      } catch {
        // Skip unreadable PATH entries
      }
    }
  }
  return matches;
}

function isWorkingPython(cmd, prefixArgs) {
  const probe = spawnSync(cmd, [...prefixArgs, "-c", "import sys"], {
    shell: false,
    stdio: "ignore",
    windowsHide: true,
    timeout: 4000,
  });
  return probe.status === 0;
}

function findPython() {
  if (process.env.CLAIMPROOF_PYTHON && isWorkingPython(process.env.CLAIMPROOF_PYTHON, [])) {
    return { cmd: process.env.CLAIMPROOF_PYTHON, prefixArgs: [] };
  }
  const order =
    process.platform === "win32"
      ? [["python", []], ["py", ["-3"]], ["python3", []]]
      : [["python3", []], ["python", []], ["py", ["-3"]]];

  for (const [name, prefixArgs] of order) {
    for (const candidate of resolveAllOnPath(name)) {
      if (isWorkingPython(candidate, prefixArgs)) {
        return { cmd: candidate, prefixArgs };
      }
    }
  }
  return null;
}

const bufferedChunks = [];
let stdinEnded = false;
let child = null;

process.stdin.on("data", (chunk) => {
  if (child && child.stdin && !child.stdin.destroyed) {
    child.stdin.write(chunk);
  } else {
    bufferedChunks.push(chunk);
  }
});

process.stdin.on("end", () => {
  stdinEnded = true;
  if (child && child.stdin && !child.stdin.destroyed) {
    child.stdin.end();
  }
});

const py = findPython();
if (!py) {
  process.stderr.write("ClaimProof MCP launcher error: Python 3.11+ interpreter not found.\n");
  process.exit(1);
}

const env = { ...process.env };
env.PYTHONPATH = env.PYTHONPATH ? `${srcDir}${path.delimiter}${env.PYTHONPATH}` : srcDir;

child = spawn(
  py.cmd,
  [...py.prefixArgs, "-m", "claimproof.mcp_server", ...process.argv.slice(2)],
  {
    env,
    stdio: ["pipe", "pipe", "pipe"],
    shell: false,
    windowsHide: true,
  }
);

if (child.stdout) {
  child.stdout.pipe(process.stdout);
}
if (child.stderr) {
  child.stderr.pipe(process.stderr);
}
if (child.stdin) {
  for (const chunk of bufferedChunks) {
    child.stdin.write(chunk);
  }
  bufferedChunks.length = 0;
  if (stdinEnded) {
    child.stdin.end();
  }
}

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    if (child && !child.killed) {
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
