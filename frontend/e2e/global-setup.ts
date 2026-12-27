import { execSync } from "node:child_process";
import path from "node:path";

/** Generate the synthetic data rooms the tests upload (never real files). */
export default function globalSetup() {
  const root = path.resolve(import.meta.dirname, "../..");
  execSync("uv run python -m tests.fixtures.generate --out .localdata/e2e-fixtures --seed 1", { cwd: root, stdio: "inherit" });
}
