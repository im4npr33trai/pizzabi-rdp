"use strict";

const DEFAULT_WORKFLOW_PATH = ".github/workflows/arch-remote.yml";

module.exports = async function selectPreviousRunnerArtifacts({ github, context, core, sourceGithub }) {
  const workflowPath = process.env.RUNNER_WORKFLOW_PATH || DEFAULT_WORKFLOW_PATH;
  const workflowId = workflowPath.split("/").pop();
  const mode = process.env.RESTORE_MODE;
  const runnerId = process.env.RUNNER_ID;
  const driveRestored = process.env.DRIVE_RESTORED === "true";
  const driveRestoreIncomplete = process.env.DRIVE_RESTORE_INCOMPLETE === "true";
  const driveRunId = Number(process.env.DRIVE_RESTORED_RUN_ID || 0);
  const currentRepository = context.repo.owner + "/" + context.repo.repo;
  const sourceRepository = process.env.SOURCE_REPOSITORY || currentRepository;
  const sourceApi = sourceRepository === currentRepository ? github : sourceGithub;
  const sourceRunIdOverride = String(process.env.RESTORE_SOURCE_RUN_ID_OVERRIDE || "").trim();

  function hasActionsApi(client) {
    return Boolean(
      client &&
        client.rest &&
        client.rest.actions &&
        typeof client.rest.actions.getWorkflowRun === "function" &&
        typeof client.rest.actions.listWorkflowRuns === "function" &&
        typeof client.rest.actions.listWorkflowRunArtifacts === "function"
    );
  }

  function isPermissionError(error) {
    return Boolean(error && (error.status === 401 || error.status === 403));
  }

  function describeSourceFailure(error) {
    const detail = error && error.message ? error.message : String(error);
    const status = error && error.status ? " (HTTP " + error.status + ")" : "";
    const tokenHint = sourceRepository === currentRepository
      ? "Verify the workflow token can read this repository."
      : "Verify SOURCE_REPO_TOKEN is valid and has Actions read access to the source repository.";
    return new Error(
      "Could not query configured source repository " + sourceRepository +
        ": " + detail + status + ". " + tokenHint +
        " Refusing to continue with an unverified restore source."
    );
  }

  if (sourceRepository !== currentRepository && !hasActionsApi(sourceApi)) {
    throw new Error(
      "A cross-repository restore source is configured, but no authenticated " +
        "source client was provided. Refusing to query the current repository " +
        "as a substitute."
    );
  }

  function clearSelection() {
    core.setOutput("candidates", "[]");
    for (const key of ["repository", "run_id", "artifact_id", "artifact_name",
      "artifact_created_at", "run_number", "run_attempt", "head_sha", "head_branch"]) {
      core.setOutput(key, "");
    }
  }

  function setCandidates(candidates) {
    const selected = candidates.slice(0, 3);
    core.setOutput("candidates", JSON.stringify(selected));
    if (selected.length) {
      const first = selected[0];
      for (const [key, value] of Object.entries({
        repository: first.repository, run_id: first.run_id, artifact_id: first.artifact_id,
        artifact_name: first.artifact_name, artifact_created_at: first.artifact_created_at,
        run_number: first.run_number, run_attempt: first.run_attempt,
        head_sha: first.head_sha, head_branch: first.head_branch
      })) core.setOutput(key, String(value || ""));
    } else clearSelection();
  }

  if (mode === "pinned" && driveRestored) {
    clearSelection();
    core.notice(driveRestoreIncomplete
      ? "Pinned mode: retaining successfully restored Drive components; artifact fallback is disabled."
      : "Google Drive snapshot is valid; keeping the restored Drive state.");
    return;
  }
  if (!["latest", "pinned", "pinned_then_latest"].includes(mode)) {
    throw new Error("Unsupported restore mode: " + mode);
  }
  if (driveRestored && !driveRestoreIncomplete) {
    clearSelection();
    core.notice("Google Drive snapshot restored completely; no artifact restore is needed.");
    return;
  }

  const repositories = [
    { name: currentRepository, api: github },
    { name: sourceRepository, api: sourceApi }
  ].filter((item, index, all) => all.findIndex(other => other.name === item.name) === index);

  const candidates = [];
  const seenArtifacts = new Set();

  async function addExplicitSourceRunOverride() {
    if (!sourceRunIdOverride) return;
    if (!/^\d+$/.test(sourceRunIdOverride)) {
      throw new Error("restore_source_run_id must be a numeric run ID.");
    }

    const [owner, repo] = sourceRepository.split("/");
    try {
      const runResponse = await sourceApi.rest.actions.getWorkflowRun({
        owner, repo, run_id: Number(sourceRunIdOverride)
      });
      const run = runResponse.data;
      if (run.path !== workflowPath ||
          run.head_branch !== String(process.env.TARGET_BRANCH || "") ||
          run.status !== "completed") {
        throw new Error(
          "Requested source run " + sourceRunIdOverride +
          " is not a completed run for the configured workflow and target branch."
        );
      }

      if (run.conclusion !== "success") {
        if (run.conclusion !== "cancelled" ||
            typeof sourceApi.rest.actions.listJobsForWorkflowRun !== "function") {
          throw new Error(
            "Requested source run " + sourceRunIdOverride +
            " is not successful; only a cancelled run with verified snapshot and upload steps is eligible."
          );
        }
        const jobsResponse = await sourceApi.rest.actions.listJobsForWorkflowRun({
          owner, repo, run_id: Number(sourceRunIdOverride), per_page: 100
        });
        const snapshotWasPublished = jobsResponse.data.jobs.some(job => {
          const steps = new Map((job.steps || []).map(step => [step.name, step.conclusion]));
          return steps.get("Create Workspace Snapshot") === "success" &&
            steps.get("Upload Workspace Artifact") === "success";
        });
        if (!snapshotWasPublished) {
          throw new Error(
            "Cancelled source run " + sourceRunIdOverride +
            " did not complete both snapshot creation and artifact upload successfully."
          );
        }
      }

      const attempt = Number(run.run_attempt || 1);
      const expectedName = "linux-remote-workspace-" + runnerId + "-" +
        sourceRunIdOverride + "-" + attempt;
      const artifactResponse = await sourceApi.rest.actions.listWorkflowRunArtifacts({
        owner, repo, run_id: Number(sourceRunIdOverride), per_page: 100
      });
      const artifact = artifactResponse.data.artifacts.find(item =>
        item.name === expectedName && item.expired !== true
      );
      if (!artifact) {
        throw new Error(
          "Requested source run " + sourceRunIdOverride +
          " has no unexpired runner artifact named " + expectedName + "."
        );
      }

      candidates.push({
        repository: sourceRepository,
        run_id: String(run.id),
        artifact_id: String(artifact.id),
        artifact_name: artifact.name,
        artifact_created_at: artifact.created_at,
        run_number: String(run.run_number),
        run_attempt: String(attempt),
        head_sha: run.head_sha || "",
        head_branch: run.head_branch || "",
        selection_reason: "explicit one-time source run override"
      });
      seenArtifacts.add(String(artifact.id));
      core.notice(
        "Using explicitly requested successful source run #" + run.run_number +
        " from " + sourceRepository + " for this dispatch."
      );
    } catch (error) {
      if (isPermissionError(error)) throw describeSourceFailure(error);
      throw new Error(
        "Could not validate requested source run " + sourceRunIdOverride +
        " in " + sourceRepository + ": " + (error.message || String(error)) +
        ". Refusing to fall back to another repository or snapshot."
      );
    }
  }

  async function addPinned() {
    if (!["pinned", "pinned_then_latest"].includes(mode)) return;
    const [owner, repo] = sourceRepository.split("/");
    const runId = Number(process.env.SOURCE_RUN_ID);
    const runNumber = Number(process.env.SOURCE_RUN_NUMBER);
    const artifactId = Number(process.env.SOURCE_ARTIFACT_ID);
    try {
      const response = await sourceApi.rest.actions.getWorkflowRun({ owner, repo, run_id: runId });
      const run = response.data;
      if (Number(run.run_number) !== runNumber ||
          run.path !== process.env.SOURCE_WORKFLOW_PATH ||
          run.status !== "completed" || run.conclusion !== "success") {
        core.warning("Pinned recovery run is not a successful completed workflow run.");
        return;
      }
      const artifacts = await sourceApi.rest.actions.listWorkflowRunArtifacts({
        owner, repo, run_id: runId, per_page: 100
      });
      const artifact = artifacts.data.artifacts.find(item =>
        String(item.id) === String(artifactId) &&
        item.name === process.env.SOURCE_ARTIFACT_NAME && item.expired !== true
      );
      if (!artifact) {
        core.warning("Pinned recovery artifact is missing or expired.");
        return;
      }
      candidates.push({
        repository: sourceRepository, run_id: String(run.id), artifact_id: String(artifact.id),
        artifact_name: artifact.name, artifact_created_at: artifact.created_at,
        run_number: String(run.run_number), run_attempt: String(run.run_attempt || 1),
        head_sha: run.head_sha || "", head_branch: run.head_branch || "",
        selection_reason: "configured pinned recovery artifact"
      });
      seenArtifacts.add(String(artifact.id));
    } catch (error) {
      if (isPermissionError(error)) throw describeSourceFailure(error);
      core.warning("Could not validate pinned recovery artifact: " + (error.message || String(error)));
    }
  }

  async function addPredecessorArtifact() {
    const predecessorRunId = String(process.env.PREDECESSOR_RUN_ID || "");
    const predecessorArtifactId = String(process.env.PREDECESSOR_ARTIFACT_ID || "");
    const predecessorArtifactName = String(process.env.PREDECESSOR_ARTIFACT_NAME || "");
    if (mode === "pinned" || !/^\d+$/.test(predecessorRunId) ||
        !/^\d+$/.test(predecessorArtifactId) || !predecessorArtifactName) return;

    const [owner, repo] = currentRepository.split("/");
    try {
      const runResponse = await github.rest.actions.getWorkflowRun({
        owner, repo, run_id: Number(predecessorRunId)
      });
      const run = runResponse.data;
      const attempt = Number(run.run_attempt || 1);
      const expectedName = "linux-remote-workspace-" + runnerId + "-" +
        predecessorRunId + "-" + attempt;
      if (run.path !== workflowPath ||
          run.head_branch !== process.env.TARGET_BRANCH ||
          predecessorArtifactName !== expectedName) {
        core.warning("Predecessor artifact metadata does not match this runner workflow/branch.");
        return;
      }
      const artifactResponse = await github.rest.actions.listWorkflowRunArtifacts({
        owner, repo, run_id: Number(predecessorRunId), per_page: 100
      });
      const artifact = artifactResponse.data.artifacts.find(item =>
        String(item.id) === predecessorArtifactId &&
        item.name === expectedName &&
        item.expired !== true
      );
      if (!artifact) {
        core.warning("The handoff predecessor artifact disappeared or expired before restore selection.");
        return;
      }
      candidates.push({
        repository: currentRepository,
        run_id: String(run.id),
        artifact_id: String(artifact.id),
        artifact_name: artifact.name,
        artifact_created_at: artifact.created_at,
        run_number: String(run.run_number),
        run_attempt: String(attempt),
        head_sha: run.head_sha || "",
        head_branch: run.head_branch || "",
        selection_reason: "predecessor artifact uploaded for handoff"
      });
      seenArtifacts.add(String(artifact.id));
      core.notice("Prioritizing uploaded predecessor artifact " + artifact.name +
        " before older completed snapshots.");
    } catch (error) {
      core.warning("Could not revalidate the uploaded predecessor artifact: " +
        (error.message || String(error)));
    }
  }

  await addExplicitSourceRunOverride();
  if (sourceRunIdOverride) {
    // A one-time explicit recovery must use only the requested run. Do not
    // silently fall back to another snapshot if its artifact cannot restore.
    if (!candidates.length) {
      throw new Error("The explicitly requested restore source produced no eligible artifact.");
    }
    setCandidates(candidates);
    core.notice("Using only the explicitly requested one-time restore source; automatic fallback is disabled for this dispatch.");
    return;
  }
  await addPinned();
  await addPredecessorArtifact();

  if (mode !== "pinned") {
    const rolling = [];
    for (const entry of repositories) {
      const [owner, repo] = entry.name.split("/");
      let runs;
      try {
        runs = await entry.api.rest.actions.listWorkflowRuns({
          owner, repo, workflow_id: workflowId,
          branch: process.env.TARGET_BRANCH, status: "completed",
          sort: "created", direction: "desc", per_page: 100
        });
      } catch (error) {
        if (entry.name === sourceRepository && entry.name !== currentRepository) {
          throw describeSourceFailure(error);
        }
        core.warning("Could not list workflow runs in " + entry.name + ": " + (error.message || String(error)));
        continue;
      }
      for (const run of runs.data.workflow_runs) {
        if (String(run.id) === String(context.runId) ||
            run.path !== workflowPath ||
            (process.env.TARGET_BRANCH && run.head_branch &&
              run.head_branch !== process.env.TARGET_BRANCH) ||
            run.status !== "completed" || run.conclusion !== "success") continue;
        if (driveRestored && (Number(run.id) < driveRunId ||
            (Number(run.id) === driveRunId && !driveRestoreIncomplete))) continue;
        const attempt = Number(run.run_attempt || 1);
        const expectedName = "linux-remote-workspace-" + runnerId + "-" + run.id + "-" + attempt;
        let artifacts;
        try {
          artifacts = await entry.api.rest.actions.listWorkflowRunArtifacts({
            owner, repo, run_id: run.id, per_page: 100
          });
        } catch (error) {
          if (entry.name === sourceRepository && entry.name !== currentRepository) {
            throw describeSourceFailure(error);
          }
          core.warning("Could not list artifacts for " + entry.name + " run #" +
            run.run_number + ": " + (error.message || String(error)));
          continue;
        }
        const artifact = artifacts.data.artifacts.find(item =>
          item.name === expectedName && item.expired !== true
        );
        if (!artifact || seenArtifacts.has(String(artifact.id))) continue;
        rolling.push({
          repository: entry.name, run_id: String(run.id), artifact_id: String(artifact.id),
          artifact_name: artifact.name, artifact_created_at: artifact.created_at,
          run_number: String(run.run_number), run_attempt: String(attempt),
          head_sha: run.head_sha || "", head_branch: run.head_branch || "",
          selection_reason: "newest successful artifact for runner " + runnerId
        });
        seenArtifacts.add(String(artifact.id));
      }
    }
    rolling.sort((a, b) =>
      Date.parse(b.artifact_created_at) - Date.parse(a.artifact_created_at) ||
      Number(b.run_id) - Number(a.run_id)
    );
    candidates.push(...rolling);
  }

  if (driveRestored && driveRestoreIncomplete) {
    // A same-run artifact is useful only to fill components omitted by Drive;
    // later successful snapshots are also valid recovery candidates.
    core.notice("Drive restore was partial; candidate artifacts will skip components already restored from the matching Drive run.");
  }

  if (mode === "pinned" && candidates.length > 1) candidates.splice(1);
  const selected = candidates.slice(0, 3);
  if (!selected.length && driveRestored && !driveRestoreIncomplete) {
    clearSelection();
    core.notice("No artifact candidate is needed; the Drive snapshot restored completely.");
    return;
  }
  if (!selected.length) {
    throw new Error("No eligible successful snapshot artifacts found for " + runnerId +
      "; refusing to start with an empty workspace.");
  }
  setCandidates(selected);
  core.notice("Selected " + selected.length + " eligible snapshot restore candidate(s): " +
    selected.map(item => item.repository + " run #" + item.run_number +
      " artifact " + item.artifact_name + " (" + item.selection_reason + ")").join("; "));
};
