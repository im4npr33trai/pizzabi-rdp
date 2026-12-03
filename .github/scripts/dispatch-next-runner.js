"use strict";

module.exports = async function dispatchNextRunner({ github, context, core }) {
  const branch = context.ref.startsWith("refs/heads/")
    ? context.ref.slice("refs/heads/".length)
    : context.ref;

  await github.rest.actions.createWorkflowDispatch({
    owner: context.repo.owner,
    repo: context.repo.repo,
    workflow_id: "arch-remote.yml",
    ref: branch,
    inputs: {
      continue_runner: "true"
    }
  });

  core.notice(
    "The 5h40 runner session completed, the GitHub snapshot was uploaded, " +
    "and the next runner session was queued on " + branch + "."
  );
};
