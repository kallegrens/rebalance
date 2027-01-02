# Rebalance

A calculator that tells you how to split your investment amongst your portfolio's assets based on your target asset allocation.

To use it, install the package and write a portfolio JSON file as described below.

## Installation

```bash
uv tool install rebalance
```

If you prefer a traditional package install instead of a uv-managed tool, use:

```bash
pip install rebalance
```

Release images are also published to GHCR:

<!-- x-release-please-start-version -->
```bash
podman pull ghcr.io/kallegrens/rebalance:v0.10.0
```
<!-- x-release-please-end -->

## Usage

```bash
rebalance portfolios/my_portfolio.json
```

Set `REBALANCE_OBJECTIVE` to change the default optimizer objective for both
`rebalance` and `rebalance-monitor`. An explicit `--objective` flag still wins.

## Container usage

The container image defaults to running `rebalance-monitor /config/portfolio.json`.
Mount your portfolio JSON at `/config/portfolio.json` and pass any additional
monitor flags after the image name.

```bash
podman run --rm \
  -e REBALANCE_APPRISE_URLS='ntfys://ntfy.example.com/your-secret-topic' \
  -v "$(pwd)/portfolios/my_portfolio.json:/config/portfolio.json:ro" \
  ghcr.io/kallegrens/rebalance:latest

podman run --rm \
  -e REBALANCE_APPRISE_URLS='ntfys://ntfy.example.com/your-secret-topic' \
  -v "$(pwd)/portfolios/my_portfolio.json:/config/portfolio.json:ro" \
  ghcr.io/kallegrens/rebalance:latest \
  --trade-non-triggered
```

If you prefer a file-based Apprise config, mount it into the container and set
`REBALANCE_APPRISE_CONFIG` to the mounted path.

The published image is built with `uv` on top of Astral's official uv base
images and installs the runtime environment from `uv.lock` using
`uv sync --locked --no-dev --no-editable`, so deployments stay pinned to the
same fully resolved dependency set that CI validates.

For local rootless Podman builds, the host must also provide `newuidmap` and
`newgidmap` plus valid `/etc/subuid` and `/etc/subgid` entries for your user.
If Podman fails with `exec: "newuidmap": executable file not found in $PATH`,
install the host package that provides those binaries, for example
`sudo apt-get install uidmap` on Debian or Ubuntu.

For a preflighted local build, run:

```bash
just container-build
```

## Scheduling the monitor

`rebalance-monitor` is a single-pass command: it fetches prices, evaluates the
band and leverage rules, sends any Apprise notifications, and exits. Run the
container every 15 minutes from cron, a systemd timer, Podman Quadlet, or a
Kubernetes CronJob. Do not keep the container running continuously unless you
intentionally wrap it in your own loop.

## Notifications

`rebalance` and `rebalance-monitor` can send notifications through Apprise.
The recommended setup is Apprise in the app, a self-hosted ntfy destination for
iPhone push, and optional e-mail destinations in the same Apprise config.

The notification hooks read configuration in this order:

1. `REBALANCE_APPRISE_URLS` for one or more whitespace-delimited Apprise URLs
2. `REBALANCE_APPRISE_CONFIG` for an explicit Apprise config file or URL
3. Apprise's default config discovery paths such as `~/.config/apprise.yml`

If rebalance discovers a default Apprise config on its own and you did not set a
tag override, it sends with the Apprise tag `rebalance` so a shared global
Apprise config does not accidentally fan out unrelated notifications.

Quick start with a single ntfy destination:

```bash
export REBALANCE_APPRISE_URLS='ntfys://ntfy.example.com/your-secret-topic'
rebalance-monitor portfolios/my_portfolio.json
```

Recommended Apprise config for ntfy plus e-mail fan-out:

