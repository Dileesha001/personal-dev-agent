# T39 cost and funding decision

**Owner update after this assessment:** the owner approved the quoted amount
and requested continuation. Record the approved monthly project allowance as
**USD 12.89**, not the earlier USD 15 candidate. The
[owner approval record](evidence/t39-owner-approval.json) preserves that scope.
Continue the staged work within this allowance and existing account controls.
Fresh funding checks and exact resource/action scope still precede live work;
the historical billing/individual-grant gaps below remain unverified, and the
full integrated hosted execution path remains disabled until its release gates
pass. The approval does not create an AWS hard billing cap or permit a paid-plan
upgrade. This update supersedes only the previous lack of an owner allowance.

**Assessment completed on 3 November 2026. Funding gate for new integrated
hosted live execution: BLOCKED.** Continue local/offline implementation and
design; this assessment authorizes no new cloud deployment, signing secret,
inference allowance or billing-plan change. Existing mock hosting and its
previously verified funding/shutdown controls were not changed.

T39's acceptance allows a stop decision when zero-out-of-pocket hosting cannot
be established. The assessment is complete; billing reconciliation and the
unverified coverage below are unresolved release gates, not successful checks.
See [authenticated observations](evidence/t39-funding-assessment.json) and the
[deterministic workload model](evidence/t39-cost-model.json).

## What was verified

The account-pinned setup session read only account `145305170734`; workload
reads used Sydney, while funding, invoicing and public pricing used their
documented global control-plane endpoints. No Greenfield reads, Cost Explorer
calls, inference, subscriptions, account-plan upgrades or resource mutations
were performed.

| Observation | Result at 13:37 UTC on 3 November 2026 |
| --- | --- |
| Account plan | `FREE`, `ACTIVE` |
| Aggregate remaining credits | USD **199.98** |
| Account-plan expiry | **20 April 2027 20:43:30.642 UTC** |
| Earlier application shutdown | **13 April 2027 20:43:30 UTC**; earlier real funding/authorization expiry still wins |
| Selected model | `qwen.qwen3-coder-30b-a3b-v1:0`, `ACTIVE`, on-demand, Sydney |
| Model access | Authorized; agreement, entitlement and region availability returned available |
| Existing stacks | All five exact production stacks were stable |
| Owned workers | No active owned worker returned; inventory was not truncated |
| Free Tier offer usage | Empty list; this does not establish zero usage or universal service coverage |
| Invoice summaries | No entries for October or November 2026; no final/service-level cost was established |

Funding observations are dated evidence, not reusable dispatch permits. Live
admission requires a fresh observation at dispatch; current controls expire
funding observations after 15 minutes. Model access is not proof that every
grant covers model inference or a new orchestration feature.

## Actual costs and coverage: what remains unknown

The initial invoice request timed out. A subsequent explicit bounded read of
`ListInvoiceSummaries` succeeded for both months and returned no records. The
API supplies invoice summaries rather than service line items; an empty result
is not a zero-dollar bill. Browser billing inspection was stopped by the
computer-use guard because it could not verify the current browser URL. No
bill or grant-detail page was read, and browser automation was stopped.

Therefore actual service charges, credit applications, taxes, current unbilled
usage and individual grant terms remain **unknown**. The assessment records
these as null/unverified, not zero. Do not subtract a past credit balance from
the current one to infer project spend: grants, timing and eligibility can
change. The T35 reservation/measured estimate of USD 0.003107 is application
accounting with one unknown-usage request, not a matched provider invoice.

