"use strict";

const assert = require("node:assert/strict");
const select = require("../../.github/scripts/select-previous-runner-artifact.js");

const DEFAULT_WORKFLOW_PATH = ".github/workflows/arch-remote.yml";
const CURRENT_REPOSITORY = "imanpr33trai/pizzabi-rdp";
const SOURCE_REPOSITORY = "im4npr33trai/pizzabi-rdp";
const RUNNER_ID = "pizzabi-remote-01";
const PINNED_RUN_ID = 47467788256;
const PINNED_ARTIFACT_ID = 550;

function httpError(status, message) {
  const error = new Error(message || "HTTP " + status);
  error.status = status;
  return error;
}

function syntheticTime(id) {
  // Keep synthetic runs in December 2026 so ordering is not dominated by the
  // small fixture IDs or by the older pinned run.
  return new Date(
    Date.UTC(2026, 11, 10, 12, 0, 0) + (Number(id) % 100000) * 1000
  ).toISOString();
}

function makeRun({
  id,
  runNumber = id,
  path = DEFAULT_WORKFLOW_PATH,
  status = "completed",
  conclusion = "success",
  branch = "Singh",
  attempt = 1,
  createdAt = syntheticTime(id),
} = {}) {
  return {
    id: Number(id),
    run_number: runNumber,
    run_attempt: attempt,
    path,
    status,
    conclusion,
    head_branch: branch,
    head_sha: "sha-" + id,
    created_at: createdAt,
  };
}

function makeArtifact({
  id,
  runId,
  name = "linux-remote-workspace-" + RUNNER_ID + "-" + runId + "-1",
  expired = false,
  createdAt = syntheticTime(runId),
} = {}) {
  return {
    id,
    name,
    created_at: createdAt,
    expired,
  };
}

function createApi({ repository, runs = [], artifacts = {}, jobs = {}, failures = {} }) {
  const calls = [];
  const findRun = (id) => runs.find((run) => String(run.id) === String(id));
  return {
    repository,
    calls,
    rest: {
      actions: {
        async getWorkflowRun(params) {
          calls.push(["getWorkflowRun", params]);
          if (failures.getWorkflowRun) throw failures.getWorkflowRun;
          const run = findRun(params.run_id);
          if (!run) throw httpError(404, "Not Found");
          return { data: run };
        },
        async listWorkflowRuns(params) {
          calls.push(["listWorkflowRuns", params]);
          if (failures.listWorkflowRuns) throw failures.listWorkflowRuns;
          return { data: { workflow_runs: runs } };
        },
        async listWorkflowRunArtifacts(params) {
          calls.push(["listWorkflowRunArtifacts", params]);
          if (failures.listWorkflowRunArtifacts) throw failures.listWorkflowRunArtifacts;
          return { data: { artifacts: artifacts[String(params.run_id)] || [] } };
        },
        async listJobsForWorkflowRun(params) {
          calls.push(["listJobsForWorkflowRun", params]);
          if (failures.listJobsForWorkflowRun) throw failures.listJobsForWorkflowRun;
          return { data: { jobs: jobs[String(params.run_id)] || [] } };
        },
      },
    },
  };
}

function makeWorld({
  currentRuns = [130, 120, 110, 100].map((id) => makeRun({ id })),
  sourceRuns,
  currentArtifacts = {},
  sourceArtifacts,
  currentJobs = {},
  sourceJobs = {},
  currentFailures = {},
  sourceFailures = {},
} = {}) {
  const pinnedRun = makeRun({
    id: PINNED_RUN_ID,
    runNumber: 55,
    createdAt: "2026-12-05T08:11:29Z",
  });
  const defaultCurrentArtifacts = {};
  for (const run of currentRuns) {
    defaultCurrentArtifacts[String(run.id)] = [
      makeArtifact({ id: run.id * 10, runId: run.id, createdAt: run.created_at }),
    ];
  }
  const rollingSourceRuns = sourceRuns || [
    pinnedRun,
    ...[125, 115, 105, 95].map((id) => makeRun({ id })),
  ];
  const defaultSourceArtifacts = {};
  for (const run of rollingSourceRuns) {
    const id = run.id === PINNED_RUN_ID ? PINNED_ARTIFACT_ID : run.id * 10;
    defaultSourceArtifacts[String(run.id)] = [
      makeArtifact({ id, runId: run.id, createdAt: run.created_at }),
    ];
  }
  return {
    currentApi: createApi({
      repository: CURRENT_REPOSITORY,
      runs: currentRuns,
      artifacts: { ...defaultCurrentArtifacts, ...currentArtifacts },
      jobs: currentJobs,
      failures: currentFailures,
    }),
    sourceApi: createApi({
      repository: SOURCE_REPOSITORY,
      runs: rollingSourceRuns,
      artifacts: { ...defaultSourceArtifacts, ...sourceArtifacts },
      jobs: sourceJobs,
      failures: sourceFailures,
    }),
  };
}

