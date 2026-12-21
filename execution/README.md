# IB Execution Bot — setup & run (Oracle Cloud, no laptop)

The bot reads the live **D3+E1** signals from the dashboard's `data.json` (the
dip rule E, with an earnings filter on US dips, plus D3 pullbacks ranked after
every dip), reconciles them against your IB positions, and places entries,
exits and trailing-stop sells. It runs **twice a day** from cron on an
always-on Oracle Cloud VM - 23:35 UTC, plus a catch-up at 10:00 London time -
and your laptop stays off. WIKI.md "Start here → What is live now" has the
whole live set-up on one screen.

> **Boundary:** these are steps *you* perform. Since August 2026 the bot
> reaches IBKR over the Client Portal Web API with OAuth (`IB_BACKEND=web`,
> keys in `/root/oauth/`); the IB Gateway steps below are history. No
> credentials ever live in the code, and I never run the live-money loop for you.

## Safety defaults (change only when you're ready)
| Setting | Default | Meaning |
|---|---|---|
| `IB_PORT` | `4002` | IB Gateway **paper**; live = `4001`. Ignored with `IB_BACKEND=web`, the live setting. |
| `IB_BACKEND` | `socket` | The old IB Gateway connection. Both live trading paths set `web` (OAuth Web API). |
| `HK_ENABLED` | `0` | New Hong Kong buys off. Both VM trading paths set `1`: the 23:35 line since 2026-09-12, the catch-up script since 2026-10-27 20:51 UTC. Exits always run. |
| `CONFIRM_FIRST` | `1` | Prints each order, waits for your Enter. Set `0` for unattended. |
| `--dry` flag | off | With it, computes + prints, places nothing — and **writes nothing**: no `state.json`, no `data/bot_state.json`, no dashboard commit, no `/root/conid_cache.json` update (it is still read). Safe on the live VM to preview a run. Two caveats: it is *ignored* (with a warning) if you also pass `--publish-only`, and the zombie-gateway self-heal runs before it, so a dry run against a **wedged** gateway can still `pkill java` and force a 2FA re-login. |
| `MAX_ORDER_BASE` | 50000 | Per-order notional cap (base ccy). A **code** default since 2026-10-26 (was 20000): leave the env var unset on the VM. Every live run publishes the value in effect (below), so a leftover override shows. |
| `DAILY_LOSS_KILL` | 0.08 | The 8% kill switch's threshold - but the switch is **OFF** since 2026-10-26 (code flag `KILL_SWITCH` in `ib_bot.py` and `daily_signal.py`). Never "turn it off" with `DAILY_LOSS_KILL=0`: that blocks entries on every day that is not a new high. |
| `TARGET_POSITIONS` | 15 | Stock slots. Each entry is sized **free cash / free slots** since 2026-10-26. The 30% crypto sleeve is on hold and crypto entries are blocked. |

**The rules a live run actually traded with** (code defaults with any env
override applied) are published into `data/bot_state.json` as `"config"` at the
end of every live trading run: `max_order_base`, `target_positions`, `sizing`,
`kill_switch`, `fx_convert`, `own_hkd_funding`, `hk_enabled`, `park_mode`,
`market_filter`, `crypto_entries`, `entry_order`, the code `commit`, and under `"env"` the raw value of every
trading-rule variable set in that run's environment (a fixed whitelist -
nothing else from the environment is ever published). `publish_web.py` carries
it over unchanged every hour; it never writes its own. Check it after a deploy:
`env` should hold only what you meant to set (e.g. `HK_ENABLED`, `IB_BACKEND`).
Each live run overwrites it and `at` names the run, so it shows which
environment each trading path had - the 23:35 line and the catch-up script
are separate. **Both carry `HK_ENABLED=1`.** On 2026-10-27 the 10:00
catch-up published `hk_enabled` false with no `HK_ENABLED` under `env` (the
2026-10-26 23:35 run had `"HK_ENABLED": "1"`): at that run new HK buys were
blocked; exits were not. The owner added `export HK_ENABLED=1` to
`/root/monday_catchup.sh` at 20:51 UTC that day (line 8, checked with
`bash -n`, the old copy kept as `/root/monday_catchup.sh.bak`). The
2026-10-28 10:00 catch-up should publish `hk_enabled` true - check it. The
first run on the 2026-10-27 release (the 23:35 run that evening) should also
show `entry_order` "tier, then score, then 90-day momentum", and
`bot_state.json` should gain its `market_filter` block.

## One-time setup

> **History (IB Gateway era).** Steps A and B set up the first, Gateway-based
> bot. Today's VM is Oracle's Always Free `VM.Standard.E2.1.Micro` (x86,
> Oracle Linux 9). It reaches IBKR over the Web API with OAuth (keys in
> `/root/oauth/`, the `ibind` library), and its live schedule is
> `vm_ops/crontab.reference`. See WIKI.md "Platform part 2: the Oracle VM".

### A. Interactive Brokers (your account)
1. Download **IB Gateway** (not TWS).
2. Config → API → Settings: enable "ActiveX and Socket Clients"; **uncheck
   Read-Only API**; note the port (4002 paper / 4001 live); trusted IP `127.0.0.1`.
3. Make sure your **paper account** is active. For crypto, enable the Paxos/
   ZeroHash permission. Subscribe to market data for US/HK/JP/EU only when going live.

### B. Oracle Cloud VM (always-free)
1. Create an **Always Free** VM (Ampere/ARM Ubuntu is plenty). Save the SSH key
   **it gives you** — that key is yours alone.
2. Install IB Gateway on the VM + **IBC** (auto-restarts Gateway on IB's daily
   reset). Log Gateway in once; approve the 2FA on IBKR Mobile.
3. Install the bot:
   ```bash
   sudo apt update && sudo apt install -y python3-pip
   git clone https://github.com/btctree/multi-product-signals.git
   cd multi-product-signals/execution
   pip3 install -r requirements.txt
   ```
   That is `execution/requirements.txt` (`ib_async`, `requests`) — the bot's own
   two dependencies. The repo root's `requirements.txt` is the signal engine's
   list and is only needed for the test export below. Neither is what CI
   installs: GitHub Actions installs the pinned, hashed `requirements-ci.txt`.

## Test it (paper, no risk)
```bash
python3 ib_bot.py --dry        # prints exactly what it WOULD do; places nothing, writes nothing
python3 ib_bot.py              # paper port + confirm-first: asks Enter per order
```
Watch it for a few days against paper; confirm the orders match the dashboard's
Actions/exit alerts.

