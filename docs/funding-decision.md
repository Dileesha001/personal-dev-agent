# T39 cost and funding decision

**Completed 4 November 2026. Funding decision: GO for a bounded, staged pilot
while the account remains FREE/ACTIVE.** The owner-approved project allowance is
**USD 12.89/month**, not the previous unapproved USD 15 candidate. This resolves
the earlier T39 funding stop for this scope; it does not enable automatic hosted
live execution or complete T41 through T51.

The [closure receipt](evidence/t39-funding-closure.json) binds the authenticated
observations, Cost Explorer responses, owner approvals and deterministic
reconciliation. The [original assessment](evidence/t39-funding-assessment.json)
and [original completion receipt](evidence/t39-completion.json) retain the
3 November stop decision as historical evidence, superseded by this follow-up.

## Actual account costs and credit application

The account-pinned setup session read only account `145305170734`. The owner
separately [approved up to four Cost Explorer requests / USD 0.04](evidence/t39-billing-query-approval.json).
Three requests succeeded without pagination, enrollment, permission changes or
a plan upgrade. Query fees are conservatively reserved as **USD 0.03**; their
final billed/credited treatment is not yet verified. Do not repeat these paid
queries under the already consumed one-time approval.

[Saved Cost Explorer responses](evidence/t39-cost-explorer.json) are filtered to
the exact account and grouped by service/record type. The latest request covers
October and November through 4 November, with an exclusive end of 5 November.
These are account costs, not resource-tag attribution to individual project jobs.

| Period | Usage charges USD | Credits USD | Tax USD | Net at USD cent precision |
| --- | ---: | ---: | ---: | ---: |
| October 2026; Cost Explorer not estimated | 0.0155740424 | -0.0155740443 | 0 | 0.00 |
| November 1-4; estimated as reported on November 4 | 0.0128057575 | -0.0128057657 | 0 | 0.00 |

The raw sums contain tiny negative residuals: October `-0.0000000019` and
November `-0.0000000082` USD. They are preserved in the receipt and round to zero
at currency precision; they are not a claimed payment or withdrawable refund.
November data can lag and change. Current-day missing rows are not proof of zero
usage. This is reconciliation of the available Cost Explorer dataset, not a
final November invoice, a payment statement or a real-time reading.

October and November invoice-summary reads still return no invoices. Empty
invoice summaries are not the evidence for the amounts above; Cost Explorer is.
The earlier aggregate balance was not subtracted from the new balance to infer
spend. [Fresh funding observations](evidence/t39-followup-observations.json)
confirm **FREE/ACTIVE**, **USD 199.97** remaining credits, expiry
**20 April 2027 20:43:30.642 UTC**, and authorized/available Sydney model access.
These dated observations are not reusable runtime dispatch permits.

## Reconciliation of the T35 model evaluation

