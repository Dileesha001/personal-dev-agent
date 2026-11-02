# Hosted owner login milestone

Live URL: https://d342p3wbtny2ux.cloudfront.net/
The initial login milestone is now the [saved offline browser job service](hosted-browser-jobs.md).
The stack and exact-owner binding reached UPDATE_COMPLETE. Anonymous session
requests returned 401 and the HTTPS page returned 200. Owner enrollment and
authenticated browser/logout checks passed as recorded below.

Follow-up acceptance: Cognito reports the owner CONFIRMED with
SOFTWARE_TOKEN_MFA enabled and preferred. The owner confirmed the verified-session
message, successful logout, and a new sign-in requiring the authenticator code.
The hosted-login milestone is verified. A captured-token replay test was not
performed, so no independent live replay-rejection claim is made.

The initial `personal-dev-agent-login` milestone created a private
versioned encrypted S3 asset bucket, CloudFront HTTPS distribution, Cognito Lite
pool with mandatory TOTP and admin-only enrollment, public authorization-code
client, JWT-authorized HTTP API and a narrowly scoped session Lambda.

The session endpoint additionally calls Cognito GetUser to reject revoked access
tokens and checks the exact configured owner subject. The initial owner subject
is `DENY_UNTIL_ENROLLED`; publishing the page never grants access to arbitrary
pool members. Access tokens expire after five minutes. The browser uses S256
PKCE, a random state and single-use ten-minute login transaction. Access and
refresh tokens stay in memory. Logout revokes the refresh token and redirects
through Cognito logout. Reload requires another login, which may reuse Cognito's
SSO session.

The owner must set their own password and enroll their own authenticator.
Never paste a password, temporary password, authenticator seed or OTP into
repository files, logs or conversation messages. Recovery remains admin-only.

## Review and package

```powershell
.\.venv\Scripts\python.exe deployment/login.py
uvx --from cfn-lint cfn-lint deployment/login.json --regions ap-southeast-2
cfn-guard validate --rules deployment/login.guard --data deployment/login.json
.\.venv\Scripts\python.exe -m unittest tests.test_login_deployment -v
```

The template passed schema lint, CloudFormation validate-template, four Guard
rules and an MFA-disabled negative control. These are separate checks; they do
not establish browser acceptance. Generated template size was 23,296 bytes.

`deployment/package_login.py` copies only five reviewed public assets. It takes
CloudFormation outputs as input and writes public Cognito domain/client config;
it does not package credentials, state databases or the source tree.

## Owned resources and eventual teardown

Record stack outputs before teardown. Disable and fully deploy the CloudFront
distribution before deletion. Preserve needed audit evidence. The versioned
asset bucket, owner pool and log group deliberately use Retain and must be
removed separately after stack deletion if complete teardown is authorized.
Delete every version/delete marker from only the exact owned asset bucket;
disable deletion protection on only the exact owned pool before removing it.
Deleting the stack alone is not full cleanup. No teardown is claimed here.

Resource use is funded only while the separate account's active Free plan and
credits remain available. This milestone does not install infrastructure expiry
shutdown by itself; the subsequently deployed operations stack installs the
funding and expiry controls. The fixed deadline remains 13 April 2027 or earlier actual
funding expiry. Do not upgrade the account or assume application request
throttles cap storage, logs or CDN charges.
