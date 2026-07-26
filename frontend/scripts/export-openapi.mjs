import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import process from "node:process";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repositoryRoot = resolve(frontendRoot, "..");
const candidates =
  process.platform === "win32"
    ? [join(repositoryRoot, ".venv", "Scripts", "python.exe"), "py"]
    : [join(repositoryRoot, ".venv", "bin", "python"), "python3"];
const python = candidates.find(
  (candidate) => candidate === "py" || candidate === "python3" || existsSync(candidate),
);

if (!python) {
  throw new Error("No repository Python environment or python3 executable was found.");
}

const result = spawnSync(
  python,
  [
    join(repositoryRoot, "scripts", "export_openapi.py"),
    "--output",
    join(frontendRoot, "openapi.json"),
    "--typescript-output",
    join(frontendRoot, "src", "api", "schema.generated.ts"),
  ],
  { cwd: repositoryRoot, encoding: "utf8", stdio: "inherit" },
);

if (result.error) {
  throw result.error;
}
if (result.status !== 0) {
  process.exit(result.status ?? 1);
}
