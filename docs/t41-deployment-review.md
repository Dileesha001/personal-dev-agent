# T41 deployment review

Historical pre-deployment review. The owner approved this scope and it is now
deployed and verified; see [T41 completion](hosted-model-admission.md) for final
artifact versions, acceptance, disabled admission and remaining limits.

The local implementation adds explicit funded text chat to the existing
authenticated owner interface. Mock remains the default. This is text-only;
repository reads, workers and publication are not part of T41.

## Proposed AWS changes

In agent account `145305170734`, Sydney only:

- Create `personal-dev-agent-live-model-stage`: one retained encrypted live-control
  table with no TTL, two retained encrypted reference queues, a bounded model
  function and filtered outbox relay, their scoped roles/boundaries/log groups,
  an immutable model version and stream mapping (13 resources).
- Create `personal-dev-agent-live-controller-stage`: a bounded durable coordinator,
  starter, scoped roles/boundaries/logs, immutable coordinator version and native
  SQS mapping (10 resources).
- Update `personal-dev-agent-login`: reviewed versioned runtime code and only the
  API's required live-table permissions. The deployed baseline matches the
  existing generator with no resource differences. The API has no Bedrock grant.
- Upload immutable runtime versions to the existing private artifact bucket and
  publish the updated owner frontend to its existing asset bucket/CloudFront.
- Open a temporary explicitly authorized live-test window for at most three
  model test calls within the existing USD 0.02 daily/window model controls and
  approved USD 12.89/month project allowance. Disable live admission afterward.

No new signing secret, App permission, selected repository, worker or paid-plan
upgrade is involved. Retained authority/queues/logs are not automatically deleted.

## Local review evidence

All three templates pass cfn-lint 1.59.0 and four Guard rules. The proposed
templates are [model](../deployment/live-model.json),
[controller](../deployment/live-controller.json) and
[application](../deployment/live-application.json). Exact stage deployment uses
template and code digest arguments and immutable S3 object versions. Controller
packaging binds the model version returned by the completed first stack.

Focused HTTP, ownership, quota, duplicate-delivery, restart, cancellation and
deployment tests pass. Full suite verification and real service validation,
deployment, role behavior, durable replay and browser acceptance remain to run.

Policy Autopilot 0.4.0 was attempted with all runtime sources, including the
pinned SDK's checkpoint client. It failed while connecting to AWS's service
reference endpoint. Required actions were verified against official
[DynamoDB transaction authorization](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis-iam.html),
[SQS authorization](https://docs.aws.amazon.com/service-authorization/latest/reference/list_sqs.html)
and [durable Lambda permissions](https://docs.aws.amazon.com/lambda/latest/dg/durable-security.html).
No generated wildcard baseline was applied.

The durable SDK is pinned to 3.0.1 in an isolated deployment package; all eight
dependency versions are recorded in [the pin manifest](../deployment/live-sdk-pins.json).
No private key or credential is packaged. Prompts/results stay in private live
authority; the coordinator checkpoints job references and usage metadata only.

Audit preflight observed no owned persistent Sydney CloudTrail trail. Only
the existing 90-day Event history was verified; organization/shadow trail
coverage was not verified; no audit configuration
change is proposed by this task. Local lint/Guard do not prove live permissions,
network behavior or Free-plan feature eligibility. Service-side validation runs
as part of approved stack operations; unsupported features stop the deployment
without upgrading the plan.