```text
# ~/.config/apprise/apprise.conf
rebalance,rebalance-trigger=ntfys://ntfy.example.com/your-secret-topic
rebalance,rebalance-failure=ntfys://ntfy.example.com/your-secret-topic
rebalance,rebalance-failure=mailtos://_?user=alerts@example.com&pass=app-password&smtp=smtp.example.com&from=alerts@example.com&to=you@example.com
```

Optional routing overrides:

```bash
export REBALANCE_NOTIFY_TRIGGER_TAG=rebalance-trigger
export REBALANCE_NOTIFY_FAILURE_TAG=rebalance-failure
```

Privacy note for iPhone push: if you self-host ntfy and want instant iOS
delivery, ntfy still forwards a minimal poll request to `ntfy.sh` so Apple can
wake the phone. The full notification body stays on your ntfy server and is
fetched from there over HTTPS.

## Band-aware monitoring

The monitor command checks configured volatility bands using the total portfolio
value, including cash. Additions and withdrawals should therefore be represented
in the portfolio cash before running the monitor. Assets use a default band
width of `2.0 sigma`, where sigma is the asset's configured annualized
volatility (the Patreon Advanced-portfolio recommendation). The default
tolerance band is `50%` of the way from target to the outer band.

Per asset, you can override the symmetric band width with `band_sigma`, set
`tolerance_fraction` (for example `0.25` for the Grundportfölj), or set
`lower_band_sigma` and `upper_band_sigma` separately for asymmetric bands
(kept for backwards compatibility; the current Advanced guide uses symmetric
2.0 sigma bands for all asset classes).

When a band rebalance is triggered, the planner follows the guide's
"best + worst" method:

- an upper-band trigger is sold down to its tolerance band; freed cash buys
  the best-momentum fund plus the most-underweight fund (excluding the trigger),
  proportionally to current weights, without pushing the momentum fund above
  its upper band or the underweight fund above its target;
- a lower-band trigger is bought up to its tolerance band, funded by selling
  the worst-momentum fund plus the most-overweight fund;
- if momentum history is unavailable, the planner falls back to the most
  underweight / most overweight assets.

Target-zero assets are sold to zero. New positive-target assets start from
their JSON target. Non-triggered assets are frozen unless selected as a
buy/sell counterparty. If the tradable assets cannot use all available cash
without leaving their bands, the remainder stays as cash.

Set `"exclude_from_rebalancing": true` on an asset (typically the long-vol
instrument, e.g. GZUR/VOOL) to keep it out of band checks and trade planning.
Its value still counts in total capital, leverage, and timing-rule reference
capital; the rebalanced remainder is normalised to 100%.

```bash
rebalance-monitor portfolios/my_portfolio.json
rebalance-monitor portfolios/my_portfolio.json --trade-non-triggered
rebalance-monitor portfolios/my_portfolio.json --withdrawal 300000 --json report.json
rebalance-monitor portfolios/my_portfolio.json --max-withdrawal --json report.json
```

Use `--withdrawal AMOUNT` to plan a withdrawal in the portfolio common currency.
The monitor sells enough assets to fund the withdrawal and, when Nordnet leverage
is configured, also reserves any credit repayment needed so the projected
post-trade debt remains inside the selected leverage policy. A negative common
currency cash balance without `--withdrawal` is treated as an already-recorded
withdrawal request; do not use both at the same time. Use `--max-withdrawal` to
estimate the largest no-new-credit withdrawal that the same planner can fund
while staying inside the policy.

## Portfolio file format

Create a JSON file describing your portfolio:

```json
{
  "name": "My portfolio",
  "selling_allowed": false,
  "common_currency": "SEK",
  "conversion_cost": 0.25,
  "courtage_profile": "nordnet_germany_uk",
  "cash": [
    {"amount": 3000.0, "currency": "USD"},
    {"amount": 200.0, "currency": "CAD"}
  ],
  "assets": [
    {"ticker": "XBB.TO", "quantity": 36, "target_allocation": 20, "volatility": 10.0},
    {"ticker": "XIC.TO", "quantity": 64, "target_allocation": 20, "volatility": 15.0},
    {"ticker": "ITOT",   "quantity": 32, "target_allocation": 36, "volatility": 17.5},
    {"ticker": "IEFA",   "quantity": 8,  "target_allocation": 20, "volatility": 17.5, "band_sigma": 2.5},
    {"ticker": "IEMG",   "quantity": 7,  "target_allocation": 4, "volatility": 20.0, "lower_band_sigma": 1.5, "upper_band_sigma": 2.5}
  ]
}
```

