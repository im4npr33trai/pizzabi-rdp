"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {
  createSourceGithubClient,
} = require("../../.github/scripts/source-github-client.js");

const ROOT = path.resolve(__dirname, "../..");
const WORKFLOW = path.join(ROOT, ".github/workflows/arch-remote.yml");

class FakeOctokit {
  constructor(options) {
    this.options = options || {};
    this.rest = {
      actions: {
        getWorkflowRun() {},
        listWorkflowRuns() {},
        listWorkflowRunArtifacts() {},
      },
    };
  }
}

function assertSafeError(fn, secret) {
  assert.throws(fn, (error) => {
    assert.ok(!String(error.message).includes(secret), "error leaked the token");
    return true;
  });
}

// Same-repository restores must keep using the client injected by github-script.
const primary = new FakeOctokit({ auth: "primary-token" });
assert.equal(
  createSourceGithubClient({ github: primary, token: "" }),
  primary,
  "no source token must preserve the existing same-repository client"
);
assert.equal(
  createSourceGithubClient({ github: primary, token: undefined }),
  primary,
  "an unset source token must preserve the existing same-repository client"
);

// Cross-repository restores construct a second Octokit instance from the exact
// class github-script injected. They must not try to require @actions/github.
const sourceToken = "source-repository-token";
const source = createSourceGithubClient({ github: primary, token: sourceToken });
assert.notEqual(source, primary);
assert.equal(source.options.auth, sourceToken);
assert.equal(typeof source.rest.actions.listWorkflowRuns, "function");
assert.equal(typeof source.rest.actions.listWorkflowRunArtifacts, "function");
assert.equal(typeof source.rest.actions.getWorkflowRun, "function");

// A runtime that does not expose an Octokit constructor must fail closed rather
// than silently issuing cross-repository requests with the primary token.
assertSafeError(
  () => createSourceGithubClient({ github: {}, token: sourceToken }),
  sourceToken
);
assertSafeError(
  () => createSourceGithubClient({ github: { rest: {} }, token: sourceToken }),
  sourceToken
);

// A constructor that returns an incomplete client is also rejected.
class BrokenOctokit {
  constructor() {
    this.rest = { actions: {} };
  }
}
const brokenPrimary = new BrokenOctokit();
assertSafeError(
  () => createSourceGithubClient({ github: brokenPrimary, token: sourceToken }),
  sourceToken
);

// Constructor failures must not echo the secret.
class ThrowingOctokit {
  constructor() {
    throw new Error("constructor exploded");
  }
  get rest() {
    return {
      actions: {
        getWorkflowRun() {},
        listWorkflowRuns() {},
        listWorkflowRunArtifacts() {},
      },
    };
  }
}
const throwingPrimary = Object.create(ThrowingOctokit.prototype);
assertSafeError(
  () => createSourceGithubClient({ github: throwingPrimary, token: sourceToken }),
  sourceToken
);

const workflow = fs.readFileSync(WORKFLOW, "utf8");
assert.ok(
  !workflow.includes('require("@actions/github")'),
  "workflow must not require @actions/github; github-script v7 does not expose it"
);
assert.ok(
  workflow.includes("source-github-client.js"),
  "workflow must use the testable source client factory"
);
assert.ok(
  workflow.includes("SOURCE_REPO_TOKEN: ${{ secrets.SOURCE_REPO_TOKEN }}"),
  "the source token must remain available through the environment"
);
assert.ok(
  !workflow.includes("process.env.SOURCE_REPO_TOKEN\n              ? require"),
  "the old unguarded require pattern must be gone"
);

process.stdout.write("Source GitHub client construction tests passed.\n");