## Run the test suites
`run_all_tests.py` runs every `test_*.py` under a guard that blocks and fails any
access to `/root`. On the desktop, from `execution/`:
```bash
PYTHONIOENCODING=utf-8 IB_BACKEND=web python run_all_tests.py      # ends: ALL N SUITES PASS
```
**Not from a checkout under `/root`.** On the VM the repo is
`/root/multi-product-signals`, where the guard blocks the suite files themselves,
and `ib_bot.STATE` / `FILLS_LEDGER` inside it are the live files - so the guard
is not loosened. `run_all_tests.py` and `testenv.isolate()` (which the suites
call before importing a bot module) stop there with exit code 2.
Run them from a clean export instead (`git archive`, so no untracked live state
comes along):
```bash
rm -rf /tmp/mps-test && mkdir -p /tmp/mps-test && git -C /root/multi-product-signals archive HEAD | tar -x -C /tmp/mps-test && cd /tmp/mps-test && PYTHONIOENCODING=utf-8 IB_BACKEND=web python3.11 execution/run_all_tests.py
```
The four engine suites (`test_data_fetch`, `test_model_d3e1`, `test_sim_lines`,
`test_market_trend`) also need pandas and numpy under python3.11, which the
VM's bot environment does not install: add them in the export first
(`python3.11 -m pip install -r requirements.txt`), or treat the desktop run as
the gate for them. Six suites (`test_adopt`, `test_dashboard_0921`,
`test_day_close`, `test_filter_line`, `test_growth_card`, `test_trade_charts`)
also run the page's script under node; without node on the PATH they skip that
part and say so (all but `test_dashboard_0921` also accept node's path in
`MPS_NODE`). At `63feabac` the runner finds 46 suites (42 here, 4 in
`engine/`).

## Go live (your decision, your hands)
```bash
export IB_PORT=4001            # live Gateway
export CONFIRM_FIRST=0         # unattended (or leave 1 to keep confirming)
export IB_BASE_CCY=HKD
```
Schedule it daily at 23:35 UTC, after the hourly signal build of 23:05. The
live line, as read from the VM on 2026-10-27 (`vm_ops/crontab.reference`),
pulls the code first and sits in a `CRON_TZ=UTC` bracket inside a
London-timed crontab:
```
CRON_TZ=UTC
35 23 * * * cd /root/multi-product-signals && git fetch origin main -q && git reset --hard origin/main -q; cd /root/multi-product-signals/execution && IB_BACKEND=web IB_PORT=4001 CONFIRM_FIRST=0 HK_ENABLED=1 python3.11 ib_bot.py >> /root/bot.log 2>&1 && touch /root/ran_$(date -u +\%F)
CRON_TZ=Europe/London
```
⚠️ **Keep the bracket.** The rest of the crontab is London time. The line it
replaced on 2026-09-25, `35 0 * * *` in the London section (history), was
23:35 UTC in summer and would have been 00:35 UTC - inside the Tokyo session -
in winter. See the dated hazard under "Rollback / kill switches" below.

### The 22:40 UTC post-close build request (2026-11-17, owner's approval)

The 23:35 run decides the US only on a signal build that STARTED after the US
close + 90 min (22:30 UTC in winter, 21:30 in US summer), and GitHub's "hourly"
cron fires only 3 to 6 times a day - since 1 Nov only 3 of 11 nights had such a
build, so most nights every US exit and entry waited for the 10:00 London
catch-up. `post_close_build.py` (`/usr/bin/python3`, 3.9, stdlib + `gitpush`,
`runlock`, `market_clock`) runs from a VM cron line at 22:40 UTC Monday to
Friday. It writes `data/post_close_build.json` (`requested_at`, `for_close`,
`reason`), commits ONLY that file as `ib-bot` in a commit WITHOUT `[skip ci]`,
and pushes it with `gitpush.push_with_retry`; `daily.yml`'s push trigger (no
paths filter) builds signals, whose download starts after the settle. It does
nothing on Saturday and Sunday (UTC), before today's US settle, or when
today's request is already on `origin/main`; `--dry` writes nothing; it exits
1 on a failure and never raises. Log: `/root/post_close.log`. Tests:
`test_post_close_build.py`.

The line, in its own `CRON_TZ=UTC` bracket at the end of the crontab (the
ADDED block of `vm_ops/crontab.reference`):
```
CRON_TZ=UTC
40 22 * * 1-5 cd /root/multi-product-signals/execution && /usr/bin/python3 post_close_build.py >> /root/post_close.log 2>&1
```
It has been on the VM since 2026-11-17 08:59 UTC and has run every weekday
since. It was installed once, from Oracle Cloud Shell, after the release was
on `main` and a `:25` had pulled it. The line below is kept as the record of
how (one line - never paste several lines into the VM); it backs up the
crontab, refuses when the program is not on the VM yet, appends the two lines
only if absent, and prints `crontab -l`:
```bash
ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo sh -c "F=/root/multi-product-signals/execution/post_close_build.py; B=/root/crontab.bak-\$(date -u +%Y%m%dT%H%M%SZ)-\$\$; if [ ! -f \$F ]; then echo NOT INSTALLED - \$F is not on the VM yet, deploy first; elif crontab -l > \$B && [ -s \$B ]; then if grep -q post_close_build.py \$B; then echo ALREADY INSTALLED - crontab unchanged; else { cat \$B; echo CRON_TZ=UTC; echo \"40 22 * * 1-5 cd /root/multi-product-signals/execution && /usr/bin/python3 post_close_build.py >> /root/post_close.log 2>&1\"; } | crontab - && echo INSTALLED - backup in \$B; fi; else echo NOT INSTALLED - could not read the crontab; fi; crontab -l"'
```
More (the `daily.yml` checks, US summer and holidays, the dry run, the
one-line check and the one-line removal, what to look at after the first
22:40): DEPLOY.md, "The 22:40 post-close build request". The alarm below went
live with the deploy (the 23:35 line pulls `ib_bot.py`), the request with this
line; both are live since 2026-11-17.

### The hourly post-close retry (2026-12-16, owner: "auto retry every hour until data updated")

