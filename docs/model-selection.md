# Live model selection (T19)

Assessment date: 25 October 2026. Provider: **Amazon Bedrock**, using the existing
separate agent account `145305170734` and Sydney (`ap-southeast-2`). This is a
selection record, not permission to deploy or enable live chat. The application
continues to accept only `mock` / `offline-mock`.

## Decision and alternatives

Select the T04 coding candidate, `qwen.qwen3-coder-30b-a3b-v1:0`, through
`bedrock-runtime` Converse for implementation and the small slug-fix evaluation.
The authenticated regional checks passed and it fits the existing estimate.
Do not silently switch models, regions, inference profiles or billing plans.

| Candidate | Regional standard input/output USD per million tokens | Assessment |
| --- | --- | --- |
| Qwen3 Coder 30B A3B | 0.1545 / 0.6180 | Preferred small coding pilot; lifecycle must be checked before use |
| Qwen3 Coder Next | 0.5150 / 1.2360 | Account availability passed; replacement still requires lifecycle and tool compatibility verification |
| Nova Micro | Regional quote not independently captured in this assessment | Low-cost tool smoke-test alternative; coding quality unproven |
| External API provider | Separate funding unverified | AWS credits cannot establish eligibility for an external API bill |

Rates are from the Sydney standard tables on [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/),
checked on the assessment date. For T04's 2 million input plus 0.5 million output
tokens/month, the Qwen 30B model subtotal remains USD **0.618**; Coder Next would
be USD **1.648**. These are gross inference estimates, excluding hosting, retries
and ancillary charges; they are not spending caps. The T04 hosting reserve still
needs service-by-service validation.

The [Qwen 30B model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-qwen-qwen3-coder-30b-a3b-instruct.html)
documents Converse and a 256K context / 16K output window. Search and opened-page
versions disagreed about its lifecycle (legacy with 30 March 2027 EOL versus
active with no EOL). Preserve this uncertainty and prefer the authenticated
regional catalogue for the current lifecycle; do not treat T04 access as permanent.
On 25 October, the authenticated Sydney catalogue reported **ACTIVE**, text
input/output, streaming and **ON_DEMAND** inference. Keep the public lifecycle
discrepancy visible and recheck before use.
The [Coder Next card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-qwen-qwen3-coder-next.html)
lists active status, Sydney in-region support and Converse. Neither catalogue
metadata nor vendor descriptions establish coding quality.

## Tool-calling contract and verification scope

AWS's [fully managed Qwen announcement](https://aws.amazon.com/about-aws/whats-new/2025/09/qwen3-models-fully-managed-amazon-bedrock/)
identifies the Coder models as supporting function calling and tool use.
However, an [older Marketplace Qwen3 article](https://aws.amazon.com/blogs/machine-learning/qwen3-family-of-reasoning-models-now-available-in-amazon-bedrock-marketplace-and-amazon-sagemaker-jumpstart/)
reported a Converse tool-use limitation for that offering. These are different
offerings; neither statement replaces an exact-model, exact-API compatibility
test. Converse is the intended transport, conditional on that test passing.

Use client-executed tools: the model proposes a tool; the existing application
validates its name, arguments, scope and approval before dispatch. A provider's
tool support never grants repository or AWS permissions.

T20 must map the existing `ModelAdapter.respond(ModelRequest)` contract to
Converse messages, `toolConfig.tools[].toolSpec` JSON schemas, assistant `toolUse`
blocks and user `toolResult` blocks linked by `toolUseId`. Map `tool_use` to
proposals, `end_turn` to a final answer, and token-limit stops to incomplete
output with no executable proposals. Preserve reported input/output usage;
unknown usage stays unknown. Validate every returned block and identifier.
The authoritative wire schema is the [Converse API reference](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html).

For the independent Nova alternative, AWS explicitly documents
[client-side tool support](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-micro.html)
and [auto, any and named-tool selection](https://aws.amazon.com/about-aws/whats-new/2025/03/amazon-nova-expands-tool-converse-api/).
This is documentation verification, not a measured Qwen tool round trip.

Before treating the selected adapter as operational, T20/T22 must record a
bounded request containing one harmless local tool, validate the proposed JSON,
return its correlated result, and receive a final answer. Include unavailable
tools, malformed arguments, failed results and incomplete responses. No model
invocation is part of this read-only assessment; empirical tool behavior and
coding quality remain unverified until that funded evaluation.

## Funding and activation gates

[T04](hosting-feasibility.md) and [credit activities](credit-activities.md) record
the active Free plan, USD 200 balance on 21 October, plan expiry
`2027-04-20T20:43:30.642000+00:00`, and an earlier shutdown deadline of
`2027-04-13T20:43:30.642000+00:00`. Those historical observations are not a fresh
balance check. [AWS Free Tier](https://aws.amazon.com/free/) lists Bedrock on both
plans; this does not prove model-specific grant coverage or an actual debit.

Fresh checks on 25 October confirmed account `145305170734`, **FREE / ACTIVE**,
**USD 200.00** remaining and unchanged plan expiry. Both Qwen models returned
`AUTHORIZED`, with agreement, entitlement and region `AVAILABLE`. See the
[saved API evidence](evidence/t19-model-selection.json). No model requests,
subscriptions, billing-plan changes or resource changes were made. Individual
grant coverage and an actual inference debit remain activation gates.

Require fresh identity, active FREE plan, positive covered credits, regional
authorization/entitlement/agreement, supported on-demand inference and acceptable
lifecycle before live requests. Stop on stale/missing evidence, exhaustion,
expiry, changed account or plan, or a disabled kill switch. Never upgrade the
plan or subscribe to a model to make a failed eligibility check pass. Verify
individual grant terms before spending; the aggregate API balance alone cannot
prove those terms. Keep the earlier shutdown date, or move it earlier for a
model/grant expiry. T21 must implement these controls before integrated use.

## T20 handoff

Implement a separate Bedrock adapter behind the shared contract; keep mock/fake
tests dependency-free and make any AWS SDK dependency optional and locked. Use
short-lived credentials and a model-scoped runtime role, never the setup role
inside a worker. Set explicit output limits, bounded I/O deadlines and response
sizes, safe error mapping and no implicit SDK retries. Preserve cancellation,
usage accounting and offline defaults. The existing disabled `ResponsesModel`
can remain disabled because this selection does not use OpenAI Responses.

T19 is complete for read-only selection, documented capability and funding
assessment. It does not establish operational tool compatibility or authorize
unbounded inference. Relevant offline checks passed without skips: 9
configuration, 14 provider-contract and 21 bounded-loop tests (44 total).

## Subsequent implementation and evaluation

T20 implemented the adapter. T21 and T22 then added [controlled live admission and measured evaluation](live-usage-and-evaluation.md), including real Converse tool exchanges and an isolated model-generated patch. The selection-time limits above remain historical observations; each new authorization still requires fresh eligibility and funding evidence.
