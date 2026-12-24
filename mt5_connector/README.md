# Acebot Windows MT5 Connector (first milestone)

This initial connector milestone authenticates to Acebot and reports local MT5 terminal/account health. It does **not** place trades yet. Order execution remains intentionally disabled until command authorization, idempotency, broker reconciliation and demo-account tests are complete.

## Setup

1. Install Python 3.11 or 3.12 on the Windows computer that runs the MT5 desktop terminal.
2. Open MT5 and sign in to the account you intend to link.
3. In PowerShell, enter this folder and run `python -m venv .venv`.
4. Activate it with `.venv\\Scripts\\Activate.ps1`.
5. Run `pip install -r requirements.txt`.
6. Copy `.env.example` to `.env` and fill in the API URL and one-time connector token generated from the authenticated Acebot dashboard/API.
7. Run `python main.py`.

Keep `.env` private. Do not commit the connector token to GitHub. The connector makes outbound HTTPS requests; it does not require router port forwarding.

## Current limitation

The connector currently reports terminal status and account identity. It deliberately does not claim queued commands or send orders. The next milestone is a tested execution adapter with command leasing, idempotency, broker-side result reconciliation and demo-account validation.
