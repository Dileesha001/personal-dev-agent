# Personal developer agent: staged delivery

User preference: separate AWS account; zero out-of-pocket cost. Telegram is excluded.

1. Review existing scaffold — complete. Python 3.14, mock model, workspace read policy; no external executors.
2. Browser chat preview — implemented locally. Responsive phone/desktop layout and offline replies. Launch with `.\.venv\Scripts\python.exe -m personal_dev_agent --web`, then open http://127.0.0.1:8765 on the PC. T08 adds local SQLite conversation/job storage, history APIs, CLI history/deletion, and safe interrupted-record recovery. Browser history controls and installable PWA support are not implemented. Phone access still requires authenticated HTTPS deployment.
3. Authentication and deployment foundation — pending. Verify separate account identity, free-plan eligibility, credits, expiration and available regions. Use an authenticated HTTPS endpoint; do not expose the local preview server publicly. Keep the existing Greenfield account untouched.
4. GitHub — pending. Recommend a GitHub App installed only on selected repositories. Start with repository reads, then branch changes and draft PRs. Keep installation credentials on the backend; record task results. Require explicit confirmation for merges/deletions.
5. AWS and model integration — pending. Separate runtime role from setup role. Start with scoped inventory and cost reads, then reviewed action plans. Never grant the model unrestricted AWS or shell access. Select the cheapest usable model after verifying regional pricing, coding capability, credit eligibility and availability. Use token limits, bounded tool loops, daily quotas, and a paid-feature kill switch. Run generated code only in an isolated worker, never inside the credential-bearing API process.
6. Deploy and verify — pending. Recommended starting architecture: static HTTPS frontend, Python on-demand Lambda API, login and small conversation store. Avoid continuous compute for this single-user workload. Final infrastructure choice and cost estimate follow account verification. Test login on phone and PC, permission boundaries, GitHub sandbox operations and expiry behavior before enabling writes.

## Cost boundary

Credits and free-tier allowances are conditional, not permanent free hosting. Check actual account terms before provisioning. Budget alerts are delayed notifications, not a hard spending cap. App quotas cannot prevent every infrastructure charge. For a strict $0 requirement, use an eligible AWS Free plan while available; do not upgrade to a paid plan automatically. Disable model/action execution before credit expiry and remove billable resources when hosting cannot remain covered. A continuously available hosted AI agent after credits expire is not guaranteed under this budget.

The [T04 feasibility assessment](hosting-feasibility.md) records current evidence and remaining gates. AWS's [current FAQ](https://aws.amazon.com/free/free-tier-faqs/) excludes existing/former customers from new Free plan credits; a separate account alone does not establish eligibility. Keep development local/offline until actual account terms and funding are verified.

No AWS resources, model calls or GitHub actions have been created by these changes.
