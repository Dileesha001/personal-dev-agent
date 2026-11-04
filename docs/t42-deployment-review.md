# T42 hosted repository reads: deployment review

Status: the owner approved this deployment and test scope. Local implementation
and acceptance checks pass, but no live T42 deployment has run: the AWS setup
session expired, and its refresh still requires browser authorization. The owner
requested a commit/push checkpoint at this stage. T42 remains unchecked until
live deployment and real authenticated-browser acceptance pass.

The funded chat panel optionally selects one file in
`Dileesha001/personal-dev-agent-sandbox` at an exact 40-character commit, with
optional issue and pull-request context. The PR head must equal that commit.
Issue/comment text is current observed data, not immutable commit content.
The browser shows saved repository, commit, file, content hash, observation time
and evidence digest separately from the advisory model reply.

The API saves this selection in the owner-bound job digest and transactional
outbox. The model stage invokes only the published private reader with a job ID.
The reader independently loads the claimed job, checks owner, funding, shared
admission, cancellation and operational generation, then reads its saved scope.
The existing T40 read broker verifies the App/installation/selection, retrieves
the pinned secret version and mints a sandbox-only read token. Existing tree,
blob, path, size, redaction and repository identity checks are reused. The token
must be revoked before success returns. No signing material or token is returned
to the API, model, durable checkpoints or browser.

All repository content is untrusted data. It is included in a bounded advisory
model request with no tools. It cannot select another repository, change the
saved revision, grant permissions, approve work or trigger publication. Evidence
is stored before inference and retained for reconnect; duplicate delivery does
not repeat the reader or model operation. Failed reads do not dispatch a model.
Unknown execution outcomes are never automatically repeated.

## Exact infrastructure scope

Account `145305170734`, Sydney `ap-southeast-2` only:

- Update the existing connectors stack's read-broker identity policy and matching
  boundary with GetItem on live authority/operational control and its exact log
  group. Signing secret, resource policy and other three roles are unchanged.
- Create `personal-dev-agent-github-reader`: three resources (retained 7-day log
  group, private Python 3.14 Lambda function and published version). The function
  uses the existing read-broker role, reserved concurrency 1, 256 MB and 120-second
  timeout. No public endpoint or event subscription is added.
- Update the existing model stack: add invocation of the one published reader
  ARN, publish model version 2 and allow 240 seconds for reading plus inference.
  Retained authority, queues and stream relay configuration remain unchanged.
- Update the existing controller code to pin model version 2 and publish the
  next coordinator version; update existing starter pin accordingly.
- Update the existing application code and versioned frontend assets. API IAM
  gains no GitHub, Lambda invocation, secret, model or publication permissions.

One new stack, four existing stack updates, three new resources; nine project
stacks afterward. No signing-key changes, App permission/repository expansion,
worker, write endpoint, plan upgrade or additional billing query.

Reviewed hashes and reused dependency pins are in
[the immutable review manifest](evidence/t42-deployment-review.json).
The existing approved T40 Linux crypto dependencies and T41 SDK are repackaged;
no dependency installation is needed. IAM Policy Autopilot produced a baseline
with overbroad dynamic-resource warnings; only required operations are retained
and scoped in the template variants. The generated baseline is
[recorded separately](evidence/t42-iam-autopilot.json), not blindly applied.

## Verification plan and funding

All five templates pass cfn-lint 1.59.0 and the applicable project Guard rules.
Focused offline tests cover exact scope, request digest, commit/PR drift,
untrusted-content handling, deadlines, cancellation, stale funding, revocation,
read failure, saved evidence and duplicate delivery. Headless Chrome verifies
explicit opt-in, required fields, saved context, reconnect and mobile layout
with simulated GitHub/model responses. This does not substitute for the real
authenticated browser test. The full affected suites passed: 423 main tests and 75 GitHub tests, with zero
failures, errors or skips. Final focused checks passed 54 tests. Results are
recorded in the [checkpoint receipt](evidence/t42-progress.json).

Read-only AWS preflight confirmed all four deployed baselines match their
generators, no active job, disabled live admission, FREE/ACTIVE plan and
USD 199.95 remaining credits at observation. Deployment will recheck funding.
Only CloudTrail Event history was verified; no owned persistent Sydney trail
was observed. Organization/shadow trail coverage remains unverified; this is
reduced auditability, and no audit configuration change is proposed.

After deployment: independently compare templates, published code and role
permissions; verify actual read success, excluded-repository denial, exact saved
provenance and scoped-token cleanup. Perform up to **two new model test calls**,
including an owner-assisted authenticated browser inspection, within the
existing **USD 0.02/day/window** and **USD 12.89/month** allowances. Preserve all
earlier charges, permits and tombstones. Disable live admission immediately
after verification and confirm no active or unresolved test job. No commits or
pushes are included in this deployment review.
