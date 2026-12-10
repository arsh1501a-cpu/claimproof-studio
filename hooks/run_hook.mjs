import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const pluginRoot = process.env.CLAUDE_PLUGIN_ROOT || path.resolve(here, "..");
const srcDir = path.join(pluginRoot, "src");
const hookScript = path.join(pluginRoot, "hooks", "verify_guard.py");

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

const chunks = [];
process.stdin.on("data", (chunk) => {
  chunks.push(chunk);
});

process.stdin.on("end", () => {
  const stdinBuf = Buffer.concat(chunks);
  const py = findPython();
  if (!py) {
    process.stdout.write(JSON.stringify({ continue: true }) + "\n");
    process.exit(0);
  }

  const env = { ...process.env };
  env.PYTHONPATH = env.PYTHONPATH ? `${srcDir}${path.delimiter}${env.PYTHONPATH}` : srcDir;

  const result = spawnSync(
    py.cmd,
    [...py.prefixArgs, hookScript, ...process.argv.slice(2)],
    {
      env,
      input: stdinBuf,
      stdio: ["pipe", "pipe", "pipe"],
      shell: false,
      windowsHide: true,
      timeout: 12000,
    }
  );

  if (result.error || result.status === null) {
    process.stdout.write(JSON.stringify({ continue: true }) + "\n");
    process.exit(0);
  }
  if (result.stdout && result.stdout.length > 0) {
    process.stdout.write(result.stdout);
  }
  if (result.stderr && result.stderr.length > 0) {
    process.stderr.write(result.stderr);
  }
  process.exit(result.status);
});

process.stdin.resume();
