# Runner handoff and stale-session policy

## Default (all new flags off)

The workflow uses the original global `ubuntu-remote-session` concurrency group with
`cancel-in-progress: false`. Manual dispatches queue behind the active run, matching
the last-known-good `Singh` workflow. The legacy post-snapshot sequential dispatch is
used when early handoff is not explicitly enabled.

## Explicit overlap mode

Set `RUNNER_ENABLE_OVERLAP=true` to use predecessor-scoped concurrency groups.
An independent/manual dispatch while a session is active reaches the API guard and
exits as a visible no-op; it is not queued behind an overlap-group session. Wait for
the active session to finish and dispatch again.

When two live successors have the same predecessor marker, the active run with the
lowest numeric GitHub run ID is elected. Completed runs do not participate, and
runs from unrelated workflows do not participate. A non-elected successor exits
without restore, services, or snapshot.

## Stale or hung runs

The default stale warning threshold is 25,200 seconds (7 hours), configurable with
`RUNNER_STALE_SESSION_SECONDS` in the bounded range 3,600–86,400 seconds. A run
older than the threshold is reported as a potential stale/hung blocker, but remains
blocking. The guard never cancels a run or takes over its persistence paths.

The owner must verify that the corresponding Tailscale device, SSH endpoint,
container, and persistence writers are inactive. Only after that verification may
the owner manually resolve/cancel the stale GitHub Actions run and dispatch again.
Do not signal `sshd` or `tailscaled` as part of this recovery.

## No-op outcomes

Guard rejections, duplicate-election losses, predecessor cancellations, and gate
timeouts write an explicit run-summary heading and notice. They do not restore
state, start session services, or publish a snapshot.


## Feature rollout switches

The experimental behaviours are opt-in and default to off:

- `RUNNER_ENABLE_OVERLAP=false`
- `RUNNER_ENABLE_EARLY_HANDOFF=false`
- `RUNNER_ENABLE_PRODUCTION_FEATURES=false` (additional production scope gate)

The two overlap/early-handoff variables are honored on `canary/*` branches. On every
other branch, they remain disabled unless the owner separately enables
`RUNNER_ENABLE_PRODUCTION_FEATURES=true`. This prevents enabling a canary from
changing the production runner on the runtime fork.

With the overlap/early-handoff variables unset, the workflow keeps the original global
concurrency group and uses the original sequential post-artifact dispatch. Hermes
checkout exclusion is controlled separately by
`features.hermes_checkout_exclusion` in `.github/runner-persistence.json`.
In-place restore and snapshot integrity checks remain active because they are data-safety
fixes, not optional features.

## Warm successor handoff

When both `RUNNER_ENABLE_OVERLAP=true` and `RUNNER_ENABLE_EARLY_HANDOFF=true`
are enabled (within the canary/production scope gate), the active runner dispatches
its successor before the rotation deadline. The default preparation lead is 900
seconds (15 minutes), configurable with `RUNNER_HANDOFF_LEAD_SECONDS` in the
60–1,800 second range. The successor performs host, container, toolchain, Tailscale
and SSH preparation while the predecessor remains the only workspace writer.

The successor's restore gate runs after environment preparation. It waits up to
`RUNNER_HANDOFF_GATE_TIMEOUT_SECONDS` (default 1,800 seconds) for the exact artifact
whose name is scoped to the declared predecessor run ID. The predecessor only
publishes that artifact after writer quiescing, snapshot validation and artifact
upload. The successor restores only after that artifact is visible and revalidated.

A completed predecessor without its exact artifact is a hard no-go: the successor
does not fall back to a generic latest/older snapshot, restore, start session
services, or take ownership. A gate timeout has the same no-go behavior. The owner
must inspect the predecessor and manually recover/restart the chain; the old
workspace and last known-good snapshots are not automatically deleted or replaced.

The warm successor is intentionally isolated from the live workspace until restore.
Do not add workspace mounts or start workspace-writing agents before the predecessor
artifact gate and restore/verification steps.
