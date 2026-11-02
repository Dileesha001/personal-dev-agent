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
drills now have live receipts. On 2 November 2026, the temporary one-shot
EventBridge rule disabled admission at generation 4 and set both functions to
zero concurrency. Its target, rule and invocation permission were removed.
See `evidence/t32-scheduled-disable.json`. This proves the installed event route
and shutdown action; the future calendar-expiry invocation is verified through
configuration and clock-boundary tests.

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

Reserved cost is conservative application accounting, not an AWS bill. The live
checks above supersede the original local-only verification status.

Structured operational audit events now use `personal_dev_agent.live.audit`.
Events have validated names, redacted fields, one-line JSON framing and a
16 KiB output ceiling. Emergency disable emits an event only after the durable
disable commits. The owner logging sink controls persistence; no remote sink is
implicitly enabled. All 21 audit/health/live-limit tests passed. Hosted log
retention and live alarm delivery are now installed and verified as described above.

`personal_dev_agent.live.cloud_shutdown.shutdown` implements bounded hosted
admission shutdown for up to four exact agent-account Sydney Lambda ARNs. It
checks every function's `AgentStackId` ownership tag before making any change,
sets reserved concurrency to zero and reads it back for confirmation. Its
effective deadline cannot exceed the fixed funding shutdown deadline. Invalid
timestamps, premature shutdown and ownership mismatch fail closed. Emergency
mode permits early admission shutdown. This does not terminate running
invocations or delete resources, and receipts explicitly retain those limits.
Three offline shutdown tests passed. The operations stack invokes this module;
the isolated module alone does not install a schedule.

The separate `personal-dev-agent-alerts` stack is now CREATE_COMPLETE in Sydney
in account `145305170734`. Its owner email subscription is confirmed. SNS
accepted the requested test notification with message ID
`0f330517-772a-53c2-ba36-66495ce2b851`. The owner confirmed inbox receipt, so
the SNS email delivery path is verified. CloudWatch subsequently recorded a
successful alarm action to the same topic, and the owner confirmed inbox delivery
on 31 October 2026. See `evidence/t32-alert-subscription.json` and
`evidence/t32-alarm-delivery.json`.

The first one-shot scheduled drill exposed Runtime.OutOfMemory at the guard's
original 256 MB allocation after repeated warm invocations. The fix reuses the
SDK session clients and allocates 512 MB. Construction failure leaves the cache
empty so the next invocation can recover; a regression test covers this behavior.
The operations stack update completed. Eight consecutive warm invocations passed;
CloudWatch reported stable 116 MB maximum memory use. See
`evidence/t32-guard-warm.json` and `evidence/t32-resource-usage.json`.
Scheduled-drill acceptance is based on the subsequent successful receipt.