function setEnvironment({
  mode = "latest",
  sourceRepository = SOURCE_REPOSITORY,
  runnerId = RUNNER_ID,
  targetBranch = "Singh",
  workflowPath = "",
  driveRestored = "false",
  driveRestoreIncomplete = "false",
  driveRestoredRunId = "",
  predecessorRunId = "",
  predecessorArtifactId = "",
  predecessorArtifactName = "",
  restoreSourceRunIdOverride = "",
} = {}) {
  process.env.RESTORE_MODE = mode;
  process.env.RUNNER_ID = runnerId;
  process.env.SOURCE_REPOSITORY = sourceRepository;
  process.env.SOURCE_RUN_ID = String(PINNED_RUN_ID);
  process.env.SOURCE_RUN_NUMBER = "55";
  process.env.SOURCE_ARTIFACT_ID = String(PINNED_ARTIFACT_ID);
  process.env.SOURCE_ARTIFACT_NAME =
    "linux-remote-workspace-" + RUNNER_ID + "-" + PINNED_RUN_ID + "-1";
  process.env.SOURCE_WORKFLOW_PATH = DEFAULT_WORKFLOW_PATH;
  process.env.TARGET_BRANCH = targetBranch;
  process.env.DRIVE_RESTORED = driveRestored;
  process.env.DRIVE_RESTORE_INCOMPLETE = driveRestoreIncomplete;
  process.env.DRIVE_RESTORED_RUN_ID = driveRestoredRunId;
  process.env.PREDECESSOR_RUN_ID = predecessorRunId;
  process.env.PREDECESSOR_ARTIFACT_ID = predecessorArtifactId;
  process.env.PREDECESSOR_ARTIFACT_NAME = predecessorArtifactName;
  process.env.RESTORE_SOURCE_RUN_ID_OVERRIDE = restoreSourceRunIdOverride;
  if (workflowPath) process.env.RUNNER_WORKFLOW_PATH = workflowPath;
  else delete process.env.RUNNER_WORKFLOW_PATH;
}

async function runSelector({
  world = makeWorld(),
  mode = "latest",
  sourceRepository = SOURCE_REPOSITORY,
  runnerId = RUNNER_ID,
  targetBranch = "Singh",
  workflowPath = "",
  driveRestored = "false",
  driveRestoreIncomplete = "false",
  driveRestoredRunId = "",
  predecessorRunId = "",
  predecessorArtifactId = "",
  predecessorArtifactName = "",
  restoreSourceRunIdOverride = "",
  includeSourceClient = true,
} = {}) {
  setEnvironment({
    mode,
    sourceRepository,
    runnerId,
    targetBranch,
    workflowPath,
    driveRestored,
    driveRestoreIncomplete,
    driveRestoredRunId,
    predecessorRunId,
    predecessorArtifactId,
    predecessorArtifactName,
    restoreSourceRunIdOverride,
  });
  const outputs = {};
  const notices = [];
  const warnings = [];
  const core = {
    setOutput(key, value) {
      outputs[key] = value;
    },
    notice(message) {
      notices.push(message);
    },
    warning(message) {
      warnings.push(message);
    },
  };
  let error = null;
  try {
    await select({
      github: world.currentApi,
      sourceGithub: includeSourceClient ? world.sourceApi : null,
      context: {
        repo: { owner: "imanpr33trai", repo: "pizzabi-rdp" },
        runId: 9999,
      },
      core,
    });
  } catch (caught) {
    error = caught;
  }
  return {
    outputs,
    candidates: JSON.parse(outputs.candidates || "[]"),
    notices,
    warnings,
    error,
  };
}

function expectNoError(result) {
  assert.equal(result.error, null, result.error && result.error.stack);
}

function expectError(result, pattern) {
  assert.ok(result.error, "expected the selector to fail closed");
  assert.match(result.error.message, pattern);
  assert.deepEqual(result.candidates, []);
}

