# Hosted saved offline browser jobs

The existing login stack is now deployed with the shared browser API, encrypted
DynamoDB state and a separate SQS-triggered Lambda consumer. The owner identity
and Cognito pool were preserved. Runtime source is pinned by SHA-256 object key
and immutable S3 version in a separate encrypted private package bucket. The
CDN cannot serve runtime packages.

Live service: https://d342p3wbtny2ux.cloudfront.net/

The browser uses the same Cognito PKCE flow as the login milestone. Gateway
authorizer checks and Cognito GetUser precede private state access. The trusted
execute-api ingress is mapped to the configured public Host for the existing
router; browser Origin checks still apply. History returned 401 to an anonymous
request, and the static page returned 200 over HTTPS.

The API persists a job before queuing a reference. A separate consumer runs the
job during its invocation; API request completion cannot freeze accepted job
execution. Consumer batches contain one record, concurrency is capped at two,
and visibility is six times its maximum invocation duration. Atomic state claims
prevent duplicate delivery from replaying work. Expired claims remain interrupted
instead of being executed late. User jobs currently use only the offline mock.
No Bedrock, GitHub publication or cloud worker permissions were granted.

## Verification

The stack reached UPDATE_COMPLETE. Live DynamoDB/SQS/Lambda acceptance confirmed
queued-to-completed progress, persistence through a new controller, immutable
request retries, unchanged saved state after duplicate delivery, and cancelled
state after cancellation before delivery. The API and consumer had no observed
ERROR log events during checks. Evidence: `evidence/t28-cloud-jobs.json`.
The synthetic jobs remain in owner history as visible acceptance records.

Schema lint and the four login Guard rules passed. Fifteen focused deployment,
state, queue, runtime and authorization tests passed before publication. Browser
reply/reconnect acceptance also passed: the owner confirmed the reply appears
and the conversation remains saved after reload and login.

## Deployment inputs

`deployment/application.py` extends the login template without replacing the
owner pool. `deployment/application.parameters.json` records the reviewed code
bucket/key/version; it preserves the existing owner-subject parameter.
`deployment/artifacts.json` owns the private package bucket. Both templates retain
stateful resources on deletion; complete teardown must separately handle their
exact physical IDs and retained data.

The shared snapshot backend remains bounded to 300 KiB compressed / 8 MiB
uncompressed owner state. Capacity breaches fail closed. This is a pilot limit,
not unbounded history storage. Browser token state stays in memory, so reloading
requires login again; Cognito may reuse its SSO session.
