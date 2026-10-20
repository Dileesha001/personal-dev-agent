# AWS credit activities

Run started 21 October 2026, explicitly requested by the owner to earn the five additional Free Tier rewards. Account identity verified with STS: `145305170734`; region `ap-southeast-2`; setup profile `personal-dev-agent-setup`. Greenfield was not accessed. The existing Free plan was not upgraded.

This temporary exercise is separate from deploying the agent. Its small resource/model usage consumes existing credits. Completion status and actual posted balance must be checked separately; offered rewards are not proof of credit receipt.

## Offered rewards and observed progress

| Activity | Activity ID | Offered reward | Latest observed status |
| --- | --- | --- | --- |
| EC2 launch | `6fffb441b82fa60bf08e7e869e0d96fb` | USD 20 | COMPLETED; instance ran and was terminated |
| Bedrock playground | `8ad1ecaa66a78d4e3c2f8a678d28b595` | USD 20 | COMPLETED after the owner's playground prompt and processing delay |
| Cost budget | `7cd845309d890faf7270bb426560c01e` | USD 20 | COMPLETED |
| Lambda web app | `798b3b7acc72600f4aed6544f1c1e7fb` | USD 20 | COMPLETED |
| RDS/Aurora database | `8205347977b6d2134653bc122ea7d4f3` | USD 20 | COMPLETED |

All five offers reported expiry `2027-04-20T20:43:30+00:00`. The final Free Tier API check reported **USD 200.00 remaining** on 21 October 2026: **USD 100.00 above the initial USD 100.00**, calculated with Python Decimal. All five activities are confirmed COMPLETED. Service usage may be reflected later.

## Resources and cleanup evidence

| Resource | Identifier and configuration | Cleanup / retention |
| --- | --- | --- |
| Budget | `agent-credit-pilot-monthly`, COST, USD 10/month, credits/refunds excluded | Retained as monitoring-only budget; no email/SNS subscriber or automatic spending stop configured |
| EC2 | `i-0c0e15537f85154f0`, t3.micro standard CPU credits, private IP only, IMDSv2, encrypted 8 GB gp3, no instance role/key pair | Verified terminated; volume-ID filtered read returned no root volume `vol-03baa8eefe118f96e` |
| Launch template | `lt-0e56105094480f4d3` / `agent-credit-ec2-20261021` | Deleted successfully |
| Security group | `sg-03491d42fdb7f2d66` in default VPC `vpc-0aad1a67e737d3094`; no inbound/outbound rules | Deleted successfully after network-interface lookup returned empty; original VPC/subnets untouched |
| RDS | `agent-credit-rds-20261021`, PostgreSQL 17.6, db.t4g.micro, encrypted 20 GB gp3, private, Single-AZ, no backups or extended support | Deleted without final snapshot; waiter succeeded and describe returned DBInstanceNotFound |
| RDS-managed secret | `rds!db-df513ac3-2f6d-48da-b816-ec0dac054f07` (generated suffix omitted) | Credentials never retrieved; post-deletion describe returned ResourceNotFoundException |
| Lambda | `agent-credit-web-20261021`, Python 3.14, 128 MB, 3-second timeout, static response, URL auth AWS_IAM | Invocation returned 200; function URL and function deleted successfully |
| Lambda role | `agent-credit-lambda-20261021`, only scoped log stream/write permissions | Inline policy and role deleted successfully |
| Lambda log group | `/aws/lambda/agent-credit-web-20261021`, one-day retention | Deleted successfully |
| Bedrock inference | Nova Micro; harmless greeting; max 32 output tokens; returned 6 input / 5 output tokens | No persistent inference resource; not claimed as playground completion |

## Final verification

Browser inventory was empty and the in-app browser unavailable, so the owner completed the final step in the [Sydney Bedrock playground](https://ap-southeast-2.console.aws.amazon.com/bedrock/home?region=ap-southeast-2#text-generation-playground). API inference alone had not satisfied the activity; no further model requests were made during reward polling.

The owner reported completing the playground prompt on 21 October 2026. Initial follow-up reads returned NOT_STARTED and USD 180; a later read returned COMPLETED and USD 200. This confirms receipt of the final reward. Temporary resource cleanup is finished; only the monitoring-only budget is intentionally retained. Account remains on the Free plan; recorded plan expiry and shutdown deadline are unchanged. The task is complete.