The 22:40 push also starts the V19 book job and the original model's shadow
job (both build on a change to `data/post_close_build.json`), and both now fail
red, committing nothing, when Yahoo's prices stop short of the last settled US
close. `post_close_retry.py` runs inside the existing `:25` line, after
`publish_web.py`'s own publish and push (`publish_web.publish_then_retry`; the
crontab is unchanged). It waits for D, the last NYSE session whose 22:40 UTC
request time has passed (`engine/nyse_holidays.py`: a US holiday is never D),
reads `origin/main`'s V19 book (`decided_on_close`, `as_of_bar`) and the shadow
curve's `as_of_bar`, and when either is short of D and the last request is at
least 55 minutes old, pushes the request again through
`post_close_build.commit_request` (the same one-file commit as `ib-bot`, under
the same lock) with `"attempt": n` and a new `requested_at`. The first retry
is 00:25 UTC after a 22:40 request that reached main, 23:25 when it did not;
that 23:25 book lands at about 23:29-23:34, just before the 23:35 run, and if
it lands after that run has read main it is never traded (the run saw a stale
book: stop sells only, no buys; V19 orders go only at 23:35).
No retry from 21:00 to 22:40 UTC on a weekday: from 22:00 the jobs take that
day's close as settled, so a retry whose runs start then would book it early
(21:25 is held too, for runs GitHub starts late). After 20 retries
for a close (counted per close, through the request file's history on
`origin/main`, so a US holiday's 22:40 request does not start the count
again) it stops and queues one Telegram alert (`alerts.enqueue`, once).
In the hold the retry answers "wait" before it takes the shared lock, so a
slow 22:25 publish line never blocks the 22:40 request; the 22:40 request
itself waits up to `REQUEST_LOCK_WAIT_S` (120 s) for that lock.
Known side effect, accepted: a retry push starts `daily.yml`, whose
`signals` concurrency group cancels a run in progress - on a night with
retries at 00:25/01:25 that can be the late-starting 00:20 daily universe
refresh, which is then lost for that day (the next day's runs it again).
V19 trading does not read it.
It only ever commits that file, so the V19 job's one-book-per-close rule
decides what is published; it never raises into the publish run. Log:
`/root/publish.log` (`current:`, `wait:`, `retry:`, `exhausted:`). Tests:
`test_post_close_retry.py`. More: `engine/v19_runtime/README.md`, "Fresh
prices and the hourly retry".

## What it does each run
1. Pulls `data.json` (today's D3+E1 signals, and `market_trend` for the shadow
   market filter) + each held product's card.
2. **Kill switch: OFF** since 2026-10-26 (owner decision; `KILL_SWITCH = False`
   in `ib_bot.py` and in the digest). Entries are no longer gated on the NetLiq
   peak, no HALT row is written. The gate's code and `kill_switch.py` are kept,
   so switching it back on is one line in each file (see "Kill-switch
   behaviour" below for how it works when on).
2b. **Hand-bought holdings the owner asked the bot to manage** (`execution/adopt.json`,
   since 2026-10-23): the exit loop below manages only holdings in `state['map']`,
   which the bot writes when IT buys, so a share bought by hand in IB gets no
   cut-loss, trailing, regime or time exit - and still takes a slot. To hand one
   over, add a line to `adopt.json`: `entry` = the signal close and `stop` = the
   signal's cut-loss (what the bot's own entry records), `entry_date` = the FILL
   day (the backtest's bars=0-on-fill-day rule; the bot's own 23:35 UTC buys
   stamp the signal day, one weekday earlier), optionally `hw` = the highest
   close since. Commit
   and push; the next run's git pull brings it. `adopt_holdings` seeds it into
   `state.json` once, logs `ADOPT <sym>` and adds an ADOPT notice to History. It
   refuses (logged, nothing changed) a holding not held long, an IB symbol that
   already belongs to another instrument, unusable numbers (stop must be below
   entry, hw not below it, entry_date a past or present YYYY-MM-DD), and a lot
   the fills ledger dates more than 10 days from `entry_date` - so an old line
   can never adopt a later re-purchase. Once adopted it is skipped, so lines can
   stay - but only a record of that lot counts as adopted: `map`/`pos` are never
   removed after a sale, so an older lot's leftover record is replaced (logged).
   `--dry` seeds in memory only. MSFT (2 shares, 2026-10-23) was the first.
3. **Exits first**: sells any holding that closed below its 200-day average, hit
   its trailing stop (the bot keeps an exact high-water mark in `state.json`),
   or has been held **>= 60 trading bars** (`MAX_HOLD_BARS`, the validated
   engine's time stop, restored 2026-08-01; counts weekdays since entry — a few
   days early per quarter vs true exchange bars, never late; 0 disables). All
   exits are close-evaluated, executed market-at-next-open. Positions opened
   before the time stop existed get their true entry date from the fills ledger.
   A market whose daily bar is still in session is left for a later run
   (`market_decidable`, 2026-09-17): on a local weekday from its open until 90
   minutes after its close, that market's holdings are not evaluated at all (no
   stop ratchet, no exit) and its BUY signals are skipped, each with a log line.
   The daily catch-up run (10:00 London time: 09:00 UTC in summer, 10:00 UTC
   in winter, so 10:00 UTC since 25 Oct 2026) therefore decides the US (its
   previous close, which counts when the 23:35 run deferred it because no
   signal build started between the US close + 90 min and 23:35 - since
   2026-11-17 the VM asks for that build at 22:40 UTC, `post_close_build.py`,
   and the bot alarms when it is still missing) and JP
   (settled 08:00 UTC), and defers EU, which is still trading. HK is deferred
   in summer by the clock. In winter the clock no longer defers it at 10:00
   UTC (past its 17:40 HKT = 09:40 UTC settle), but the build stamp (below)
   normally still does: the hourly signal build is scheduled at :05, so the
   build in hand at 10:00 started before 09:40 unless GitHub ran it 35+
   minutes late. In practice HK is decided at 23:35, and `HK_ENABLED` on the
   catch-up matters only on such days and on the 12:00 London retry (which
   runs only when the 10:00 run failed, and is past the settle on any build).
   No holiday calendar: a holiday counts as a trading day. The clock rule lives
   in `market_clock.py`, which the `/update` digest shares: a symbol whose market
   is still in session is listed there as "decided after the close", not as a
   SELL or BUY line. The data must be fresh too: a market is decided only when
   the build's `generated_at` (card first, else `data.json`) is at or after that
   market's last close + 90 min (`last_settled_close`). An older build defers the
   market exactly as the clock does (logged). Only when the newest build is more
   than 26 h old is one "signals are stale" alert queued per UTC day - a morning
   JP deferral to the 23:35 run is routine. A build with no `generated_at` is
   judged on the clock alone (logged). The `/update` and 23:40 digests mirror
   this build check too, as a label only: such a symbol is listed under
   "decided after the close" ("newest build started HH:MMZ, before its close
   settled"), one reason line per market, not as a SELL or BUY line.
4. **Entries** (rules of 2026-10-26, owner decisions):
   - **Order**: BUY and BUY/HOLD rows, by `(tier, -score, -mom)` - `tier` 0
     for the E rows, 1 for the D3 rows of the D3+E1 model, absent = 0 - so D3
     fills a slot only after every E candidate. Without a tier field this is
     the old score order. The digest uses the same filter and order. The
     History row names the kind when data.json carries it: "entry signal D3,
     score 72".
   - **Ties on score (since 2026-10-27, owner decision)**: `mom` is the card's
     raw 90-day momentum (0.62 = +62%), which the engine writes on every card.
     The score stops at 100 from +50%, so many rows tie there, and a tie used
     to keep the universe file's order; now the higher momentum goes first,
     as the backtest favoured (about +1pp a year, the live simulator's arm
     K5). A row without a finite numeric `mom` sorts after those with one at
     the same tier and score and never raises, so an older data.json gives
     exactly the old order. The engine's `production.action_rank` is the same
     key, and the published config's `entry_order` reads "tier, then score,
     then 90-day momentum".
   - **Crypto is not traded**: a `-USD` symbol or market `CRYPTO` is skipped
     before any IB call - no slot, no state. PAXOS is not offered by IBKR HK,
     and the crypto sleeve is on hold. Exits and the phone SELL are untouched.
   - **Slots**: free = 15 − stock holdings − working stock BUYs (SGOV, the
     parking ETF, never counts).
   - **Sizing = free cash / free slots**, worked out ONCE per run after the
     exits, the working-order reservations and the earmark freeze. Free cash =
     every balance net of what working orders and this run's entries claim,
     valued at the sizing rate - but not GBP (the month-end pass-through), not
     the HKD balance (only the bot's own HKD, when its pocket is known), and a
     balance with no rate is left out (a DEBT with no rate places no entries).
     Any read error: no entries this run, exits and the save/publish as usual.
     First run on the 2026-10-26 book: HK$78,351 / 4 free = **HK$19,588 a
     slot** (was NetLiq/15 = HK$14,800). Under this rule the last free slot can
     take up to the cap - one HK$50k order is ~22% of NetLiq.
   - **Per-order cap HK$50,000** (`MAX_ORDER_BASE`), and each order is cut to
     what ONE conversion can pay (own cash + the single largest other balance).
   - **Value guard**: the entry is re-priced at IB's quote first; more than 10%
     from the signal price and it is skipped (one of the two is wrong).
     Otherwise it is sized, funded and reserved at the higher of the two, and
     the limit is set from that same quote, never above cap × 1.01.
   - **Funding**: cash in the order's currency first, then ONE conversion from
     the largest other balance (`FX_FUND_NONBASE`, on). Since 2026-10-26 the
     bot's **own** stamped HKD pocket is one of those sources for a
     USD/JPY/EUR order - bounded by min(pocket, HKD held − earmark), less what
     working HK buys need ×1.03, less HK$100, and only while the pocket is
     known, the earmark frozen and every working order reserved. It never
     sells the operator's HKD, and **never use `FX_CONVERT=1` for this**: that
     pays every shortfall from HKD with no pocket or earmark check. An **HK
     buy** spends HKD only from the known pocket; with the pocket unknown it
     spends no HKD at all and is funded wholly by conversion into HKD.
4b. **Cash parking (SHADOW)**: after the entries, one log line - `park (SHADOW -
   nothing placed): ... -> would BUY n SGOV` (or SELL, or nothing) - on what
   parking idle USD in the SGOV T-bill ETF would do: keep 3 slots' worth of
   spendable USD, park the rest above US$1,000, unpark below half the buffer.
   Nothing is placed, and a live mode is not built. The 2026-10-27 buffer
   study kept 3 slots (2 equal; 0 and 1 lose, because SGOV round trips cost
   more than the days of interest) and found parking worth about HK$5 a year
   at HK$222k, so live parking is low priority. If it is ever built: a yield
   floor of about 1%, parked SGOV counted as cash for sizing, SGOV sold to fund
   buys, and a check that the account may hold a US-domiciled ETF. SGOV never
   takes a slot or a `state['map']` entry.
4c. **Market filter (SHADOW - log only; decided 2026-10-26, live since the
   2026-10-27 release `63feabac`, first trading run 23:35 UTC that day)**: the per-country
   rule the owner asked to test - no new buy in a market while its home index
   (US `^GSPC`, HK `^HSI`, JP `^N225`, EU `^STOXX50E`) closes below its 100-day
   simple average on its last finished bar; exits never gated. The engine
   publishes each index against its average as `data.json` `market_trend`
   (`engine/market_trend.py`, finished bars only, by `market_clock`'s settle
   rule). The bot (`MARKET_FILTER = "shadow"`) **sends every order exactly as
   it would without the filter** - the exit loop, slots, sizing, funding and
   placement never read it. It only:
   - logs the four markets once per run: `market filter (SHADOW - log only,
     ...): US above +0.26% (bar 2026-10-23) · HK below -6.60% ...`;
   - for each BUY it actually sends (after every existing check) in a market
     that is below: logs `shadow market filter: would have skipped <SYM> (<market>
     index <close> is <pct> below its 100-day average, bar <date>)`, adds
     `"shadow": "market filter would have skipped"` to that History row, and
     keeps `{time, symbol, market, pct}` in `state.json` `_market_filter_skips`
     (last 50);
   - publishes `"market_filter"` in `data/bot_state.json` - `mode`, the
     `markets` it read, `would_have_skipped` - which `--publish-only` and
     `publish_web.py` carry over like `"config"`. `--dry` logs, records nothing.

   A missing or malformed `market_trend` is "unknown" and tags nothing. The
   market is the row's own `market` field (as in the backtest), so CHF, DKK,
   SEK and NOK names are EU; crypto has no index. **Where to see it**: the
   Positions tab strip "Market filter · log only", the "filter would have
   skipped" label in History, the digest's Notes line, `/root/bot.log`, and
   until 21 Dec 2026 the "Sim: you with market filter (shadow)" line on the
   Growth vs S&P 500 card (2026-10-27 to 2026-12-21, display only, now taken
   off; its data is still built into `docs/sim_lines.json`, which nothing
   reads): the account with the skipped bot
   BUYs taken out, from this record (and the History tag once a row has
   rolled out of it) plus `data/filter_backfill.json` for the bot BUYs
   before it (`engine/build_filter_backfill.py`, by hand). That file was
   built at the 2026-10-27 deploy with `--first-live` "2026-10-27 21:00 UTC"
   and committed in the push: 46 bot orders, 39 lots, 2 skipped (7733 and
   7272). Re-run it only if it must be rebuilt, with the same `--first-live`,
   and commit it in its own push - see WIKI.md "The market filter". Nothing
   in `execution/` reads either.
   **Switch off**: `MARKET_FILTER = "off"` in `ib_bot.py` (and in
   `daily_signal.py` for the digest line). **A live mode is not built** -
   actually skipping orders needs the owner's approval after the shadow record
   has been read; any other value, `"live"` included, runs as shadow.

   **The trading model - `LIVE_MODEL` (build of 2026-12-15, ships OFF)**. The
   owner approved V19-Cap30-Live to replace D3+E1 (transition option A: the
   first V19 run sells what V19 does not hold and buys its book). Code flags in
   `ib_bot.py` - ONE switch: the digest reads the model the last trading run
   published (`bot_state.json` `config.live_model`):
   - `LIVE_MODEL = "D3E1"` (default): every D3+E1 rule exactly as above. With
     `V19_PLAN = "shadow"` each run also works out, AFTER every D3+E1 order
     of the run (so none of its reads can change an entry), from the positions,
     working orders and cash claims as they stood before the exits and entries,
     the V19 plan it WOULD send (`execution/v19_adapter.plan_v19`
     on `data/v19_target_book.json`, from this run's own reads: bot-managed
     holdings only, IB quotes, FX, trading NAV = managed holdings + the free
     cash the entry sizing uses + working V19 buys, the working orders and the
     market clock's settled US close), logs it (`V19 dry run (NOT traded ...)`),
     and after the D3+E1 entries asks IB's what-if preview
     (`iserver/account/<acct>/orders/whatif`, which places nothing) about every
     V19 instrument, once a day each, publishes it as `bot_state.json`
     `"v19"` (`mode: "plan"`) and **sends nothing for it**. The digest shows it
     as "V19 dry run - not traded". `V19_PLAN = "off"` silences it.
   - `LIVE_MODEL = "V19"` (a separate one-line commit, only on the owner's
     go): no D3+E1 exit or entry. **V19 places orders at the 23:35 UTC run
     only** (every DAY order then expires before the next evening run); the
     10:00/12:00 London catch-ups in V19 mode check stops and sell only, then
     publish. V19 manages only the bot's OWN shares (its stamped fills, or an
     adopt.json holding) - never shares the owner bought by hand - and never
     buys back a name sold from the phone until the book exits and re-enters
     it. **A stock is opened only on a V19 buy signal the bot read in a
     published book** (`SIGNALLED_ENTRIES_ONLY` in `v19_adapter.py`, owner
     18 Dec 2026): the book queues the buy for the next open, or one did at
     most 3 trading days ago and V19 has held the stock since (a missed order).
     A stock V19 bought before that, or that a replay of rewritten prices put
     into its past, waits for V19's next signal; its share stays in cash.
     Funds (TBF, USDU, BIL ...) follow the book. The signals are kept in
     `state.json` `_v19_signals`, from every book a run reads; one is forgotten
     when the book drops the stock or the bot holds it. A Tokyo or Hong Kong
     signal given on a US market holiday is in no published book and is
     missed. `False` is the rollback. When the plan is refused or the book is stale it checks each
     holding's stop (V19's, else the stored D3+E1 stop) on the settled close
     and sells only. The plan goes through the order path above:
     sells first, market at the next open; buys as DAY limits at the quote x
     1.005 on lots and ticks, behind the 10% guard (IB's quote against the book's close) and the one-pass
     funding clamp, under the stamped-HKD-pocket rule; the open-order guard
     (a symbol with a working order is never ordered again, so two runs a day
     never duplicate); no HK$50k cap, but no order above its planned value x
     1.01. 3042.HK and 3046.HK may be bought (HKEX lot 100), every other crypto
     never. SGOV parking off; the market-filter and timed kill-switch shadows
     tag nothing. A stale book (decided before the settled US close) buys
     nothing and sells only stocks at or below the last book's stop; a missing
     book falls back to the last good book kept in `state.json` `_v19_book`.
     A V19 buy is recorded `"model": "V19"` in `state.json` once it FILLS.
     The dry run asks IB's what-if for every V19 instrument (TBF, USDU,
     3042.HK, 3046.HK, the stocks) after the D3+E1 entries, once a day each.
   - **Own account** (`V19_OWN_ACCOUNT = True`, owner 20 Dec 2026, live from
     21 Dec): instead of copying the 2015 model's weights (`v19_adapter`), the
     evening run applies V19's rules to the account's own cash and holdings:
     `_v19_own_plan` reads the book's `own_facts`, the account's cash by
     currency (`_v19_own_cash`, the same pockets as `_free_cash_base`), its
     V19 holdings and the bot's fills since the last evening, then
     `v19_own.catch_up` (splits, dividends, fills, stops per close) and
     `v19_own.plan` (orders for the next open). The orders go through the same
     order path; `_v19_own_commit` stores `state["_v19_own"]` only after they
     are out. A repeat run for the same close (`v19_own.again`) sends only what
     IB did not take. Stops-only runs use the account's own stops
     (`stop_from` "V19, this account"). Refused (stops only) when the book or
     its facts are missing or stale, the facts' USD/JPY rate is more than 5%
     off IB's, or the trading money is under HK$1,000. Holdings it cannot
     explain are frozen and alerted daily. The 2015 model is the shadow line.
     Only the bot's own working buys ("mps-" stamp or the orders ledger) count
     as V19's money and places; the owner's hand orders only keep V19 off that
     name. The first evening (`new_state(takeover=True)`) sets the fund sleeve;
     a fund order cut by one-pass funding or refused leaves `retry` (the shares
     still missing): the next evening buys or sells only those, at most
     `MAX_RETRY` evenings in a row. Names the bot cannot buy (the owner holds the
     IB symbol by hand, crypto) are passed as `nobuy`, so the next signal gets the
     place and a fund's weight goes to BIL. A buy IB refused is kept in
     `_v19_own.ib_refused` and passed as `nobuy` for `V19_REFUSED_BARS` (15)
     sessions. With a stored record that cannot be read, the plan is refused and
     the stops-only pass falls back to each holding's stored `v19_stop`
     (fund parts never sold on it; a split IB has done is not taken for a fall). The nightly facts also price every name the account holds or may be
     handed (`own_facts.account_names`). Rollback to copy mode
     (`V19_OWN_ACCOUNT = False`) sells, at the next 23:35 run, every own-signal
     stock the 2015 book does not hold.
     Tests: `test_v19_own.py` (the rules), `test_v19_own_bot.py` (through
     `run()`); proof: `engine/v19_runtime/prove_own_account.py`.
   - **Rollback**: `LIVE_MODEL = "D3E1"` again. With `V19_UNWIND_ON_ROLLBACK =
     True` (default) the next run sells every holding a V19 run bought, market
     at the next open, so D3+E1 restarts from a clean book. Any value of
     `LIVE_MODEL` but exactly `"V19"` runs D3+E1 and sends no V19 order.