`volatility` remains the annualized standard deviation used for band sizing.
If you omit all band sigma fields, the monitor uses `2.0 sigma`. Set
`band_sigma` to override both sides symmetrically, `tolerance_fraction` to
change the tolerance band, or set `lower_band_sigma` and `upper_band_sigma`
to override each side independently.

Set `courtage_profile` to `nordnet_germany_uk` to apply the built-in foreign-market
Nordnet Sweden schedule in the portfolio common currency. Use
`nordnet_stockholm` for Swedish-listed stocks and exchange-traded products
such as Virtune; that profile uses the 1/39/69/99 schedule with `Fast` modeled
as a flat 99 fee. A per-asset `courtage_profile` overrides the portfolio
default, which is useful when the same portfolio mixes German or UK listings
with Swedish-listed products. Courtage is added on top of any
`conversion_cost` FX spread and is shown in verbose rebalance output under
the `Courtage`, `Courtage Fee <CCY>`, and `FX Fee <CCY>` columns. Assets marked
with `fractional: true` are treated as courtage-free mutual funds.

## Nordnet leverage monitoring

`rebalance-monitor --json PATH` writes a JSON report on every run. When no band
has triggered, the trade rows are empty but the report still includes current
band statuses and leverage diagnostics.

Withdrawal-aware reports include top-level `withdrawal_plan` and, when requested,
`max_withdrawal`. Trade reports also include synthetic `withdrawal_rows` and
`financing_rows` entries so the external withdrawal and any Nordnet credit
repayment are visible next to the asset trades without being modeled as assets.

Nordnet margin debt is configured explicitly under `leverage`; do not represent
it as negative cash. Cash remains available for deposits, withdrawals, and normal
rebalancing capacity, while leverage analysis treats margin debt as a separate
liability.

```json
{
  "name": "My portfolio",
  "common_currency": "SEK",
  "leverage": {
    "provider": "nordnet",
    "margin_debt": {"amount": 370000.0, "currency": "SEK"},
    "drawdown_from_ath_pct": 0.0,
    "target_leverage": 1.41,
    "target_mode": "fixed",
    "drawdown_buffer_pct": 8.0
  },
  "assets": [
    {
      "ticker": "0P00018JII.ST",
      "quantity": 109,
      "target_allocation": 1.9,
      "lending_value": 80.0,
      "extended_lending_value": 85.0,
      "instrument_type": "fund"
    }
  ]
}
```

For Nordnet's advanced-portfolio policy, the default target leverage is `1.41x`
(the management article's Nordnet figure; the 2026-05-16 backtest update cites
1.37x, so this is configurable and should be chosen explicitly). Set
`target_mode` to `"drawdown"` to derive the target from the unlevered drawdown
and the bracket capacity with a configurable `drawdown_buffer_pct` (default 8%
to the next interest level). The default
fallback weighted lending value is `84.4%` (the current model portfolio's
approximate weighted extended lending value), and the tier-1 discount limit is
`40%` of lending value. If assets define `lending_value` and
`extended_lending_value`, the monitor computes the current weighted lending value
from actual live holdings instead of using the fallback. Positions with
`interest_discount_eligible: false` are excluded from the Plus approved-holdings
denominator and discount bracket, while their collateral lending value is still
included.

