// Author: benoitmarsot

// Builds the QA results grid from Playwright's JSON report. Deterministic: no AI, no network.
//   node scripts/build-grid.mjs [path/to/results.json]
// Writes results/RESULTS.md, results/results.csv, appends results/history.csv and archives the
// raw reports under results/runs/<run-id>/. Exits 1 when any test failed.
import { execSync } from "node:child_process";
import { appendFileSync, copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const results = join(root, "results");
const source = process.argv[2] ?? join(results, "latest", "results.json");
const report = JSON.parse(readFileSync(source, "utf8"));

const AREAS = {
  AUTH: "Authentication & session", NAV: "Navigation", HH: "Households", ACC: "Accounts", SLV: "Sleeves",
  SEC: "Securities catalog", LED: "Ledger", MOD: "Target models", ASG: "Model assignments",
  RST: "Buy restrictions", DRF: "Valuation & drift", RBL: "Rebalance preview", ORD: "Paper orders",
  AI: "Assistant", API: "API contracts", MCP: "External MCP",
};
const STATUS = { expected: "PASS", unexpected: "FAIL", flaky: "FLAKY", skipped: "SKIP" };

const started = new Date(report.stats.startTime);
const runId = process.env.QA_RUN_ID ?? started.toISOString().replace(/[-:]/g, "").replace(/\..+/, "").replace("T", "-");

const rows = [];
(function walk(suite, file) {
  for (const spec of suite.specs ?? []) {
    const match = spec.title.match(/^(TC-([A-Z]+)-\d+)\s+(.*)$/);
    if (!match) continue;
    const test = spec.tests[0];
    const last = test.results.at(-1) ?? {};
    const skip = test.annotations.find((a) => a.type === "skip");
    const error = (last.error?.message ?? "").replace(/\u001b\[[0-9;]*m/g, "").split("\n").find((l) => l.trim()) ?? "";
    rows.push({
      id: match[1], area: AREAS[match[2]] ?? match[2], title: match[3].replace(/\s*@\w+/g, "").trim(),
      smoke: (spec.tags ?? []).includes("smoke") || (spec.tags ?? []).includes("@smoke"),
      status: STATUS[test.status] ?? test.status.toUpperCase(), duration: last.duration ?? 0,
      file: spec.file ?? file, note: test.status === "skipped" ? skip?.description ?? "" : error,
    });
  }
  for (const child of suite.suites ?? []) walk(child, child.file ?? file);
})({ suites: report.suites }, "");
const ORDER = Object.keys(AREAS);
const byId = (a, b) => {
  const [, pa, na] = a.split("-"), [, pb, nb] = b.split("-");
  return (ORDER.indexOf(pa) - ORDER.indexOf(pb)) || Number(na) - Number(nb);
};
rows.sort((a, b) => byId(a.id, b.id));

const count = (status) => rows.filter((r) => r.status === status).length;
const totals = { PASS: count("PASS"), FAIL: count("FAIL"), FLAKY: count("FLAKY"), SKIP: count("SKIP") };
const sh = (cmd) => { try { return execSync(cmd, { cwd: root, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim(); } catch { return ""; } };
const env = {
  run_id: runId, started_at: report.stats.startTime, duration_ms: Math.round(report.stats.duration),
  git_commit: sh("git rev-parse --short HEAD"), git_dirty: sh("git status --porcelain -- ..") !== "",
  web_url: process.env.QA_WEB_URL ?? "http://localhost:5173", api_url: process.env.QA_API_URL ?? "http://127.0.0.1:8000",
  playwright: report.config.version, node: process.version,
  live_ai: process.env.QA_LIVE_AI === "1", mcp_url: process.env.QA_MCP_URL ?? null, totals,
};

const csv = (values) => values.map((v) => /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v)).join(",");
const csvText = [csv(["run_id", "id", "area", "title", "smoke", "status", "duration_ms", "file", "note"]),
  ...rows.map((r) => csv([runId, r.id, r.area, r.title, r.smoke ? "yes" : "", r.status, r.duration, r.file, r.note]))].join("\n") + "\n";

const runDir = join(results, "runs", runId);
mkdirSync(runDir, { recursive: true });
writeFileSync(join(runDir, "results.csv"), csvText);
writeFileSync(join(runDir, "environment.json"), JSON.stringify(env, null, 2) + "\n");
copyFileSync(source, join(runDir, "results.json"));
const junit = join(dirname(source), "junit.xml");
if (existsSync(junit)) copyFileSync(junit, join(runDir, "junit.xml"));
writeFileSync(join(results, "results.csv"), csvText);

const historyFile = join(results, "history.csv");
if (!existsSync(historyFile)) writeFileSync(historyFile, csv(["run_id", "git_commit", "id", "status", "duration_ms"]) + "\n");
const history = readFileSync(historyFile, "utf8").split("\n").slice(1).filter(Boolean).map((line) => line.split(","));
if (!history.some(([run]) => run === runId)) {
  appendFileSync(historyFile, rows.map((r) => csv([runId, env.git_commit, r.id, r.status, r.duration])).join("\n") + "\n");
  history.push(...rows.map((r) => [runId, env.git_commit, r.id, r.status, String(r.duration)]));
}

const icon = { PASS: "✅ PASS", FAIL: "❌ FAIL", FLAKY: "⚠️ FLAKY", SKIP: "⏭️ SKIP" };
const cell = (text) => String(text).replace(/\|/g, "\\|").slice(0, 160);
const runs = [...new Set(history.map(([run]) => run))].slice(-10);
const byRun = new Map(history.map(([run, , id, status]) => [`${run}|${id}`, status]));
const ids = [...new Set([...rows.map((r) => r.id), ...history.map(([, , id]) => id)])].sort(byId);
const areas = Object.values(AREAS).filter((area) => rows.some((r) => r.area === area));

const md = [
  "# BRSMA QA results",
  "",
  "Generated by `npm run report` (scripts/build-grid.mjs) from the Playwright JSON report. Do not edit by hand.",
  "",
  `- **Run:** \`${runId}\` · started ${env.started_at} · ${(env.duration_ms / 1000).toFixed(1)} s`,
  `- **Build:** commit \`${env.git_commit}\`${env.git_dirty ? " (with uncommitted changes)" : ""} · Playwright ${env.playwright} · Node ${env.node}`,
  `- **Target:** UI ${env.web_url} · API ${env.api_url} · live AI ${env.live_ai ? "on" : "off"} · MCP ${env.mcp_url ?? "not configured"}`,
  `- **Totals:** ${rows.length} cases · ${totals.PASS} passed · ${totals.FAIL} failed · ${totals.FLAKY} flaky · ${totals.SKIP} skipped`,
  `- **Raw reports:** [runs/${runId}/](runs/${runId}/) (JSON, JUnit, CSV, environment) · HTML report: \`npm run show-report\``,
  "",
  "## Summary by area",
  "",
  "| Area | Cases | Pass | Fail | Skip |",
  "|---|---:|---:|---:|---:|",
  ...areas.map((area) => {
    const items = rows.filter((r) => r.area === area);
    const n = (s) => items.filter((r) => r.status === s).length;
    return `| ${area} | ${items.length} | ${n("PASS")} | ${n("FAIL") + n("FLAKY")} | ${n("SKIP")} |`;
  }),
  "",
  "## Latest run",
  "",
  "| ID | Area | Test case | Smoke | Result | Time (s) | Notes |",
  "|---|---|---|:-:|---|---:|---|",
  ...rows.map((r) => `| ${r.id} | ${r.area} | ${cell(r.title)} | ${r.smoke ? "●" : ""} | ${icon[r.status] ?? r.status} | ${(r.duration / 1000).toFixed(1)} | ${cell(r.note)} |`),
  "",
  `## History (last ${runs.length} run${runs.length === 1 ? "" : "s"})`,
  "",
  `| ID | ${runs.map((run) => `\`${run}\``).join(" | ")} |`,
  `|---|${runs.map(() => ":-:").join("|")}|`,
  ...ids.map((id) => `| ${id} | ${runs.map((run) => ({ PASS: "✅", FAIL: "❌", FLAKY: "⚠️", SKIP: "⏭️" })[byRun.get(`${run}|${id}`)] ?? "—").join(" | ")} |`),
  "",
  "Legend: ✅ pass · ❌ fail · ⚠️ flaky (passed on retry) · ⏭️ skipped (reason in Notes) · — not in that run.",
  "",
].join("\n");
writeFileSync(join(results, "RESULTS.md"), md);

console.log(`QA grid: ${rows.length} cases, ${totals.PASS} pass, ${totals.FAIL} fail, ${totals.FLAKY} flaky, ${totals.SKIP} skip -> results/RESULTS.md`);
process.exit(totals.FAIL > 0 ? 1 : 0);