The daily Bedrock query reports November 3 Sydney Qwen3 Coder usage of
**6,087 input tokens and 1,009 output tokens**. Those quantities exactly match
[T35's reported usage](evidence/t35-model-usage.json). The corresponding estimated
provider charge is **USD 0.0015640035**, offset by **USD -0.0015640035** in credits.
The token quantities and the existing input/output rates independently recompute
that charge using Decimal arithmetic.

T35 retained **USD 0.003107** in reported/reserved application accounting,
including **one unknown-usage request**. The larger conservative charge is kept.
An aggregate provider report does not identify the outcome of that individual
request or authorize refunding its reservation. No usage ledger, unknown-call
state or admission record was reset or changed by T39.

## Why a Free-plan pilot is supportable

The attempted `billing:GetCredits` read was denied by an organization service
control policy. No IAM change can override that explicit deny. Individual
promotional-grant terms remain **unread**, and browser access was unavailable.
The new decision does not relabel those failed reads as successful verification.

Instead, the funding basis is the authenticated **FREE/ACTIVE** plan, observed
credit offsets on actual account usage, and AWS's explicit Free-plan contract:
[AWS Settings billing documentation](https://docs.aws.amazon.com/accounts/latest/reference/view-billing-information.html)
states that usage on the Free plan is covered by Free Tier credits. The
[account-plan comparison](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)
confirms no usage charges on the Free plan and restricted access to some services.
This establishes a basis for services/features permitted on this plan; it is not
verification of an individual promotional grant or eligibility on a Paid plan.

New stages must verify that their intended feature is usable **without upgrading
or enrolling in a paid-only offering**. API/pricing availability alone does not
prove feature eligibility. If an operation requires a plan upgrade or a service
control-policy change, stop; neither is authorized. Model access is currently
available, but no new inference or deployment was performed in this follow-up.

## Approved allowance and workload estimate

The [owner approval](evidence/t39-owner-approval.json) adopts **USD 12.89/month**.
The [dated cost model](evidence/t39-cost-model.json) remains a planning scenario:
100 development jobs over 30 days, one active job, up to three sequential
15-minute workers per job, 8 GiB gp3/host, model input/output assumptions of
1 million/200,000 tokens, bounded controller/API compute, state, retained
artifacts, recovery storage, queue/log/alarm usage and one signing secret.

All **25 priced components** were independently recomputed. Their subtotal is
**USD 7.884086294979666095890410959**. An explicitly **unvalidated USD 5.00
overhead reserve** produces **USD 12.89 rounded upward to cents**. The source
rates were observed on 3 November; this is not a new tariff quote or measured
integrated workload. No free allowances or credits are subtracted from this
gross estimate. Taxes, exchange fees, unrelated resources, external backup
subscriptions, NAT gateways, always-on workers and extra regions remain excluded.

The reserve covers unmeasured CloudFront/transfer, identity, notifications,
outbox/stream/relay effects, optional KMS needs and other listed variance. It is
not a guaranteed upper bound. The old JSON's USD 15 candidate and `authorized:
false` describe the original assessment, not a new allowance; the separate owner
approval and this closure are the current decision. A monthly planning allowance
is not an AWS hard spending cap. T41/T43 must measure actual integrated usage and
implement shared model/resource accounting before enabling their live stages.

## Continue-or-stop rules

Continue staged implementation and bounded verification within the approved
allowance, account `145305170734`, Sydney, selected sandbox and existing limits.
Full hosted live execution remains disabled until its integration/release gates
pass. T39 changes no runtime flag, IAM policy, deployment or account setting.

At each live stage, require fresh FREE/ACTIVE and sufficient-credit observations,
model/service eligibility, exact stage permissions and the existing quotas.
Funding observations expire after **15 minutes**. Preserve the existing
**1,024 output tokens/call, 32,768 units/job, 100,000 units/day, one active job and
USD 0.02/day/authorization-window model controls**; retain unknown usage and
stop on overruns, stale funding, cancellation, disabled admission or plan drift.
Do not introduce a provider fallback or retry an uncertain external effect.

The fixed application shutdown stays **13 April 2027 20:43:30 UTC**. Earlier real
funding expiry/exhaustion or authorization expiry wins. No automatic plan upgrade,
Organizations/Control Tower enrollment, paid-only feature, commitment or new
subscription is authorized. The no-charge Free-plan basis stops applying if the
plan changes; a new funding decision is then required.

Before the stop date, export and verify recovery data and explicitly decide the
retention/removal of exact owned resources. Retained storage may continue to
consume credits after execution stops. Follow [recovery and teardown](recovery-and-teardown.md).
There is still **no verified continuously hosted zero-out-of-pocket option after
Free-plan eligibility/credits end**. The approved fallback is local/offline use;
do not depend on a paid upgrade to recover the only backup after expiry.

## Reproduce the local reconciliation

```powershell
.\.venv\Scripts\python.exe -m deployment.reconcile_funding
.\.venv\Scripts\python.exe -m unittest tests.test_funding_reconciliation -v
```

These commands read saved evidence only and make no AWS or paid API calls.
The verifier checks account/query scope, approval/fee bounds, credit offsets,
model quantities/rates, retained reservations and all scenario arithmetic. It
preserves the distinction between estimated Cost Explorer data and final invoices.