5. Saves state; disconnects. A live run that dies on an exception still saves
   `state.json` before the error propagates (logged `!! run aborted`), so an
   order already sent keeps its map entry and stops; it publishes nothing.
   `--dry` writes nothing on that path either. The orders that run did send are
   carried in `state["_unpublished_activity"]` and published by the next live
   run, so they still reach the dashboard's History instead of vanishing.

## One lock: the bot and the phone poller cannot both sell

Two processes on the VM can send an order: the trading run (`ib_bot.py`) and
the phone-command poller (`ib_commands.py`, every 10 minutes). Cron starts them
in the same minute, and nothing serialized them — so a phone SELL and the bot's
own exit for the same holding could both be sent, each having read the order
book before the other's order existed. Both fill at the open and the account is
left short a position no exit path ever closes (board review 2026-09-21).

`execution/runlock.py` is now the single lock: one exclusive OS file lock on
`/root/mps_run.lock` (override with `MPS_LOCK_FILE`; `fcntl` on the VM,
`msvcrt` on a Windows checkout so the tests run).

| Process | Waits | If it cannot get the lock |
|---|---|---|
| `ib_bot.py` live run (`run_locked()`) | up to **600 s** (`RUN_LOCK_WAIT_S`) | logs, alerts, exits **3** (`RUN_LOCK_EXIT`), having read and sent nothing |
| `ib_commands.py` poller | tries once (`wait_s=0`) | skips the turn; the commands are **not** marked done, so the next poll picks them up |

