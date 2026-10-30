# T28 cloud state and dispatch components

`CloudStateStore` preserves the local `StateStore` transaction and approval
methods using a strongly consistent DynamoDB snapshot read and a conditional
versioned snapshot write. SQLite runs in memory only. A failed condition raises
`StateConflict`; no operation is automatically replayed. Transport failures
propagate, so an uncertain commit cannot be reported as confirmed success.

This is a bounded single-owner pilot backend: the uncompressed image is limited
to 8 MiB and compressed storage to 300 KiB. A capacity breach rejects the commit
without overwriting the last persisted snapshot. This leaves space below the
[400 KiB DynamoDB item limit](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Constraints.html).
Larger production histories require a different storage implementation.
Snapshots are hashed; corrupt data and oversized decompression fail closed.
Compression and hashes do not provide confidentiality: the table must retain
encryption and exact-role access controls from the hosting template.

The runtime table factory pins account `145305170734` and Sydney and configures
bounded SDK timeouts with one total attempt. It uses the injected runtime
session, never the human setup profile. Each owner has a distinct snapshot key.

`CloudBrowserJobs` persists a job before sending an SQS message containing only
its identifier. A lost send response leaves the original saved job available;
an explicit identical retry may resend that reference. `consume_job` loads the
saved redacted input and delegates to the existing transactional claim boundary.
Duplicate delivery cannot claim a nonqueued job. Running jobs observe persisted
cancellation. The existing 30-second claim window remains enforced; stale queue
delivery does not authorize a late run.

Seven offline component tests passed, covering controller replacement, owner
isolation, commit conflicts, corruption, wrong-account denial, duplicate delivery,
lost send responses and cancellation. The combined cloud/operational suites
passed 28 tests. These tests use an in-memory fake table and queue; they do not
establish SDK serialization, live DynamoDB concurrency or hosted acceptance.

Remaining integration: Lambda entry points, Cognito owner authentication and
browser login, queue event source, durable live usage admission, isolated cloud
worker/controller transport, monitoring and expiry shutdown, packaging,
deployment and exact-resource teardown. No cloud resources were provisioned.

## HTTP and queue runtime follow-up

`web/lambda_api.py` now adapts HTTP API v2 requests to the shared authenticated
router without creating background threads. It requires gateway-verified access
token claims matching the configured API ID, issuer, client and exact owner
subject, and a finite future expiry. Private responses retain no-store and HTTPS
security headers. The invocation policy must restrict the Lambda to that API;
the event authorizer context is not independently signed by this adapter.

`web/cloud_runtime.py` provides lazy API and single-record SQS Lambda entry
points. Unauthorized API requests and foreign queue references are rejected
before constructing cloud clients. SDK calls use the function's role rather
than a human profile. Queue work executes during the consumer invocation.
Hosted login/logout must use Cognito; the loopback secret login routes are
unavailable in this adapter.

The router accepts an injected job controller while retaining its original
default behavior. All 56 relevant API, cloud runtime/state/queue, shutdown and
operational checks passed. These entry points remain unprovisioned; browser
Cognito flow, cloud worker and complete deployment still require integration.

The hosted-only `hosted-auth.js` now implements Cognito authorization code login
with a random state, S256 PKCE, a single-use ten-minute transaction and bounded
token exchange. Tokens remain in memory. Logout revokes the refresh token before
redirecting to Cognito logout. The runtime calls Cognito GetUser before state
access to enforce current access-token validity beyond API Gateway's signature
check. The local frontend retains its existing secret-login behavior unless the
hosted auth script is explicitly included by packaging. JavaScript syntax checks
passed, and 25 API/runtime tests passed after this change. This browser flow has
not yet been exercised against a deployed Cognito pool; no hosted frontend was
published in this change.
