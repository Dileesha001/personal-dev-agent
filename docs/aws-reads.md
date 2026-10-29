# Scoped AWS reads (T30)

T30 implements explicit read-only tools for account `145305170734` and region
`ap-southeast-2`. The existing Greenfield account `802823597623` is rejected
before inventory or funding calls. No roles or other AWS resources were created,
no model calls were made, and no live account reads were performed for this task.
SDK verification uses fake credentials and stubbed AWS responses.

## Available tools

| Tool | Arguments | Result |
| --- | --- | --- |
| `aws_identity` | Empty object | Verified agent account, dedicated read-role name, selected region and observation timestamp |
| `aws_stack_inventory` | Exact owner-selected `stack` | Bounded logical resource IDs, resource types and statuses for that stack |
| `aws_cost_status` | Empty object | Account plan/status, remaining credits/expiry when reported, and Sydney Free Tier offer usage |

There is no generic service/action, endpoint, shell, SQL, ARN, account, region,
credential or profile argument available to a model. Inventory omits physical
resource identifiers, descriptions, stack parameters, outputs, tags, templates,
logs and secret values. Selected stack names come from an immutable trusted scope
(at most five names); the generated read role grants access only to its own stack.
Other stack access requires separately reviewed IAM changes.

The cost tool is a funding/offer-usage snapshot, **not an actual bill**, individual
credit-grant eligibility check, spending cap or authorization to invoke a model.
Absent credits/expiry stay unknown (`null`); missing offer usage does not mean
zero spend. No balance-difference estimate or other arithmetic is inferred.
Cost Explorer is intentionally neither granted nor called: its
[API requests are priced](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/).
Actual billing reconciliation needs a separate approved data source/budget.

## Dispatch boundaries

`ReadScope` validates the fixed account, Sydney region, exact dedicated read-role
ARN and stack names before dispatch. The named `personal-dev-agent-setup` profile
cannot be used directly. The SDK resolves credentials once, freezes them, requires
a temporary session token and uses those exact credentials for STS and every
service client. STS must report the exact expected assumed-role name in the agent
account. IAM user/root/setup identities and other role/account identities fail
closed. Repeated STS verification precedes each service request, including each
pagination fetch, without refreshing the credential source mid-operation.

Inventory always sends an explicit stack name to
`ListStackResources`; there is no all-account inventory operation. Billing calls
use the explicitly fixed `us-east-1` Free Tier endpoint, an exception for a global
billing control plane rather than a change to the deployment scope. Offer usage
is filtered to Sydney and returned rows must match that region. Remaining credits
and plan status are account-wide. Neither endpoint nor region can be changed by
environment endpoint overrides or tool arguments.

Each read runs in the existing bounded spawned-process transport with a
20-second overall deadline and cancellation cleanup. SDK connect/read deadlines
are 2/4 seconds, automatic retries are disabled, raw response bodies are capped
at 262,144 bytes through the shared tested HTTP wrapper, pagination stops at two
pages or 30 items, and normalized output is capped at 16,384 bytes. Partial results
carry `truncated: true`; they are never presented as complete inventories. Errors
use fixed codes and omit raw SDK messages. Secret redaction remains best effort,
not a guarantee that arbitrary remote text cannot encode sensitive information.

## Roles and activation

The local hosting template adds `AwsReadRole`, `AwsReadBoundary` and an
`AwsReadRoleArn` output. Their capabilities are limited to STS identity,
`cloudformation:ListStackResources` on this stack's ARN, and the two account-wide
Free Tier reads. Global actions necessarily use `Resource: "*"`; inventory is
resource-scoped, and service-region denials restrict CloudFormation to Sydney
and Free Tier to us-east-1. Explicit denials prevent adding other capabilities
or widening inventory to another stack through later grants. There is no Cost
Explorer, secret, data write, model, IAM mutation, PassRole or infrastructure write
permission. The existing API/worker roles remain separate.

Trust permits Lambda and the exact owner setup role previously verified in T22,
`arn:aws:iam::145305170734:role/managed/AccountFullAccessRole`. The latter may assume
the bounded read role for the owner CLI; it is never the dispatched identity.
Reverify that setup principal before any future deployment. Only this read role
has that human assumption path; API and worker service trusts are unchanged.
The read-role suffix alone allows stack names up to 55 characters. T31's
additional infrastructure-role suffix limits the current deployment template
to **51 characters**.

Nothing is deployed or enabled by default. After a separately authorized
deployment and role verification, a temporary scoped profile outside the repo
can assume the exact output ARN using the named setup profile as its source.
Use a short duration (for example 900 seconds), never static access keys. The
controller accepts only the resulting read-role identity. It must not distribute
either setup or read-role credentials to worker processes or model context.

The explicit invocation shape is:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.aws aws_identity --role-arn READ_ROLE_ARN --profile personal-dev-agent-read --live
.\.venv\Scripts\python.exe -m personal_dev_agent.aws aws_stack_inventory --role-arn READ_ROLE_ARN --profile personal-dev-agent-read --allowed-stack STACK_NAME --stack STACK_NAME --live
.\.venv\Scripts\python.exe -m personal_dev_agent.aws aws_cost_status --role-arn READ_ROLE_ARN --profile personal-dev-agent-read --live
```

Replace the uppercase identifiers with reviewed actual outputs. Without `--live`,
the CLI returns `aws_disabled` before credential loading. It does not create a
profile, assume the setup identity directly, provision resources or enable
browser access. SDK support uses the already locked optional `bedrock` extra;
no application dependency changes are required.

Trusted live controllers can explicitly pass `AwsReadConnector(...).tools()`
to `run_live_job` to obtain the three validated `LiveTool` bindings. They must
still use the existing ledger, funding admission and cancellation controls for
model calls. No model inference is needed to use the owner CLI. The default
browser/CLI mock catalogue and disabled mutation flags are unchanged.

## Verification and remaining gates

The offline contract tests cover scope/argument rejection before dispatch,
default-disabled behavior, cancelled requests, bounded/redacted results, safe
process errors and the exact read-only IAM grants. Real SDK Stubber tests cover
frozen credentials, wrong-account/setup/user rejection, identity drift between
pages, pinned endpoints, safe field projection, pagination/item limits,
unknown funding, Sydney filters and error/timeout behavior. No credentials from
the actual owner environment are used in those tests.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_aws_reads tests.aws.test_sdk_reads tests.test_hosting tests.test_runtime_permissions -v
.\.venv\Scripts\python.exe deployment/validate_hosting.py
```

Schema lint and Guard are separate from IAM service evaluation. Live role
provisioning/assumption, actual selected-stack reads, account funding refresh and
hosted access remain T28/release gates; no live pass is claimed. Use the
[T29 revocation procedure](runtime-permissions.md) to disable/revoke the exact
read role, stop active controllers and remove it during authorized teardown.
These tools implement no AWS mutation or credential-management operation.

Verified on 29 October 2026: all 34 targeted offline/SDK checks passed without
skips, schema lint had no findings, and seven Guard rules plus two negative
controls passed. The CLI's disabled path was also exercised without credentials.
See the [saved verification record](evidence/t30-aws-reads.json).

References: [Free Tier plan API](https://docs.aws.amazon.com/boto3/latest/reference/services/freetier/client/get_account_plan_state.html),
[Free Tier usage API](https://docs.aws.amazon.com/boto3/latest/reference/services/freetier/client/get_free_tier_usage.html),
[stack resource inventory API](https://docs.aws.amazon.com/AWSCloudFormation/latest/APIReference/API_ListStackResources.html).
