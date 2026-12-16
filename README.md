# castanha-cli
<p align="center">
<img width="256" height="256" alt="pandeiros" src="https://github.com/user-attachments/assets/a19f23c6-47b2-4f2c-8efe-51ff2edbdf4b" />
</p>
Castanha is a personal CLI for the Caju employee app. It logs in through the OAuth/OIDC browser flow and downloads the account owner's own benefit statement as JSON and CSV.

Tested against Caju Android app **3.11.23** (`com.caju.employeeApp`, versionCode `1797009798`). Endpoints can change in newer app releases.

## Install

Requires Python 3.10+ and git.

```bash
curl -fsSL https://raw.githubusercontent.com/dccarbone/castanha-cli/main/install.sh | bash
```

With the optional MCP extra (Playwright, used by `castanha mcp setup`):

```bash
curl -fsSL https://raw.githubusercontent.com/dccarbone/castanha-cli/main/install.sh | bash -s -- --mcp
```

Then log in:

```bash
castanha login
```

The installer clones the repo to `~/.local/share/castanha-cli` (override with `CASTANHA_HOME`), links `castanha` into `~/.local/bin` (make sure it is on your `PATH`), and migrates state from the old `~/.local/state/pitanga` if it exists. Re-running it updates the install.

From a local checkout instead:

```bash
./install.sh
```

```bash
./install.sh --mcp
```

## Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/dccarbone/castanha-cli/main/install.sh | bash -s -- --uninstall
```

This removes the `castanha` command and the files in `~/.local/share/castanha-cli`, but keeps your login data. To also delete tokens, cookies and statements in `~/.local/state/castanha`:

```bash
curl -fsSL https://raw.githubusercontent.com/dccarbone/castanha-cli/main/install.sh | bash -s -- --uninstall --purge
```

## Motivation

The Caju employee app does not provide a native way to export the benefit statement. This project was created for personal use by the account owner to export their own statement (JSON/CSV) and to read their own balances and transactions through the Caju MCP server.

## Disclaimer

- **Own account only.** Use this software only with your own Caju account and your own credentials. Do not use it with accounts that belong to someone else.
- **Use at your own risk.** This software is provided "as is", without warranty of any kind. The author is not liable for any account block, rate limit, data loss, financial loss, or other damage caused by using this software.
- **No affiliation.** This is an independent, unofficial project. It is not affiliated with, endorsed by, or sponsored by Caju. Caju is a trademark of its respective owner (Empresa Brasileira de Benefícios e Pagamentos Ltda.).
- **Your responsibility.** You are responsible for using the software in compliance with Caju's terms of use and applicable law. Endpoints, tokens, and policies can change or be blocked without notice.
- **Local secrets.** Tokens, cookies, and statements stay on your machine under `~/.local/state/castanha/` and are never sent anywhere except to Caju's own services.

Licensed under the MIT License.

## Sample data (fictional)

The `examples/` directory contains completely fictional data for reference only:

- `examples/sample-statement.json` — raw paginated response shape
- `examples/sample-statement.csv` — flattened CSV output
- `examples/sample-mcp-balances.json` — MCP `get_my_benefit_balances` response shape

CSV preview (all values are invented; no real account, merchant, card, or transaction data):

| createdAt | action | amount_brl | status | paymentMethod | merchantName | cardMaskedNumber |
| --- | --- | ---: | --- | --- | --- | --- |
| 2026-02-01T03:00:00Z | CREDIT | 1200.00 | CONFIRMED | GENERAL | — | — |
| 2026-02-02T12:15:00Z | DEBIT | 24.50 | CONFIRMED | FOOD_AID | PADARIA EXEMPLO LTDA | 0000********0000 |
| 2026-02-03T18:42:00Z | DEBIT | 187.35 | CONFIRMED | FOOD_AID | MERCADO MODELO SAO PAULO BR | 0000********0000 |
| 2026-02-05T20:05:00Z | DEBIT | 59.90 | CONFIRMED | FOOD_AID | RESTAURANTE FICTICIO | 0000********0000 |
| 2026-02-06T09:30:00Z | DEBIT | 14.32 | REFUNDED | FOOD_AID | CAFE CONTO DE FADAS | 0000********0000 |
| 2026-02-08T11:20:00Z | DEBIT | 76.30 | CONFIRMED | FOOD_AID | EMPORIO EXEMPLO | 0000********0000 |
| 2026-02-10T08:10:00Z | DEBIT | 31.20 | CONFIRMED | FOOD_AID | PADARIA EXEMPLO LTDA | 0000********0000 |
| 2026-02-12T19:55:00Z | DEBIT | 219.90 | CONFIRMED | FOOD_AID | SUPERMERCADO FANTASIA | 0000********0000 |

Statement item JSON shape (fictional):

```json
{
  "hasNext": false,
  "items": [
    {
      "cursor": "MjAyNi0wMi0wMlQxMjoxNTowMC4wMDAwMDAwMDBa",
      "item": {
        "id": "sample-item-0002",
        "action": "DEBIT",
        "amount": 2450,
        "status": "CONFIRMED",
        "paymentMethod": "FOOD_AID",
        "type": "CREDIT_CARD",
        "createdAt": "2026-02-02T12:15:00.000000000Z",
        "data": {
          "merchantName": "PADARIA EXEMPLO LTDA",
          "description": "PADARIAEXEMPLOLTDA",
          "operationType": "PURCHASE",
          "cardMaskedNumber": "0000********0000",
          "cardType": "VIRTUAL",
          "mcc": "5462"
        }
      }
    }
  ]
}
```

MCP `get_my_benefit_balances` JSON shape (fictional):

```json
{
  "categories": [
    {
      "categoryId": "FOOD_AID",
      "categoryName": "Auxílio Alimentação",
      "balance": 42150,
      "transferableBalance": 0,
      "eligibleForTransfer": false
    }
  ],
  "canTransfer": false
}
```

## Login

```bash
castanha login
```

- Opens the Caju login page in Safari (macOS default). Use `--browser chrome` or `--browser default` to change it.
- Complete CPF, password and OTP/SMS in the browser.
- On macOS, the CLI registers a small local URL handler (`CastanhaCallback.app`) for `com.caju.app://` so it captures the final redirect and exchanges the code for tokens automatically.
- If auto-capture is not available (other OS or blocked handler), use `castanha login --paste` or `--no-open` and paste the final `com.caju.app://...` URL.
- Tokens are stored with mode 600 in `~/.local/state/castanha/tokens.json`. Override with `CASTANHA_STATE_DIR`.

