# T32 operational controls

The deployed `personal-dev-agent-operations` stack now runs a bounded funding
check every minute. Shared DynamoDB admission fails closed if disabled, missing,
foreign, expired or more than fifteen minutes stale. The API, queue consumer and
explicit cloud-worker controller all check it. Runtime roles cannot change it.
The fixed expiry rule is installed for 13 April 2027 at 20:43 UTC; injected-clock
tests verify the expiry branch. Observation of that future event is not claimed.

The live emergency drill disabled admission, set both application functions to
zero concurrency and terminated the owned worker. The controller verified the
instance terminated with no remaining tagged disks or interfaces. A direct
Lambda invocation was rejected while disabled. The owner confirmed receipt of
the email titled “Personal agent operational disable”. See
`evidence/t32-emergency-worker.json` and `evidence/t32-disabled-observation.json`.

Owner restoration checks fresh funding, ownership, captured configuration and
the exact disabled generation. It drains scheduled guard work before restoring
concurrency and admission. A new real DynamoDB/SQS/Lambda job completed after
restoration, including reconnect, retry, duplicate-delivery and cancellation
checks: `evidence/t32-restored-job.json`.

CloudWatch retains redacted API, consumer and guard logs for seven days. Runtime
events record failures, wall duration and zero live model calls; Lambda REPORT
records provide billed duration and memory usage. The hosted consumer remains
offline mock. Four scoped alarms cover API failures, consumer failures, guard
failures and the dead-letter queue. Alarm-action and scheduled-trigger live
drills are tracked separately before final T32 acceptance.

The application cannot cap AWS storage, request, logging, network, IPv4 or
unrelated-account-resource charges. Admission reserves are application controls,
not an AWS hard billing limit. Shutdown retains conversations, assets, identity
and logs; it does not stop storage charges or terminate an already executing
Lambda invocation. Active jobs observe the shared cancellation control.

The local usage controller now provides a bounded aggregate health report:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.live health
.\.venv\Scripts\python.exe -m personal_dev_agent.live disable
```

Health reports effective admission readiness, the admission failure reason,
job counts by state, cumulative reserved/measured token and cost units, failure
counts, and the fixed shutdown timestamp. It excludes request keys and funding
attestations. A disabled or stale-funding controller is never reported ready.
The command does not execute models, cancel cloud resources, or clear uncertain
reservations. Emergency disable uses the existing durable generation change;
active controlled calls observe it through their stop checks.

Verification: all 19 operational-health/live-limit tests passed, including
emergency disable, stale funding, expiry shutdown and usage overrun controls.

Application quotas cannot cap AWS storage, requests, logs, transfer or resources
created outside the controller. Reserved cost is conservative application
accounting, not an AWS bill. Hosted alarms/notifications, resource measurements,
scheduled infrastructure shutdown and end-to-end cleanup are still required
before T32 is complete. No external notifications were sent.

Structured operational audit events now use `personal_dev_agent.live.audit`.
Events have validated names, redacted fields, one-line JSON framing and a
16 KiB output ceiling. Emergency disable emits an event only after the durable
disable commits. The owner logging sink controls persistence; no remote sink is
implicitly enabled. All 21 audit/health/live-limit tests passed. Hosted log
retention, alarm delivery and failure notification acceptance remain pending.

`personal_dev_agent.live.cloud_shutdown.shutdown` implements bounded hosted
admission shutdown for up to four exact agent-account Sydney Lambda ARNs. It
checks every function's `AgentStackId` ownership tag before making any change,
sets reserved concurrency to zero and reads it back for confirmation. Its
effective deadline cannot exceed the fixed funding shutdown deadline. Invalid
timestamps, premature shutdown and ownership mismatch fail closed. Emergency
mode permits early admission shutdown. This does not terminate running
invocations or delete resources, and receipts explicitly retain those limits.
Three offline shutdown tests passed. Scheduler deployment and live execution
verification are still required; this module is not an installed schedule.

The separate `personal-dev-agent-alerts` stack is now CREATE_COMPLETE in Sydney
in account `145305170734`. Its owner email subscription is confirmed. SNS
accepted the requested test notification with message ID
`0f330517-772a-53c2-ba36-66495ce2b851`. The owner confirmed inbox receipt, so
the SNS email delivery path is verified. Alarm integration remains a separate
verification step. See `evidence/t32-alert-subscription.json`.