The run takes the lock before the signals are read and before IB is connected,
and holds it until `run()` returns — exits, entries, `save_state` and
`publish_state` are all inside it. The poller deliberately does not queue behind
a run: it waits for the next poll, which then reads a book that already holds
the run's exits. `--dry` takes no lock at all, so a preview never holds up a
real run. The lock is released by the OS when a process dies, so a crashed run
cannot leave the account locked.

## Crash safety and what alerts you

- **Atomic writes.** `state.json` and `commands_done.json` are written to a
  temp file, flushed, fsynced and `os.replace`d. A power cut or a kill mid-write
  can no longer leave a truncated file that the next run refuses to parse.
- **A run that DIES now tells you.** Before this, a run that raised — the IB
  session failing at 23:35, say — left a traceback in `/root/bot.log` and
  nothing else, while the publisher and the digest used other endpoints and
  stayed green: the dashboard looked fresh and the digest still listed a SELL
  that was never sent. One alert per UTC hour.
- **A held position whose product card 404s** alerts once per symbol per day —
  without its card the bot has no price, ATR or SMA200 to judge the exit on.
- **The phone-command poller alerts** when it cannot read GitHub or its
  done-list, once per outage, after ~30 minutes (`POLL_ALERT_AFTER_S = 1800`).
  A brief blip heals on the next poll and stays quiet.
