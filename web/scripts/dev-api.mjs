// npm run dev:api → the FastAPI server (web/backend) on http://127.0.0.1:8000, reloaded on change.
// npm run dev:api:demo → same, with SAWTI_TTS_MOCK=1 (short silent test audio, flagged as such).
// npm run test:api → the Python tests (pytest).
// Uses web/backend/.venv when it exists (python -m venv backend/.venv && pip install -r backend/requirements-dev.txt).
import { existsSync } from "node:fs";
import { join } from "node:path";
import { spawn } from "node:child_process";

const web = join(import.meta.dirname, "..");
const backend = join(web, "backend");
const venv = process.platform === "win32" ? join(backend, ".venv", "Scripts", "python.exe") : join(backend, ".venv", "bin", "python");
const python = existsSync(venv) ? venv : process.platform === "win32" ? "python" : "python3";
const args = process.argv.includes("--test")
  ? ["-m", "pytest", "-q"]
  : ["-m", "uvicorn", "sawti_api.main:app", "--host", "127.0.0.1", "--port", "8000", "--reload", "--reload-dir", "sawti_api"];
const env = { ...process.env, ...(process.argv.includes("--demo") ? { SAWTI_TTS_MOCK: "1" } : {}) };

const child = spawn(python, args, { cwd: backend, env, stdio: "inherit" });
child.on("exit", (code) => process.exit(code ?? 0));
child.on("error", (err) => {
  console.error(`[sawti] Python introuvable (${err.message}). Installez Python 3.12+, puis : python -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements-dev.txt`);
  process.exit(1);
});
