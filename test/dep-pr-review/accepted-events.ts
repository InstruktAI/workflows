// Every event a workflow triggers on either reaches claude-code-action only
// where the action accepts it, or the jobs that reach the action are skipped
// for it. Which events the action accepts is decided by running its own
// parseGitHubContext (src/github/context.ts at the SHA dep-pr-review.yml
// pins) once per event, with `@actions/github` stubbed: it throws for an
// event it does not handle.
// A job reaches the action through a step that uses it or through a local
// reusable workflow that does; a job is skipped for an event when a
// top-level `&&` term of its `if` is `github.event_name != '<event>'`.
// Usage: bun run accepted-events.ts <path to context.ts> <pinned SHA> <workflow>
import { dirname, join } from "node:path";

const [contextPath, pin, workflowPath] = process.argv.slice(2);
const action = "anthropics/claude-code-action@";

// Bun.YAML reads the bare `on` key as `true`, as YAML 1.1 does.
const load = async (path: string) => Bun.YAML.parse(await Bun.file(path).text()) as any;
function triggers(w: any): string[] {
  const on = w.on ?? w[true as any];
  if (typeof on === "string") return [on];
  return Array.isArray(on) ? on : Object.keys(on ?? {});
}

// Any property of the stubbed payload exists, so the switch alone decides.
const anything: any = new Proxy(() => anything, { get: () => anything });
const github = { context: { eventName: "", payload: anything, repo: { owner: "o", repo: "r" }, actor: "a" } };
Bun.plugin({ setup: (build) => build.module("@actions/github", () => ({ exports: github, loader: "object" })) });
const { parseGitHubContext } = await import(contextPath);
function accepts(event: string): boolean {
  github.context.eventName = event;
  try {
    parseGitHubContext();
    return true;
  } catch {
    return false;
  }
}

// The action refs a job reaches, directly or through local reusable workflows.
async function refs(job: any, root: string): Promise<string[]> {
  const found = (job.steps ?? []).map((s: any) => s.uses).filter((u: any) => u?.startsWith(action));
  if (job.uses?.startsWith("./")) {
    const called = await load(join(root, job.uses));
    for (const j of Object.values<any>(called.jobs)) found.push(...(await refs(j, root)));
  }
  return found;
}
const skips = (job: any, event: string) =>
  String(job.if ?? "").split("&&").some((t) => t.trim() === `github.event_name != '${event}'`);

const workflow = await load(workflowPath);
const root = dirname(dirname(dirname(workflowPath)));
let failed = 0;
const fail = (msg: string) => (console.log(`FAIL ${msg}`), failed++);
const events = triggers(workflow).map((e) => [e, accepts(e)] as const);
for (const [e, ok] of events) console.log(`     the action ${ok ? "accepts" : "rejects"} ${e}`);

let reaching = 0;
for (const [id, job] of Object.entries<any>(workflow.jobs)) {
  const r = await refs(job, root);
  if (!r.length) continue;
  reaching++;
  for (const ref of r) if (ref.slice(action.length) !== pin) fail(`${id} uses ${ref}, not the pinned ${pin}`);
  for (const [e, ok] of events) {
    const skipped = skips(job, e);
    if (!ok && !skipped) fail(`${id} reaches the action on ${e}, which it rejects`);
    else console.log(`${skipped && ok ? "note" : "ok  "} ${id} on ${e}: ${skipped ? "skipped" : "runs"}`);
  }
}
if (!reaching) fail(`no job of ${workflowPath} reaches ${action}${pin}`);
process.exit(failed ? 1 : 0);