The access token lasts 5 minutes and is refreshed automatically from the saved refresh token.

## Commands

```bash
castanha status                      # session metadata (never prints tokens)
castanha refresh                     # refresh the access token
castanha logout                      # delete saved tokens
castanha whoami                      # OIDC userinfo
castanha me                          # employee profile endpoint
castanha statements                  # last 365 days, paginated, JSON to stdout
castanha statements --from 2026-01-01 --to 2026-12-31 --out statement.json --csv statement.csv
castanha statements --employee-id <uuid> --from 2025-12-16 --to 2026-12-16 --limit 100 --order DESC
castanha api GET /v1/me --base api   # raw authenticated request (bases: bff, core, api)
castanha config                      # endpoints and settings

# MCP server (mcp.caju.com.br)
castanha mcp setup                   # capture edge WAF cookies from a real Chrome window
castanha mcp tools                   # list tools
castanha mcp call get_my_benefit_balances
castanha mcp call list_my_transactions --arg start_date=2026-12-01 --arg end_date=2026-12-15 --arg limit=20
```

`castanha mcp setup` needs the optional Playwright package (the system Chrome is used; no browser download):

```bash
.venv/bin/pip install '.[mcp]'
castanha mcp setup
```

The MCP endpoint sits behind the same edge WAF (Imperva). The saved cookies come from one real Chrome window and expire, so re-run `castanha mcp setup` if a request is blocked. Tools that can change account data (for example card block/cancel, balance transfer, address update) require `--yes`.

`statements` resolves the employee id from the access token claim. Use `--employee-id` or `CASTANHA_EMPLOYEE_ID` to override it. Output files are written with mode 600.

## MCP tools

The Caju MCP server (`https://mcp.caju.com.br/mcp`) exposes 30 tools. `castanha mcp tools` lists them with their parameters. Run any tool with `castanha mcp call <tool> --arg key=value`; use `--arg` once per parameter, or pass `--args-json` with a JSON object. Parameters marked with `*` are required.

Access column: **ro** reads data only, **rw** changes account data and needs `--yes`, **rw!** changes data and cannot be undone.

### Personal benefits and account

