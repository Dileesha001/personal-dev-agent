# Hosting and model feasibility

T04 assessed on 21 October 2026. **Decision: a temporary credit-funded pilot is conditionally feasible; continue implementation locally.** No resources were created, model calls made, or billing settings changed. This preliminary assessment does not authorize deployment.

After this assessment, the owner separately authorized the five credit-earning exercises. All five are confirmed complete, with a verified USD 200 credit balance; resources, model requests, owner-completed playground step, and finished cleanup are recorded in [credit activities](credit-activities.md). The table and estimate below preserve the initial T04 baseline; the agent itself remains undeployed.

## Verified evidence

| Check | Result |
| --- | --- |
| Authenticated account | STS returned `145305170734` |
| Human setup profile / role | `personal-dev-agent-setup` / `AccountFullAccessRole`; never use as the runtime role |
| Deployment region | `ap-southeast-2` (Sydney), owner selected |
| Plan | Free Tier API returned `FREE`, `ACTIVE` |
| Remaining credits | USD 100.00 at verification |
| Plan expiry | `2027-04-20T20:43:30.642000+00:00` |
| Free Tier usage | Empty `freeTierUsages`; not proof of zero resources/spend or universal service eligibility |
| Regional model access | Nova Micro and Qwen3 Coder 30B A3B listed with on-demand support; availability checks returned authorization `AUTHORIZED` and agreement/entitlement/region `AVAILABLE` |
| External provider funding | Separate OpenAI API funding not verified; AWS credits do not fund that adapter |
| Greenfield | No account-specific reads or changes to `802823597623` |

AWS CLI 2.38.1 browser login succeeded. Credentials remain outside the repository. Identity was checked before account reads. The Free Tier control plane was queried in `us-east-1`; this does not change the deployment region.

Evidence commands used with the named profile, JSON output, and no CLI pager:

- `sts get-caller-identity` in Sydney.
- `freetier get-account-plan-state` and `freetier get-free-tier-usage` in us-east-1.
- `bedrock list-foundation-models --by-output-modality TEXT` in Sydney.
- `bedrock get-foundation-model-availability --model-id amazon.nova-micro-v1:0` and the same check for `qwen.qwen3-coder-30b-a3b-v1:0` in Sydney.

These read-only checks establish current access, not successful inference, coding quality, or worker isolation. T19–T22 still select/evaluate the model and implement usage controls.

## Funding terms

