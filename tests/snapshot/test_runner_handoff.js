"use strict";
const assert = require("node:assert/strict");
const { guardRunnerSession, waitForPredecessor } = require("../../.github/scripts/runner-handoff");
const { dispatchNextRunner } = require("../../.github/scripts/dispatch-next-runner");

const context = { repo: { owner: "owner", repo: "repo" }, ref: "refs/heads/Singh", runId: 900 };
const artifact = { id: 777, name: "linux-remote-workspace-pizzabi-remote-01-123-1", expired: false };
function githubFor(run, artifacts = []) {
  return { rest: { actions: {
    getWorkflowRun: async () => ({ data: run }),
    listWorkflowRunArtifacts: async () => ({ data: { artifacts } }),
    listJobsForWorkflowRun: async () => ({ data: { jobs: [{ steps: [
      { name: "Maintain Remote Linux Session", completed_at: "2026-12-07T10:00:00Z" },
    ] }] } }),
    listWorkflowRuns: async () => ({ data: { workflow_runs: [] } }),
  } } };
}
async function testGateOutcomes() {
  let output = {};
  const core = { setOutput: (k,v) => { output[k] = v; }, notice() {}, warning() {}, info() {} };
  const success = await waitForPredecessor({
    github: githubFor({ id: 123, status: "in_progress", conclusion: null, path: ".github/workflows/arch-remote.yml", head_branch: "Singh" }, [artifact]),
    context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
    waitCapSeconds: 5, now: () => 1000, sleep: async () => {},
  });
  assert.equal(success.proceed, true);
  assert.equal(success.reason, "predecessor_snapshot_uploaded");
  assert.equal(output.artifact_id, "777");
  assert.equal(output.predecessor_session_ended_at, "2026-12-07T10:00:00Z");

  const completedSuccess = await waitForPredecessor({
    github: githubFor({
      id: 123, status: "completed", conclusion: "success",
      path: ".github/workflows/arch-remote.yml", head_branch: "Singh",
    }, [artifact]),
    context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
    waitCapSeconds: 5, now: () => 1500, sleep: async () => {},
  });
  assert.equal(completedSuccess.proceed, true);
  assert.equal(completedSuccess.reason, "predecessor_snapshot_uploaded");

  const successfulWithoutArtifact = await waitForPredecessor({
    github: githubFor({
      id: 123, status: "completed", conclusion: "success",
      path: ".github/workflows/arch-remote.yml", head_branch: "Singh",
    }),
    context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
    waitCapSeconds: 5, now: () => 1750, sleep: async () => {},
  });
  assert.equal(successfulWithoutArtifact.proceed, true);
  assert.equal(successfulWithoutArtifact.reason, "predecessor_completed_without_snapshot_fallback");

  const failed = await waitForPredecessor({
    github: githubFor({ id: 123, status: "completed", conclusion: "failure", path: ".github/workflows/arch-remote.yml", head_branch: "Singh" }),
    context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
    waitCapSeconds: 5, now: () => 2000, sleep: async () => {},
  });
  assert.equal(failed.proceed, true);
  assert.equal(failed.reason, "predecessor_failed_without_snapshot_fallback");

  output = {};
  const cancelled = await waitForPredecessor({
    github: githubFor({ id: 123, status: "completed", conclusion: "cancelled", path: ".github/workflows/arch-remote.yml", head_branch: "Singh" }, [artifact]),
    context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
    waitCapSeconds: 5, now: () => 3000, sleep: async () => {},
  });
  assert.equal(cancelled.proceed, false);
  assert.equal(cancelled.reason, "predecessor_cancelled");
  assert.equal(output.proceed, "false");

  let clock = 0;
  let noOpSummary = "";
  const timeoutCore = {
    setOutput: (k,v) => { output[k] = v; },
    warning() {},
    notice(message) { noOpSummary += message; },
    summary: {
      addHeading(value) { noOpSummary += value + "\\n"; return this; },
      addRaw(value) { noOpSummary += value; return this; },
      addEOL() { return this; },
      async write() {},
    },
  };
  const timedOut = await waitForPredecessor({
    github: githubFor({ id: 123, status: "in_progress", conclusion: null, path: ".github/workflows/arch-remote.yml", head_branch: "Singh" }),
    context, core: timeoutCore, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
    waitCapSeconds: 2, pollSeconds: 1,
    now: () => clock, sleep: async (ms) => { clock += ms; },
  });
  assert.equal(timedOut.proceed, false);
  assert.equal(timedOut.reason, "predecessor_wait_timeout");
  assert.equal(output.proceed, "false");
  assert.match(noOpSummary, /HANDOFF NOT STARTED/);
  assert.match(noOpSummary, /No restore, session services, or snapshot ran/);
  assert.match(noOpSummary, /manual arch-remote\\.yml dispatch/);
}
async function testConcurrencyGuard() {
  let output = {};
  const core = { setOutput: (k,v) => { output[k] = v; }, notice() {}, warning() {} };
  const active = (id) => ({ id, run_number: id, status: "in_progress",
    path: ".github/workflows/arch-remote.yml" });
  const api = githubFor({});
  api.rest.actions.listWorkflowRuns = async () => ({ data: { workflow_runs: [active(101)] } });
  const manual = await guardRunnerSession({ github: api, context, core, runnerId: "pizzabi-remote-01" });
  assert.equal(manual.allowed, false);
  api.rest.actions.listWorkflowRuns = async () => ({
    data: { workflow_runs: [{
      id: 102, status: "completed", path: ".github/workflows/arch-remote.yml",
      display_title: "Pizzabi handoff from 123",
    }] },
  });
  const duplicate = await guardRunnerSession({
    github: api, context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
  });
  assert.equal(duplicate.allowed, false);
  assert.equal(duplicate.reason, "successor_already_registered");
  api.rest.actions.listWorkflowRuns = async () => ({ data: { workflow_runs: [
    { id: 103, status: "completed", path: ".github/workflows/unrelated.yml",
      run_name: "Pizzabi handoff from 123" },
    active(123),
  ] } });
  const child = await guardRunnerSession({
    github: api, context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
  });
  assert.equal(child.allowed, true);
  api.rest.actions.listWorkflowRuns = async () => ({ data: { workflow_runs: [active(123), active(124)] } });
  const third = await guardRunnerSession({
    github: api, context, core, runnerId: "pizzabi-remote-01", predecessorRunId: "123",
  });
  assert.equal(third.allowed, false);
}
async function testDispatchIdempotency() {
  const marker = "Pizzabi handoff from 123";
  let posts = 0;
  let successorVisible = false;
  const createFetch = async (_url, options = {}) => {
    if (options.method === "POST") {
      posts += 1;
      const input = JSON.parse(options.body).inputs;
      assert.equal(input.predecessor_run_id, "123");
      assert.equal(input.continue_runner, "true");
      successorVisible = true;
      return { ok: true, status: 204 };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        workflow_runs: successorVisible
          ? [{ id: 456, display_title: marker }]
          : [],
      }),
    };
  };

  const first = await dispatchNextRunner({
    fetchImpl: createFetch, token: "test", owner: "owner", repo: "repo",
    branch: "Singh", parentRunId: "123", continueRunner: true,
  });
  assert.equal(first.dispatched, true);
  assert.equal(posts, 1);

  const second = await dispatchNextRunner({
    fetchImpl: createFetch, token: "test", owner: "owner", repo: "repo",
    branch: "Singh", parentRunId: "123", continueRunner: true,
  });
  assert.equal(second.dispatched, false);
  assert.equal(second.reason, "successor_already_exists");
  assert.equal(posts, 1);

  const disabled = await dispatchNextRunner({
    fetchImpl: createFetch, token: "test", owner: "owner", repo: "repo",
    branch: "Singh", parentRunId: "123", continueRunner: false,
  });
  assert.equal(disabled.dispatched, false);
  assert.equal(disabled.reason, "continue_runner_disabled");
  assert.equal(posts, 1);
}
(async () => {
  await testGateOutcomes();
  await testConcurrencyGuard();
  await testDispatchIdempotency();
  console.log("Runner handoff unit tests passed.");
})().catch((error) => { console.error(error); process.exitCode = 1; });