| Tool | Access | What it does | Required parameters |
| --- | --- | --- | --- |
| `list_my_companies` | ro | Lists all companies where you work, with the company id. | — |
| `get_current_user_info` | ro | Returns your employee profile in the Caju HR system, one per company that uses it. | — |
| `get_my_profile` | ro | Returns your full name and company name. | — |
| `get_my_benefit_balances` | ro | Shows the balance of each benefit in cents, the transferable amount, and transfer suggestions. | — |
| `transfer_my_benefit_balance` | rw | Transfers a value in BRL from one benefit to another. | `origin_category`*, `destination_category`*, `amount`* |
| `list_my_transactions` | ro | Lists your transactions (purchases, credits, refunds, transfers) by period, wallet, or card. Use `product=account` for the Conta Caju statement. | — |
| `get_my_transaction` | ro | Returns the detail of one transaction and says if it can be disputed. | `transaction_id`* |
| `get_my_home_address` | ro | Returns the home address registered at Caju. | — |
| `update_my_home_address` | rw! | Replaces your home address with the new address. | `zip_code`*, `street`*, `neighborhood`*, `city`*, `state`* |
| `list_departments` | ro | Lists the departments of a company. | `sponsor_id`* |
| `list_positions` | ro | Lists the job positions of a company. | `sponsor_id`* |
| `ping` | ro | Tests the connection and authentication, and returns the identity from the token. | — |

### Cards

| Tool | Access | What it does | Required parameters |
| --- | --- | --- | --- |
| `list_my_cards` | ro | Shows your physical and virtual cards with status, product, and the last 4 digits. | — |
| `find_my_cards` | ro | Finds your cards by status, product, and type without showing the list. Use it to get a `card_id`. | — |
| `block_my_card` | rw | Temporarily blocks a card. You can unblock it later. | `card_id`* |
| `unblock_my_card` | rw | Unblocks a card that you blocked. | `card_id`* |
| `cancel_my_card` | rw! | Permanently cancels an expired card. It does not order a new card. | `card_id`* |
| `get_my_card_delivery` | ro | Returns the last delivery of your physical card, with tracking and second-copy eligibility. | — |

### Team, HR, and approvals

| Tool | Access | What it does | Required parameters |
| --- | --- | --- | --- |
| `list_my_team_members` | ro | Lists the active employees below you in the company hierarchy, including indirect reports. | `sponsor_id`* |
| `list_my_team_vacations` | ro | Lists your team vacations by period, status, and name. | `sponsor_id`* |
| `list_my_team_vacation_deadlines` | ro | Lists team vacation periods that are close to expiring. | `sponsor_id`* |
| `get_employee_summary` | ro | Returns a summary of an employee: personal data, employment data, leave status, and groups. | `sponsor_id`* |
| `get_employee_registry` | ro | Returns hire date, probation period, and registration number of an employee. | `sponsor_id`* |
| `list_employee_history` | ro | Lists an employee's movements: hires, promotions, salary, role, department, manager, leave, and termination. | `sponsor_id`* |
| `list_employee_absences` | ro | Lists an employee's leaves and absences. It does not include vacations. | `sponsor_id`* |
| `get_employee_vacation_summary` | ro | Returns vacation balance and accrual/concession periods of an employee. | `sponsor_id`* |
| `list_employee_vacations` | ro | Lists an employee's vacations by period and status. | `sponsor_id`* |
| `list_employee_vacation_periods` | ro | Lists the history of an employee's vacation accrual periods. | `sponsor_id`* |
| `list_approval_items` | ro | Lists expenses and reimbursements that wait for a decision, with requester and status. | `sponsor_id`* |
| `get_approval_item` | ro | Returns one approval item with its current decision, steps, and history. | `sponsor_id`*, `approval_item_id`* |

## Endpoints used

| Purpose | Endpoint |
| --- | --- |
| OIDC realm | `https://auth.caju.com.br/realms/caju` |
| Authorize / token / userinfo | `/protocol/openid-connect/{auth,token,userinfo}` |
| Client | `employee-app`, PKCE S256, redirects `com.caju.app://home` and `com.caju.app://payments/pix-home` |
| Employee profile | `GET https://apigw.caju.com.br/v1/me` |
| Benefit statement | `GET https://services.caju.com.br/core/mobile-bff/v1/benefits/employee/{employeeId}/statement` |
| Statement item | `GET https://services.caju.com.br/core/mobile-bff/v1/benefits/employee/{employeeId}/statement_item/{itemId}` |
| MCP (Streamable HTTP) | `POST https://mcp.caju.com.br/mcp` (Bearer token with `caju-mcp` audience/scope; MCP protocol `2025-06-18`) |

Statement query parameters: `start_date`, `end_date`, `limit`, `cursor`, `order`, `product`, `payment_method`. Pagination uses `hasNext` and the last item's `cursor`.

## Notes

- The Caju edge (Imperva) blocks automated browser sessions. That is why the CLI uses a normal browser plus a local URL scheme handler instead of Playwright/CDP.
- The app's native `POST https://services.caju.com.br/core/idp/oauth2/authorize-challenge` exists but requires an undocumented `scope` value; it is not used by this CLI.
- No credentials, tokens, or statements are bundled in this repository.
