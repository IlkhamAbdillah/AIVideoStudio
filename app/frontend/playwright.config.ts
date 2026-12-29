import { defineConfig } from "@playwright/test";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";

// The real server, sandbox and dashboard run with a stand-in for Claude Code,
// so these tests use no quota. Data goes to .e2e, never to the real projects.
const root = path.resolve(__dirname, "../..");
const READY = 18780;
const FRESH = 18781; // an installation where Claude Code is missing
export const KEY = "avs_browser-test-key-0123456789-abcdefghij";

function server(name: string, port: number, claude: string) {
  const home = path.join(__dirname, ".e2e", name);
  // Worker processes load this file again; only the first load may reset the data.
  if (!process.env.TEST_WORKER_INDEX) {
    rmSync(home, { recursive: true, force: true });
    mkdirSync(path.join(home, "config"), { recursive: true });
    writeFileSync(path.join(home, "config/access_key"), KEY, { mode: 0o600 });
  }
  return {
    command: `"${path.join(root, ".venv/bin/python")}" -m avs`,
    cwd: path.join(root, "app/backend"),
    url: `http://127.0.0.1:${port}/api/health`,
    reuseExistingServer: false,
    env: {
      AVS_PORT: String(port), AVS_DATA_ROOT: home, AVS_OUTPUT_DIR: path.join(home, "output"), AVS_BLENDER_BIN: "/nonexistent", AVS_CLAUDE_BIN: claude, AVS_VOICE_URL: "http://127.0.0.1:9", AVS_VOICE_CLI: "/nonexistent", AVS_FISH_AUDIO_URL: "http://127.0.0.1:9",
      FAKE_MCP: "claude.ai Fish Audio: https://api.fish.audio/mcp - ✔ Connected",
    },
  };
}

export default defineConfig({
  testDir: path.join(__dirname, "e2e"),
  outputDir: path.join(__dirname, "test-results"),
  fullyParallel: true,
  workers: 4,
  timeout: 40_000,
  expect: { timeout: 8_000 },
  use: { actionTimeout: 8_000, baseURL: `http://127.0.0.1:${READY}`, trace: "retain-on-failure", viewport: { width: 1360, height: 900 } },
  webServer: [server("ready", READY, path.join(root, "app/backend/tests/fake_bin/claude")), server("fresh", FRESH, "/nonexistent/claude")],
});