- **A refused push is retried.** `execution/gitpush.py` `push_with_retry`
  (pull `--rebase --autostash`, up to 3 pushes, aborts a conflicted rebase,
  clears a stranded one, never raises) is used by `ib_bot.publish_state` and
  `publish_web`. A push that still fails leaves the commit local and the next
  `:25` reset drops it — as it always did.
- **A missing after-close build is said** (2026-11-17, message only). When
  a holding or a BUY candidate is deferred because the newest build started
  before its market's settled close, and the 22:40 UTC request for that close
  has had 30 minutes to build, ONE alert per market per close: "After-close
  update missing: ... US buys and sells wait for the next run (Tue 10:00 UTC)"
  when the next scheduled run can still decide that close, or "... close of
  ... is being MISSED" when it cannot (the 10:00 catch-up still behind on the
  US close; Europe, Tokyo or Hong Kong still behind at 23:35). Europe is ONE
  market: every European exchange, London included, shares one message per
  close (`_market_name`). A candidate counts only if the loop could otherwise
  buy it (`_entry_could_follow`: not London, whose pence are not scaled yet,
  and not refused by `entry_blocked_reason`); a London holding does count. A
  morning Tokyo or Hong Kong wait for the 23:35 run stays routine (logged
  only). It changes no order (`test_post_close_alarm.py`). The 26 h
  stale-signals alert is unchanged.
- **A dead VM is noticed from outside.** Every Telegram message comes from the
  VM, so a dead VM is silent. The hourly CI run checks the `updated` stamp in
  `data/bot_state.json` and warns (and messages Telegram) when it is more than
  3 h old — at least two missed publishes. While the VM is down, no stops and
  no exits run.
- **An orders-ledger line that cannot be written is said** (2026-12-16). The
  write in `ib_orders._record` used to fail without a word. Now every failed
  line is logged (`!! orders ledger NOT written`) and ONE alert goes out per UTC
  day (key `orders-ledger-unwritable-<date>`). The order is sent, or refused,
  exactly as before (`test_records_mirror.py` t5).
  **Limit: a full disk can silence the alert too.** The alert is a small file
  in the outbox (`/root/alert_outbox`), on the same disk as the ledger. When the
  ledger cannot be written because the disk is full, the alert file usually
  cannot be written either, so no Telegram message comes. The log line is then
  the only trace, and only if the log's own disk has room. The backstop is the
  hourly CI check above: it runs outside the VM, and a disk too full for a
  ledger line usually stops the publishes too, so after 3 h CI warns.

## Public copies of the VM-only records (2026-12-16, owner's approval)

Both publishers (`ib_bot.publish_state` and `publish_web.py`) call
`execution/records_mirror.py` after they write `data/bot_state.json`, and commit
what it writes in the same commit. Standard library only. It never raises, and
it only ever READS the VM files.

| File | What it is |
|---|---|
| `data/orders_ledger.jsonl` | Add-only, sanitized mirror of `/root/orders_ledger.jsonl` (`submit`, `submitted`, `declined` events). One `id` per source line, never written twice. |
| `data/bot_internal_state.json` | Sanitized copy of `execution/state.json` (stops, high-water marks, entry dates, run memos), rewritten only when it changes. A record only: nothing reads it back. |
| `data/activity_ledger.jsonl` | Add-only: every History row ever published. `bot_state.json` keeps only the last 100. The History tab reads this file, and uses bot_state's rows when it cannot be read. |