For Portfoljbelaning Plus level 1, the diversification check uses only approved
holdings, meaning positions with a positive ordinary `lending_value` that are
not explicitly `interest_discount_eligible: false`. The default Plus caps are
`20%` for one approved stock/ETF and `60%` for one approved fund of approved
holdings. Extended lending values additionally require the largest position to
be within the guide's extended-lending table (default `10%` for ETF/stock and
`30%` for funds of total portfolio value). The discount bracket is applied to
positions whose ordinary `lending_value` is at least `70%`.


## Diagnostics and timing rules

`rebalance-doctor` prints a human-readable and JSON diagnostic view: bands,
tolerance levels, distance in sigma, momentum, leverage/lending diagnostics,
config audit, and optional CSV quantity diffs.

```bash
rebalance-doctor portfolios/my_portfolio.json --holdings-csv fonder.csv --holdings-csv aktier.csv
rebalance-doctor portfolios/my_portfolio.json --no-momentum --json /tmp/doctor.json
rebalance-doctor portfolios/my_portfolio.json --timing
```

`rebalance-monitor --timing` (or `REBALANCE_TIMING_ENABLED=1`) evaluates the
three tactical timing rules (negative real rate, high credit spread, VIX/ATH)
and includes their state in logs/JSON. The VIX rule uses daily VIX high/low,
supports the guide's 1%-step buy ladder (default four steps), and uses the
unlevered portfolio excluding `exclude_from_rebalancing` assets as its
reference. Rule state and notification dedup state
are stored in `REBALANCE_STATE_FILE` (default `~/.cache/rebalance/state.json`).
Set `REBALANCE_NOTIFY_COOLDOWN_HOURS` to control how often an unchanged trigger
set may re-notify (default 24h). Mount a persistent volume for the state file
in container/Kubernetes deployments if dedup and rule state must survive pod
restarts.


## Web dashboard

`rebalance-web` serves a read-only dashboard (FastAPI + Jinja2 + lightweight JS)
with overview, holdings/bands, leverage, timing, rebalance preview, and
diagnostics pages.

```bash
REBALANCE_PORTFOLIO=portfolios/my_portfolio.json \
REBALANCE_STATE_FILE=~/.cache/rebalance/state.json \
REBALANCE_SNAPSHOT_FILE=~/.cache/rebalance/snapshot.json \
rebalance-web
```

Environment variables:

- `REBALANCE_PORTFOLIO` — portfolio JSON path (default `/config/portfolio.json`)
- `REBALANCE_REFRESH_MINUTES` — background refresh interval (default `15`)
- `REBALANCE_SNAPSHOT_FILE` — snapshot path (default beside state file)
- `REBALANCE_TIMING_ENABLED` — evaluate timing rules during refresh (default on)
- `REBALANCE_WEB_HOST` / `REBALANCE_WEB_PORT` — bind address (default `0.0.0.0:8080`)

The background loop refreshes on weekdays 09:00–17:00 Europe/Stockholm at the
configured interval (and refreshes immediately on startup or when the snapshot
is stale). It also evaluates notifications through Apprise (Pushover and/or
email) with the same cooldown/state logic as `rebalance-monitor`. `POST
/api/refresh` triggers an immediate refresh; `GET /healthz` is the health probe.

## Example output

```text
 Ticker      Ask     Quantity      Amount    Currency     Old allocation   New allocation     Target allocation
                      to buy         ($)                      (%)              (%)                 (%)
---------------------------------------------------------------------------------------------------------------
  XBB.TO    33.43       30         1002.90      CAD          17.52            19.99               20.00
  XIC.TO    24.27       27          655.29      CAD          22.61            20.01               20.00
    ITOT    69.38       10          693.80      USD          43.93            35.88               36.00
    IEFA    57.65       20         1153.00      USD           9.13            19.88               20.00
    IEMG    49.14        0            0.00      USD           6.81             4.24                4.00

Largest discrepancy between the new and the target asset allocation is 0.24 %.

Before making the above purchases, the following currency conversion is required:
    1072.88 USD to 1458.19 CAD at a rate of 1.3591.

Remaining cash:
    80.32 USD.
    0.00 CAD.
```