(async () => {
  {
    // Same-repository restores keep the primary client and never touch the
    // secondary client, even when a separate client object was supplied.
    const world = makeWorld();
    const result = await runSelector({
      world,
      sourceRepository: CURRENT_REPOSITORY,
    });
    expectNoError(result);
    assert.equal(result.candidates.length, 3);
    assert.ok(result.candidates.every((item) => item.repository === CURRENT_REPOSITORY));
    assert.deepEqual(result.candidates.map((item) => item.run_id), ["130", "120", "110"]);
    assert.equal(world.sourceApi.calls.length, 0);
  }

  {
    // Cross-repository selection uses the secondary authenticated client for
    // the source repository and the primary client for the current repository.
    const world = makeWorld();
    const result = await runSelector({ world });
    expectNoError(result);
    assert.deepEqual(result.candidates.map((item) => item.run_id), ["130", "125", "120"]);
    assert.deepEqual(result.candidates.map((item) => item.repository), [
      CURRENT_REPOSITORY,
      SOURCE_REPOSITORY,
      CURRENT_REPOSITORY,
    ]);
    assert.ok(
      world.sourceApi.calls.some(
        ([method, params]) =>
          method === "listWorkflowRuns" &&
          params.owner === "im4npr33trai" &&
          params.repo === "pizzabi-rdp"
      ),
      "source repository must be queried through the source client"
    );
    assert.ok(
      world.currentApi.calls.every(([, params]) => params.owner === "imanpr33trai"),
      "the primary client must not be used for the source repository"
    );
    const sourceListing = world.sourceApi.calls.find(
      ([method]) => method === "listWorkflowRuns"
    );
    assert.equal(sourceListing[1].branch, "Singh");
    assert.equal(sourceListing[1].status, "completed");
    assert.equal(sourceListing[1].workflow_id, "arch-remote.yml");
    assert.equal(sourceListing[1].per_page, 100);
  }

  {
    // Pinned restore is preferred, then bounded fallback fills the remaining
    // slots with the newest eligible successful snapshots.
    const result = await runSelector({ mode: "pinned_then_latest" });
    expectNoError(result);
    assert.equal(result.candidates.length, 3);
    assert.equal(result.candidates[0].run_id, String(PINNED_RUN_ID));
    assert.equal(
      result.candidates[0].selection_reason,
      "configured pinned recovery artifact"
    );
    assert.deepEqual(
      result.candidates.slice(1).map((item) => item.run_id),
      ["130", "125"]
    );
  }

  {
    // Pinned mode is strict: exactly one verified configured artifact.
    const result = await runSelector({ mode: "pinned" });
    expectNoError(result);
    assert.equal(result.candidates.length, 1);
    assert.equal(result.candidates[0].run_id, String(PINNED_RUN_ID));
    assert.equal(result.candidates[0].artifact_id, String(PINNED_ARTIFACT_ID));
  }

  {
    // Missing pinned artifact falls back only when the mode permits it.
    const world = makeWorld({ sourceArtifacts: { [PINNED_RUN_ID]: [] } });
    const fallback = await runSelector({ world, mode: "pinned_then_latest" });
    expectNoError(fallback);
    assert.deepEqual(
      fallback.candidates.map((item) => item.run_id),
      ["130", "125", "120"]
    );
    assert.ok(
      fallback.warnings.some((message) => message.includes("Pinned recovery artifact")),
      "missing pinned artifact must be reported"
    );

    const strictWorld = makeWorld({ sourceArtifacts: { [PINNED_RUN_ID]: [] } });
    const strict = await runSelector({ world: strictWorld, mode: "pinned" });
    expectError(strict, /No eligible successful snapshot artifacts/);
  }

  {
    // Expired pinned artifacts are never selected.
    const world = makeWorld({
      sourceArtifacts: {
        [PINNED_RUN_ID]: [
          makeArtifact({
            id: PINNED_ARTIFACT_ID,
            runId: PINNED_RUN_ID,
            expired: true,
          }),
        ],
      },
    });
    const result = await runSelector({ world, mode: "pinned" });
    expectError(result, /No eligible successful snapshot artifacts/);
  }

  {
    // A configured source token that cannot read the source repository fails
    // closed. It must not be silently replaced by a same-repository result.
    const world = makeWorld({
      sourceFailures: { listWorkflowRuns: httpError(403, "Resource not accessible") },
    });
    const result = await runSelector({ world });
    expectError(result, /configured source repository/);
    assert.match(result.error.message, /SOURCE_REPO_TOKEN/);
    assert.doesNotMatch(result.error.message, /No eligible successful/);
  }

  {
    // Authentication failures while validating a pinned artifact also fail
    // closed instead of falling back to the current repository.
    const world = makeWorld({
      sourceFailures: { getWorkflowRun: httpError(401, "Bad credentials") },
    });
    const result = await runSelector({ world, mode: "pinned_then_latest" });
    expectError(result, /configured source repository/);
    assert.match(result.error.message, /401/);
  }

  {
    // A caller that forgets to provide the secondary client cannot
    // accidentally query the source repository with the primary client.
    const world = makeWorld();
    const result = await runSelector({ world, includeSourceClient: false });
    expectError(result, /authenticated source client/);
  }

  {
    // Unreachable or incorrectly named source repositories fail explicitly.
    const world = makeWorld({
      sourceFailures: { listWorkflowRuns: httpError(404, "Not Found") },
    });
    const result = await runSelector({ world });
    expectError(result, /configured source repository/);
    assert.match(result.error.message, /404/);
  }

  {
    // Wrong workflow paths are never eligible.
    const wrongPath = ".github/workflows/arch-remote-canary.yml";
    const world = makeWorld({
      currentRuns: [130, 120].map((id) => makeRun({ id, path: wrongPath })),
      sourceRuns: [125, 115].map((id) => makeRun({ id, path: wrongPath })),
    });
    const result = await runSelector({ world });
    expectError(result, /No eligible successful snapshot artifacts/);
  }

  {
    // Wrong runner IDs and artifact names are never eligible.
    const world = makeWorld({
      currentRuns: [130].map((id) => makeRun({ id })),
      sourceRuns: [125].map((id) => makeRun({ id })),
      currentArtifacts: {
        130: [makeArtifact({ id: 1300, runId: 130, name: "linux-remote-workspace-other-runner-130-1" })],
      },
      sourceArtifacts: {
        125: [makeArtifact({ id: 1250, runId: 125, name: "linux-remote-workspace-other-runner-125-1" })],
      },
    });
    const wrongRunner = await runSelector({ world });
    expectError(wrongRunner, /No eligible successful snapshot artifacts/);

    const wrongArtifactWorld = makeWorld({
      currentRuns: [130].map((id) => makeRun({ id })),
      sourceRuns: [125].map((id) => makeRun({ id })),
      currentArtifacts: {
        130: [makeArtifact({ id: 1300, runId: 130, name: "wrong-artifact-name" })],
      },
      sourceArtifacts: {
        125: [makeArtifact({ id: 1250, runId: 125, name: "wrong-artifact-name" })],
      },
    });
    const wrongName = await runSelector({ world: wrongArtifactWorld });
    expectError(wrongName, /No eligible successful snapshot artifacts/);
  }

  {
    // Runs that are not completed successful runs are not candidates.
    const world = makeWorld({
      currentRuns: [
        makeRun({ id: 130, conclusion: "failure" }),
        makeRun({ id: 120, status: "in_progress", conclusion: null }),
      ],
      sourceRuns: [
        makeRun({ id: 125, conclusion: "cancelled" }),
        makeRun({ id: 115, status: "queued", conclusion: null }),
      ],
    });
    const result = await runSelector({ world });
    expectError(result, /No eligible successful snapshot artifacts/);
  }

  {
    // Incorrect pinned run metadata is rejected rather than trusted.
    const world = makeWorld({
      sourceRuns: [
        makeRun({
          id: PINNED_RUN_ID,
          runNumber: 55,
          path: ".github/workflows/wrong.yml",
          createdAt: "2026-12-05T08:11:29Z",
        }),
        ...[130, 120].map((id) => makeRun({ id })),
      ],
    });
    const strict = await runSelector({ world, mode: "pinned" });
    expectError(strict, /No eligible successful snapshot artifacts/);
    const fallbackWorld = makeWorld({
      sourceRuns: [
        makeRun({
          id: PINNED_RUN_ID,
          runNumber: 55,
          path: ".github/workflows/wrong.yml",
          createdAt: "2026-12-05T08:11:29Z",
        }),
        ...[130, 120].map((id) => makeRun({ id })),
      ],
    });
    const fallback = await runSelector({ world: fallbackWorld, mode: "pinned_then_latest" });
    expectNoError(fallback);
    assert.deepEqual(
      fallback.candidates.slice(0, 2).map((item) => item.run_id),
      ["130", "120"]
    );
  }

  {
    // A completely restored Drive snapshot short-circuits artifact selection.
    const world = makeWorld();
    const result = await runSelector({
      world,
      driveRestored: "true",
      driveRestoreIncomplete: "false",
    });
    expectNoError(result);
    assert.deepEqual(result.candidates, []);
    assert.equal(world.currentApi.calls.length, 0);
    assert.equal(world.sourceApi.calls.length, 0);
  }

  {
    // Predecessor artifacts keep priority without duplicating the same
    // artifact later in the rolling candidate list.
    const world = makeWorld();
    world.currentApi.rest.actions.listWorkflowRunArtifacts = (params) => {
      world.currentApi.calls.push(["listWorkflowRunArtifacts", params]);
      if (String(params.run_id) === "130") {
        return Promise.resolve({
          data: {
            artifacts: [
              makeArtifact({
                id: 1300,
                runId: 130,
                name: "linux-remote-workspace-" + RUNNER_ID + "-130-1",
              }),
            ],
          },
        });
      }
      return Promise.resolve({
        data: {
          artifacts: [
            makeArtifact({ id: Number(params.run_id) * 10, runId: params.run_id }),
          ],
        },
      });
    };
    const result = await runSelector({
      world,
      predecessorRunId: "130",
      predecessorArtifactId: "1300",
      predecessorArtifactName: "linux-remote-workspace-" + RUNNER_ID + "-130-1",
    });
    expectNoError(result);
    assert.equal(result.candidates[0].run_id, "130");
    assert.equal(
      result.candidates[0].selection_reason,
      "predecessor artifact uploaded for handoff"
    );
    assert.deepEqual(
      result.candidates.slice(1).map((item) => item.run_id),
      ["125", "120"]
    );
  }


  {
    // A one-time source run override must select the exact successful artifact
    // from the configured secondary repository ahead of newer local candidates.
    const sourceRun = makeRun({
      id: 48519548145,
      runNumber: 79,
      createdAt: "2026-12-10T15:45:05Z",
    });
    const expectedName =
      "linux-remote-workspace-" + RUNNER_ID + "-48519548145-1";
    const world = makeWorld({
      currentRuns: [makeRun({ id: 130 })],
      sourceRuns: [sourceRun],
      sourceArtifacts: {
        "48519548145": [makeArtifact({
          id: 16421754152,
          runId: 48519548145,
          name: expectedName,
          createdAt: "2026-12-10T15:45:05Z",
        })],
      },
    });
    const result = await runSelector({
      world,
      restoreSourceRunIdOverride: "48519548145",
    });
    expectNoError(result);
    assert.equal(result.candidates[0].repository, SOURCE_REPOSITORY);
    assert.equal(result.candidates[0].run_id, "48519548145");
    assert.equal(result.candidates[0].artifact_id, "16421754152");
    assert.equal(result.candidates[0].artifact_name, expectedName);
    assert.equal(
      result.candidates[0].selection_reason,
      "explicit one-time source run override"
    );
    assert.ok(
      world.sourceApi.calls.some(([method, params]) =>
        method === "getWorkflowRun" && params.run_id === 48519548145
      )
    );
  }

  {
    // A cancelled explicit source is eligible only when both publication steps
    // succeeded; the explicit one-time override must not add fallback snapshots.
    const cancelledRun = makeRun({
      id: 48519548145,
      runNumber: 79,
      conclusion: "cancelled",
    });
    const world = makeWorld({
      currentRuns: [makeRun({ id: 130 })],
      sourceRuns: [cancelledRun],
      sourceArtifacts: {
        "48519548145": [makeArtifact({ id: 16421754152, runId: 48519548145 })],
      },
      sourceJobs: {
        "48519548145": [{ steps: [
          { name: "Create Workspace Snapshot", conclusion: "success" },
          { name: "Upload Workspace Artifact", conclusion: "success" },
        ] }],
      },
    });
    const result = await runSelector({
      world,
      restoreSourceRunIdOverride: "48519548145",
    });
    expectNoError(result);
    assert.deepEqual(result.candidates.map((item) => item.run_id), ["48519548145"]);
    assert.ok(world.sourceApi.calls.some(([method]) => method === "listJobsForWorkflowRun"));

    const unsafeWorld = makeWorld({
      currentRuns: [makeRun({ id: 130 })],
      sourceRuns: [cancelledRun],
      sourceArtifacts: {
        "48519548145": [makeArtifact({ id: 16421754152, runId: 48519548145 })],
      },
      sourceJobs: {
        "48519548145": [{ steps: [
          { name: "Create Workspace Snapshot", conclusion: "success" },
          { name: "Upload Workspace Artifact", conclusion: "skipped" },
        ] }],
      },
    });
    const unsafe = await runSelector({
      world: unsafeWorld,
      restoreSourceRunIdOverride: "48519548145",
    });
    expectError(unsafe, /did not complete both snapshot creation and artifact upload/);
  }

  process.stdout.write("Artifact selector regression tests passed.\n");
})().catch((error) => {
  process.stderr.write(String(error.stack || error) + "\n");
  process.exitCode = 1;
});