**Sanitized** means that before anything is written, `records_mirror.sanitize`
removes IBKR account ids (also glued to other text, as in `U<digits>_main`),
tokens and `key=value` secrets (the label quoted or not, camelCase too, as in
`'token': '...'` or `"accessToken": "..."`), `Authorization` headers, Telegram
tokens (also inside the API URL), session ids, e-mail addresses, IP addresses
(also at the end of a sentence), this machine's hostname and cloud-internal
hostnames. `/root` is written as `~`. Any value under a key named like a secret
(`token`, `password`, `session`, `account`, `host`, `ip`, `sessionToken`,
`x-api-key` and so on) becomes `[removed]`. One exception: in a dict keyed by
symbol (`map`, `pos`, `_phone_sold`, `_v19_pending`, `_v19_whatif`, the V19
book's ETF `files`), a ticker-shaped key is a ticker, so a holding in IP
(International Paper) is kept. A secret-named key inside it still loses its
value.

**Two publishers at once.** The hourly publish and a phone command can
overlap. New ledger lines are appended, never by rewriting the file. On the VM
each publisher takes an exclusive `flock` on the ledger, then reads it and
appends. So neither can drop the other's lines, and no line is added twice. If
the lock is still held after 20 s, the publisher appends anyway: nothing is
lost, but one line may appear twice (readers keep the first). Before
2026-12-17 the file was read and then replaced whole, so overlapping
publishers could drop each other's new lines.

**The activity seed.** The ledger starts with the 202 distinct rows found in
the 4,910 versions of `data/bot_state.json` on `main`, from 2026-07-20 09:00 UTC
to 2026-12-14 23:35 UTC. Two kinds of row are not recovered, because no
published version ever held them:

- orders from before the first publish (2026-07-20);
- rows from a run whose publish was lost.

The orders ledger and `state.json` were never in git. Their copies start with
the first publish after this change.

## Known refinements (history)
- **HK/JP board lots**: done. Japan uses 100-share lots, and Hong Kong uses
  HKEX's own per-stock table (`data/hk_board_lots.json`), since 2026-09-12.
- **FX funding**: done. Only the shortfall × 1.03 (HKD) or × 1.02 (others) is
  converted, and the stock order waits for the conversion to fill.
- **Crypto** entries are blocked in code since 2026-10-26 (PAXOS is not offered
  by IBKR HK; the crypto sleeve is on hold). The dashboard may still show BTC
  and ETH cards - the bot does not trade them.

## Rollback / kill switches (env vars on the VM, or code flags where marked)

⚠️ A rollback env var must be set in **every** site that runs `ib_bot.py`
without `--publish-only`, or the old behaviour persists in the sites you
missed. **Dump the real crontab first: `sudo crontab -l`** — that is the only
authority, and this file is a note about it.

What the 2026-09-22 Cloud Shell inspection found: the root crontab runs
under **`CRON_TZ=Europe/London`**, not UTC. The daily trading line was then
`35 0 * * *` = **23:35 UTC** while the UK was on BST (history: replaced on
2026-09-25, below), and the 09:00 and 11:00 UTC runs of that summer came from
`/root/monday_catchup.sh` (`0 10` and `0 12` London) rather than from
separate crontab lines.

**How many sites.** An earlier version of this file said three — the daily
line, the catch-up script, and a separate 09:00 weekday run — and so did
`_excluded_cash()`'s docstring in `ib_bot.py`. The live crontab read on 2026-10-27
(`vm_ops/crontab.reference`) has two: the `35 23` UTC line, and
`/root/monday_catchup.sh`, which the `0 10` and `0 12` London lines run (the
12:00 one a retry). Set a rollback variable in both - on the 23:35 line and
in the script - and **count them again from `crontab -l`** before relying on
this.

✅ **Was a dated hazard, fixed 2026-09-25.** The crontab is written in London
time, so when UK clocks go back on **25 October 2026** the old `35 0` line would
have become **00:35 UTC = 09:35 Tokyo** — inside the Japanese session — and
`.T` holdings would have been deferred on weekdays by the `market_decidable`
rule. The trading line alone is now pinned to UTC:

    CRON_TZ=UTC
    35 23 * * * cd /root/multi-product-signals && ... ib_bot.py
    CRON_TZ=Europe/London

so it fires at 23:35 UTC all year. Everything else keeps London time, including
the `0 10` / `0 12` catch-up lines (09:00 and 11:00 UTC in summer, 10:00 and
12:00 UTC in winter - so 10:00 and 12:00 UTC since 25 Oct 2026; the 12:00 line
is a retry that exits at once when the 10:00 run succeeded, marker
`/root/ran_<date>`) and the `40 23` digest (22:40 UTC in summer, 23:40 UTC in
winter, which puts it 5 minutes after the run rather than an hour before it).

⚠️ The catch-up script does **not** pull new code first. Two lines do
(`git fetch; git reset --hard origin/main`): the hourly `publish_web` line at
`25 * * * *`, so a deploy reaches the VM at the next `:25`, and the 23:35
trading line itself, just before `ib_bot.py`, so that run always trades the
newest `main`.

⚠️ **`HK_ENABLED=1` belongs on both trading paths** - the 23:35 line and the
catch-up script - like any rollback variable. Both carry it since 2026-10-27
20:51 UTC, when the owner added it to the catch-up script; at that day's 10:00
run it was missing (its published `config`: `hk_enabled` false), which blocked
only new HK buys at that run. It seldom matters there: since the clocks went back,
10:00 UTC is past Hong Kong's settle on the clock, but the build in hand at
10:00 normally started at about 09:05, before it (the hourly build runs at
:05), so the catch-up still defers HK unless GitHub ran that build 35+
minutes late; the 12:00 London retry, which runs only when the 10:00 run
failed, is past it on any build. In practice HK is decided at 23:35.

⚠️ **The repo copies of the VM set-up**: `vm_ops/crontab.reference` and
`vm_ops/monday_catchup.sh` hold the live text read from the VM on 2026-10-27
(Oracle Cloud Shell, `sudo crontab -l` and `sudo cat /root/monday_catchup.sh`),
each under a header saying how to read it. The script copy's
`export HK_ENABLED=1`, in a block marked APPLIED, was added on the VM at
20:51 UTC that day, after the reading (line 8, `bash -n` OK, backup
`/root/monday_catchup.sh.bak`). Refresh both after any change on the VM.
`setup_vm.sh` is still stale (IB Gateway era) and points to them; never
rebuild the VM from it.

| Change | Revert with | Effect |
|---|---|---|
| Time stop (2026-08-01) | `MAX_HOLD_BARS=0` | positions never exit on age |
| Bot FX out of HKD (off since 2026-07-30) | **do not** set `FX_CONVERT=1` | it would pay every USD/JPY/EUR shortfall from HKD with no pocket or earmark check - a margin loan against the operator's transfer money. The bot's own HKD is funded through the narrow pocket path instead |
| The 2026-10-26 package (free-cash sizing, HK$50k cap, value guard, crypto block, own-HKD funding, kill switch off, SGOV shadow, published config) | Prefer the code flags in the rows below, and `MODEL = "E"` in `engine/config.py` for the model alone. A whole-release revert must be prepared on a branch and tested. Its merge `0d96763d` was made by merging `origin/main` into the release branch and fast-forwarding `main`, so the old `main` is parent **2**: `git revert -m 2 0d96763d`, checked first with `git show -s --format=%p 0d96763d`. **Never `-m 1`**: that reverts only the VM's last state commit, live data files included. The 2026-10-27 release builds on it, so expect conflicts. Reverting single bot commits is not clean either: b419e921 and 312446ca touch the same `place()` call, and reverting only the bot also drops the tier sort and the crypto block while the engine keeps publishing D3 rows | the old NetLiq/15 sizing, 20k cap and 8% switch. No `state.json` change was made, so old and new code read the same state |
| Kill switch off (2026-10-26) | code: `KILL_SWITCH = True` in `ib_bot.py` AND `daily_signal.py` | the 8% gate as described below - never via `DAILY_LOSS_KILL` |
| Own-HKD funding (2026-10-26) | code: `OWN_BASE_FUND = False` in `ib_bot.py` | HKD is never a funding source again |
| SGOV shadow log (2026-10-26) | code: `PARK_MODE = "off"` | the log line stops; nothing else changes |
| Market filter shadow log (live 2026-10-27) | code: `MARKET_FILTER = "off"` in `ib_bot.py` (and `daily_signal.py`) | no filter log lines, History tags or new record rows; the page hides the strip once a live run publishes `mode: "off"`. Orders were never affected, so nothing else changes |
| V19 as the live model (switch commit, owner's go) | code: `LIVE_MODEL = "D3E1"` in `ib_bot.py` (the digest follows `config.live_model`) | D3+E1 trades again; with `V19_UNWIND_ON_ROLLBACK = True` the next run sells every V19-bought holding at the next open |
| V19 dry run (2026-12-15) | code: `V19_PLAN = "off"` in `ib_bot.py` | no plan, no what-if, `"v19"` published as `mode: "off"`; D3+E1 orders were never affected |
| Momentum tie-break (2026-10-27) | no code flag: revert `fe569d91` (bot + digest) and `9f7eb0e2` (engine) together on a branch, test, push | ties at the same tier and score fall back to the universe file's order. A `data.json` without `mom` already gives that order |
| All trading | comment out both trading paths on the VM: the `35 23` UTC line and the `0 10` / `0 12` London `monday_catchup.sh` lines (there is no gateway to stop) | exits stop too — see the kill-switch caveat |
| Kill-switch tripped by a deposit/withdrawal (only when switched on) | since 2026-10-23: enter it in `data/netliq_history.json` `flows`; the gate nets recorded flows out on its own (`kill_switch.py`). No `state.json` edit | entries resume at the next run (exits are never blocked) |

**Kill-switch behaviour (OFF since 2026-10-26; this is how it works when
`KILL_SWITCH = True`):** an 8% fall from the peak blocks **new entries
only** — exits (regime, trailing, time) always run (fixed 2026-08-06). The
trip is logged loudly and surfaced as a HALT row in the dashboard History and in
the digest. While it is off the run logs `kill switch: OFF`, the digest says
"Kill switch: off", `_peak_netliq` is no longer refreshed and
`_kill_peak_since` is inert.

**Since 2026-10-23 the peak is net of deposits and withdrawals**
(`execution/kill_switch.py`, shared by the bot and the digest). It is tracked in
trading wealth — NetLiq minus the net money paid in so far, from `flows` — so
a RECORDED deposit or withdrawal is neither a new high nor a fall. The old
cash-flow-naive peak (240,603, taken while the July deposit sat in the account,
before the 32,000 withdrawal) blocked entries on 28 Sep–1 Oct and from 15 Oct
while the real fall from the real high (230,661 on 13 Oct) never passed 5.4%.
Every run recomputes the peak from the published history; the stale
`_peak_netliq` is never read by the rule. A withdrawal you do NOT enter in `flows` still
reads as a fall, so keep `flows` current. After a GENUINE 8% fall, entries stay
blocked until the account recovers — deliberately: the pause after real losses
is intended. To override it after deciding to re-risk, set
`"_kill_peak_since": "YYYY-MM-DD"` in `state.json`: the peak is then taken only
from that day on. Editing `_peak_netliq` does nothing any more - it is only a
report of the peak used. Nothing is remembered between runs: the peak is
recomputed from the published history every time, so a flows entry made a day
late, or corrected, fixes itself at the next run. Date each flows entry the day
the money actually moved.

## Money in and out — two different routines

The dashboard's Calendar tab shows TRADING P&L, so any money that moves for a
reason other than trading has to be taken out of the comparison. There are two
ways to do that and **they are not interchangeable**. Pick by one question:
*is this money staying in the account?*

| | Money that STAYS (a real deposit or withdrawal) | Money PASSING THROUGH (arrives, waits, leaves) |
|---|---|---|
| Example | you top the account up to trade with; you take profit out for good | the monthly GBP deposit converted to HKD and withdrawn early the next month |
| What you do | add a `flows` entry by hand (below) | **earmark it** (below) |
| Put it in `flows`? | yes | **NO — never, neither leg** |
| Does the bot size against it? | only once it is in a currency other than HKD or GBP (since 2026-10-26 the HKD balance is left out of sizing, except the bot's own) | no |

### A. Money that stays — the `flows` list

`data/netliq_history.json` holds the daily NetLiq series (maintained
automatically by the hourly publish) plus a manual `flows` list. After a real
deposit or withdrawal, add an entry BY HAND:

    {"d": "YYYY-MM-DD", "amt": 23746, "note": "deposit GBP 2,250"}

(amount in HKD, positive = deposit, negative = withdrawal). Validate before
committing — a malformed file stops history updates (loudly) until repaired:

    python -m json.tool data/netliq_history.json

Then commit and push; the VM picks it up at the next :25 publish. The
kill-switch reads the same `flows`, so a recorded deposit or withdrawal needs no
separate reset (since 2026-10-23).

### B. Money passing through — the earmark, and NOT `flows`

⚠️ **Correction (2026-09-22).** Earlier operator notes said to enter a
pass-through in `flows` as well. **That instruction is wrong and must not be
followed.** Both publishers already write NetLiq *net* of the earmark
(`execution/earmark.py`, used identically by `ib_bot`, `publish_web` and the
digest), so a deposit earmarked on arrival never moves the published figure. A
`flows` entry on top of that subtracts the same money a second time: the
calendar reads a fake loss on the day it arrives and a fake gain on the day it
leaves. The 2026-09-19 experiment that added the day's earmark change back into
P&L had the mirror-image effect and was removed on 2026-09-22 — earmarked cash
now takes no part in the calendar arithmetic at all. It is published beside
NetLiq as `excluded_cash`; it is simply not P&L.

The routine, unchanged and correct:

1. The GBP deposit lands; convert it to HKD.
2. **Earmark it the same day** — Positions tab → the earmark box → the HKD
   amount → **Set**. The phone-command poller validates the author and writes
   `/root/excluded_cash`; it applies within ~10 minutes.
3. Withdraw it early the next month.
4. **Send 0** to clear the earmark once the money has left.
5. Enter **neither leg** in `flows`.

What the earmark actually does: the amount is excluded from net worth **and**
from what the bot may spend, so it cannot be spent on a position, and it
cannot ratchet the kill-switch peak either (the switch is off since 2026-10-26;
a real deposit or withdrawal needs only its `flows` entry: the kill-switch nets
recorded flows out on its own when it is on). It is
capped at the HKD actually held, so a stale marker can never exclude more money
than exists. **Clear it once the money leaves**, or NetLiq stays understated;
every run logs the amount loudly so that cannot go unnoticed. HKD that is held but not earmarked is flagged on the Positions
card ("is NOT earmarked, so it counts in net worth and P&L") rather than
hidden — if you see that warning and the money is a pass-through, earmark it. Since
2026-10-26 entries are sized from free cash, which leaves the HKD balance out
(only the bot's own stamped HKD counts) and the GBP balance too, and an HK buy
spends no HKD that is not provably the bot's - so an unmarked pot is no longer
spent or sized on; it still counts in NetLiq until earmarked.

*You bear the execution risk. Paper-verify first; the defaults keep you safe until
you deliberately switch them.*
