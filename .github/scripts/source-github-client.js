"use strict";

// actions/github-script@v7 evaluates user scripts with a wrapped require that
// cannot resolve the bundled @actions/github package. The runtime injects an
// authenticated Octokit instance instead, so a second repository-scoped client
// must be constructed from that exact runtime class.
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

function createSourceGithubClient({ github, token } = {}) {
  const configuredToken = typeof token === "string" ? token.trim() : "";
  if (!configuredToken) return github;

  if (!hasActionsApi(github)) {
    throw new Error(
      "A source repository token is configured, but the github-script runtime " +
        "did not provide a usable Octokit client. Refusing to fall back to the " +
        "current repository client."
    );
  }

  const Octokit = github.constructor;
  if (typeof Octokit !== "function") {
    throw new Error(
      "A source repository token is configured, but the github-script runtime " +
        "does not expose a constructible Octokit client. Refusing to fall back " +
        "to the current repository client."
    );
  }

  let source;
  try {
    source = new Octokit({ auth: configuredToken });
  } catch {
    // Never include the token or constructor options in the diagnostic.
    throw new Error(
      "Could not create an authenticated client for the configured source " +
        "repository. Verify SOURCE_REPO_TOKEN is valid and has Actions read " +
        "access to the source repository."
    );
  }

  if (!hasActionsApi(source)) {
    throw new Error(
      "The source repository Octokit client is missing the required Actions " +
        "API methods. Refusing to continue."
    );
  }

  return source;
}

module.exports = { createSourceGithubClient };
