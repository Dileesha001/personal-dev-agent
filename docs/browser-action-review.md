# Browser action review and usability (T26/T27)

The owner can review saved simulated proposals from conversation history. Select
**Review action** to open the exact saved tool name and arguments, repository and
branch targets, scope and execution limits, plan digest/version, expiry, decision
history and effects. The dialog explicitly says when no file patch or worker
validation is attached. It does not infer a diff or passing checks from model prose.

Approve simulation records an exact-plan decision. Run approved simulation is a
separate deliberate action. Reject and revoke are available before dispatch.
The server reuses the transactional T09 approval workflow and its current scope,
expiry, digest and single-use checks. Resume constructs only the built-in simulator.
No client-supplied connector, tool arguments, provider or owner is accepted.
Real GitHub publication plans and worker file diffs still use the separately
reviewed CLI workflow; this screen does not approve those plans or enable live writes.

Authenticated routes share the T23/T24 owner/origin/body/deadline gates:

| Method | Route | Body |
| --- | --- | --- |
| GET | `/api/approvals/{id}` | None; exact saved review |
| POST | `/api/approvals/{id}/decision` | `digest`, integer `version`, `decision` (`approved`, `rejected`, `revoked`) |
| POST | `/api/approvals/{id}/resume` | `digest`, integer `version`; dispatch stored simulation once |

Approval and execution are never automatically retried. On an unknown response,
close and reopen the review to read saved state. Reload/reconnect only reads.
An expired or unavailable plan cannot be executed. Server-side checks remain the
final authority even if the UI has an older copy. A rejected job retains its
proposal and audit history; rejection does not delete history or restart the job.

The native modal supports Tab navigation and Escape. Closing restores focus to
the action button, including when background polling replaced that button. Argument,
scope and receipt blocks can be focused and scrolled by keyboard. Controls use
visible focus rings and at least 44px height. At narrow widths the composer and
review controls stack; content wraps without page overflow. Loading/disabled
states prevent repeated decisions. Session expiry closes and clears the private
review and moves focus to login, while preserving the unsent draft. No PWA added.

## Verification, 28 October 2026

All 121 relevant Python tests passed with no skips. Python checks cover authenticated review, owner isolation, malformed/extra fields,
wrong digest, expiry, rejection/revocation, approval without dispatch, simulated
execution and replay refusal, alongside existing approval/API/history/report tests.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_api tests.test_owner_auth tests.test_web tests.test_history_web tests.test_config tests.test_state tests.test_approvals tests.test_browser_jobs tests.test_action_review.ActionReviewTests tests.test_reports tests.integration.test_api_https -q
node tests/integration/browser_chat.mjs
```

The real Chrome integration uses temporary local state and no external services.
It checks exact targets, keyboard approval via Space, modal focus, Escape/focus
restoration, simulation receipt and disabled replay, page/dialog overflow at
320/390/768/1360px, open-review clearing and login focus on session expiry,
loading/progress, lost-response recovery, cancellation, draft restoration and
logout. Review screenshots are saved locally to `.setup-temp/t26-review-390.png`
and `.setup-temp/t26-review-1360.png`; chat screenshots retain the T25 filenames.

T27 verification is desktop Chrome with emulated phone/tablet viewports, not a
physical iPhone/Android or Safari run. Full sandbox workflow from a physical phone
over hosted authenticated HTTPS remains a release acceptance gate after T28;
local TLS API verification is retained. These tasks do not establish a hosted
release or a live-model/browser/worker integration.

Saved [verification evidence](evidence/t26-t27-browser-review.json) records the scope and results.