The [AWS Free Tier FAQ](https://aws.amazon.com/free/free-tier-faqs/) excludes existing/former customers from new Free plan credits. Nevertheless, the authenticated API reports this account as active Free with USD 100 remaining. Record the observed state without asserting how eligibility was granted or seeking additional accounts/credits.

AWS documents that Free plans end after six months or credit exhaustion, whichever happens first. Paid plans can charge beyond credits or for excluded services, and some account actions can cause a paid upgrade. See [Choosing a plan](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html). No upgrade, organization enrollment, advanced-feature activation, subscription, or model agreement change is authorized here.

The [AWS Bedrock Free Tier guide](https://builder.aws.com/content/37sJKL0vWEJnXGcAfAzCknNY6tR/using-amazon-bedrock-with-aws-free-tier-for-the-10000-aideas-competition) describes credits covering inference. This provides a plausible funding path in the verified account. Recheck the chosen model's coverage before invocation; catalogue access alone is not an invoice-level coverage guarantee. No paid probe was made.

## Preliminary monthly estimate

Assumptions: one owner; 100 jobs/month; 2 million input and 0.5 million output tokens/month across all calls and retries; 10,000 API requests at 512 MB and one billed second each; 100 Linux/x86 worker tasks at 0.25 vCPU and 0.5 GB, five billed minutes each including startup/image pull. Worker sizing is a costing scenario; T12 must establish actual isolation.

Qwen3 Coder 30B A3B is an estimate candidate, not a final model selection. [Bedrock's Sydney standard pricing](https://aws.amazon.com/bedrock/pricing/) lists USD 0.1545/million input tokens and USD 0.6180/million output tokens.

AWS Price List API checks returned Sydney first-tier Lambda compute at USD 0.0000166667/GB-second, Fargate vCPU at USD 0.04856/hour, and Fargate memory at USD 0.00532/GB-hour. Product queries used `AWSLambda / APS2-Lambda-GB-Second` and `AmazonECS / APS2-Fargate-vCPU-Hours:perCPU / APS2-Fargate-GB-Hours`. Lambda requests use USD 0.20/million from [Lambda pricing](https://aws.amazon.com/lambda/pricing/). No free allowances are subtracted.

| Component | Calculation | Monthly gross USD |
| --- | --- | --- |
| Model | 2 × 0.1545 + 0.5 × 0.6180 | 0.618000 |
| Worker compute | 100 × 5/60 × (0.25 × 0.04856 + 0.5 × 0.00532) | 0.123333 |
| API compute | 10,000 × 0.5 × 1 × 0.0000166667 | 0.083334 |
| API requests | 10,000 / 1,000,000 × 0.20 | 0.002000 |
| Other services reserve | Frontend/HTTPS, gateway, login, storage, logs, secrets, images/artifacts, worker public IP/transfer, teardown retention | 5.000000 |
| Total, from unrounded values | Python Decimal calculation | **5.83** |

The six-month planning envelope is **USD 34.96**, leaving **USD 65.04** of the currently observed credits under these assumptions. These calculations used Python Decimal, not rounded line items.

The USD 5 reserve is unvalidated; it is not a sum of regional service quotes. This is a preliminary estimate, not a deployment quote or spending cap. Additional workloads, abuse, longer startup, more tokens, larger models, and retained resources can consume credits faster. T28 must replace the reserve with service-by-service regional prices and verify that the actual plan permits each required service. Authenticated API availability is not sufficient evidence for all hosting services.

Exclude continuous compute, NAT gateways, paid domains, SMS, provisioned model capacity, and paid upgrades from the pilot design. If safe isolation or authentication requires unavailable services, keep that capability local and reassess.

Expected cash cost is USD 0 only while the account remains on verified Free-plan terms and uses eligible services; credit consumption is not zero. Local/offline development adds USD 0 AWS/model API service cost, excluding hardware, electricity, internet, and Greenfield. Hosting after coverage ends is not established.

## Shutdown policy

- Verified: 21 October 2026; recheck before deployment and live jobs.
- Plan expiry: `2027-04-20T20:43:30.642000+00:00`.
- Disable live execution by: **`2027-04-13T20:43:30.642000+00:00`**.
- Export data and finish teardown by: **`2027-04-13T20:43:30.642000+00:00`**.

Deadlines were calculated with Python by subtracting seven days from plan expiry. They are proposed deadlines for T21/T32/T36 to implement and test, not automation already scheduled. Use earlier dates if any actual grant/provider expires sooner. The API exposes aggregate plan credits; individual grant restrictions/expiries remain a predeployment check.

Credit exhaustion, missing/stale coverage evidence, account-plan changes, cancellation, or a kill switch must stop new execution earlier. A calendar margin cannot prevent early exhaustion. Before launch, verify notifications, enforce quotas and bounded execution, and test export/teardown. Do not upgrade automatically or rely on delayed budget alerts as a hard cap.

## Outcome and launch gates

T04's assessment is complete: account identity, observed plan/credits, plan expiry, region, model-access candidates, preliminary cost estimate, and a concrete shutdown date are recorded. The conclusion is a **conditional pilot**, not a deployed service or permission to invoke models now.

Launch still requires scoped runtime/worker roles, authenticated HTTPS, service-by-service eligibility and final estimates, individual grant coverage checks, model evaluation, verified notifications, quotas, isolation, and tested shutdown/recovery. These remain implementation gates. If they fail, keep operation local/offline.