AWS documents [how credits apply to eligible services and where to view grant details](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/useconsolidatedbilling-credits.html).
The [Free Tier FAQ](https://aws.amazon.com/free/free-tier-faqs/) describes the
Free-plan boundary and expiry behavior. [Secrets Manager pricing](https://aws.amazon.com/secrets-manager/pricing/)
explicitly lists eligible Free Tier credit use, but that is not an individual
grant statement for this account or proof that all new components are covered.

No paid Cost Explorer query was used to fill the gap; its
[API pricing](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/)
requires a separate budget decision. Available approved invoice exports or a
verified owner billing-console review can provide the missing evidence without
automatically enabling a new billing service.

## Integrated workload estimate

This is a **planning scenario**, not observed production usage or an AWS quote
for the whole account. The model uses current Sydney Price List API dimensions
and Decimal arithmetic; each component's quantity, rate, source and subtotal
are retained in the JSON model. No free allowances, promotional discounts or
credits are subtracted. Taxes and currency conversion are excluded.

Scenario: **100 development jobs over 30 days**. Model input/output assumptions
are 1 million/200,000 tokens. Each job can require three sequential worker
hosts, each at its existing 15-minute ceiling, with 8 GiB gp3 and one public
IPv4 while alive. This avoids assuming the future implementation reuses one
host across all three checks. Actual T43 lifecycle measurements may reduce or
increase the cost and must replace these assumptions.

Compute includes 10,000 API requests at 256 MiB/one second, the existing
minute guard at 512 MiB/three seconds, and two active 300-second controller
segments per development job at 512 MiB. The durable model assumes 200
operations/job, 4 KiB reference data per operation and a full month of retained
checkpoint bytes. Additional wakeups/relay invocations are within the reserve,
not proven to be zero. [Lambda pricing](https://aws.amazon.com/lambda/pricing/)
separately charges compute, requests, durable operations, data writes and
retention. The API returned Sydney durable rates of USD 0.0000087/operation,
USD 0.28/GB written and USD 0.17/GB-month retained; US-region example rates must
not be substituted for Sydney.

State assumptions are 1 GiB DynamoDB state and 1 GiB-month on-demand backup,
one million billed write units and one million billed read units. These are
billed units including size/transaction factors, not counts of logical tool
calls. S3 includes 10 GiB-month runtime/artifact versions plus 5 GiB-month
recovery-copy storage. Recovery-copy pricing is not proof of off-device/key
recovery; T50 must verify that arrangement and update any external costs.

Other assumptions: one candidate hosted secret, 10,000 secret reads, 100,000
billed SQS units, 10,000 S3 writes, 100,000 S3 reads, 1 GiB log ingest, 1
GiB-month log retention and four standard alarms. The existing
[Bedrock pricing table](https://aws.amazon.com/bedrock/pricing/) was rechecked:
Sydney Qwen3 Coder 30B A3B Standard remains USD 0.1545/million input and
USD 0.6180/million output tokens. No inference call was needed to verify access.

The detailed component table follows. Amounts are shown to six decimal places
for auditability; the final planning total is rounded upward to cents.

| Component | Modeled monthly USD |
| --- | ---: |
| Model input | 0.154500 |
| Model output | 0.123600 |
| Worker EC2 | 1.980000 |
| Worker IPv4 | 0.375000 |
| Worker root disks | 0.078904 |
| Lambda compute | 1.621670 |
| Lambda requests | 0.010680 |
| Durable operations | 0.174000 |
| Checkpoint writes | 0.021362 |
| Checkpoint retention | 0.012970 |
| DynamoDB writes | 0.710000 |
| DynamoDB reads | 0.142500 |
| DynamoDB state | 0.285000 |
| DynamoDB backup | 0.114000 |
| S3 runtime and artifacts | 0.250000 |
| S3 recovery copy | 0.125000 |
| S3 writes | 0.055000 |
| S3 reads | 0.044000 |
| SQS | 0.040000 |
| Hosted signing secret | 0.400000 |
| Secret reads | 0.050000 |
| HTTP API | 0.012900 |
| Log ingest | 0.670000 |
| Retained logs | 0.033000 |
| Standard alarms | 0.400000 |

The quoted-component subtotal is **USD 7.884086**. Add an explicitly
**unvalidated USD 5.00 overhead reserve** for CloudFront/transfer, Cognito,
notifications, stream/outbox effects, extra invocations, optional KMS needs,
build downloads and other listed control-plane variance. The resulting scenario
total is **USD 12.89 per modeled month**. This reserve is a planning assumption,
not measured spend, a complete tariff inventory or a guaranteed upper bound.
Unrelated resources, taxes, external backup subscriptions, NAT gateways,
always-on workers, extra regions and additional services are excluded.

## Candidate allowance and go/no-go

If the missing funding gates are later satisfied, the candidate pilot envelope
is **100 jobs/month and USD 15/month gross planning allowance**, one active live
job, no more than three sequential 15-minute worker hosts/job, and the existing
USD 0.02 model daily/authorization-window limit. Preserve all existing token,
iteration, deadline and unknown-usage controls. This candidate is **not approved
or installed** by T39. T41/T43 must implement distributed admission and worker
resource accounting; a model token ledger alone cannot enforce this envelope.
All controllers must share effective accounting rather than separate local
ledgers. A monthly planning allowance is not an AWS hard spending cap.

**Decision: do not activate or provision the new integrated hosted live path.**
Positive aggregate credits and an affordable-looking scenario do not close:

1. Reconciliation of available service bills, current unbilled usage and credit
   application, including the historical unknown model usage.
2. Eligibility/coverage of the actual grant for new durable operations/data,
   hosted credential storage and every added service; API availability alone
   does not establish coverage.
3. Measurements confirming the integrated workflow's operation counts, billed
   units, retained bytes, worker lifetime and acceptable variance/reserve.
4. A verified zero-out-of-pocket decision for the intended funding window and
   an owner decision on any cost outside the proposed covered envelope.

T40 and later work can continue locally/offline. Any necessary live provisioning
or evaluation must first pass its own fresh funding and exact scope approval;
T39 is not blanket permission to incur the candidate allowance. Preserve the
existing mock deployment's controls and retained owner data while those gates
remain open. This task did not disable or restore production admission.

## Funding exhaustion and expiry

Do not extrapolate the current balance into guaranteed months of operation.
Stop new and active controlled execution by the earlier real funding expiry or
**13 April 2027 20:43:30 UTC**. Do not upgrade the plan, extend the deadline or
activate advanced features automatically. Existing storage can continue to
consume credits after execution stops.

Before expiry, export/verify protected recovery copies and explicitly decide
which exact retained resources/data to preserve or remove using
[recovery and teardown](recovery-and-teardown.md). The Free Tier FAQ describes
account suspension and later data deletion after Free-plan expiry; do not rely
on post-expiry access or a paid upgrade to retrieve the only backup. There is
currently **no verified continuously hosted zero-out-of-pocket option after
credits/eligibility end**. The supported fallback is local/offline use, with
hosted resources retired only under explicit data-disposition authorization.

The assessment receipt binds the observations and calculations. Runtime code,
IAM, feature flags, account settings and deployed templates were unchanged.
