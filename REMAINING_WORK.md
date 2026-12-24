# Acebot implementation status and remaining work

Last reviewed branch: `fix/acebot-connector-pipeline`
Latest reviewed commit: `98703996e2cc9d738bcf1488216536ff43e4c5f1`

## Implemented in the repair branch

- Windows connector registration uses a one-time bearer token; the backend stores its SHA-256 digest.
- Connector heartbeat checks the linked MT5 login and broker server before marking the account online.
- Durable execution commands have expiry, a claim timestamp, and stale-claim quarantine to prevent blind replay.
- Cloud-side MT5 password connection is retired for the local-connector workflow; the broker password is intended to remain in the local MT5 terminal.
- Manual and automatic signal routes enqueue connector commands instead of placing orders directly from the cloud service; live execution is blocked.
- Successful connector reports create a trade record and update the proposal.
- Per-account authorization records and endpoints support ANALYSIS_ONLY, MANUAL, and AUTOMATIC, with explicit confirmation for trading modes.
- The connector command-pull route requires a demo account and an account-level authorization; it checks the symbol allowlist and maximum lot size.
- Dashboard controls allow a user to select and save account authorization.
- The connector recognizes both manual and automatic command types.

## Remaining work — do not treat as production-ready

### P0 — correctness and safety
- Fix the frontend authorization state hydration: load the saved per-account mode when the account is loaded, and refresh it after saving.
- Enforce account authorization at every order-creation and approval endpoint, not only when the connector polls. Verify that a manual approval can only queue a manual command and an automatic signal can only queue an automatic command.
- Apply all saved limits server-side: risk per trade, daily loss, maximum open positions, symbol allowlist, and maximum lot. Currently the connector pull gate only checks symbol and lot; the other saved fields are not enforced there.
- Revalidate the account authorization, account identity, command expiry, price freshness, spread, risk and emergency stop immediately before the broker order is sent.
- Add a safe revoke/pause path that cancels unclaimed commands and prevents claimed commands from being executed if authorization was revoked. Claimed commands require reconciliation, not blind cancellation or replay.
- Correct connector disconnect behavior: account disconnect must revoke or pause that account's authorization and command processing, without relying only on a user-wide permission flag.
- Make uncertain broker outcomes reconcilable using order/deal history and a durable external command identifier. Do not rely only on searching currently open positions by comment.
- Handle partial fills, broker-specific filling policies, ticket selection, and duplicate execution reports. The current trade record/reporting path is not sufficient to certify these cases.
- Check the MT5 terminal's external Python trading permission and provide clear diagnostics if it blocks API trading.

### P1 — complete the local connector data bridge
- Add authenticated endpoints for account snapshots, market candles/ticks, symbol specifications, open positions, and historical deals.
- Route analysis and account display through connector-supplied data for local accounts. At present some endpoints return HTTP 503 for connector-managed accounts, so connecting a live account does not yet provide full read-only analysis.
- Implement position modification and close commands through the durable queue; remove the current 503 placeholders only after end-to-end verification.
- Add connector installation packaging, secure token storage, token rotation/revocation, startup registration, and user-friendly reconnect/error handling.
- Support multiple MT5 accounts and multiple connector devices without accidentally selecting another account's latest connector.

### P1 — dashboard and user experience
- Load and display saved account authorization and connector status on refresh.
- Show the account's selected mode, consent time, risk limits, and a clear Revoke / Analysis only action.
- Let users configure limits rather than hard-coding the dashboard defaults.
- Distinguish queued, claimed, broker-confirmed, rejected, expired, and reconciliation-required states. Do not show “executed” immediately after a command is merely queued.
- Keep global user preferences separate from per-account authorization; document their interaction and avoid conflicting controls.

### P2 — automated verification and release
- Add backend tests for ownership isolation, consent required, live-account block, mode-to-command matching, revocation, stale heartbeat, stale command expiry, stale claim quarantine, risk limits, duplicate reports and uncertain broker outcomes.
- Add frontend typecheck/build tests and Windows connector unit tests using a mocked MetaTrader5 module.
- Add CI for Python lint/compile/tests, Alembic migration checks, frontend lint/typecheck/build, and connector packaging.
- Run migration against a clean database and a copy of an existing database; verify upgrade and downgrade behavior.
- Complete MT5 demo certification with a dedicated test account: connect, read data, manual approval, automatic mode, disconnect/reconnect, broker rejection, partial fill, restart during order submission, history reconciliation, and revoke during queued/claimed commands.
- Only after independent review and successful demo certification should live-account execution be considered. Live analysis must remain read-only until its data bridge is implemented and verified.

## Verification record

- GitHub confirms the repair branch points to the latest commit listed above.
- The changed source files were fetched back from GitHub after the push.
- The latest commit diff was inspected; it includes the account authorization endpoints, connector mode handling, and dashboard controls.
- No GitHub Actions run was found for the latest commit.
- No running PostgreSQL database, Windows MT5 terminal, broker demo account, or local build/test environment was available through the GitHub connection. Therefore migrations, pytest, frontend build, connector execution, and broker behavior are **not verified**.
- This checklist is a release blocker list, not a claim that the listed work has been completed.
