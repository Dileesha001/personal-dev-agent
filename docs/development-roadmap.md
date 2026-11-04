# Delivery status and remaining release work

As of **3 November 2026**, **T01–T37 are complete for their documented scopes**.
Start with the [operating guide](operating-guide.md) for setup, daily use,
permissions, deployment, costs, recovery and shutdown. The
[task checklist](task-list.md) retains each task's acceptance evidence.

| Delivered area | Verified behavior |
| --- | --- |
| Core/browser | Bounded offline orchestration, owner-scoped persistent conversations, exact approvals, evidence reports and authenticated saved browser jobs |
| Isolation/recovery | Scoped Git edits/checks, disposable Docker and explicit EC2 workers, durable cancellation/controller-loss recovery and exact cleanup |
| GitHub | Sandbox-only App reads and reviewed branch/commit/draft-PR publication; no merge, delete or force push |
| Live model | Separate credit-funded Bedrock controller with durable usage admission; T35 model-generated fix validated and published as approved draft PR #4 |
| Hosting/operations | Owner MFA, HTTPS API/frontend, durable cloud state/queue, five deployed stacks, alerts, funding/expiry admission, emergency disable and restoration |
| Verification | 465 strict offline tests, seven hosted conversations backed up/restored, fresh revocation and Docker recovery checks, real rollback and disposable-stack/retained-table removal |
| Documentation | Owner operating guide, aligned README and explicit recovery, retirement and release limits |

The ordinary browser/CLI composer and original hosted consumer use **offline mock replies**.
T41 adds explicit funded hosted text chat through separate bounded model stages;
admission is disabled after verification. Repository, worker and publication
integration with hosted chat remains pending.

## Remaining product release work

The actionable follow-on checklist is [T38–T51: remaining release tasks](remaining-release-tasks.md),
with dependencies and acceptance criteria. T38's
[integrated workflow design](integrated-hosted-workflow.md) is complete;
T39's [cost/funding assessment](funding-decision.md) is complete: available
account charges are reconciled with credit offsets and a bounded Free-plan pilot
is supported within the approved USD 12.89/month allowance. Final/current-month
billing remains estimated; no Paid-plan operation is authorized.
T40's [scoped hosted credentials](hosted-credentials.md) are complete with real
role/token revocation and secret-denial evidence. T41's
[persisted hosted text chat](hosted-model-admission.md) is complete with a real
owner-assisted browser job and shared DynamoDB authority checks. The deployment
now has eight project stacks. Admission is disabled after verification;
T42 through T51 remain open.

1. Integrate live models, workers and exact publication review into authenticated
   hosted jobs while preserving accounting, scope and non-replay boundaries.
   Define and verify this expanded scope before enabling it.
2. Complete physical-phone/Safari and hosted full-workflow acceptance. Chrome
   mobile viewports were emulated; installable PWA behavior is not implemented.
3. Reconcile billing and individual grant/service coverage, recheck model
   lifecycle/pricing before use, and decide how hosting remains funded after
   the recorded credit/plan period. No automatic paid-plan upgrade is authorized.
4. Establish off-device or broader disaster recovery if required. Conversation
   archives depend on the original Windows DPAPI context and do not back up
   MFA, credentials or every operational journal.

These are broader release limitations, not unchecked original T01–T37 tasks.
The project is not yet a fully autonomous hosted agent. Provider changes need
explicit adapter, role/funding and evaluation work; flags cannot activate an
arbitrary model.

## Cost and ownership boundary

Use only agent account `145305170734`, Sydney workloads and the documented
funding endpoint exception. Keep Greenfield untouched; Telegram is excluded.
The owner requires zero out-of-pocket cost. Dated credit observations are not
current balance guarantees.

Stop execution by **13 April 2027 20:43:30 UTC**, or earlier funding expiry.
Quotas and alerts do not cap all AWS charges. Shutdown retains owner data;
retirement requires verified backup, explicit data disposition, exact teardown
plans and retained-resource absence checks. Production hosting/identity stayed
intact during T36's disposable recovery drill. See [operations](operational-controls.md)
and [recovery/teardown](recovery-and-teardown.md).
