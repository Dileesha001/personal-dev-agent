# T41: persisted hosted live text chat

Completed 5 November 2026 (Sri Lanka). The authenticated workspace has an explicit **Funded live chat · text only** panel. The ordinary composer remains offline mock. Live admission was disabled after verification, with no active job or unresolved test reservation. See the [completion receipt](evidence/t41-completion.json).

The owner submitted a real funded browser message and pasted its queued status. Independent DynamoDB readback verified the completed job, saved reply and one provider permit. This was owner-assisted browser acceptance, not automated authenticated-browser testing. A separate automated service job also completed. Together the two calls reserved or measured USD 0.001528 conservatively, within the approved three-call and USD 0.02 test envelope. These are application ledger amounts, not a final AWS bill. Headless Chrome separately verified the UI using a simulated provider, including reload, text escaping and mobile layout.

## Verified scope

This feature sends one bounded text turn to the approved Sydney Bedrock model. It has no repository tools, generated-code execution, publication or AWS tools. Saved history is readable, but earlier conversation turns are not added to model context. T42-T51 remain open; T41 does not complete the project.

The API accepts only message, request ID and conversation ID. It derives identity from the authenticated owner and rejects caller-selected providers, credentials, role identities, funding or quotas. Saved reads and cancellation remain available when new admission is disabled. Polling and reconnect only read saved jobs; they never resubmit the provider operation. Listing reads up to 100 authority records and explicitly reports truncation; stable request lookup continues to resolve retained jobs.

## Deployment and authority

Two new stacks create 23 resources: a retained encrypted DynamoDB authority, retained encrypted work/dead-letter queues, four bounded Lambda stages and their logs, Lambda-only roles and matching permission boundaries. The existing login stack and static frontend were updated. There are now eight project stacks. The API has no Bedrock or connector-secret permission. Only the model stage can invoke the exact approved model. The coordinator uses published model version 1, and the starter uses published coordinator version 2. No signing key changed.

Submission atomically commits the owner-bound job, shared slot and outbox. A filtered DynamoDB stream relays reference-only messages to SQS. The starter records a permanent dispatch intent before starting the durable coordinator; the coordinator invokes the separate model stage. Prompts and results are not returned through durable checkpoints. The starter uses the 64-character job hash as the durable execution name, validated against the SDK schema. An earlier prefixed name failed validation before provider invocation and was corrected in the controller archive.

`CloudUsageLedger` uses strong reads and revision-conditional transactions in `personal-dev-agent-live-control`, namespace `live#v1`. It is separate from restorable conversation state. No TTL or runtime deletion is allowed. Stable request digests, consumed permits, daily charges and request tombstones survive restart and conversation restoration. Conditional conflicts and unknown write acknowledgements fail closed without automatic application retry.

Before dispatch, the ledger binds a single-use permit to the exact encoded payload and reserves job/day/window capacity. Dispatch rechecks generation, funding freshness, cancellation and deadline. Reported usage has a conservative reservation floor; missing usage keeps the full reservation. Overruns disable admission atomically. Limits cannot exceed one active job, 1,024 output tokens, 32,768 units/job, 100,000/day or USD 0.02/day/window. Encoded-byte units are a conservative estimate, not an exact tokenizer or AWS financial hard cap.

Cancellation and disable prevent later dispatch but cannot undo a request already accepted by the provider. An uncertain dispatched call retains its reservation and shared slot after expiry or restart. Never free that slot merely because a timer elapsed. Reconciliation must establish the remote outcome and prove the old controller has stopped. Broader integrated recovery remains T47.

The outbox is retained if delivery fails. A trusted operator may reconcile and redeliver its exact reference; the reference does not grant inference authority. An unknown durable-start acknowledgement must be investigated using its saved intent and execution identity, never repaired by blindly invoking again.

## Owner operations

Run from the repository root with the existing setup profile and dependencies:

```powershell
.\.venv\Scripts\python.exe -m deployment.manage_live_model status
.\.venv\Scripts\python.exe -m deployment.manage_live_model authorize
.\.venv\Scripts\python.exe -m deployment.manage_live_model disable
```

`authorize` is an explicit owner operation under the approved USD 12.89/month bounded Free-plan pilot. It requires no active job and fresh account, plan, credit, model-availability and operational-admission checks. Funding expires after 15 minutes without refresh, or earlier at the existing shutdown deadline. Daily accounting and request tombstones are preserved. Never automate repeated authorization to evade window limits. Test-only commands are not routine activation commands. `disable` preserves charges and reservations; inspect `status` afterward. Existing operational disable also blocks new model work.

Do not restore or replace live authority from an older conversation backup. Retained tables/queues can incur storage charges after disable or stack deletion. Follow the [funding decision](funding-decision.md), existing shutdown deadline and reviewed teardown procedures. No paid-plan upgrade or additional billing query was performed for T41.

## Evidence and limits

- [Real browser job](evidence/t41-browser-live.json) and [automated service job](evidence/t41-automated-live.json).
- [Duplicate delivery](evidence/t41-live-duplicate.json) retained the identical completed job and one permit.
- [Native DynamoDB checks](evidence/t41-native-admission.json) verified four competing controllers, restart, timeout uncertainty, disable and cancellation with synthetic funding in runtime-inaccessible namespaces: zero model calls, eight synthetic records removed, namespaces confirmed empty.
- [Deployment journal](evidence/t41-deployment.json), [independent readback](evidence/t41-final-readback.json), and [versioned frontend manifest](evidence/t41-frontend-publication.json) bind separate runtime archives and frontend assets. The starter fix has its own controller archive; final static assets have separate hashes.
- [Offline suite](evidence/t41-main-final.json): 408 passed. Targeted checks after the starter fix and final UI changes are recorded in the completion receipt. [Simulated browser checks](evidence/t41-browser-fixture.json) are distinct from real owner-assisted acceptance.

IAM Autopilot enrichment was unavailable because its service-reference endpoint could not be reached; no generated policy baseline was applied. Policies were reviewed against official service documentation, template checks and deployed role readback. Only 90-day CloudTrail Event history was verified; no owned persistent Sydney trail was observed. Organization/shadow audit coverage was not verified. Physical-phone acceptance, integrated recovery and expanded operational coverage remain separate tasks.
