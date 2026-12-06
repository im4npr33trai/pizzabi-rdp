"use strict";

module.exports = async function selectPreviousRunnerArtifact({ github, context, core, sourceGithub }) {
  const mode = process.env.RESTORE_MODE;
  const runnerId = process.env.RUNNER_ID;
  const driveRestored = process.env.DRIVE_RESTORED === "true";
  const driveRestoreIncomplete = process.env.DRIVE_RESTORE_INCOMPLETE === "true";
  const driveRunId = Number(process.env.DRIVE_RESTORED_RUN_ID || 0);
  const currentRepository = context.repo.owner + "/" + context.repo.repo;
  const sourceRepository = process.env.SOURCE_REPOSITORY || currentRepository;
  const sourceApi = sourceRepository === currentRepository
    ? github
    : sourceGithub;
  
  function clearArtifactSelection() {
    for (const key of [
      "repository", "run_id", "artifact_id", "artifact_name",
      "artifact_created_at", "run_number", "run_attempt",
      "head_sha", "head_branch"
    ]) {
      core.setOutput(key, "");
    }
  }
  
  function selectArtifact(repository, run, artifact, attempt) {
    core.setOutput("repository", repository);
    core.setOutput("run_id", String(run.id));
    core.setOutput("artifact_id", String(artifact.id));
    core.setOutput("artifact_name", artifact.name);
    core.setOutput("artifact_created_at", artifact.created_at);
    core.setOutput("run_number", String(run.run_number));
    core.setOutput("run_attempt", String(attempt));
    core.setOutput("head_sha", run.head_sha || "");
    core.setOutput("head_branch", run.head_branch || "");
  }
  
  // Strict pinned mode means never advance to rolling artifacts.
  if (mode === "pinned" && driveRestored) {
    clearArtifactSelection();
    core.notice(
      driveRestoreIncomplete
        ? "Pinned mode: retaining the successfully restored Drive components; rolling artifact fallback is disabled."
        : "Google Drive snapshot is valid; keeping the restored Drive state."
    );
    return;
  }
  
  if (mode !== "latest" && mode !== "pinned_then_latest" && mode !== "pinned") {
    throw new Error("Unsupported restore mode: " + mode);
  }

  // pinned_then_latest: use the explicitly configured successful recovery
  // artifact first. Fall back only if the exact run/artifact cannot be verified.
  if (mode === "pinned_then_latest") {
    const [pinnedOwner, pinnedRepo] = sourceRepository.split("/");
    const pinnedRunId = Number(process.env.SOURCE_RUN_ID);
    const pinnedRunNumber = Number(process.env.SOURCE_RUN_NUMBER);
    const pinnedArtifactId = Number(process.env.SOURCE_ARTIFACT_ID);
    try {
      const runResponse = await sourceApi.rest.actions.getWorkflowRun({
        owner: pinnedOwner,
        repo: pinnedRepo,
        run_id: pinnedRunId
      });
      const pinnedRun = runResponse.data;
      if (
        Number(pinnedRun.run_number) === pinnedRunNumber &&
        pinnedRun.path === process.env.SOURCE_WORKFLOW_PATH &&
        pinnedRun.status === "completed" &&
        pinnedRun.conclusion === "success"
      ) {
        const artifactsResponse = await sourceApi.rest.actions.listWorkflowRunArtifacts({
          owner: pinnedOwner,
          repo: pinnedRepo,
          run_id: pinnedRunId,
          per_page: 100
        });
        const pinnedArtifact = artifactsResponse.data.artifacts.find(item =>
          String(item.id) === String(pinnedArtifactId) &&
          item.name === process.env.SOURCE_ARTIFACT_NAME &&
          item.expired !== true
        );
        if (pinnedArtifact) {
          selectArtifact(
            sourceRepository,
            pinnedRun,
            pinnedArtifact,
            pinnedRun.run_attempt || 1
          );
          core.notice(
            "Selected configured pinned snapshot " + pinnedArtifact.name +
            " from " + sourceRepository + " run #" + pinnedRunNumber + "."
          );
          return;
        }
        core.warning("Configured pinned snapshot artifact is missing or expired; falling back to the newest successful runner artifact.");
      } else {
        core.warning("Configured pinned snapshot run is not a successful completed workflow run; falling back to the newest successful runner artifact.");
      }
    } catch (error) {
      core.warning(
        "Could not validate configured pinned snapshot: " +
        (error.message || String(error)) +
        ". Falling back to the newest successful runner artifact."
      );
    }
  }
  
  // Search both the active repository and configured source repository.
  // This matters when the runner is launched from the fork but the
  // management workflow lives in the primary repository (or vice versa).
  const repositories = [
    { name: currentRepository, api: github },
    { name: sourceRepository, api: sourceApi }
  ].filter((item, index, all) =>
    all.findIndex(other => other.name === item.name) === index
  );
  
  let newest = null;
  
  if (mode !== "pinned") {
    for (const entry of repositories) {
      const [owner, repo] = entry.name.split("/");
      let runsResponse;
  
      try {
        runsResponse = await entry.api.rest.actions.listWorkflowRuns({
          owner,
          repo,
          workflow_id: "arch-remote.yml",
          branch: process.env.TARGET_BRANCH,
          status: "completed",
          sort: "created",
          direction: "desc",
          per_page: 100
        });
      } catch (error) {
        core.warning(
          "Could not list workflow runs in " + entry.name + ": " +
          (error.message || String(error))
        );
        continue;
      }
  
      for (const candidate of runsResponse.data.workflow_runs) {
        if (String(candidate.id) === String(context.runId)) continue;
        if (candidate.path !== ".github/workflows/arch-remote.yml") continue;
  
        const attempt = Number(candidate.run_attempt || 1);
        const expectedName =
          "linux-remote-workspace-" + runnerId +
          "-" + candidate.id + "-" + attempt;
  
        let artifactsResponse;
        try {
          artifactsResponse = await entry.api.rest.actions.listWorkflowRunArtifacts({
            owner,
            repo,
            run_id: candidate.id,
            per_page: 100
          });
        } catch (error) {
          core.warning(
            "Could not list artifacts for " + entry.name +
            " run #" + candidate.run_number + ": " +
            (error.message || String(error))
          );
          continue;
        }
  
        const artifact = artifactsResponse.data.artifacts.find(item =>
          item.name === expectedName && item.expired !== true
        );
  
        if (!artifact) continue;
  
        const candidateRecord = {
          repository: entry.name,
          run: candidate,
          artifact,
          attempt
        };
  
        if (!newest ||
            Date.parse(candidate.created_at) > Date.parse(newest.run.created_at) ||
            (candidate.created_at === newest.run.created_at &&
             Number(candidate.id) > Number(newest.run.id))) {
          newest = candidateRecord;
        }
  
        // Runs are already newest-first for this repository. The
        // first matching runner artifact is the best for that repo.
        break;
      }
    }
  }
  
  if (newest) {
    const isNewerThanDrive =
      !driveRestored ||
      Number(newest.run.id) > driveRunId ||
      (driveRestoreIncomplete && Number(newest.run.id) === driveRunId);
  
    if (isNewerThanDrive) {
      selectArtifact(
        newest.repository,
        newest.run,
        newest.artifact,
        newest.attempt
      );
      core.notice(
        "Selected newest runner artifact " + newest.artifact.name +
        " from " + newest.repository + " run #" + newest.run.run_number +
        " (artifact ID " + newest.artifact.id + ")."
      );
      return;
    }
  }
  
  if (driveRestored) {
    clearArtifactSelection();
    core.notice(
      driveRestoreIncomplete
        ? "Google Drive restore was partial; no matching artifact for that run is available. Keeping the successfully restored Drive components."
        : "Verified Google Drive snapshot is current; no newer matching runner artifact exists."
    );
    return;
  }
  
  // Use the configured pinned artifact only when neither repository
  // has a matching runner-specific artifact available.
  if (mode === "pinned_then_latest") {
    const [sourceOwner, sourceRepo] = sourceRepository.split("/");
    const sourceRunId = Number(process.env.SOURCE_RUN_ID);
    const sourceRunNumber = Number(process.env.SOURCE_RUN_NUMBER);
    const sourceArtifactId = Number(process.env.SOURCE_ARTIFACT_ID);
  
    const runResponse = await sourceApi.rest.actions.getWorkflowRun({
      owner: sourceOwner,
      repo: sourceRepo,
      run_id: sourceRunId
    });
    const sourceRun = runResponse.data;
  
    if (Number(sourceRun.run_number) !== sourceRunNumber ||
        sourceRun.path !== process.env.SOURCE_WORKFLOW_PATH ||
        sourceRun.status !== "completed") {
      throw new Error("Pinned bootstrap workflow run does not match configuration.");
    }
  
    const artifactsResponse = await sourceApi.rest.actions.listWorkflowRunArtifacts({
      owner: sourceOwner,
      repo: sourceRepo,
      run_id: sourceRunId,
      per_page: 100
    });
    const pinnedArtifact = artifactsResponse.data.artifacts.find(item =>
      String(item.id) === String(sourceArtifactId) &&
      item.name === process.env.SOURCE_ARTIFACT_NAME &&
      item.expired !== true
    );
  
    if (!pinnedArtifact) {
      throw new Error("Pinned bootstrap artifact is missing or expired.");
    }
  
    selectArtifact(
      sourceRepository,
      sourceRun,
      pinnedArtifact,
      sourceRun.run_attempt || 1
    );
    core.notice(
      "No Drive snapshot or newer runner artifact was found. " +
      "Using pinned bootstrap " + sourceRepository + " run #" +
      sourceRunNumber + ", artifact " + pinnedArtifact.name + "."
    );
    return;
  }
  
  throw new Error(
    "No valid Drive snapshot and no unexpired runner artifact were found for " +
    runnerId + ". Refusing to start with an empty workspace."
  );
};
