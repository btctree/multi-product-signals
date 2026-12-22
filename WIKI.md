# Multi Product Trading System Wiki

*Written 2026-09-17 (code at commit dc1e520). Revised 2026-09-25 for the fix round of 2026-09-22 (`0e0d05a`) and the dashboard work after it. Revised again from 2026-10-26 to 2026-10-28 for the releases of 26 October (`0d96763d`) and 27 October (`63feabac`), on 9 November 2026 for the fill-currency and position-card release (merge `18e7e6f9`), on 17 November 2026 for the 22:40 UTC post-close build request and its alarm (an ops timing fix, no trading rule change), and on 21 November 2026 for the studies of 19 to 21 November, the owner's choice to keep the market filter log-only, and the 22:40 request and the timed kill switch now running (documentation only: no code and no trading rule changed). This file in the repo is the living copy: change it in the same round as the code.*

> **What is live now (21 November 2026):** see [Start here → What is live now](#what-is-live-now-21-november-2026). Since 17 November the VM asks GitHub for a signals build at 22:40 UTC, after every market has settled, and the bot says so when that build is missing - see [The 22:40 post-close build](#the-2240-post-close-build). New on 21 November, with no code change: the owner chose to keep the market filter log-only ("Route A"), and the studies of 19 to 21 November are in the [Research decisions log](#research-decisions-log). The 25 October clock change passed as planned: the nightly trading run stayed at 23:35 UTC, and the catch-up run moved to 10:00 UTC (it keeps London time). See [Platform part 2 → The clock change on 25 October](#the-clock-change-on-25-october-2026-fixed).

## Start here

Multi Product is a robot that invests a real brokerage account on its own, twice a day, across US, European, Japanese and Hong Kong shares. A person sets the rules and watches; the machines do the daily work.

It has three moving parts. A **signal factory** on GitHub downloads prices every hour and decides which shares look attractive. A **trading bot** on a rented cloud computer reads those decisions and places real orders with the broker, Interactive Brokers. A **phone dashboard** and a **Telegram chat** show what happened and let the owner step in.

The account is in Hong Kong dollars (HKD). The owner also uses HKD to move money in and out every month, so the bot must never sell the owner's HKD. Since 2026-10-26 it may sell only HKD it bought itself (its stamped "pocket"), to pay for a US, Japanese or European buy. The general switch that would let it sell any HKD, `FX_CONVERT`, stays off.

### What is live now (16 December 2026)

**21 December 2026: V19 runs on this account's own money; the 2015 model becomes the shadow** (owner, 20 December: "build it, and go live. the v19 from 2015 run as shadow"). Until now the bot copied the holdings of the V19 model that has run since May 2015. That model is now about 16 times the account, so its stocks mostly could not be bought here and the account held only funds. Now the bot applies V19's own rules to the account's own cash and holdings every evening: its buy signals, cut-losses and break-even raise, the 180-session limit, the stock limit that follows the market, its trims, top-ups and re-expansions, and the fund sleeves (TBF, USDU, BIL, and the others when calm).

- **How it works:** the nightly GitHub build adds the facts the rules need to the book, as `own_facts` (`engine/v19_runtime/own_facts.py`): the last 8 closes of every stock signalled in the last 200 sessions, fund prices and scores, exchange rates, the market flags, and tonight's ranked signals. The bot (`execution/v19_own.py`, standard library only) keeps the account's side in `state.json` `_v19_own` and decides from both. The 2015 model's holdings are still in the book and on the Model tab, for comparison only. The switch is `V19_OWN_ACCOUNT = True` in `execution/ib_bot.py`. `False` goes back to copying the 2015 model, which is a full swap, not a pause: at the next 23:35 UTC run copy mode sells every stock bought on this account's own signals that the 2015 model does not hold, and buys the 2015 model's weights.
- **The first evening:** the account already holds TBF and USDU from copying. The first evening sets the fund sleeve to V19's own weights for this account at once (the idle cash goes mostly to BIL) instead of waiting for the next 15-session rebalance. A fund buy that one currency conversion cannot pay in full, or that IB refuses, is sent at the size it can pay; the next evening buys only the shares still missing (no new weights, no other fund touched), and after two such evenings it is left to the next rebalance.
- **What was proven:** run night by night beside the engine over 299 start dates from 2015 to 2026 (about 72,000 nights), with every night's state written to JSON and read back, the bot's module placed exactly the engine's orders on every night of every start. Planning on the last close, as the live bot must, and filling at the real next open, the average one-year return was 23.4% against the engine's 24.0%.
- **What was not proven:** that these rules make more money than copying. The fair comparison on 20 December gave +4.0 points a year over 118 one-year starts, with a range from -3 to +9: a lead, not proof. The 28% a year headline is one backtest on today's stock list.
- **Safety:** the bot buys nothing when the book is stale, missing its facts, or its exchange rate disagrees with IB's by more than 5%. A buy order the owner places by hand is not V19's: its money is not counted as V19's and it takes none of V19's 10 places, and V19 sends nothing in that name while it waits. A stock or fund the owner holds by hand is left to the owner: V19 gives that signal's place and money to the next signal, and a fund's share to BIL. A buy IB refuses (the pre-trade check, or the order itself) is left out of V19's plan for 15 sessions, so one refused name cannot hold back every evening's plan; the evening of the refusal still follows the pre-trade rule (nothing sent when the plan also sells). When V19 holds a name both as a stock and as a fund (GLD, SLV, PDBC), the stock's cut-loss sells only the stock part. A holding whose share count or price it cannot explain (a split it cannot match, unexplained shares) is frozen: no order for it, and a daily Telegram alert. Everything else in the order path is unchanged: the 10% quote guard, the stamped-HKD-pocket rule, the open-order guard, and the 23:35 UTC order window. The rule "stocks only on a fresh signal" (next paragraph) was for copying; the own rules buy only on a signal by design.

**21 December 2026: the Growth card's model lines.** The Positions tab's Growth vs S&P 500 card now shows this account, the S&P 500, the Dow and the Nasdaq-100, and three model lines: V19-Cap30-Live, D3+E1 and D3+E1 with market filter, each simulated from 20 Jul 2026 in cash with the account's HK$208,327 and brought up to date every night by the new job `growth-sims.yml`, add-only (`data/growth_sim_*.json`). The Sim lines and the Original model lines were taken off at the owner's request. See [the Growth card](#positions-tab) below. Nothing here touches trading.

**16 December 2026: the live trading model switched from D3+E1 to V19-Cap30-Live** (owner: "switch it now"). The switch is `LIVE_MODEL = "V19"` in `execution/ib_bot.py`. V19 places orders only at the 23:35 UTC run, so its first trades are at the 23:35 UTC run on 16 December: option A, all at once - it sells what V19 does not hold and buys the V19 book (`data/v19_target_book.json`, built on GitHub after the 22:40 UTC request). The 10:00 and 12:00 London runs only check stops. It sells only the bot's own shares, never the owner's, and keeps the stamped-HKD-pocket rule. D3+E1 now runs only as nightly shadow lines on the Model tab and the Growth card. **Rollback:** set `LIVE_MODEL = "D3E1"` and push; with `V19_UNWIND_ON_ROLLBACK = True` the next run sells the V19 holdings so D3+E1 starts clean. Evidence, stated plainly: V19's 28.06% a year / -13.91% worst fall / 42.5% win rate are one backtest on today's stock list; the owner waived the corrected-list test. The table below describes D3+E1 as it ran until the switch.

**Stocks are bought only on a fresh V19 signal (owner, 18 December 2026).** V19 buys a stock at the one open after its buy signal and never chases it. The bot used to buy whatever V19 already held as well. Now it opens a stock only when that night's book queues V19's own buy for the next open, or when a book did so at most 3 trading days ago, the bot's order missed, and V19 has held the stock since. Anything else is listed as skipped, with the date V19 bought it, and its share stays in cash. Funds (TBF, USDU, BIL) follow the book every night as before, because V19 decides their size afresh from current prices.

- **Why:** the nightly rebuild re-reads old prices, and when Yahoo changes those, V19's past trades change too. PANW was in the book on 16 December, out on the 17th and back on the 18th, with no new signal (its only one was on 3 December).
- **What it does not fix:** a rewritten past can still drop a stock the account holds, and the bot then sells it. That needs V19's holdings to be carried forward instead of rebuilt each night, which is still open.
- **What the test said:** over 129 monthly start dates, taking over V19's open stocks did better than waiting for new signals about two times in three (about 1.4 points in the first month). So the reason for the rule is that each buy can be traced to a signal published on the night, not a higher return.
- **Switch:** `SIGNALLED_ENTRIES_ONLY` in `execution/v19_adapter.py`; `False` goes back to buying the whole book.

This is the system as it runs today, after the releases of 26 October (`0d96763d`, pushed about 10:51 UTC) and 27 October (`63feabac`, pushed about 20:49 UTC), the FX funding fix of 5 November, and the release of 9 November (merge `18e7e6f9`): fill currencies, the Calendar's day sheet and the new position cards. The 17 November work is live too. The after-close alarm came with release `27d26744`, pushed on 17 November at about 01:50 UTC. The 22:40 UTC post-close build request has run every weekday since its cron line was installed on the VM on 17 November at 08:59 UTC. The kill switch with a timer has run in log-only mode since the 5 November 23:35 UTC run (merge `716b5e20`). No code has changed since 17 November. On 21 November the owner chose to keep the market filter log-only. The sections below explain each line.

| Part | What runs | Since |
| --- | --- | --- |
| Stock signals | **D3+E1** (`MODEL = "D3E1"` in `engine/config.py`; `MODEL = "E"` is the one-line rollback). It buys a sharp dip in a strong uptrend (E), but skips a US dip whose earnings per share are shrinking (E1). It also buys a pullback that held the 0.618 level (D3), ranked after every dip | 2026-10-26 |
| Order of buys | Tier (dips first), then score, then raw 90-day momentum (`mom` on each card), so equal scores go to the stronger stock. The research called this tie-break "A" | 2026-10-27 |
| Exits | Unchanged: a close below SMA200, the trailing stop checked on the close, or 60 bars held; sold at the next open | — |
| Slots and size | 15 stock slots. Each buy gets free cash ÷ free slots, worked out once per run, at most HK$50,000. It is re-priced at IBKR's quote first, and skipped if the two prices are more than 10% apart | 2026-10-26 |
| Kill switch | Off. The code is kept; switching it back on is one line in each of two files. Its timed version runs in shadow (next rows) | 2026-10-26 |
| HKD | The bot may sell only HKD it bought itself (its stamped pocket), to pay for a USD, JPY or EUR buy. It never sells the owner's HKD. `FX_CONVERT` stays 0 | 2026-10-26 |
| Crypto | Never bought. IBKR Hong Kong does not offer the PAXOS route, and the crypto sleeve is on hold | 2026-10-26 |
| Trading runs | Two a day: 23:35 UTC, and the catch-up at 10:00 London time (10:00 UTC in winter). A 12:00 London retry runs only when the 10:00 run did not succeed | — |
| Post-close build request | At 22:40 UTC Monday to Friday the VM pushes `data/post_close_build.json` in a commit without `[skip ci]`, so GitHub builds signals after every market has settled and before the 23:35 run (`execution/post_close_build.py`). Before it, most nights had no build between the US settle and 23:35, and US exits and entries waited for the catch-up. Ops timing only; no trading rule changed. See [The 22:40 post-close build](#the-2240-post-close-build) | 2026-11-17: the cron line was installed on the VM at 08:59 UTC and the first request went out at 22:40 UTC. It has run every weekday since ([DEPLOY.md](DEPLOY.md) keeps the install commands) |
| After-close update alarm | When a run still reads a build from before a market's settled close, one Telegram message per market and close (US, Hong Kong, Tokyo, and Europe as one market): "After-close update missing" while the next run can still decide that close, or "is being MISSED" when it cannot. Message only: no order changes. See [The after-close update alarm](#the-after-close-update-alarm) | 2026-11-17: release `27d26744`, pushed about 01:50 UTC; the 10:00 UTC catch-up that morning was the first run with it |
| Hong Kong buys | Allowed at both trading runs (`HK_ENABLED=1`) | 23:35 run since 2026-09-12; catch-up since 2026-10-27 20:51 UTC |
| A working order whose cash cannot be reserved | No new buys that run; exits still run | 2026-10-26 |
| FX funding check | A conversion that buys the pair's base, such as USD to EUR, must also fit IBKR's hold of about 5% plus the fee. The order is cut to fit rather than refused. See [IB's hold on a BUY-side conversion](#ibs-hold-on-a-buy-side-conversion) | 2026-11-05 |
| Fill currencies | IB's trades feed sends no currency, so the bot works it out from the venue the trade went through (`execution/venue_ccy.py`). The table now knows Japannext and Chi-X Japan (yen), the US-only venues (dollars), Copenhagen, Stockholm and Oslo, and has Swiss EBS fixed to francs. A fill that still has no currency takes it from the same stock's earlier rows in the ledger, and a row written with a guessed currency is repaired in place at the next run. One trading effect: a Japanese stock's first fill on Japannext or Chi-X Japan no longer makes the bot distrust its HKD pocket for that run. See [Step 1: capturing fills](#step-1-capturing-fills) | 2026-11-09 |
| Position cards and the day sheet | Every bot card shows Total P&L and Today's P&L in HKD, its paid price, price now and cut-loss, and how long it has been held of the 60-day limit. A holdings summary sits above the cards, and net worth shows Today with a link to the day's breakdown. The Calendar's day sheet never prints a wrong-currency or not-yet-recorded trade as profit. The Growth card's notes fold away. Display only. See [Positions tab](#positions-tab) and [Calendar tab](#calendar-tab) | 2026-11-09 |
| Market filter | **Shadow.** It logs and tags each BUY it would have skipped, and every order is still sent unchanged. A live mode is not built. On 21 November 2026 the owner chose to keep it log-only ("Route A"). A test the same day found no rule that can be read from the log to switch it on. See [Kept log-only, and why the log cannot decide](#kept-log-only-and-why-the-log-cannot-decide-21-november-2026) | 2026-10-27 |
| Kill switch with a timer | **Shadow.** The rule the 5 November study tested: a day-end close of trading wealth 8% or more below its peak would block new buys for 20 weekdays, and then the peak resets. It logs and tags each BUY it would have blocked, publishes `kill_switch_shadow` and draws a Sim line. Every order is still sent unchanged. A live mode is not built. Its record shows one trip, on the 5 November close: NetLiq HK$209,944 against the line of HK$212,208, 8.98% below the peak of HK$230,661. It would block new buys from 5 November until the 23:35 UTC run on 2 December. At the 21 November 10:00 UTC run that was weekday 12 of 20, with NetLiq 11.72% below the peak. See [The kill switch with a timer](#the-kill-switch-with-a-timer-shadow-log-only) | 2026-11-05: merge `716b5e20`; the 23:35 UTC run that day was the first with it |
| SGOV cash parking | **Shadow.** It logs what it would park and places nothing. A live mode is not built | 2026-10-26 |
| Published rules | Every live run writes the rules it actually ran with into `data/bot_state.json` as `config` | 2026-10-26 |
| Dashboard | The header shows the research 70/30 figure: 51.6% win rate, 31.8% a year, −28.7% worst fall (stocks only: 53.1% / 22.5% / −26.9%). The bot cannot earn that. The Growth card has ranges All/6M/3M/2M/1M, and tapping a row hides its line. Besides the account and three indexes it has three model lines, V19-Cap30-Live, D3+E1 and D3+E1 with market filter, each simulated from 20 Jul 2026 in cash with the account's HK$208,327 and brought up to date every night, add-only (`data/growth_sim_*.json`, job `growth-sims.yml`). The four Sim lines and the two Original model lines were taken off on 21 Dec 2026 (owner's request) | 26 and 27 Oct; model lines 21 Dec 2026 |
| On hold or not built | The M1 Bitcoin slot, the 30% crypto trend sleeve, a live market filter, a live kill switch with a timer, live SGOV parking | — |

**Checked.**

- The 2026-10-27 23:35 UTC run published `entry_order` "tier, then score, then 90-day momentum" in `config`, and a `market_filter` block in `bot_state.json`.
- The 2026-10-28 10:00 UTC catch-up ran with `hk_enabled` true. The shadow filter tagged one buy it would have skipped: 4661.T, with the Nikkei 3.9% below its 100-day average. The order was still sent.
- The stale earmark marker of 21,898 from the 28 October pass-through was cleared on 4 November: the owner sent `EARMARK: 0` at 20:15 UTC, and `earmark_marker` reads 0 from the 20:20 UTC state.
- The FX fix went live as `aace4aa7`: the 2026-11-05 10:00 UTC run published `ib_fx_buy_hold` 1.05 in `config`.
- The kill switch with a timer is running. The 2026-11-05 23:35 UTC run was the first to publish `kill_switch_shadow` "8% / 20 weekdays, log only" in `config`. The `kill_switch_shadow` block in `bot_state.json`, as the 2026-11-21 10:00 UTC run wrote it, has `status` "ok" and one trip, on the 5 November close: NetLiq 209,944 against the line 212,208, 8.98% below the peak of 230,661 (set at the 13 October close). `block_start` is 2026-11-05 and `block_end` 2026-12-02. At that run the block was on weekday 12 of 20, and NetLiq 203,620 was 11.72% below the peak. The 12 BUYs sent since the trip, from COP on 6 November to ALLE on 20 November, all carry the "kill switch would have blocked" tag, and all were sent.
- The 22:40 post-close build request is running. Its cron line was installed on the VM on 17 November 2026 at 08:59 UTC, and a dry run just after it answered "refused: too early", which is right before the US close has settled. The repo holds one request commit for every weekday since, each at 22:40 UTC: 17 November (`910f931b`), 18 November (`703007cf`), 19 November (`c223e69d`) and 20 November (`b5f501f6`). The 17 and 18 November requests each started a push build that succeeded (checked on 19 November). The History rows show the US decided at the 23:35 run on all four nights: ZBRA and IQV sold and HAS and CRL bought on 17 November, VEEV sold and MSFT bought on 18 November, LLY sold and REGN bought on 19 November, and ALLE bought on 20 November.
- The after-close alarm is live: release `27d26744` is an ancestor of the commit the 2026-11-21 10:00 UTC run reported in `config` (`3a8273e9bca4`).

**Still to check.**

- The market filter stays log-only (owner, 21 November 2026). How its record is read each 1 May and 1 November was proposed in five points on 21 November and awaits the owner's approval. Two upkeep points wait with it: the record keeps only its last 50 rows, and the forward scoreboard has no filter line. See [Kept log-only, and why the log cannot decide](#kept-log-only-and-why-the-log-cannot-decide-21-november-2026).
- After the FX fix, read the first few BUY-side conversions and the first order cut to fit: a USD to EUR conversion on a last slot should fill, not be refused. A refusal there would mean the hold is more than about 1.056.
- The kill switch with a timer: at the 23:35 UTC run on 2 December 2026 the peak should reset, and `kill_switch_shadow` should then read `would_block` false with the trip marked `reset` true. On the Growth card, its Sim line should be the account itself up to the 5 November trip and part from it afterwards. That line is built by GitHub into `docs/sim_lines.json`, which is not kept in the repo, so it was not checked here. The `kill switch with timer` line in `/root/bot.log` has not been read on the VM either.
- After the first bot run that publishes with the 9 November release (normally the 23:35 UTC run that day; a phone command publishes too): the 7272 sale's row in `data/fills_ledger.jsonl` should read JPY, flagged `ccy_repaired`, with a GBP rate of 0.00471524. The Tax tab should then value the sale (the tests expect proceeds of £806.78 and a loss of £27.86), and the Growth card's market filter line should carry on from 9 November. On the Calendar, 9 November should show COP and CRM as recorded trades, with what is left over near 0 (the replay in the tests gives −0.02).
- If `bot.log` ever says "currency unknown - add the venue to execution/venue_ccy.py", a fill went through a venue the table does not know yet. That row stays guessed and unvalued until the venue is added.
- The 22:40 request, on the VM's own files, which have not been read since the install: `/root/post_close.log` should hold one `requested: data/post_close_build.json pushed for <date>` line per weekday, and the 23:35 runs should log no `deferred to a fresh build` line for US names. The 23:40 digest should list US BUYs and SELLs as such, not under "decided after the close". The repo record under "Checked" shows the same thing from outside the VM.

Ideas that were tested and not adopted are listed in the [Research decisions log](#research-decisions-log).

### How to read this wiki

1. Sections 2 and 3 teach the trading and coding basics you need. Skip them if you already know both.
2. Section 4 is the whole system on one page. Read it before anything else after the basics.
3. Sections 5 to 11 explain how the robot thinks and trades, in the order a trade happens.
4. Sections 12 to 17 explain the dashboard, the platforms, the code and daily operations.
5. Section 18 is the research decisions log: what was tested, and what was decided. Section 19 is a step-by-step path to build your own system. Section 20 is the glossary.

### If you read this wiki before 2026-10-26

Two releases went live on 26 and 27 October 2026. These are the new or rewritten parts, in the order they appear:

| What | Where |
| --- | --- |
| What runs today, on one screen | [What is live now](#what-is-live-now-21-november-2026) |
| The stock model is **D3+E1**: dips with a US earnings filter, plus 0.618 holds after every dip (26 Oct) | [How signals are designed → The D3+E1 model](#the-d3e1-model-since-2026-10-26) |
| Equal scores go to the higher 90-day momentum; every card carries `mom` (27 Oct) | [Step 4: ranking and filling free slots](#step-4-ranking-and-filling-free-slots) |
| The header shows the research 70/30 figure (31.8%), which the bot cannot earn, why its own rules simulate at 17-19%, and what to plan on instead (about 7-12%) | [Two different backtest numbers](#two-different-backtest-numbers-and-which-one-the-page-shows) |
| Free cash ÷ free slots, the HK$50,000 cap, the order value guard; a working order whose cash cannot be reserved stops that run's buys (26 Oct) | [Sizing one entry](#sizing-one-entry) |
| The kill switch is off (26 Oct) | [The kill switch](#the-kill-switch) |
| The bot may sell its own stamped HKD, never the owner's (26 Oct) | [The per-run earmark freeze](#the-per-run-earmark-freeze) and [Currencies and funding](#currencies-and-funding) |
| Crypto is never bought (26 Oct) | [Step 2: which classes the bot may trade](#step-2-which-classes-the-bot-may-trade) |
| Hong Kong buys at the catch-up run too (27 Oct, 20:51 UTC) | [How the bot uses a signal](#how-the-bot-uses-a-signal) |
| The market filter in shadow, and its line on the Growth card (27 Oct; off the card since 21 Dec) | [The market filter](#the-market-filter-shadow-log-only) |
| SGOV parking in shadow (26 Oct) | [Idle USD and SGOV: shadow only](#idle-usd-and-sgov-shadow-only) |
| Every live run publishes its rules as `config` (26 Oct) | [The settings](#the-settings) |
| Dashboard ranges All/6M/3M/2M/1M, tap a row to hide a line, three simulated lines | [The dashboard and Telegram → Positions tab](#positions-tab) |
| Ideas tested and not adopted: intraday stop, SGOV buffer, M1 Bitcoin slot, crypto sleeve and more | [Research decisions log](#research-decisions-log) |

### If you read this wiki before 2026-09-25

A week of changes went live after the first version was written. These are the new or rewritten parts, in the order they appear:

| What | Where |
| --- | --- |
| A dividend-adjusted cut-loss was written, backtested and **dropped**; the live stop is unchanged | [How signals are designed → A dividend-adjusted stop was written, tested and dropped](#a-dividend-adjusted-stop-was-written-tested-and-dropped) |
| The dashboard header shows a **different backtest** from the one quoted for the rules | [How signals are designed → Two different backtest numbers](#two-different-backtest-numbers-and-which-one-the-page-shows) |
| The run lock, atomic writes, three new alerts, the retrying push, the VM-liveness watchdog | [Safety nets](#safety-nets) |
| Sorting, buy dates, dividends and the moving cut-loss on position cards; tap an Actions card or a disposal for its chart | [The dashboard and Telegram](#the-dashboard-and-telegram) |
| Every Telegram message now comes from the VM — the CI signals push was removed | [The dashboard and Telegram → Telegram](#telegram) |
| The hashed dependency lock, the build job that can no longer push, and the separate persist job | [Platform part 1: GitHub](#platform-part-1-github) |
| **The crontab runs on London time; the nightly run is pinned to UTC so 25 October cannot move it** | [Platform part 2 → The clock change on 25 October](#the-clock-change-on-25-october-2026-fixed) |
| `runlock.py`, `gitpush.py`, `stop_history.py`, `backfill_stop_history.py` and their tests | [Code walkthrough](#code-walkthrough) |
| Earmark it, do **not** enter it in `flows`; the deploy traps; the 25 October job | [Operating runbook](#operating-runbook) |

### Facts at a glance

| Item | Value |
| --- | --- |
| Broker | Interactive Brokers (IBKR), Hong Kong entity |
| Account currency | HKD |
| Account size | about HK$221,000 (27 October 2026; the October studies start at HK$222k); HK$203,620 on 21 November 2026 (`netliq` in `data/bot_state.json`) |
| Positions held at once | up to 15 |
| Size of a new position | free cash ÷ free slots, at most HK$50,000 (since 2026-10-26); the 8% kill switch is off and crypto is not traded |
| Stock model | D3+E1 since 2026-10-26: dips in an uptrend, an earnings filter on US dips, and 0.618 holds ranked after every dip. Equal scores go to the higher 90-day momentum since 2026-10-27 |
| Shadow only (logged, never traded) | The market filter (since 2026-10-27), SGOV cash parking (since 2026-10-26) and the kill switch with a timer (since 2026-11-05) |
| Trading runs | 23:35 UTC every day (pinned to UTC since 2026-09-25), plus a catch-up run every day at 10:00 London time: 09:00 UTC in summer, 10:00 UTC in winter (so 10:00 UTC since the clocks went back on 25 October 2026). A 12:00 London retry runs only if the 10:00 one did not succeed |
| Post-close build | Requested by the VM at 22:40 UTC Monday to Friday (since 2026-11-17), so the 23:35 run reads a build that started after every market settled |
| Markets traded | US, Germany, France, Netherlands, Italy, Spain, Belgium, Finland, Austria, Portugal, Japan, Hong Kong |
| Markets parked | London (prices in pence), Switzerland, Denmark, Sweden, Norway |
| Code language | Python |
| Where signals are built | GitHub Actions, hourly |
| Where the bot runs | Oracle Cloud virtual machine (VM), Linux |
| Where you watch it | GitHub Pages dashboard on your phone, plus Telegram |

## Trading basics for a beginner

To follow this system you need about a dozen ideas: shares, exchanges, brokers, orders, prices, currencies and risk. Each one is explained below with the exact meaning used in this wiki.

### Shares and exchanges

A **share** (also called a stock) is a small piece of ownership in a company. If you own 10 shares of Apple and the price rises from US$200 to US$210, your holding gains US$100.

Shares trade on an **exchange**, a marketplace with fixed opening hours. Examples used here: NASDAQ and NYSE (New York), Xetra (Frankfurt), Euronext (Paris, Amsterdam, Brussels, Lisbon), the Tokyo Stock Exchange and the Hong Kong Stock Exchange (HKEX).

Each share has a **ticker**, a short code. This system uses Yahoo Finance tickers: `AAPL` is Apple in the US, `SAP.DE` is SAP in Germany, `7203.T` is Toyota in Tokyo and `0700.HK` is Tencent in Hong Kong. The part after the dot tells you the market.

### Brokers and accounts

You cannot trade on an exchange directly. A **broker** does it for you. This system uses Interactive Brokers (IBKR), which reaches almost every exchange from one account.

The account holds **cash** in several currencies and **positions** (shares you own). **Net liquidation value (NetLiq)** is what the account would be worth if everything were sold now, expressed in the account's base currency, HKD.

### Orders

An **order** is an instruction to buy or sell. Two kinds matter here:

| Order type | What it means | Used by this bot for |
| --- | --- | --- |
| Market order (MKT) | Buy or sell now at whatever price is available | Exits (selling), so a stop is never missed |
| Limit order (LMT) | Buy only at this price or better | Entries (buying), so the bot never overpays |

Orders here are **DAY** orders: if not filled during that market's next trading session, they expire. When an order is **filled**, the trade actually happened. An order can also be **refused** (rejected) by the broker, for example for an illegal price.

### Prices, ticks and lots

Prices cannot be any number. Each exchange has a **tick size**, the smallest allowed price step. A US share moves in steps of US$0.01; a German share around €48 might have to move in steps of €0.01 or €0.005.

Some markets also have a **lot size**, the smallest bundle you may buy. Tokyo shares trade in lots of 100. Hong Kong lots vary per company, from 50 to 2,000 shares or more.

### Currencies

A US share costs US dollars, a German share costs euros, and so on. To buy it you need cash in that currency, or you must **convert** (exchange) money first.

A conversion is itself a trade on a currency pair such as `USD.HKD` (US dollars priced in Hong Kong dollars). The **exchange rate** says how much of one currency buys one unit of another. For example, about 7.8 HKD buys 1 USD.

### Profit, loss and risk

You make money when you sell above your buying price and lose when you sell below it. Every rule in this system exists to keep losses small and let gains run.

- **Diversification**: holding up to 15 different positions, so one bad company cannot sink the account.
- **Stop loss**: a price at which you sell to cap a loss. This bot uses a **trailing stop**, which moves up as the price rises but never down.
- **Position sizing**: deciding how much money goes into each share. Here each new position gets the free cash divided by the free slots (since 2026-10-26; before that, one fifteenth of the account), at most HK$50,000.
- **Drawdown**: how far the account has fallen from its highest value. The kill switch that used to pause new buying after an 8% drawdown is switched off since 2026-10-26.

### Signals and systematic trading

A **signal** is a rule-based opinion on a share: BUY, HOLD, WATCH or SELL. **Systematic trading** means following such rules exactly, without emotion, and testing the rules on past data first. That test on history is a **backtest**.

Nothing in this wiki is financial advice. It describes how one private system works.

## Coding and tools basics for a beginner

The whole system is ordinary Python programs, stored on GitHub and run on a schedule by two computers you rent for free or cheaply. These are the building blocks.

### Programs, Python and files

A **program** is a text file of instructions a computer follows. This system is written in **Python**, a popular, readable language. A Python file ends in `.py`; you run it with a command such as `python3 ib_bot.py`.

Programs read and write **files**. Two formats appear everywhere here:

- **JSON**: structured text such as `{"symbol": "AAPL", "price": 210.5}`. Used for signals, bot state and dashboard data.
- **JSONL** (JSON Lines): one JSON record per line, handy for logs that only grow, like the fills ledger.

A **library** (or package) is code someone else wrote that you reuse. Examples here: `yfinance` downloads prices from Yahoo, `pandas` handles tables of numbers, `ibind` talks to Interactive Brokers.

### Git and GitHub

**Git** records every change to the code as a **commit**, a saved snapshot with a message. You can always see who changed what and go back.

The full history lives in a **repository** (repo). **GitHub** hosts the repo online. **Pushing** sends your commits to GitHub; **pulling** fetches others' commits. A **branch** is a separate line of work that is merged back when finished.

GitHub also gives this system three free services:

| Service | What it is | Used here for |
| --- | --- | --- |
| GitHub Actions | Runs programs on GitHub's computers on a schedule or when code changes | Building the signals every hour |
| GitHub Pages | Hosts a simple website from files in the repo | The phone dashboard and the published signals |
| GitHub Issues | A to-do list with titles and authors | A command channel: a phone tap creates an issue the bot reads |

### Servers, VMs and the cloud

A **server** is a computer that runs all day without a person at it. A **virtual machine (VM)** is a rented slice of a big computer in a data centre that behaves like your own server.

This system uses an Oracle Cloud VM running **Linux**. The owner reaches it through **SSH**, a secure remote terminal, from Oracle Cloud Shell in a web browser.

### Schedules with cron

**cron** is Linux's alarm clock for programs. A crontab line such as `35 23 * * *  python3.11 ib_bot.py` means "run the bot at 23:35 every day". The VM's cron runs the bot, the publisher, the phone-command reader, the digest and the Telegram poller.

### APIs and authentication

An **API** (application programming interface) lets one program ask another for data or actions over the internet. The bot uses the **IBKR Web API** to read the account and place orders, the **Telegram Bot API** to send messages and the **GitHub API** to read issues.

**Authentication** proves who is calling. IBKR uses **OAuth**, a signed-token login that works without a password on the VM. Secrets such as tokens live in files only on the VM or in GitHub's encrypted secrets, never in the code.

### Environment variables, flags and logs

- An **environment variable** is a named setting given to a program from outside, for example `IB_BACKEND=web` or `HK_ENABLED=1`.
- A **flag** is an option on the command line, for example `--dry` to preview without placing orders.
- A **log** is a text file where a program writes what it did, line by line. The bot writes `/root/bot.log`.

### Tests

A **test** is a small program that runs part of the real code on invented data and checks the answer. This repo has 51 test suites (46 in `execution/`, 5 in `engine/`, at `18e7e6f9`); `python execution/run_all_tests.py` runs them all and fails any test that touches the live files under `/root`.

## The big picture

The system is a loop: GitHub turns prices into signals every hour, the VM turns signals into orders twice a day, and results flow back to your phone. No part talks to another directly except through files and APIs, so each part can fail without breaking the others.

```mermaid
flowchart LR
    Y[Yahoo Finance<br/>prices] --> A[GitHub Actions<br/>signal factory]
    A --> P[GitHub Pages<br/>data.json + cards]
    P --> B[VM: ib_bot.py<br/>23:35 UTC and 10:00 London]
    B <--> I[IBKR Web API<br/>account and orders]
    I <--> X[Exchanges]
    B --> S[bot_state.json<br/>pushed to GitHub]
    S --> D[Phone dashboard]
    D -->|Sell / Earmark tap| G[GitHub Issue]
    G --> C[VM: ib_commands.py<br/>every 10 min]
    C <--> I
    B --> T[Telegram<br/>digest and alerts]
```

Read left to right: prices become signals on GitHub, the VM trades on them through IBKR, and the dashboard and Telegram report back. The one path back into the bot is a phone tap, which travels as a GitHub issue.

### The five parts

| Part | Where it runs | When | What it does |
| --- | --- | --- | --- |
| Signal factory (`engine/`) | GitHub Actions | Every hour at :05, plus on every code push | Downloads prices for about 1,000 tickers, computes indicators and scores, writes `docs/data.json` and one card per product |
| Trading bot (`execution/ib_bot.py`) | Oracle VM | 23:35 UTC; catch-up at 10:00 London (10:00 UTC in winter, 09:00 UTC in summer) | Reads signals and the live account, manages exits, buys new positions, saves state, publishes results |
| Publisher (`execution/publish_web.py`) | Oracle VM | Hourly at :25 | Pulls the latest code, refreshes account numbers for the dashboard |
| Command reader (`execution/ib_commands.py`) | Oracle VM | Every 10 minutes | Executes phone commands: Sell, Earmark, Refresh |
| Messengers (`daily_signal.py`, `telegram_poll.py`) | Oracle VM | 23:40 London daily (23:40 UTC in winter, 22:40 UTC in summer); every 2 minutes | Sends the nightly digest; answers `/update` and delivers alerts |

### One day in the life

| Time (UTC) | What happens |
| --- | --- |
| Every hour :05 | GitHub rebuilds signals with the latest prices and republishes them |
| Every hour :25 | The VM pulls any new code and republishes account numbers |
| 00:00 | Tokyo opens; Japanese orders placed at 23:35 execute |
| 01:30 | Hong Kong opens; Hong Kong orders execute |
| 07:00 | European markets open (08:00 in winter) |
| 10:00 (09:00 in summer) | Catch-up run, at 10:00 London time (a 12:00 London retry runs only if it failed): decides only markets whose last session has finished and been published - the US's previous close, and Japan when a fresh build is out. Europe is still trading. Hong Kong is in practice decided at 23:35: in summer the clock holds it back, and in winter, though 10:00 is past its 09:40 settle, the build in hand normally started at about 09:05, before it (the hourly build runs at :05; only one GitHub ran 35+ minutes late passes). The 12:00 retry is past it on any build |
| 13:30 | US market opens (14:30 in winter); US orders execute |
| 23:35 | Main run: every market has closed. Each one is decided only if the build in hand started at or after its close + 90 minutes. The US needs a build that started after 21:30 UTC (22:30 UTC once US clocks change on 1 November). If none arrived in time, the US waits for the next morning's catch-up, which is still before its open (see [What each daily run decides](#what-each-daily-run-decides)) |
| 23:40 (22:40 in summer) | Telegram digest arrives with positions, P&L and actions. It is a London-timed line: in winter it runs five minutes after the night's trading run; while BST lasts it runs before it |

### Why it is built this way

- **Free and simple hosting.** GitHub Actions and Pages cost nothing; the VM is on Oracle's free tier.
- **Decisions on finished days only.** Signals use daily closing prices, so the bot waits until a market's day is over and the data is published.
- **Nothing trusts a single check.** Money rules such as "never sell the owner's HKD" have several independent guards, and every change is tested and reviewed before it goes live.
- **You stay in control.** The dashboard shows everything, Telegram alerts anything unusual, and a phone tap can sell a position.

## How signals are designed

Every hour, the signal factory gives about 1,000 products one verdict from daily prices: buy a sharp dip in a strong uptrend, or wait. It runs on GitHub Actions (GitHub's free build servers that run on a schedule), not on the trading VM. It publishes JSON files (structured text data) that the bot and the dashboard read.

### The idea: a trend filter plus buying dips

The code gives its own reasoning. A short dip inside an uptrend is "the highest-win-rate long entry", and buying a dip in a downtrend is "catching a falling knife". So the trend test always comes first.

`analyze()` in `engine/production.py` asks three kinds of question about each stock:

- **Trend:** is the price above its 200-day average, and the 50-day average above the 200-day one?
- **Dip:** have the last few days fallen hard (RSI(3) below 25)?
- **Quality:** is the stock up more than 30% over 90 bars, within 12% of its 52-week high, and moving enough to cover costs?

Winners are then left to run under a trailing stop instead of a fixed profit target. Bitcoin and Ether use a simpler rule: hold them while they are in an uptrend, with no dip needed. The +30% momentum gate is "config D", picked on 2026-07-11 after a four-way re-test in which two alternatives broke the 30% drawdown limit.

Since 2026-10-26 the stock model is **D3+E1** (`MODEL = "D3E1"` in `engine/config.py`, owner decision). It keeps the dip above, now called signal **E**, and adds two things, described in "The D3+E1 model" below. **E1** is an earnings filter: a US dip is skipped when the company's earnings per share are shrinking. **D3** is a second entry signal: a pullback that held a set retracement of a recent rally, which fills only the slots the dips leave. Exits do not change. `MODEL = "E"` switches both off and builds every card exactly as before.

### Step 1: fetching the prices

Prices come from Yahoo Finance through yfinance, a free Python library. The product list, called the universe, lives in `data/universe.json`. The build of 2026-09-17 09:57 UTC analysed 993 tickers (a ticker is a product's trading symbol).

| Market group | Products | Can reach the BUY list? |
| --- | --- | --- |
| US stocks | 502 | Yes |
| Japan stocks (`.T`) | 223 | Yes |
| Hong Kong stocks (`.HK`) | 83 | Yes |
| Europe and UK stocks | 73 | Yes |
| Crypto (`BTC-USD`, `ETH-USD`) | 2 | Yes |
| ETFs, bond and leveraged ETFs, indices, FX, commodities | 110 | No, their cards say "Analysis only" |

`fetch_all()` in `engine/data_fetch.py` downloads about 11.2 years of daily bars. A bar is one day's open, high, low, close and volume. It passes `auto_adjust=True` (prices corrected for splits and dividends) and `keepna=True` (keep empty rows so the code can judge them).

**Per-calendar batches.** Tickers are fetched in batches of up to 80, and a batch never mixes trading calendars. yfinance lines up a whole batch on every date any member traded. So a US stock batched with Tokyo names used to get an empty row on a Tokyo-only day.

That row was filled in as a flat bar with zero range. It cut the 14-day ATR by 1/14 (7.1%) and tightened live trailing stops for good. `_calendar_group()` now keys batches on the exchange suffix, and only Paris, Amsterdam, Brussels and Lisbon share one Euronext calendar.

On the 2026-09-17 universe this gives 57 batches, including 562 unsuffixed US listings in 8 batches of 70 or 71. A ticker missing from its batch is retried alone by `fetch_one()`. Files are cached as `data/prices/<ticker>.csv` for 20 hours, but the hourly GitHub build starts empty because that folder is not committed.

**Cleaning.** `_clean()` keeps the five price columns, drops rows with no close, and drops closes of zero or below. Only products with more than 260 clean bars are analysed.

**The null-close fill.** Yahoo sometimes leaves the newest close empty for hours after a market shuts. On 2026-08-31 the engine read Tokyo's 5301.T at 1,681.5 (the previous close) instead of 1,811.0. That fake fall produced a false trailing-stop exit (stop 1,686.65) on a position that was up 7.7%.

`_fill_last_close()` repairs only the newest row, and only when its close is missing. It uses Yahoo's live quote, but only with proof that the exchange traded that day. Proof means part of the bar arrived, or the last trade is dated that day on the exchange's own clock.

The filled bar takes the day's high and low from the quote, so it is not flattened. Without proof, the row is dropped as before.

**The build stamp.** `generated_at` records when the price download started, in UTC, for example `2026-09-17T09:57:32Z`. `data.json` and every card carry the same value. If the start is unknown, the build time is used and a `!!` warning is printed.

`.github/workflows/daily.yml` builds at :05 each hour, and also on every push to `main`. A daily run at 00:20 UTC also calls `update_universe()`, which adds market-cap leaders, momentum leaders and names near their 52-week high. Names are removed only after five failed checks in a row, for poor trading volume or missing data.

### Step 2: the indicators

`add_features()` in `engine/indicators.py` builds each indicator only from data up to that bar. A decision made on a close is acted on at a later open, so no future data leaks in. The live settings are the `PROD` dictionary in `engine/config.py`.

A simple moving average (SMA) is the plain average of the last N closes. RSI (Relative Strength Index) scores recent gains against recent losses on a 0 to 100 scale. ATR (Average True Range) is the typical daily move, counting overnight gaps as part of the range.

| Indicator | Column | Setting in `PROD` | Live use |
| --- | --- | --- | --- |
| SMA200 | `sma_trend` | `sma_trend = 200` | Trend filter; a close below it means AVOID |
| SMA50 | `sma_fast` | `sma_fast = 50` | Must sit above SMA200; sets the WATCH buy zone |
| RSI(3) | `rsi` | `rsi_period = 3`, `rsi_entry = 25` | Dip test: below 25 |
| ATR(14) | `atr` | `atr_period = 14`, `min_atr_pct = 0.012` | Stop, target, and the 1.2%-of-price cost floor |
| 90-bar momentum | `mom_90` | `min_mom = 0.30` | Quality gate, the score, and the tie-break between equal scores (`mom` on the card) |
| 52-week high | `hi_52w` (highest close of 252 bars) | `near_high = 0.88` | Close must be at least 88% of it |

RSI and ATR both use Wilder smoothing (`ewm(alpha=1/n)`), a running average that favours recent days. "90-day" momentum really means 90 bars: about four months for stocks, but 90 calendar days for crypto, which trades every day.

`add_features()` also computes `vol_surge`, `prev_high`, `sma_250`, `sma200_slope`, `sma50_slope` and `ext_atr`. No live card uses them; they serve research variants in `engine/engine_rr.py`. The older `STRAT` dictionary (RSI below 15, 2 ATR target) belongs to the superseded X4 generation.

### Step 3: from indicators to an action

`analyze()` turns each product's latest bar into a card, testing in this order:

```mermaid
flowchart TD
    A[Latest daily bar] --> B{Crypto?}
    B -->|yes| C{Uptrend?}
    C -->|yes| D["BUY/HOLD"]
    C -->|no| E[AVOID]
    B -->|no| F{Close below SMA200?}
    F -->|yes| G["AVOID: Downtrend"]
    F -->|no| H{SMA50 above SMA200?}
    H -->|no| I["WATCH: Neutral"]
    H -->|yes| J{RSI3 below 25?}
    J -->|no| K["WATCH: Uptrend extended"]
    J -->|yes| L{Momentum, high, ATR pass?}
    L -->|yes| M[BUY]
    L -->|no| N["WATCH: dip below gate"]
```

A stock moves down the chart until a test fails, and that test sets its verdict; crypto only checks the uptrend.

| Action | When it appears | What it means |
| --- | --- | --- |
| BUY | A stock passes the trend, dip and all quality tests | Candidate to buy at the next open |
| BUY/HOLD | Crypto closes above SMA200, with SMA50 above SMA200 | Trend engine is long: buy if flat, keep if held |
| WATCH | Not a downtrend, but no qualifying dip | No trade; `reasons` says what is missing |
| AVOID | A stock closes below SMA200, or crypto has no uptrend | Stand aside |
| SELL | Never on a card | Exits for held positions are decided by the bot: close below SMA200, trailing stop, or 60-bar time stop |

The 09:57 UTC build held 560 WATCH, 428 AVOID, 3 BUY and 2 BUY/HOLD cards. BUYs are rare by design.

A BUY card carries these price levels:

- `entry`: the latest close, the reference price for a next-open buy.
- `stop` (the cut-loss, where a losing trade is closed): the higher of close − 3.5 × ATR and close − 12%. Crypto uses close − 4 × ATR.
- `target`: close + 3 × ATR, shown for information only. The real exit is a trailing stop, which ratchets up behind the price.
- `confidence`: High when momentum is above 15% and the price is within 12% of its high, else Medium. A BUY already passes both tests, so it almost always shows High.

On AVOID cards and most WATCH cards, `stop` shows the SMA200 level instead.

The chart and table above are the dip rules alone (`MODEL = "E"`). Under D3+E1 two more outcomes sit in the "uptrend" part of the chart: a US dip that E1 vetoes becomes a WATCH, and a bar that is not a kept dip can still be a D3 BUY. The next section has the rules.

### The D3+E1 model (since 2026-10-26)

The owner approved it on 2026-10-26 as part of one deploy. The logic lives in `engine/model_d3e1.py`, and `analyze()` applies it only in the uptrend branch, after price, ATR and SMA200 are set. Those three fields are all the bot's exits read, so they are the same under either model.

**E1, the earnings filter (US dips only).** For a US dip, the build looks up the company's diluted earnings per share (EPS) in SEC EDGAR filings, using basic EPS when diluted has fewer than 8 usable rows. TTM (trailing twelve months) EPS is the sum of the last four quarters, and the dip is kept only if it is above the four quarters before.

- **Point in time.** Only filings dated on or before the signal bar are read, and for each quarter the latest of them. Q4 is the full year minus the nine-month figure.
- **Splits.** A filing that restates old quarters at a stock-split ratio is detected, and older values are divided back to match.
- **Unscored means kept.** A name is unscored with no SEC data, fewer than 8 regular quarters, a prior TTM of zero, or a newest quarter that ended more than 200 days ago. An unscored dip stays a plain E BUY, as in the research.

About 75% of US names can be scored, and E1 removed a third of the scored US dips in research. HK, JP and EU dips are never filtered.

A vetoed dip becomes a WATCH card, "Uptrend — dip, EPS falling (filter)", with the stop showing SMA200 and an `e1` block (`decision`, `growth`, `qend`). A kept US dip carries the same block with `"decision": "keep"` or `"unscored"`.

**D3, the second signal (US, HK, JP and EU).** D3 needs the same trend as a dip: close above SMA200, SMA50 above SMA200, 90-bar momentum above +30%, and ATR above 1.2% of the close. Then:

1. **Swing.** The swing high is the highest high of the last 40 bars. The swing low is the lowest low of the 121 bars that end on the swing-high bar: that bar and the 120 before it (`fib_swing()` in `engine/model_d3e1.py`). The rally between them must be at least 10%.
2. **The levels.** The 0.618 level is swing high − 0.618 × (high − low). The 0.886 floor is swing high − 0.886 × (high − low).
3. **The hold.** The lowest low of the last 5 bars is no higher than 1% above the 0.618 level and no lower than the 0.886 floor (`fib_hold()`). So a low well below the level also counts, as long as the floor held. Today's close is back above the level and above yesterday's close.

A D3 card is a BUY with regime "Uptrend — held 0.618 retracement (BUY zone)" and confidence Medium. Its entry, target and stop are exactly a dip's: stop = the higher of close − 3.5 × ATR and close − 12%. It carries `"signal": "D3"`, `"tier": 1` and a `d3` block with `swing_high`, `swing_low`, `level_0618`, `floor_0886` and `low5`.

ETFs, bond and leveraged ETFs, crypto and the other monitor-only classes never get D3. E BUY cards carry `"signal": "E"` and `"tier": 0`.

**Ranking.** `scan_actions()` sorts by tier, then by score, then by the raw 90-day momentum, each highest first (`action_rank()`). Every E row comes before every D3 row, as the research tested: D3 only fills slots the dips leave. On a day with 20 or more dips, no D3 row makes the 20 the build keeps.

**Ties on score (since 2026-10-27).** The score stops at 100 from +50% momentum, so on a strong day many BUYs tie there, and a tie used to keep the universe file's order. Now the raw momentum breaks it: the backtest favoured the stronger momentum, about +1 point a year (the live simulator's tie-break arm K5, "rawmom"; owner decision 2026-10-27). The score never disagrees with the raw number, so within a tier this is simply highest momentum first. The cut to 20 comes after the sort, so it keeps the strongest of the ties. A card with no `mom` sorts after those that have one at the same tier and score, in file order.

**Never a lost card.** The whole D3/E1 block runs inside one `try`. A ticker with no card collects `prune_dead` strikes until it is dropped from the universe, and a held name with no card gets no exits. So on any error the card is built exactly as `MODEL = "E"` builds it, and a `model_note` says why.

**Where the SEC data comes from.** `engine/sec_fetch.py` runs as its own step of `.github/workflows/daily.yml`, just before "Build dashboard". It is `continue-on-error`, has a 3-minute timeout and always exits 0.

1. It finds the US names whose card is an E dip on the newest cached bar. That is about 3 a day, so 2 to 6 requests a build.
2. It fetches their EPS facts from SEC's companyconcept API into `data/sec/`, which is gitignored, so every CI run starts it empty. CIKs (SEC's company numbers) come from the committed `data/sec_cik.json`.
3. It writes `data/sec/_status.json`.

SEC's fair-access policy requires a User-Agent with a name and contact address. It comes from the repo Actions **secret** `SEC_USER_AGENT` (set 2026-10-26; a secret rather than a variable because the repo and its build logs are public, and GitHub masks secrets in logs); no address is written in the code. With the secret unset, the step makes no request at all, every US dip is unscored and kept, and the build log carries a `::warning::`.

**What the research found, honestly.** D3+E1 beat plain E in the live-faithful simulation by about 2.5 to 3 points a year. Both parts are weaker evidence than that suggests:

- D3 was a "lead only" in its own study: about half its gain comes from filling idle slots.
- E1 failed its bootstrap test.

The header figure is a different, research-engine number; see "Two different backtest numbers" below.

### Step 4: the score

The score is momentum alone: `momentum_score(mom) = round(clamp(mom / 0.50) × 100)`. `clamp` pins the ratio between 0 and 1, so a rise of 50% or more over 90 bars scores 100. `band()` labels 65 and up Strong, 50 to 64 Moderate, and below 50 Marginal.

`SCORE_ENTRY_GATE = 60` in `config.py` is the same line as `min_mom = 0.30`, since 30% ÷ 50% × 100 = 60. The code tests the momentum itself; the score sorts candidates and explains a refused dip. Crypto has no gate: `BTC-USD` showed BUY/HOLD with a score of 40 in the same build.

A richer mix, `scoring.composite()` (trend 40, dip 20, strength 15, risk 25 points), was tested for ordering on 2026-07-09. It cut backtested CAGR (compound yearly growth) from 26.7% to 5.1%, and win rate from 54.5% to 49.6%. It was rejected and nothing on the live path calls it.

### Worked example

A made-up stock, ABC, closes at 100.00. Its SMA200 is 80.00, SMA50 is 92.00, RSI(3) is 18, 90-bar momentum is +36%, the 52-week high is 106.00, and ATR is 2.50.

1. Trend: 100 > 80 and 92 > 80, so it is in an uptrend.
2. Dip: an RSI of 18 is below 25.
3. Quality: 36% > 30%; 100 ≥ 0.88 × 106 = 93.28; ATR is 2.5% of price, above 1.2%.
4. Verdict: BUY, with score 0.36 ÷ 0.50 × 100 = 72, band Strong.
5. Stop: max(100 − 3.5 × 2.50, 100 × 0.88) = max(91.25, 88.00) = 91.25, a cut-loss of −8.75%.
6. Target: 100 + 3 × 2.50 = 107.50.

With momentum of +24% instead, the score would be 48. The card would say WATCH: "Score 48 is below the entry gate (60)".

### What gets published

`engine/build_dashboard.py` writes into `docs/`, which GitHub Pages (GitHub's free web hosting) serves at btctree.github.io/multi-product-signals.

| Key in `docs/data.json` | Contents |
| --- | --- |
| `generated`, `generated_at` | Build date; UTC time the download started |
| `product`, `headline` | Live model name. Backtest figures (`win`, `cagr`, `maxdd`, `grows`, `years`, `basis`): with `MODEL = "D3E1"` the research figure in `data/model_headline.json`, plus `stocks_only`, the same run without the crypto sleeve ("win 53.1%, CAGR 22.5%, maxDD -26.9%"), which the page sets beside it. Otherwise, or if that file is missing, arm "E" of `data/exit_timing_test.json`, then the "D" row of `data/revalidation.json`. `headline.basis` says which was used |
| `model` | Which stock signals ran and what E1 decided this build: US dips checked, kept, blocked and unscored (with the names), the SEC step's status, and how many D3 rows made the list |
| `universe_count`, `universe_listed` | Products analysed; tickers in the universe file |
| `universe_updated`, `universe_changes`, `add_reasons` | Last refresh; recent additions and removals; why each name was added |
| `actions` | Up to 20 full BUY or BUY/HOLD cards from tradeable markets, written in their final order: E rows (`tier` 0, or no tier) by score, then D3 rows (`tier` 1) by score; equal scores by `mom`, highest first (since 2026-10-27). Each card carries `mom`, its raw 90-bar momentum as a fraction rounded to 6 places (0.62 = +62%); the bot and the digest sort on it too |
| `index` | One short row per analysed product |
| `market_trend` | Since 2026-10-27 (requested 2026-10-26). For each home index (US `^GSPC`, HK `^HSI`, JP `^N225`, EU `^STOXX50E`): its value against its 100-day simple average on its last finished bar, as `index`, `name`, `close`, `sma100`, `pct_vs_sma100` (in percent), `below` and `bar`. It feeds the market filter, which runs in shadow mode (log only). A market the build could not judge is left out; with no market at all there is no key (`engine/market_trend.py`) |
| `positions`, `history` | From old manual tracker files; empty in the live build |
| `backtest_trades` | The 200 most recent backtest trades, not live fills |

An abbreviated `data.json`. The `product`, `headline` and `model` blocks are as `build_dashboard.py` writes them since 2026-10-26, and `market_trend` since 2026-10-27; the rest is the 2026-09-17 build:

```json
{
  "generated": "2026-09-17",
  "generated_at": "2026-09-17T09:57:32Z",
  "product": "D3+E1: score>60 dips (US: EPS growing) + 0.618 holds · 15 positions",
  "headline": {"win": "51.6%", "cagr": "31.8%", "maxdd": "-28.7%",
               "grows": "HK$150k -> 3.55M (11.5y backtest)", "years": "11.5",
               "basis": "research engine: 70% stocks + 30% crypto (crypto on hold) · 15 slots · HK$50k cap",
               "stocks_only": "win 53.1%, CAGR 22.5%, maxDD -26.9%"},
  "model": {"name": "D3+E1", "code": "D3E1",
            "e1": {"checked": 3, "kept": 1, "blocked": 1, "unscored": 1,
                   "blocked_symbols": ["..."], "unscored_symbols": ["..."],
                   "sec_status": {"state": "ok", "message": "...", "ran_at": "..."}},
            "d3_actions": 1},
  "market_trend": {"US": {"index": "^GSPC", "name": "S&P 500", "close": 7623.7, "sma100": 7603.7,
                          "pct_vs_sma100": 0.26, "below": false, "bar": "2026-10-23"},
                   "...": "HK, JP, EU"},
  "universe_count": 993,          // the 2026-09-17 build; the universe file lists 992 tickers on 2026-10-27
  "universe_listed": 993,
  "actions": [
    {"symbol": "HUM", "action": "BUY", "score": 100, "price": 384.72,
     "signal": "E", "tier": 0, "e1": {"decision": "keep", "growth": "...", "qend": "..."},
     "...": "full card"},
    {"symbol": "ETH-USD", "action": "BUY/HOLD", "score": 85, "...": "full card"},
    {"symbol": "...", "action": "BUY", "signal": "D3", "tier": 1, "d3": {"...": "levels"}}
  ],
  "positions": [],
  "backtest_trades": [
    {"sym": "MS", "sleeve": "DIP", "entry_date": "2026-07-20",
     "exit_date": "2026-09-15", "ret_pct": -6.03, "hold_days": 39, "reason": "trail"}
  ],
  "index": [
    {"sym": "HYG", "market": "BOND", "action": "WATCH",
     "regime": "Uptrend — dip (below entry gate)", "price": 78.42}
  ]
}
```

#### Two different backtest numbers, and which one the page shows

There are several measurements of the strategy, and they are easy to confuse. Since 2026-10-26 the header shows the first row of this table.

| Measurement | Where it lives | Win rate | CAGR | Max drawdown | Grows HK$150k to |
| --- | --- | --- | --- | --- | --- |
| **D3+E1, research engine, 70% stocks + 30% crypto** — 15 slots, HK$50k order cap, no kill switch, the bot's own exit rules, 2015-05-04 to 2026-10-23 (11.5 years). **What the header shows.** | `data/model_headline.json` | 51.6% | 31.8% | −28.7% | HK$3.55M |
| The same run, **stocks only** | `stocks_only` in that file | 53.1% | 22.5% | −26.9% | — |
| **Exit-timing arm "E"** — the dips alone, the bot's OWN rules: test the stop on the close, sell at the next open, 60-bar time stop (11.2 years). The header's fallback. | `data/exit_timing_test.json` | 51.6% | 30.1% | −28.5% | HK$2.86M |
| **Full-ruleset revalidation**, row "D" — the validated engine, which takes a stop the moment price touches it, intraday | `data/revalidation.json` | 52.5% | 30.8% | −29.0% | HK$3.04M |

**The header figure is not what the bot can earn.** It is the owner's choice (2026-10-26), and its wording says what it is: `basis` reads "research engine: 70% stocks + 30% crypto (crypto on hold) · 15 slots · HK$50k cap".

- **The crypto sleeve is on hold.** 30% of that blend is a crypto trend sleeve the bot does not trade; its PAXOS crypto path is blocked.
- **Stocks only it is lower.** The same run gives 22.5% / −26.9% without the sleeve.
- **The bot itself is lower again.** The live-faithful simulation of 2026-10-25 put D3+E1 at roughly 12 to 17% a year, depending on the rules in force.

**From the header to the bot, one step at a time.** A study on 2026-10-27 walked from the header figure down to the live rules. The research engine reproduces 31.8% and 22.5% exactly, so each step changes one thing:

| Step | CAGR |
| --- | --- |
| The 70/30 header: 70% stocks, 30% crypto trend sleeve | 31.8% |
| Stocks only | 22.5% |
| Started with HK$222k, today's size, instead of HK$150k | 20.5% |
| With the tie-break the bot used until 27 Oct (universe-file order) | 19.3% |
| The live simulator, which copies the bot's own sizing, funding and timing | 16.9% |
| The live simulator with the momentum tie-break now live (A) | 18.1% |
| The live simulator if the market filter were also live | 18.8% (a gain that rests on two April 2026 trades) |

The crypto sleeve that lifts the header made about 78% a year in 2015-21, about 11% a year since 2022 and about 0% since May 2024, with a worst fall of −61%. So the bot's own rules simulate nearer 17-19% a year than 30%. That is still a simulation on today's stock list, not an expectation.

#### What to plan on

Added 5 November 2026, after the backtest trap review (see the [Research decisions log](#research-decisions-log)). Every figure here is simulated, on the live model from HK$222k, with 15 starts in May-June 2015 run to October 2026.

| What the simulator is given | Growth a year | Worst fall |
| --- | --- | --- |
| Today's stock list for every past year | 17.8% | −22.4% |
| Real S&P 500 members at the time; other markets as today | 9.7% | −30.4% |
| Same, plus former S&P members Yahoo still has prices for | 8.5% | −32.0% |
| Also real Nikkei 225, Hang Seng, DAX and CAC 40 members, and real Tokyo lot sizes | 5.1% | −36.7% (worst single monthly start −41.6%) |

**Why the list matters.** The list holds today's survivors and winners. Today's US list held only 46% of the real S&P 500 in 2006 and 63% in 2015. The bottom row is still not the truth: companies that died are missing because Yahoo keeps almost no prices for them, about a third of the money sits idle, and the other European names stay as today.

**Measured again on 19 November 2026.** The same baseline was run again with the frozen simulator of the [forward scoreboard](#the-forward-scoreboard) and prices to 18 November 2026, again from HK$222k with 15 starts in May-June 2015. The bottom row came out at 6.2% a year with a worst fall of −32.2%, against 5.1% and −36.7% on 4 November. The top row came out at 18.2% and −22.3%, against 17.8% and −22.4%. The two builds differ: the lists of real index members were rebuilt, the simulator is the frozen one, and the prices run to 18 November, not to October. The difference was not fully traced, and the 4 November files are no longer on disk, so only the 19 November figures can be re-derived. On the rebuilt list the other start groups gave 4.9% and −33.9% (monthly starts), 6.6% and −30.9% (January 2022), 22.8% and −20.7% (May 2024), and 2.5% and −25.5% (2006 starts, run to April 2015). The studies of 19 to 21 November measure against these figures. The planning range below is unchanged.

**The range to plan on is about 7-12% a year, with a worst fall of −30% to −40%.** The arithmetic gives no credit for an edge: 2.2% on cash, plus an invested share of 0.56 to 0.84 of the market's excess return. In HKD total return, 2015-26, SPY made 13.8% a year, RSP 10.7% and ACWI 10.6%, so this range sits mostly below a broad market fund's past return. The market inputs are past returns, so it is not a forecast.

**Is there an edge at all?** Against random uptrend names on the same days, the live model's gap on corrected lists is about 0 to +1 point a year, with a 95% range of about −3 to +5. That is neither established nor shown absent: one 11.5-year path cannot settle it, and in the single-market tests even an edge of the size earlier reviews assumed would reach the usual bar only 7-12% of the time. In these books the simulator also falls about 10 points deeper than the random names.

`build_dashboard.py` reads `data/model_headline.json` only when `MODEL = "D3E1"`. If the file is missing or malformed, or `MODEL = "E"`, it falls back to arm E with `basis` "the bot's own exit rules", which is what the header showed from 2026-09-22. Arm E itself falls back to the revalidation row ("validated engine") if it is missing.

Revalidation's 52.5% / 30.8% / −29.0% is still the right figure to quote for the dip *rules*: the entry gate re-test, the drawdown limit, the research write-ups. It is **not** what the phone shows. Wherever this wiki quotes one, it says which.

The gap between arm E and the revalidation is the cost of deciding on a close instead of intraday, and it is small: about 0.7 CAGR points, with a slightly shallower drawdown in exchange. On today's model an intraday stop does worse, not better: see [Step 5: the exit rules](#step-5-the-exit-rules). `exit_timing_test.json` also holds arms A to D (variants with and without the time stop); `build_dashboard.py` deliberately reads only the row whose key starts `E `.

Both files are **study results** that the hourly build never refreshes. A MAINTENANCE comment in `build_dashboard.py` says when to re-run them, or the header will describe an old run:

- `model_headline.json`: re-run the D3+E1 study when D3, E1, the slot count or the order cap change.
- `exit_timing_test.json`: re-run `engine/research_exit_timing.py` when config D or the revalidation changes.

Each product also gets `docs/products/<safe name>.json`. `safe_name()` turns `.` into `_`, so `0700.HK` becomes `0700_HK.json`. The file holds the last 500 closes and SMA200 values for the chart, plus the full card:

```json
{
  "sym": "HUM", "name": "Humana", "market": "US",
  "generated_at": "2026-09-17T09:57:32Z",
  "prices": [["2024-09-18", 306.7191], "...", ["2026-09-16", 384.72]],
  "sma200": ["...", ["2026-09-16", 284.6559]],
  "card": {
    "symbol": "HUM", "tradeable": true, "action": "BUY",
    "regime": "Uptrend — pullback (BUY zone)",
    "price": 384.72, "atr": 13.807942, "sma200": 284.6559,
    "score": 100, "score_band": "Strong", "confidence": "High",
    "entry": 384.72, "stop": 338.55, "target": 426.14,
    "reasons": ["Short-term oversold pullback: RSI(3) = 15 (< 25) ...", "..."]
  }
}
```

Here the 12% floor set the stop. 3.5 × 13.81 is 48.33, a wider gap than 12% of 384.72 (46.17), so 338.55 is the higher price.

Since 2026-10-27 every card whose 90-bar momentum is a number also carries `mom`, that momentum as a fraction rounded to 6 places (0.62 = +62%), whatever its action. It is the tie-break between equal scores (see "Ranking" above). A card from an older build has none, nor does a product with fewer than 91 bars; such a card sorts after those that have one at the same tier and score. The example above predates the field.

### How the bot uses a signal

`execution/ib_bot.py` reads `data.json` at its 23:35 UTC run and at the catch-up run (10:00 London time: 09:00 UTC in summer, 10:00 UTC in winter). It keeps BUY and BUY/HOLD actions, sorts them by `tier`, then score, then raw 90-day momentum `mom` (since 2026-10-26: tier 0 for E rows, 1 for the D3 rows of the D3+E1 model, absent = 0, so every E candidate comes before any D3 one; since 2026-10-27: equal scores go to the higher momentum, and a row without a usable `mom` comes after those with one, so an older `data.json` keeps the old order), and fills free slots up to 15 positions. For held positions it reads each card's `price`, `atr` and `sma200`, and a new position's first stop is the card's `stop`.

`execution/market_clock.py` checks that the prices are final. `market_decidable()` blocks decisions on a market during its session and for 90 minutes after its close. `last_settled_close()` also requires `generated_at` to fall at or after that settle time.

Example: Tokyo closes at 15:30 JST, which is 06:30 UTC, so its bar settles at 08:00 UTC. The catch-up run (09:00 UTC in summer, 10:00 UTC in winter) acts on Tokyo only if the build's download started at 08:00 UTC or later. Otherwise the decision waits for a later run.

Some BUYs never become orders:

- London (`.L`) entries are skipped, because Yahoo quotes pence and orders would be sized 100 times too small.
- Swiss, Danish, Swedish and Norwegian listings are refused at contract lookup in `execution/ib_orders.py`.
- Crypto (a `-USD` symbol or market CRYPTO) is refused in code since 2026-10-26, before any call to IBKR: the PAXOS route does not exist at IBKR Hong Kong, and the crypto sleeve is on hold. The live bot has never traded crypto.
- SGOV, the T-bill ETF the bot may one day park idle dollars in, is never a stock entry.
- Hong Kong entries need `HK_ENABLED=1`, and the code default is off. On the live VM both trading paths now set it: the 23:35 line since 2026-09-12, and the catch-up script since 2026-10-27 20:51 UTC. That evening the owner added `export HK_ENABLED=1` to `/root/monday_catchup.sh` (line 8, checked with `bash -n`; the old script is kept as `/root/monday_catchup.sh.bak`). Before that the catch-up had none: its 2026-10-27 10:00 UTC run published `hk_enabled` false. That blocked only new HK buys at that run; exits are never affected. The first catch-up with it, at 2026-10-28 10:00 UTC, published `hk_enabled` true.

### Backtests and research, briefly

A backtest replays the rules over past prices to measure how they would have done. `engine/engine_rr.py` simulates the stock side: decide on a close, fill at the next open, and charge costs on each buy and sell (US 0.10%, HK 0.25%, Japan and EU 0.15%, crypto 0.20%). `engine/research_revalidate.py` measured config D at a 52.5% win rate, 30.8% CAGR and −29.0% maximum drawdown (worst fall from a peak) over 11.2 years. That run uses the validated engine, which takes a stop intraday. `engine/research_exit_timing.py` re-measured the same strategy with the LIVE bot's exit timing — stop tested on the close, sold at the next open, 60-bar time stop — and got 51.6%, 30.1% and −28.5% (arm "E"). Those were the header's figures from 2026-09-22 to 2026-10-26, and are its fallback now. The header shows the research engine's D3+E1 figure instead; see "Two different backtest numbers" above.

The dashboard warns those figures carry survivorship bias. They test today's index members over past years, so companies that failed are missing. `engine/backtest.py` is the older X4 simulator, and 26 `engine/research_*.py` scripts tested alternatives such as shorts, options and margin, which were rejected.

The October 2026 studies (D3, E1, the tie-break, the market filter, the intraday stop, the SGOV buffer and others) ran outside the repo. Their results and the owner's decisions are in the [Research decisions log](#research-decisions-log).

### Where it lives in the code

| File | Role |
| --- | --- |
| `engine/data_fetch.py` | Yahoo download, calendar batches, `_clean()`, `_fill_last_close()`, download-start record |
| `engine/universe.py` | Product list, `market_of()`, `update_universe()`, `prune_dead()` |
| `engine/indicators.py` | `sma`, `rsi`, `atr`, `roc`, `add_features()` |
| `engine/config.py` | `PROD` live settings, `SCORE_ENTRY_GATE`, per-market costs; `MODEL` ("D3E1" or "E"), `D3`, `E1` and `SEC` settings |
| `engine/production.py` | `analyze()` cards and `scan_actions()` BUY list, tier, then score, then 90-day momentum (`action_rank()`) |
| `engine/model_d3e1.py` | D3 (`fib_swing`, `fib_hold`, `d3_series`, `d3_last`) and E1 (SEC facts, split detection, `e1_asof`); no network |
| `engine/sec_fetch.py` | The SEC step: EPS facts for today's US dips into `data/sec/`, plus `_status.json`; `--all-us` fetches every US name |
| `engine/market_trend.py` | Each home index against its 100-day average on its last finished bar: `data.json` `market_trend`, read by the shadow market filter |
| `engine/test_model_d3e1.py` | D3 against the research loops, E1 on SEC fixtures, `analyze()` invariants, `scan_actions()` order and the momentum tie-break (t5b), the dashboard wiring, the SEC step |
| `data/sec_cik.json` | SEC company number (CIK) for each US name, built offline from SEC's own ticker list |
| `data/model_headline.json` | The header's D3+E1 research figure (2026-10-26 study) |
| `engine/scoring.py` | `momentum_score()`, `band()`, the rejected `composite()` |
| `engine/build_dashboard.py` | Writes `docs/data.json`, `docs/products/*.json` and `generated_at`; the E1 resolver, `headline` and `model` |
| `.github/workflows/daily.yml` | Hourly build at :05, universe refresh at 00:20 UTC, the SEC step, Pages deploy |
| `execution/market_clock.py` | The close + 90 minutes rule the bot applies to signals |
| `engine/engine_rr.py`, `engine/backtest.py`, `engine/research_*.py` | Backtests and research |

## Conditions and selection

The bot buys a strong stock during a short dip inside an uptrend. It sells on the first of three exits: a trend break, a trailing stop, or 60 trading days held. These are the exact dip rules, which the code calls "D" (`engine/config.py`). Since 2026-10-26 the live model, D3+E1, keeps them as signal E and adds an earnings filter and a second entry signal; see the end of Step 3.

### Words used in this section

| Term | Meaning |
| --- | --- |
| Bar | One trading day of prices: open, high, low and close. The prices are Yahoo Finance daily data. |
| Close | The day's last price. Every entry and exit rule here is judged on closes. |
| SMA200, SMA50 | Simple moving average: the plain average of the last 200 (or 50) closes. |
| RSI(3) | Relative Strength Index over 3 bars, a gauge from 0 to 100. Below 25 means the price just fell hard. |
| ATR | Average True Range over 14 bars: the stock's typical daily move, in price units. |
| 90-day momentum | The percent price change over the last 90 bars (`mom_90`). |
| 52-week high | The highest close of the last 252 bars. |
| Slot | One of the 15 positions the bot may hold at once. |

`indicators.add_features` computes all of these. RSI and ATR use Wilder smoothing, an exponential average with weight 1/n.

### Step 1: the universe (what gets looked at)

The universe is the list of products the engine analyses on every build. It is stored in `data/universe.json`. On 2026-09-17 it held 993 tickers, and `market_of()` sorts each one into a class by its Yahoo suffix.

| Class | Count | Example |
| --- | --- | --- |
| US stocks | 502 | NVDA |
| JP (`.T`) | 223 | 7733.T |
| HK (`.HK`) | 83 | 0700.HK |
| EU (`.DE`, `.PA`, `.L`, `.SW` and others) | 73 | DBK.DE |
| ETF, LEV, BOND, MACRO | 60 | SPY, TQQQ, TLT, UUP |
| INDEX, FX, COMMODITY | 50 | ^GSPC, EURUSD=X, GC=F |
| CRYPTO | 2 | BTC-USD, ETH-USD |

The list was built in three layers:

- **Seed lists** (`universe.initial_universe`): the top 50 US, 30 HK, 50 JP and 30 EU names by market cap. Indices, futures, FX, crypto, leveraged ETFs and bond ETFs were added.
- **One-time expansion** (`gen_expanded_universe.py`, approved 2026-07-09): S&P 500 and Hang Seng members scraped from Wikipedia, and Nikkei 225 members from Nikkei's site. It also added hand-picked European names, commodities, FX pairs, indices and ETFs. It only adds, seeds `data/company_names.json`, and is not scheduled.
- **Daily refresh** (`update_universe()`): run by `.github/workflows/daily.yml` at 00:20 UTC, or on a manual run. Only this run commits the updated file.

| Rule | Test | When |
| --- | --- | --- |
| A: size | Enters its market's top N by market cap (US 50, HK 30, JP 50, EU 30) | Mondays only (about 950 slow lookups), or `FORCE_CAP_SCAN=1` |
| B: momentum | A watch-pool name up 30% or more over about three months, with enough trading value | Daily |
| C: near high | A watch-pool name within 3% of its 1-year high, with enough trading value | Daily |
| Remove: illiquid | 60-day median daily traded value in its market's bottom 10% and under the floor, 5 checks in a row | Daily |
| Remove: dead | No analysable card for 5 strikes in a row (`prune_dead`); young, active listings are spared | Every build |

The watch pool is a fixed list of 59 extra names (`EXTRA_CANDIDATES`). The liquidity floors (`VOL_FLOOR`) are 10 million a day for US and EU, HK$50 million and ¥1 billion, in local currency. Dropping out of the top N never removes a name, which the code calls "grow-only".

Held positions are never removed, and there is a reason. A removed ticker loses its product card, and the bot skips every exit for a holding with no card. `held_from_bot_state()` reads the bot's own holdings so that this cannot happen.

### Step 2: which classes the bot may trade

`production.TRADEABLE` limits the BUY list to US, HK, JP, EU and CRYPTO. Every other class gets cards stamped "Analysis only" and never reaches the bot. The bot then applies its own filters.

| Class | On the BUY list | Bot enters? | Where it is decided, and why |
| --- | --- | --- | --- |
| US stocks | Yes | Yes | `contracts.to_ib`. A symbol with `-`, such as BRK-B, returns None and is skipped. |
| JP | Yes | Yes, in whole board lots | `lot_size` uses IB's lot, or 100 if IB gives none. TSE will not trade odd share counts. |
| EU in EUR (`.DE .PA .AS .MC .MI .BR .HE .VI .LS`) | Yes | Yes | Contract lookup must match the exact exchange, so SAN.MC (Santander) never resolves to SAN.PA (Sanofi). |
| London (`.L`, GBP) | Yes | No | LSE prices are in pence, so sizing would come out 100 times too small. |
| Swiss, Danish, Swedish, Norwegian (`.SW .CO .ST .OL`) | Yes | No | These venues are missing from `ib_orders._VENUE_LISTINGS`, so IB cannot qualify the contract. |
| HK | Yes | Yes at both live trading runs (`HK_ENABLED=1`: the 23:35 line since 2026-09-12, the catch-up since 2026-10-27 20:51 UTC; the code default is 0) | `ib_bot.entry_blocked_reason`. Exits are never blocked. |
| CRYPTO | Yes, as BUY/HOLD | No, blocked since 2026-10-26 | `ib_bot.is_crypto_entry`, before any IB call. See below |
| ETF, LEV, BOND, MACRO, FX, INDEX, COMMODITY | No | No | Monitored only, not part of the validated strategy |

HK entries needed two safety pieces first. Each stock's board lot (the minimum trading unit) must come from HKEX's own list, and prices must snap to HKEX's tick table. Both now exist in code (`data/hk_board_lots.json` with 2,793 stocks, and `hk_tick`), and the operator switched HK entries on for the live VM on 2026-09-12.

Crypto is not traded by the bot (owner decision 2026-10-26). `contracts.to_ib` maps a `-USD` symbol to a Crypto contract on PAXOS, which IBKR Hong Kong does not offer, and the 30% crypto sleeve of the research blend is on hold. While a position's budget was NetLiq ÷ 15 (about US$1,840) a coin rounded to 0 units and was dropped silently; at the larger free-cash slot ETH would size to 1 unit and go to PAXOS, and a refused entry still uses a slot. So `is_crypto_entry` (a `-USD` symbol or market CRYPTO) skips the row before `to_ib` and `qualifyContracts`: no slot, no IBKR call, no `state.json` write. The digest skips the same rows. A held coin would still be sellable. The committed fills ledger holds no crypto trade.

### Step 3: the entry rules (what makes a BUY)

`production.analyze()` builds one card per product from its latest close. An equity card says BUY only when all seven tests pass.

| # | Test | Exact rule | Why it exists |
| --- | --- | --- | --- |
| 1 | Long-term uptrend | close > SMA200 | Below it the card says AVOID. The code calls dip-buying in a downtrend "catching a falling knife". |
| 2 | Confirmed trend | SMA50 > SMA200 | Otherwise the card says WATCH, "Neutral / transition". |
| 3 | Short dip | RSI(3) < 25 | Buys a pullback inside the uptrend, which the code calls the highest-win-rate long entry. |
| 4 | Momentum gate | `mom_90` > +30% (score above 60) | The "D" gate, chosen 2026-07-11 after a four-way re-test |
| 5 | Strong stock | close ≥ 0.88 × 52-week high | Only names within 12% of their high |
| 6 | Moves enough | ATR ÷ close > 1.2% | The expected bounce must clear costs, modelled at 0.10% to 0.25% per side. |
| 7 | Enough history | 260 bars or more | `scan_actions` skips shorter series. |

Rule 4's re-test covered 11.2 years, after costs: win rate 52.5%, CAGR 30.8%, maximum drawdown −29.0%. CAGR is the average yearly growth rate, and drawdown is the largest fall from a peak. Two wider variants grew faster but broke the 30% drawdown limit (`data/revalidation.json`). Those are the validated engine's numbers. The bot's own exit timing gives 51.6% / 30.1% / −28.5% for the same rules (arm E). The dashboard header shows neither: since 2026-10-26 it shows the research D3+E1 figure, which includes a crypto sleeve the bot does not trade.

If rules 1 to 3 pass but rule 4, 5 or 6 fails, the card says WATCH and names the failed test. With no dip yet, it says WATCH and shows a "buy zone" near the SMA50. A BUY card also carries a cut-loss: the higher of close − 3.5 × ATR and 88% of the close.

Crypto cards use a simpler trend rule (`_crypto_card`). BUY/HOLD needs only close > SMA200 and SMA50 > SMA200, with no dip test and no momentum gate. The stop shown is close − 4 × ATR.

Under D3+E1 (since 2026-10-26) the seven tests above are signal E, with two changes:

- **E1 can veto a US dip.** A US dip whose trailing-twelve-month EPS fell, per SEC filings dated on or before the signal day, becomes a WATCH. A dip that cannot be scored is kept.
- **D3 can buy without a dip.** A US, HK, JP or EU stock passing tests 1, 2, 4 and 6 can be a BUY when its pullback held the 0.618 retracement of a recent swing. It gets the same 12%-floor cut-loss as a dip.

"The D3+E1 model" under "How signals are designed" has the exact rules.

### Step 4: ranking and filling free slots

Each BUY gets a score from 0 to 100, based on momentum alone: `round(clamp(mom_90 / 0.50) × 100)`. A stock up 38% scores 76, and anything up 50% or more scores 100. The build sorts by tier first (dips, `tier` 0, before D3 rows, `tier` 1), then by score, then by the raw 90-day momentum, and keeps the top 20 cards in `docs/data.json` in that order. The momentum step is new on 2026-10-27: many BUYs tie at 100, and those ties used to follow the universe file's order; the backtest favoured the stronger momentum, about +1 point a year.

Ranking by momentum is what the validated backtest did (`engine_rr.run` sorts candidates by `mom_90`). A richer score (trend 40, dip depth 20, nearness to high 15, stop tightness 25) was tested on 2026-07-09. It cut backtest CAGR from 26.7% to 5.1% and was rejected.

Free slots = 15 − stock positions held − working BUY orders for names not yet held. SGOV (the cash-parking ETF) never counts. The kill switch that set free slots to 0 when NetLiq fell below 92% of its peak is off since 2026-10-26; a working order whose cash cannot be reserved does set them to 0 for that run (see [Sizing one entry](#sizing-one-entry)). The backtest's split of 13 equity and 2 crypto slots is not enforced: the bot has one pool of 15 stock slots, and crypto is not traded.

Since 2026-10-26 (owner decision) each entry gets `min(free cash ÷ free slots, HK$50,000)`, worked out once per run after the exits; free cash leaves out GBP and the HKD balance (see [Sizing one entry](#sizing-one-entry)). On the first run after the change that is HK$78,351 ÷ 4 = HK$19,588. It used to be `min(NetLiq ÷ 15, HK$20,000)`, about HK$14,800. The order is a DAY limit at signal price × 1.005. When IBKR's quote is more than 1% away from the signal price, higher or lower, the limit is the quote × 1.005 instead. A quote more than 10% away skips the entry. The share count is always worked out at the higher of the two prices.

```mermaid
flowchart TD
  A["BUY cards in data.json"] --> B["Sort by tier, then score, then 90-day momentum, high first"]
  B --> C{"Free slot left?"}
  C -- no --> Z["Stop entries"]
  C -- yes --> X{"Crypto row?"}
  X -- yes --> N
  X -- no --> D{"Contract found on venue?"}
  D -- no --> N["Skip this candidate"]
  D -- yes --> E{"Held or order working?"}
  E -- yes --> N
  E -- no --> F{"Bar final, build fresh?"}
  F -- no --> N
  F -- yes --> G{"HK off, GBP or no FX rate?"}
  G -- yes --> N
  G -- no --> V{"IBKR quote within 10% of signal?"}
  V -- no --> N
  V -- yes --> H{"Whole lot fits budget?"}
  H -- no --> N
  H -- yes --> I{"Currency funded?"}
  I -- no --> N
  I -- yes --> J["Limit BUY, use a slot"]
  J --> C
  N --> C
```

A failed check skips only that candidate, and the loop moves on to the next candidate until the slots run out. The budget in "Whole lot fits budget?" is the run's one per-slot figure, cut to what one currency conversion can pay.

"Bar final, build fresh" comes from `market_clock.py`. A market is decided only after its close + 90 minutes, and only on a build that started after that. So the catch-up run decides US and JP and leaves EU to 23:35. Hong Kong waits for 23:35 too. In summer the clock defers it (09:00 UTC is before its 09:40 UTC settle). In winter (10:00 UTC) the clock no longer does, but the build stamp normally still does: the hourly build is scheduled at :05, so the build in hand at 10:00 started before 09:40 unless GitHub ran it 35 or more minutes late. Only on such a day, or at the 12:00 London retry (past the settle on any build), can the catch-up decide Hong Kong - and only then does `HK_ENABLED=1` in its environment matter. It has been set there since 2026-10-27 20:51 UTC.

A deferred candidate uses no slot. An order that is sent uses a slot for the rest of the run, even if IB refuses it.

### Step 5: the exit rules

Exits run before entries, so they free cash and slots first. For each holding with a card and no working order, the bot checks three rules in order and acts on the first that fires.

| Order | Exit | Test on the latest close | Setting | Why |
| --- | --- | --- | --- | --- |
| 1 | Regime break | close < SMA200 | `regime_exit_sma: 200` | The uptrend the trade was bought for has ended. |
| 2 | Trailing stop | close ≤ stop | k = 3.5, or 2.0 once close ≥ entry + 1.5 × ATR | Room to move early, then gains locked in once the move proves itself |
| 3 | Time stop | bars held ≥ 60 | `MAX_HOLD_BARS=60` | Validated default, restored 2026-08-01. It measured +0.8 to +0.9 points CAGR and a 2.0 to 2.3 point shallower drawdown. |

The trailing stop is a "chandelier" stop: it hangs a set distance below the highest close since entry. `ib_bot.run()` does this on every run:

```
hw   = max(stored hw, today's close)            # high-water mark
k    = 2.0 if close >= entry + 1.5 * ATR else 3.5
stop = max(stored stop, hw - k * ATR)           # can never move down
```

The first stored stop is the card's cut-loss on entry day. `bars_held` counts weekdays after the entry date and ignores holidays, so the time stop can fire slightly early, never late.

A stock exit is a DAY market order that fills at the next open. Exits ignore the kill switch and `HK_ENABLED`, so a holding can always be sold. Running twice on the same close changes nothing, because both `max` steps return the same values.

The live bot differs from the backtest (`engine/engine_rr.py`) in three places:

- **Stop test:** the backtest tests the stop against the day's low and exits at the stop price. The bot tests the close and sells at the next open.
- **Tightening:** the backtest tightens when the high-water mark reaches entry + 1.5 × the entry-day ATR. The bot uses today's close and today's ATR.
- **Crypto:** the backtest's crypto sleeve exits after two closes below SMA50. The bot runs the stock exit rules on every holding.

**An intraday stop was tested and rejected (2026-10-27).** The owner asked whether a stop order resting at IBKR should sell as soon as the price touches the cut-loss, instead of the close check and next-open sale above. The order would be moved up with each ratchet.

In the live simulator (D3+E1 with the momentum tie-break, HK$222k) it changed growth by −1.25, −0.85, +1.59 and −13.99 points a year in the 2015, monthly, January 2022 and May 2024 start groups. Worst falls were 2.5 to 3.8 points deeper in two groups, and at 0.3% slippage it was worse in all four. About 52% of its stop sales were shake-outs: the price dipped through the stop during the day and closed back above it. The research engine agrees.

The September exit-timing study had favoured the intraday trail by about 2 points a year on the stock side (arm A 22.8% against arm E 20.7% in `data/exit_timing_test.json`). That held only on the old setup. So the bot keeps checking the cut-loss on the close and selling at the next open (see the [Research decisions log](#research-decisions-log)).

#### A dividend-adjusted stop was written, tested and dropped

There is a known, real gap between the two: when a share goes ex-dividend its price drops by roughly the dividend, but the bot's stored high-water mark and stop do not move, so an ex-dividend drop can push a holding towards its stop for a reason that is not a loss. The backtest never sees this, because it runs on dividend-adjusted prices.

A change to close that gap was written in September 2026: it would have rescaled the stored high-water mark and stop on an ex-dividend date so they stayed comparable with the new price. It was backtested and board-reviewed. The measured effect on returns was **noise with an unstable sign**; individual trades moved by up to 15.8 percentage points, but the rescaled run reproduced the validated run on every exit it was tested against. The review also found three unfixed blockers, including that a dividend Yahoo applies late would be lost for good.

On 2026-09-22 the operator decided not to ship it. **The live stop is exactly what it has always been**: `max(stored stop, hw − k × ATR)`, with nothing ever scaling it down. The stop rescaling itself was then taken out by commit `8771f33`, "Drop the dividend/split-following cut-loss; the trailing stop stays as on main": `execution/div_adjust.py` and its test do not exist in the live tree, `ib_bot.py` holds no `px_ref` or `adjustment_since`, and no published file carries an `adj` field. Be careful reading the git history, though: the branch that carried the rescaling also carried work that *did* ship in the same round — the arm-E headline figures and the dividends shown on each position card among them — so "the branch was dropped" is too broad. What was declined is the stop rescaling alone. If you read about this change elsewhere, it is not pending; it was measured and declined.

What that means in practice: on a big ex-dividend day a holding's cut-loss may look closer than the business reality warrants, and the position card's "Dividends received" row (added 2026-09-22) exists partly so the owner can see the cash that the price drop paid out.

### Worked example: from entry to a trailing-stop exit

These numbers are made up, but they follow the code exactly. ACME is a US stock, so the 23:35 UTC run decides it after the US close has settled.

Signal day: close $100.00, SMA50 $92.00, SMA200 $80.00, RSI(3) 18, 90-day momentum +38%, 52-week high $108.00, ATR $2.50.

- **Trend (rules 1 and 2):** 100 > 80, and 92 > 80.
- **Dip and momentum (rules 3 and 4):** 18 < 25, and +38% > +30%, for a score of 76.
- **Strength and movement (rules 5 and 6):** 100 ≥ 0.88 × 108 = 95.04, and 2.50 ÷ 100 = 2.5% > 1.2%.
- **Cut-loss:** max(100 − 3.5 × 2.50, 88.00) = $91.25.

Say the run finds HK$58,764 of free cash and 3 free slots, so the budget is min(58,764 ÷ 3, 50,000) = HK$19,588. IBKR's quote matches the signal. At 7.80 HKD per USD the budget is US$2,511.28, which buys int(2,511.28 ÷ 100.00) = 25 whole shares. The bot sends BUY 25 at a $100.50 limit. It stores entry 100.00, hw 100.00 and stop 91.25.

| Bar | Close | ATR | Tighten line | k | hw | hw − k × ATR | Stored stop | Decision |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 102.00 | 2.50 | 103.75 | 3.5 | 102.00 | 93.25 | 93.25 | Hold |
| 5 | 106.00 | 2.60 | 103.90 | 2.0 | 106.00 | 100.80 | 100.80 | Hold |
| 9 | 111.00 | 2.80 | 104.20 | 2.0 | 111.00 | 105.40 | 105.40 | Hold |
| 12 | 108.50 | 2.90 | 104.35 | 2.0 | 111.00 | 105.20 | 105.40 | Hold; the stop does not fall |
| 14 | 105.00 | 3.00 | 104.50 | 2.0 | 111.00 | 105.00 | 105.40 | SELL: 105.00 ≤ 105.40 |

On bar 14 the close is still far above SMA200, and 14 bars is under 60. The trailing stop is therefore the exit, so the bot sells 25 shares at market at the next open. If the buy filled at $100.50 and the sell at $104.60, the gain is 25 × $4.10 = US$102.50, about 4%, before commission.

### Where it lives in the code

| File | What it holds |
| --- | --- |
| `engine/config.py` | `PROD` settings (RSI 25, near-high 0.88, momentum 0.30, ATR 1.2%, K 3.5 and 2.0), `SCORE_ENTRY_GATE` |
| `engine/indicators.py` | SMA, RSI, ATR, `mom_90`, 52-week high |
| `engine/production.py` | `analyze()` card rules, `_crypto_card()`, `_d3_fields()`, `_e1_watch_fields()`, `scan_actions()`, `TRADEABLE` |
| `engine/model_d3e1.py` | The D3 swing and hold tests, and the E1 earnings filter |
| `engine/scoring.py` | `momentum_score()` and the rejected composite score |
| `engine/universe.py` | Seed lists, `market_of()`, `update_universe()`, `prune_dead()` |
| `engine/gen_expanded_universe.py` | The one-time 2026-07-09 expansion |
| `engine/build_dashboard.py` | Writes `docs/data.json` (top 20 actions) and product cards |
| `engine/engine_rr.py` | The validated backtest engine |
| `.github/workflows/daily.yml` | Hourly build at :05, universe refresh at 00:20 UTC |
| `execution/contracts.py` | `to_ib()`, `currency_of()` |
| `execution/ib_bot.py` | `run()` exits and entries, `HK_ENABLED`, `entry_blocked_reason()`, `MAX_HOLD_BARS`, `lot_size()`, `bars_held()` |
| `execution/market_clock.py` | `market_decidable()`, `last_settled_close()` |
| `execution/ib_orders.py` | `resolve_conid()`, `_VENUE_LISTINGS`, `_CCY_EXCHANGES` |

## Trading logic: slots, sizing and protection

The bot holds at most 15 stock positions, sizes each new one at the free cash divided by the free slots (capped at HK$50,000), and guards it with an order value check and an earmark. The 8% kill switch is kept in the code but switched off since 2026-10-26. NetLiq (net liquidation value) is what the account would be worth in HKD if everything were sold now. Every rule below lives in `execution/ib_bot.py` and `execution/earmark.py`.

### The settings

Most settings are environment variables (values handed to the program when cron, the Linux scheduler, starts it); the 2026-10-26 switches are code flags, so that one cron line cannot drift from the others.

| Setting | Default | What it does |
| --- | --- | --- |
| `TARGET_POSITIONS` | 15 | Most stock holdings at once |
| `MAX_ORDER_BASE` | 50000 (since 2026-10-26; was 20000) | Cap on one entry's value, in HKD |
| `KILL_SWITCH` | `False`, a code flag (2026-10-26) | The 8% NetLiq kill switch, kept in the code but off. Turning it back on means `True` in both `ib_bot.py` and `daily_signal.py`. It is not the timed rule below |
| `DAILY_LOSS_KILL` | 0.08 | The kill switch's threshold, used only when it is on. Never set it to 0 to switch the gate off: 0 blocks entries on every day that is not a new high |
| `ENTRY_MOVE_MAX` | 0.10, code | Skip an entry whose IBKR quote is more than 10% from the signal price |
| `LIMIT_BUFFER` | 0.005 | Buy limit (the highest price accepted) = price × 1.005 |
| `BASE_FUND_BUFFER` | 1.03 | An HKD shortfall is bought with 3% extra |
| `OWN_BASE_FUND` | `True`, a code flag (2026-10-26) | The bot may sell its own stamped HKD to fund a USD/JPY/EUR order |
| `PARK_MODE` | `"shadow"`, code (2026-10-26) | Parking idle USD in SGOV: log only, nothing placed. A live mode is not built, and it is low priority: a 2026-10-27 backtest put parking at about HK$5 a year at this account's size (see [Idle USD and SGOV](#idle-usd-and-sgov-shadow-only)) |
| `PARK_BUFFER_SLOTS` | 3, code | USD the parking log keeps unparked: 3 slots' worth, at the larger of this run's slot size and NetLiq ÷ 15. Tested on 2026-10-27 against 0, 1 and 2: 3 is best (2 equal); 0 and 1 lose, because SGOV round trips cost more than a few days' interest |
| `MARKET_FILTER` | `"shadow"`, code (live since 2026-10-27) | The per-country market filter: log only; every order is sent as it would be without it. `"off"` silences it; a live mode is not built (see [The market filter](#the-market-filter-shadow-log-only)) |
| `KS_SHADOW` | `"shadow"`, code (built 2026-11-05) | The kill switch with a timer: log only; every order is sent as it would be without it. `"off"` silences it. Any other value, `"live"` included, runs as shadow: a live mode is not built (see [The kill switch with a timer](#the-kill-switch-with-a-timer-shadow-log-only)) |
| `KS_SHADOW_TRIP` | 0.08, code | Its trip: a day-end close of trading wealth 8% or more below its peak |
| `KS_SHADOW_DAYS` | 20, code | How long a block lasts, in weekdays. The trip day is weekday 1. A value that is not a whole number of at least 2, or a trip not between 0 and 1, makes the shadow "unknown" |
| `FX_CONVERT` | 0, off | Must stay 0. With it on, any USD, JPY or EUR shortfall would be paid by selling HKD with no pocket or earmark check. The bot's own HKD goes through `OWN_BASE_FUND` instead |
| `HK_ENABLED` | 0 in code; 1 at both live trading runs | Hong Kong entries happen only when this is 1 (the 23:35 line since 2026-09-12; the catch-up script since 2026-10-27 20:51 UTC) |

The live crontab (cron's schedule file) is in the repo as `execution/vm_ops/crontab.reference`. It is the text read from the VM (the Oracle cloud server) on 2026-10-27, to be refreshed after any change there. Its 23:35 trading line sets `HK_ENABLED=1` and leaves the other defaults, including `FX_CONVERT=0`.

The catch-up script beside it (`execution/vm_ops/monday_catchup.sh`) had no `HK_ENABLED=1` in that reading. The owner added `export HK_ENABLED=1` on the VM at 20:51 UTC the same day, and the repo copy now marks that line as APPLIED.

You can check what each run actually used without the VM. Every live trading run publishes its rules into `data/bot_state.json` as `"config"` (`effective_config()`, since 2026-10-26): the code defaults with any environment override applied, the code commit, and the raw value of every trading-rule variable set in its environment. `publish_web.py` carries it over unchanged every hour. The first run on the 27 October code was 2026-10-27 23:35 UTC. Since then `config` shows `entry_order` "tier, then score, then 90-day momentum" and `market_filter` "shadow", and since the 2026-10-28 10:00 UTC catch-up, `hk_enabled` true at both runs.

### Position slots

A position slot is one seat for one holding. Before buying, `run()` counts the free seats:

`free = TARGET_POSITIONS − stock holdings with quantity > 0 − working stock BUY orders`

A working order is one IB has accepted but not yet filled (status PendingSubmit, PreSubmitted, Submitted or ApiPending). Working buys count because a 23:35 order can still be waiting at the next morning's catch-up run. On 2026-07-31 the bot tried to open a 16th position that way, and only IB's rejection stopped it. SGOV, the cash-parking ETF, is cash rather than a stock: neither a holding of it nor a working order for it takes a slot.

BUY candidates from the signal file `data.json` are tried by tier (E rows before D3 rows), then highest score, then highest raw 90-day momentum (`mom`; since 2026-10-27, it settles the many ties at 100). Crypto rows are skipped before anything else and use no slot. Every order the bot sends uses a slot, even one IB then refuses. A candidate skipped before sending (market not settled, quote too far from the signal, lot too big, cash not ready) leaves its slot for the next one.

`engine/config.py` describes the 15 as 13 equity plus 2 crypto slots with 70/30 weights. The live bot does not enforce that split: all 15 slots are stock slots, and every entry in one run gets the same budget.

### Sizing one entry

Since 2026-10-26 (owner decision) each entry's budget is `notional = min(free cash / free slots, MAX_ORDER_BASE)`, in HKD, where `MAX_ORDER_BASE` is HK$50,000. Notional means the money value of an order. It used to be `min(NetLiq / TARGET_POSITIONS, 20,000)`; that sized every slot alike while cash sat idle behind small holdings, whereas the backtest the owner approved spends the cash that is actually free.

`_free_cash_base()` works free cash out **once per run**, after the exits, after `reserve_working_cash()` and after the earmark freeze, and only when a slot is free:

- every currency's cash, minus what working orders and this run's earlier entries have claimed (`_FX_COMMITTED`), valued in HKD at the sizing rate;
- GBP is left out: it is the owner's month-end pass-through money;
- the HKD balance is left out, except the bot's own stamped HKD (see [Currencies and funding](#currencies-and-funding)) when its pocket is known, and an HKD debt, which counts against;
- a balance with no exchange rate is left out, never valued at 1.0; a **debt** with no rate stops all entries that run.

Any error reading the cash places no entries that run, and only that: the exits have run, and `state.json` is saved and published as usual. The size is never recomputed per candidate, because `free` drops by one even for an order IB refuses: re-dividing would pour every refused name's cash into fewer, larger orders.

**A working order whose cash cannot be reserved also stops that run's entries** (since 2026-10-26, a review fix). This can be a buy placed by hand in IB as a MARKET order, which has no limit price, a working conversion whose cost cannot be priced, or an order book that fails to read at that point. Either way `reserve_working_cash()` cannot set that money aside, and free cash would count it as spare. In the review, a working MKT BUY of 100 7272 had its yen spent on US entries and then filled into about JPY −140,000. So the run logs `!! a working order's cash could not be reserved (unpriced or unreadable order book) - NO entries this run`, sets the free slots to 0, and still runs the exits and saves state as usual. The bot's own HKD is not offered as a funding source in such a run either.

Two guards then shape each order:

1. **One funding pass.** The order is cut to what one conversion can pay: the cash already in its currency, plus the most payable single other balance divided by its conversion buffer. On a BUY-side pair such as EUR.USD, IBKR's hold and fee come off that balance first (see [IB's hold on a BUY-side conversion](#ibs-hold-on-a-buy-side-conversion)). The funding code never pools two balances, so free cash split over USD, JPY and EUR could otherwise size a slot that fails funding on every run.
2. **Order value guard.** The entry is re-priced at IBKR's own quote first. More than 10% from the signal price and it is skipped, because one of the two prices is wrong. Otherwise the shares are sized, funded and reserved at the higher of the two, the limit is set from that same quote, and an order worth more than the cap × 1.01 is never sent. Without this, a signal price ten times too low would have gone out as an order ten times the cap: `place()` re-bases the limit to IBKR's quote but keeps the share count, and IBKR's own order-value warning is auto-confirmed.

The share count is `int(notional / rate / price)`, with price the higher of the signal price and IBKR's quote. Here `rate` is HKD per one unit of the stock's currency, and `int` rounds down. The count is then rounded down again to a whole number of board lots (the smallest bundle an exchange matches automatically).

Under free cash / free slots the last free slot can take everything up to the cap: with 14 of 15 held and HK$60k free, one HK$50k order is about 22% of NetLiq, against 6.7% before. That is what the approved backtest modelled.

An order that is not a whole number of lots is an odd lot, which SEHK (the Hong Kong exchange) will not match normally. `lot_size()` picks the lot:

| Market | Lot | Where it comes from |
| --- | --- | --- |
| US, EU, crypto | 1 share | These venues have no board lots |
| Japan (JPY) | IB's size increment if above 1, else 100 | TSE (Tokyo Stock Exchange) has used 100 since Oct 2018 |
| Hong Kong (HKD) | Per stock: 0700 = 100, 1810 = 200, 2269 = 500 | `data/hk_board_lots.json`, from the List of Securities of HKEX, the Hong Kong exchange operator (2,793 codes, as at 14/09/2026) |

An HK code missing from that file gets lot 0, meaning unknown, and is skipped. IB's figure is only a cross-check, because IB reported a flat 100 for every stock on 2026-09-05. London (GBP) names are skipped before sizing, because London prices are in pence.

```mermaid
flowchart TD
  P["Once per run: budget = min(free cash / free slots, 50,000)"] --> A
  A[Next BUY: tier, then best score, then momentum] --> B{Free slot?}
  B -- no --> Z[Entries end]
  B -- yes --> Q{IBKR quote within 10% of signal?}
  Q -- no --> S[Skip, slot kept]
  Q -- yes --> K["Cut budget to one funding pass"]
  K --> D["shares = budget/rate/higher price"]
  D --> E[Round down to board lot]
  E --> F{At least one lot?}
  F -- no --> S
  F -- yes --> G{Cash there or FX filled?}
  G -- no --> S
  G -- yes --> H[Send limit BUY]
  H --> I[Write map and pos]
  I --> J[free minus 1]
  J --> B
  S --> B
```

Each candidate passes the slot check, the price check, the lot check and the funding check in that order, and only a sent order uses a slot.

### Worked example: a US, a JP and an HK buy

The first run after the 2026-10-26 change, on the live book: ten holdings and VLO's buy working, so 4 free slots. Free cash is USD (8,066 − 1,685.52 claimed by VLO) × 7.8413 + JPY 462,392 × 0.04974 + EUR 605 × 8.7932 = HK$78,351; the HKD pot (21) and any GBP are left out. Each budget is 78,351 ÷ 4 = HK$19,588, under the HK$50,000 cap. The stock prices are made up but realistic, and IBKR's quote is taken to match the signal.

| Step | US stock | JP stock | HK stock 1810.HK |
| --- | --- | --- | --- |
| Signal price | USD 182.40 | JPY 2,450 | HKD 52.30 |
| Rate, HKD per unit | 7.8413 | 0.04974 | 1 |
| Raw shares | 19,588 / 7.8413 / 182.40 = 13.7 → 13 | 19,588 / 0.04974 / 2,450 = 160.7 → 160 | 19,588 / 52.30 = 374.5 → 374 |
| Board lot | 1 | 100 | 200 |
| Final shares | 13 | 100 | 200 |
| Cost in HKD | 18,593 | 12,186 | 10,460 |
| Limit (price × 1.005, rounded to a legal price step) | 183.31 | 2,462 | 52.55 |

The JP column shows lots biting. At JPY 4,000 the raw count would be 98, which is zero lots. The bot logs that one lot (about HK$19,900) exceeds the position size and moves on. Each budget also passes the one-funding-pass cut: the USD left after VLO (HK$50,031) pays the US buy alone, the yen (HK$22,999) the JP buy, and the HK buy can be bought with USD in one conversion.

Before sending, `ensure_ccy()` checks the cash exists in the stock's currency. The bot holds no HKD of its own for the HK buy (its pocket is 0 on that book, and an unknown pocket counts as 0 too), so the whole order is bought: it sells about USD 1,374 in an FX order (a currency conversion) for 10,460 × 1.03 = 10,774 HKD.

The stock order goes out only if that conversion has filled; otherwise the candidate is skipped. Other currencies get a 1.02 buffer. HKD is sold only from the bot's own stamped pocket, for a USD, JPY or EUR order (see [Currencies and funding](#currencies-and-funding)); `FX_CONVERT` stays off. Once sent, the order's cost at its limit is added to `_FX_COMMITTED`, so the next candidate cannot spend the same cash.

### The kill switch

**Off since 2026-10-26** (owner decision): `KILL_SWITCH = False` in `ib_bot.py` and in `daily_signal.py`. Research found that the rule as coded - a peak with no reset - freezes entries for good after a genuine fall, and every time it fired in this account's life the trigger was a deposit or withdrawal, not a loss. While it is off the run logs `kill switch: OFF`, writes no HALT row and never gates entries on the peak; `_peak_netliq` is no longer refreshed and `_kill_peak_since` is inert. The code and `execution/kill_switch.py` are kept whole, so switching it back on is one line in each file. Never switch it off with `DAILY_LOSS_KILL=0`: the test is `NetLiq < peak × (1 − kill)`, so 0 blocks entries on every day that is not a new high. Its timed version, the rule the 5 November study tested, runs in shadow from the 2026-11-05 build: see [The kill switch with a timer](#the-kill-switch-with-a-timer-shadow-log-only). The rest of this section describes the gate as it works when it is on.

The kill switch stops new buys after a big fall in account value. Each run works out the account's peak from the published day-end history in `data/netliq_history.json`, net of the deposits and withdrawals recorded in its `flows` list (`execution/kill_switch.py`, since 2026-10-23), then computes:

`peak = max(stored peak, NetLiq)` and `killed = NetLiq < peak × (1 − 0.08)`

Despite its name, `DAILY_LOSS_KILL` never resets daily; the peak only rises. When `killed` is true, `free` becomes 0 and no entries happen. Exits still run: a close under the 200-day average, a hit trailing stop (a rising sell level), or 60 weekdays held.

Example: the stored peak is HK$228,000, so the trip line is 228,000 × 0.92 = HK$209,760. A run seeing NetLiq HK$209,000 logs `KILL-SWITCH` and adds one HALT row per UTC day to the dashboard, tracked by `_kill_noted`. The check repeats every run, so entries restart by themselves once NetLiq is back above HK$209,760.

Until 2026-10-23 the peak was the highest NetLiq ever stored in `state.json`, and it ignored deposits and withdrawals: a withdrawal tripped it with no trading loss at all (2026-08-03 to 08-06, and again on 28 Sep-1 Oct and from 15 Oct, against a 240,603 peak taken while a since-withdrawn deposit sat in the account). The peak is now *trading wealth* - NetLiq minus the net money paid in - and it is recomputed from the history on every run rather than remembered, so a recorded deposit or withdrawal is never a high or a fall, and a `flows` entry made a day late heals itself at the next run.

### The kill switch with a timer (shadow, log only)

**Running since 5 November 2026, log only.** The owner approved it on 2026-11-05: "agree to run in shadow, also add a line on performance compare chart to show this". It went live with the deploy of that evening (merge `716b5e20`, 21:32 UTC), and the 2026-11-05 23:35 UTC run was the first trading run with it. It is a different rule from the switch above: `KILL_SWITCH` stays `False`, and `kill_switch.check()` is neither changed nor called.

The rule is the one the 5 November study tested (its arm X8N20, see the [Research decisions log](#research-decisions-log)), with the details its interpretation note fixed before any arm ran:

- **A close** is a weekday's day-end NetLiq: its row in `data/netliq_history.json`. That is the hourly publisher's 23:25 UTC reading or the bot's 23:35 one, whichever the day kept. At the 23:35 UTC run, the run's own NetLiq stands in for today's close. Weekend rows are hourly marks and are never read.
- **Trading wealth** is NetLiq minus the net money paid in up to that day, from `flows`, read exactly as `kill_switch.py` reads it (`read_history`). A recorded deposit or withdrawal is never a high or a fall. The peak is the best trading wealth since the first row or the last reset, today's included. The line is 92% of that peak in today's money: the peak plus the net money in today.
- **A trip** is a close at or below the line while no block is running. The block starts that day, which is weekday 1, and that day's 23:35 run would buy nothing.
- **Every weekday counts**, holidays included, and so does a weekday with no row. The timer runs on whatever the account does: a recovery does not end the block, and a further fall does not restart it.
- **The last day** is weekday 20. Its catch-up run is still blocked. At its 23:35 run the peak resets to that day's trading wealth, and that run may buy again. If the last day has no row, the reset waits for the next one. After a reset the rule can trip again from the new peak.
- **Exits are never blocked.**

**Which run an order belongs to.** The study's simulator runs twice a weekday: at 09:00, which only obeys a block already running, and at 23:35, which reads the close and can trip it. Live, the 23:35 UTC run is the evening run: every bot order since 20 July placed at 23:00 UTC or later came from it. So an order placed from 23:00 UTC on a weekday obeys that day's close. The 10:00 UTC catch-up, its 12:00 retry and anything else obey the last weekday's close before their day, and a Sunday 23:35 run obeys Friday's.

Example: a trip on Thursday 5 November. Weekday 20 is Wednesday 2 December (Thanksgiving counts). The 5 November 23:35 run is blocked, and so is every run up to the 2 December catch-up. The 2 December 23:35 run buys again.

**Nothing is remembered.** `execution/ks_shadow.py` holds the rule (standard library only) and replays it from the first history row, 2026-07-20, on every run. Nothing is read from or written to `state.json`, so nothing can go stale, and a late or corrected `flows` entry heals at the next run, as with `kill_switch.py`. One consequence, by design: a run decides on its own NetLiq, and every later replay on the close the history recorded for that day, which can be the publisher's reading ten minutes earlier. Only a close within a few hundred HKD of the line can be judged both ways.

In shadow mode (`KS_SHADOW = "shadow"` in `ib_bot.py`) the bot **sends exactly the orders it would send without the rule**. The exit loop, the slot count, the sizing, the funding and the orders do not change. What it adds:

- Once per run, after NetLiq is read, one log line. For example `kill switch with timer (SHADOW - log only, every order is sent as without it): would not block - NetLiq 214,594 is 6.97% below the peak 230,661 (trading wealth, 2026-10-13); the 8% line is 212,208; closes to 2026-11-04, this run's NetLiq is not a close`, or `... WOULD BLOCK new buys - trading wealth closed 8.39% below its peak on 2026-11-05 (NetLiq 211,303 against the line 212,208); weekday 1 of 20, buys would resume at the 23:35 UTC run on 2026-12-02`.
- For every BUY the bot actually sends while the rule would block, at the same place as the market filter's tag (after every check, with the order already out): a `"shadow_ks": "kill switch would have blocked (8%, 20 weekdays, until 2026-12-02)"` field on its History row. It is its own field: the market filter's `"shadow"` field belongs to the filter line. A summary closes the entry loop: `shadow kill switch: N BUY(s) this run would have been blocked - ...; all were sent (log only)`.
- `data/bot_state.json` carries a `kill_switch_shadow` block: `mode`, `at`, `trip`, `days`, `status`, `evening` (whether the run's NetLiq was a close), `close_through`, `first_day`, `netliq`, `peak` (in today's money), `peak_wealth`, `peak_date`, `line`, `fall_pct`, `would_block`, `block_start`, `block_end`, `block_day`, and `trips`, every block since 2026-07-20. A live trading run writes it; `--publish-only` and the hourly `publish_web.py` carry it over unchanged. `config` gains `"kill_switch_shadow": "8% / 20 weekdays, log only"` beside `"kill_switch": "off"`. `--dry` logs the lines and records nothing.
- A history that cannot be read or has no close yet, or settings that are not usable, is **unknown**: logged, published with `status` "unknown" and the reason, and nothing is tagged. It never raises, and the run goes on.

**Where to see it:** the "kill switch would have blocked" label on History rows, and `/root/bot.log`. The Telegram digest does not show it. Until 21 Dec 2026 the Growth vs S&P 500 card also drew a "Sim: you + kill switch (log only)" line with a status sentence under it ("... it would block new buys until the 23:35 UTC run on 2 Dec"); both were taken off at the owner's request, and the bot still publishes `kill_switch_shadow` in `bot_state.json`.

**What it would have changed - the kill switch line** (off the card since 21 Dec 2026; still built into `docs/sim_lines.json`, which nothing reads now). The Growth card drew the account with the bot BUYs ordered while the rule would have blocked new buys taken out, their money left as idle cash. It is built the same way as the filter line, by `engine/build_sim_lines.py` (`killswitch_line()`), into `docs/sim_lines.json` `killswitch`:

- **Which blocks.** The build replays the rule with the bot's own `execution/ks_shadow.py`, loaded by path, on the closes a run at that hour would read: a day's row counts as its close once the publisher's 23:25 UTC day-end snapshot is in (that day's `day_parts.json` row taken at or after 23:00 UTC), and from the next day in any case.
- **Which buys.** Every bot BUY order the records know: `data/filter_backfill.json` (every bot BUY to 2026-10-27 21:00 UTC), the bot's current History, and an order known only from its fills, through the bot BUY reference (`order_ref`) every bot fill carries since 17 September. A buy counts when its **order** was placed during a block, whenever it filled. This is decided from the replay and the order times, never only from the tags, because every order before the shadow carries none. Hand trades have no bot reference and are never taken out. The bot's own tags are cross-checked: a tagged buy that no replayed block covers is listed in `tag_disagrees`, with a build warning, and the line follows the replay.
- **The figure** is the filter line's: for each day, the lots' value less cost in HKD (`engine/filter_lots.py`), which the page subtracts from NetLiq with the account's own arithmetic, stepping across a day with no figure. Until the first trip nothing is taken out, and the line is the account. It does not guess what the money would have bought after a block ends. It fails on its own: `"killswitch": null` with an error, and the other lines unchanged.

**On the real history** (`data/netliq_history.json` on `origin/main`, 5 November 2026, 20:25 UTC): the best trading wealth is HK$238,915 at the 13 October close, HK$230,661 in today's money, with net money in of −8,254. The 8% line is HK$212,208. The closes to 4 November never reached it: the worst was 6.97% below, on 4 November. On 5 November the hourly marks were below the line (HK$211,303 at 20:25 UTC, 8.39% below), but a mark is not a close; only the 23:35 UTC run's NetLiq can trip it.

**It tripped that evening.** The 23:35 UTC run of 5 November, the first with this code, read its own NetLiq of HK$209,063, 9.36% below the peak, and published that it would block: weekday 1 of 20. Every later run replays the close the history kept for that day, HK$209,944, which is 8.98% below the peak and still under the line. So the record now shows one trip. The `kill_switch_shadow` block in `data/bot_state.json`, as the 21 November 10:00 UTC run wrote it:

| Field | Value |
| --- | --- |
| `status`, `would_block` | "ok", true |
| `peak` (set on `peak_date` 2026-10-13; `peak_wealth` 238,915) | 230,661 |
| `line` | 212,208 |
| The one row of `trips` | start 2026-11-05, end 2026-12-02, NetLiq 209,944, 8.98% below the peak, `reset` false |
| `block_start`, `block_end`, `block_day` | 2026-11-05, 2026-12-02, 12 |
| `netliq`, `fall_pct` at that run | 203,620, 11.72 |

In words: the rule would block new buys from 5 November until the 23:35 UTC run on Wednesday 2 December, when the peak resets. Friday 20 November was weekday 12 of 20. Every BUY the bot has sent since the trip carries the "kill switch would have blocked" tag: 12 orders, from COP on 6 November to ALLE on 20 November. All 12 were sent, because the rule is log only.

**Switching it off:** `KS_SHADOW = "off"` in `execution/ib_bot.py`, committed and pushed. The next live run then publishes `kill_switch_shadow` as `{"mode": "off", "at": ...}` in place of the last shadow block, and the Growth card drops the status sentence; the Sim line, a replay, stays. **A live mode is not built**: making the rule block orders needs the owner's approval after the shadow record has been read, and code that skips the candidate before its slot, its funding and its state write.

### The market filter (shadow, log only)

**Live since 2026-10-27, log only.** The owner asked on 2026-10-26 to "test the country filter only, starting in log-only mode". The code was written that day and went live with the release of 2026-10-27 (`63feabac`, pushed about 20:49 UTC), so the first trading run with it is 2026-10-27 23:35 UTC.

The rule, as backtested in the live simulator: no new buy in a market while its home index closes below its 100-day simple moving average, judged on the last finished index bar. The home indexes are the US S&P 500 (`^GSPC`), HK Hang Seng (`^HSI`), JP Nikkei 225 (`^N225`) and EU Euro Stoxx 50 (`^STOXX50E`). Exits are never gated.

Measured on 2026-10-26 with D3+E1, it gave about the same return as no gate, with worst falls about 5-6 points smaller. Re-measured on 2026-10-27 with the momentum tie-break (today's model), worst falls were 3.5 to 5 points smaller in three of the four test groups, and the return about level. Its whole-period gain comes from two trades bought in April 2026, and the research engine puts it 2 to 9 points a year behind. Hence shadow first.

In shadow mode (`MARKET_FILTER = "shadow"` in `ib_bot.py`) the bot **sends exactly the orders it would send without the filter**. Nothing about the exit loop, the slot count, the sizing, the funding or the order itself changes. What it adds:

- The engine writes `market_trend` into `data.json` from the index prices the build already downloads (`engine/market_trend.py`). A bar counts only when the download behind the index's file started at or after that market's close + 90 minutes - `market_clock.py`'s settle rule, the one the bot uses for every card - so a bar still trading is dropped and the row is judged on the one before. A market it cannot judge is left out with a `::warning::` in the build log, and the build never fails on it. That covers four main cases: no price file, fewer than 100 finished bars, no recorded download start, and a newest finished bar more than 5 weekdays before the market's last finished day, which means Yahoo has stopped updating the index (`MAX_BAR_AGE_WEEKDAYS`). A number that cannot be used, or a clock that cannot be read, leaves the market out too.
- Each run logs the four markets once: `market filter (SHADOW - log only, every order is sent as without it): US above +0.26% (bar 2026-10-23) · HK below -6.60% ...`.
- For every BUY the bot actually sends, after every existing check, in a market whose index is below: the log line `  shadow market filter: would have skipped 7203.T (JP index 62,693.16 is 5.96% below its 100-day average, bar 2026-10-23)`, a `"shadow": "market filter would have skipped"` field on that History row, and a row `{time, symbol, market, pct}` in `state.json`'s `_market_filter_skips` (the last 50). A summary closes the entry loop: `shadow market filter: N BUY(s) this run would have been skipped - ...; all were sent (log only)`.
- `data/bot_state.json` carries a `market_filter` block: `{"mode", "at", "markets" (the rows the run read), "would_have_skipped" (the last 50)}`. Like `config`, a live trading run writes it, and `--publish-only` and the hourly `publish_web.py` carry it over unchanged. `--dry` logs the lines but records nothing.

The market is the BUY row's own `market` (the engine's `market_of`, the key the backtest filtered on), so Swiss, Danish, Swedish and Norwegian names count as EU; only a row without one falls back to the symbol's suffix. Crypto has no index. A missing or malformed `market_trend` - an older build, a market left out, a `below` that contradicts its own numbers - is **unknown**, and an unknown market tags nothing.

The record shows only the orders the filter would have stopped. A live filter would also leave those slots to later candidates in markets that are above, and the shadow log does not try to guess which ones.

**Where to see it:** the Positions tab's "Market filter · log only" strip (four chips, up or down, % against the 100-day average, the bar date), the "filter would have skipped" label on History rows, the Notes line of the Telegram digest (`Market filter (log only): US above (+0.3%) · ...`), and `/root/bot.log`. The "Sim: you with market filter (shadow)" line on the Growth vs S&P 500 card (below) was taken off on 21 Dec 2026; the card's "D3+E1 with market filter" line is a different thing, the model simulated from 20 Jul with the filter on, not the account with buys taken out.

**What it would have changed - the filter line** (owner's request 2026-10-27; off the card since 21 Dec 2026, still built into `docs/sim_lines.json`, which nothing reads now). The Growth vs S&P 500 card drew the account with the bot BUYs the filter would have skipped taken out, their money left as idle cash, which IBKR HK pays this account nothing on. It is display only and never traded. Its one caveat is printed under it: a live filter would have used those free slots for other buys, and the line does not guess which.

- **Which buys.** Only the bot's own entry orders: a BUY row with reason "entry signal" in the bot's History, status ok / sent / filled (the 20 Jul rows, written before the field existed, have none), paired with its fills in `data/fills_ledger.jsonl` - same IB symbol and currency, at or after the order, within 7 days, each fill to the newest such order. Since 17 Sep every bot fill also carries its order's client order id (`order_ref`, such as `mps-14017331-B-20261025233535`), and such a fill goes only to the order it names: the one whose History minute is the id's stamp or up to 5 minutes later. Rejected and unfilled orders bought nothing. Hand trades are never skipped: URI on 26 Aug and MSFT on 23 Oct are the owner's, and are not bot lots.
- **Before the shadow record began**, every bot BUY was judged once, by hand, by `engine/build_filter_backfill.py` into `data/filter_backfill.json`: the History rows of every version of `bot_state.json` in git (the file keeps only the last 100), the ledger, and the four index files from Yahoo, judged with `market_trend.trend_row` on the bar that had finished when the order went in. Each lot carries the bar, close and average it was judged on. The only difference from the live shadow: the bot judges on the newest hourly build's `data.json`, which can be an hour older than the order.
- **From the shadow record on**, the bot's own `would_have_skipped` rows decide. A lot listed in both records counts once. The record keeps only its last 50 rows, so the shadow's tag on the BUY's own History row counts too, for as long as History keeps that row (its last 100): the market then comes from the row's currency and the percentage is unknown. A record row whose History row is there but is REJECTED or marked manual is ignored: IB refused that order, it bought nothing, and it must not claim the owner's own hand buy of the same symbol. A record row whose History row has rolled off is an order of unknown size, which takes only the fills whose `order_ref` names it, never a fill without one - so a refused order claims nothing after its History row has gone either. When the record is full and its oldest row is newer than the backfill reaches, the hourly build warns that lots could be lost.
- **The figure.** For each day, `engine/build_sim_lines.py` adds up the skipped lots' value less cost in HKD (`engine/filter_lots.py`): while held, the lot's share of the position's HKD value in `day_parts.json`; once sold, the sale proceeds; less the price paid and commissions, each at that day's rate. The page subtracts it from NetLiq and measures the rest exactly as it measures the account, money in and out included - with nothing skipped the line IS the account. A day it cannot price without guessing (no breakdown, a position or rate missing) gets no figure: the page steps across it on levels - growth over the gap is NetLiq less c at its end against NetLiq less c at its start plus the money in or out between - and shows a gap on the chart that day, and the build log warns. Only when such days run to the end does the line stop early. The newest breakdown not yet the 23:25 day-end one is the routine case: that day waits for the day-end publish, with no warning. The line reads only the repo's own records, so BTC/ETH price files that cannot be read cost only the file's crypto trend and M1 rows (no longer drawn since 21 Dec 2026), never this line.

The backfill on 2026-10-27, from 46 bot BUY orders (39 lots, 7 never filled): two would have been skipped, both in Japan - 7733 (Olympus), ordered 4 Sep with the Nikkei 0.09% below its 100-day average, held 7 Sep to 15 Oct for a loss of HK$1,676; and 7272 (Yamaha Motor), ordered 25 Oct with the Nikkei 5.96% below, +HK$205 on 26 Oct. To 26 Oct the filter line was HK$1,471 and about 0.7 points of time-weighted growth ahead of the account (+12.6% against +11.9%). Two lots in three months is nothing to judge a rule by.

**Done at the deploy (2026-10-27).** The backfill was re-run just before the push and committed in it (`63feabac`). `orders_through` and `first_live` are both 2026-10-27 21:00 UTC: 46 bot orders, 39 lots, and still only 7733 and 7272 skipped. Every bot order up to that instant is judged from the index history. Every later order comes from the shadow record of a bot that already runs it: the 23:35 UTC line pulls the code itself, so the first such run is 2026-10-27 23:35 UTC. There is nothing left to run. If the file ever has to be rebuilt, keep `--first-live` at that same instant, so the two records still meet with no gap:

```
git fetch origin
cd engine && python build_filter_backfill.py --download <an empty scratch folder> --first-live "2026-10-27 21:00 UTC"
```

The run prints any order it left to the shadow's record; there should be none.

Without a `first_live`, the page would show the cut-off with its date and time, say that later buys are not judged yet, and name each bot BUY newer than `orders_through` that neither record judged (`unjudged` in `docs/sim_lines.json`, also a warning in the hourly build). A run without `--first-live` made after the shadow went live takes the `at` of the first shadow `market_filter` block as `first_live`, and judges every order before it.

**Switching it off:** `MARKET_FILTER = "off"` in `execution/ib_bot.py` (and `"off"` in `daily_signal.py` to drop the digest line), committed and pushed. The engine keeps publishing `market_trend`; nothing reads it for orders. **A live mode is not built**: making the filter actually skip orders needs the owner's approval after the shadow record has been read, and code that skips the candidate before its slot, its funding and its state write. Any other value of `MARKET_FILTER`, `"live"` included, runs as shadow.

#### Kept log-only, and why the log cannot decide (21 November 2026)

**The owner's choice: Route A.** After study 1120, on 20 November, two routes were put to the owner. Route A keeps the filter log-only and writes down now what would switch it on. Route B switches it on as a risk control, which first needs the live skip mode built and reviewed. On 21 November 2026 the owner chose Route A: "ok route A." The filter stays in shadow, and no live mode is built.

**What the tests of 19 to 21 November found.** Both ran on the corrected stock list (the real index members at each date) from HK$222,000, against the six-test bar. Their full rows are in the [Research decisions log](#research-decisions-log).

- **Study 1120 (20 November).** The filter fails the bar, with 3 of 6 tests passed. The reports of that day called it the strongest result so far, which is a comparison and not a test. Worst falls were 9.3, 9.8 and 12.3 points smaller from the 2015, monthly and January 2022 starts. Growth was 2.9 and 1.7 points a year higher from the 2015 and monthly starts. It fails because it grew 1.76 points a year less than the plain rules from the May 2024 starts, and because its year-by-year gain is not large enough to rule out luck (t 1.93; two years, 2008 and 2026, carry much of it).
- **Study 1121F (21 November).** The filter failed again, on the same three tests. With a world filter and an industry filter laid on top of it, growth from the 2015 and monthly starts was 2.69 and 0.85 points a year lower than with the filter alone. Also selling a held stock when a filter turns off gave about half the growth of the plain rules from those starts.

**Can a switch-on rule be read from the log? Tested on 21 November 2026: no.** Before the rule was written, its behaviour on the past record was tested. No trading rule was run. The buys that the saved runs of the live model had already made were marked "the filter would have skipped this" or not, and valued day by day. That rebuilds the dashboard's filter line for 2006 to 2026. Two decision rules were then scored on that line:

- **Rule 1, one half-year of skipped buys.** "Help" if the skipped buys lost money in total and did worse than random sets of the same number of the bot's buys. "Harm" for the mirror case. Otherwise "unclear".
- **Rule 2, a running record of two or three years, read every 1 May and 1 November.** Switch on when the filter line is at least 3 points ahead of the account, its worst fall is at least 3 points smaller, the account has been through a fall of 10% or more with 60 weekdays passed since its low, and the lead does not rest on two buys. Drop when the line is 6 points behind, or behind at all after such a fall. Otherwise keep logging. This main setting was fixed before any result, and 191 nearby settings were scored beside it.

Each rule was scored three times: on the real filter, and on two filters with no skill. The first is the same filter moved 7 to 61 months in time (10 versions), which keeps its long off-spells and removes any link to the market. The second is random skipping at the same rate (20 versions).

Rule 1 almost never speaks. At its middle setting it called the real filter "help" in 0.0% of half-years, "harm" in 0.8% and "unclear" in 99.2%. A half-year has a median of only 8 skipped buys.

Rule 2 does decide, but it cannot tell the real filter from a filter with no skill:

| Two-year record, main setting | Switched on | Dropped | No decision |
| --- | --- | --- | --- |
| Real filter, both groups of starts | 38.4% | 48.4% | 13.1% |
| The same filter moved in time (no skill) | 26.0% | 59.5% | 14.5% |
| Random skipping (no skill) | 16.3% | 60.5% | 23.1% |
| Real filter, 2006 starts (run to April 2015) | 60.0% | 37.8% | 2.2% |
| Moved in time, 2006 starts | 21.1% | 73.6% | 5.2% |
| Real filter, 2015 starts (run to 18 November 2026) | 21.4% | 56.8% | 21.8% |
| Moved in time, 2015 starts | 29.9% | 48.2% | 21.9% |

- **The two periods disagree.** The whole margin over the moved filter comes from 2006 to 2015. From 2015 to 2026 the rule switched on the real filter less often than the moved one.
- **A filter with no skill is switched on too often.** The moved filter is switched on about a quarter of the time (22.9% to 29.4%, depending on how the fall is dated), and random skipping about a sixth. Counted over both groups of starts, none of the 192 settings brings the moved filter's rate under 10%.
- **The rule drops the real filter about half the time**, though the filter's own simulated account (the saved run of the filter itself, which gives a freed slot to the next candidate) was ahead of the plain account over most two-year stretches.
- **A switch-on said nothing about what came next.** Over the two years after the decision, the filter's own account was ahead in 155 of 196 records that ended "switched on", in 103 of 160 that ended "dropped" and in 52 of 65 with no decision.
- **A three-year record is no better**: the real filter was switched on 51.3% of the time, the moved one 33.3%.

**Why the log cannot see it.** The filter line takes the skipped buys out and leaves their money idle. From the 2015 starts (medians of the 15 start dates), the skipped buys' own results add up to +HK$8,482, so skipping them gained nothing directly. Yet the saved run of the filter itself still ended HK$151,582 ahead. That lead came from buys only the filter's account made, with a slot or cash free where the plain account had none (HK$137,957), and from larger sizes on buys both made. A log of skipped buys cannot record those.

The filter also behaves like insurance: it pays in rare large falls. In the 9 half-years where the plain account lost more than 5%, the filter line was ahead in all 9. That count rests on where the 5% line is drawn: from November 2021 to April 2022 the plain account lost 4.99%, and the filter line was 1.90 points behind. In the 14 half-years where the plain account gained more than 5%, the line was ahead in 4. A filter with no skill is also ahead in most bad half-years (68 of 90 for the moved filter), so "it helped in a fall" does not separate the two.

**The verdict.** No rule read from the log-only record passes as a way to decide. This is a finding about the measuring tool, not about the filter. On the past record, two or three years of log could not have proved the filter. The samples are small: 40 half-years, and 9 two-year records that do not overlap. An independent checker rebuilt Rule 2 with its own code: 8,698 of 8,705 figures were equal, and the other 7 change no headline. No trading rule was run, so this adds no tries; 201 settings of the two decision rules were scored.

**The wording that follows from it** (proposed on 21 November 2026, awaiting the owner's approval):

1. The market filter stays log-only. No live mode is built.
2. Each 1 May and 1 November, with the forward scoreboard, the filter line is reported against the account (growth and worst fall since the last reading and since the record began), with the list of skipped buys. The reading is for information.
3. A reading does not switch the filter on or drop it. The test above shows that such a rule would act on luck about as often as on skill.
4. Switching it on stays the owner's choice as a risk control (Route B), at any time. It would then be built on a branch, reviewed, and pushed only on the owner's approval. What is known for that choice: in the long backtest the worst fall was about −23% against −32%; it lags in strong markets; it fails the luck test of the six-test bar.
5. New evidence can only come from history that no study here has used, such as bought data with dead companies and the years before 2006. That would be one test, fixed in advance. Buying data is the owner's decision.

**The live record so far, for information** (the 20 November 2026 day-end, on the repo's own day-end values). From 28 October to 20 November the bot made 19 buys that filled, and the log marks 17 of them as buys the filter would have skipped. Those 17 stood at −HK$6,969 together, against −HK$1,575 for the 2 allowed buys. With the two earlier skips found by the backfill, the filter line was HK$8,880 above the account. An earlier figure, −HK$6,251 for 18 buys, was given to the owner on 19 and 20 November; it valued the open positions at exchange closes, and the repo's own day-end values give −HK$7,086 for the same 18. On 20 November all four home indexes were below their 100-day average, and 13 of the 14 positions held were buys the filter would have skipped. These buys sit in one fall of about three weeks, so they are close to one observation.

**Two upkeep points.** A change for either needs the owner's approval.

- **The 50-row record.** The log keeps only its last 50 skipped buys, and History its last 100 rows. At the present rate the dashboard's filter line would start to lose buys before May 2027, unless the back-record is re-run by hand or the limit is raised. Every row is still in the repo's history, so nothing is lost for good.
- **No filter line on the forward scoreboard.** The scoreboard has no line of its own for the filter, and it cannot be given one without breaking its freeze.

#### The on/off button for a live filter (idea on record, 22 November 2026)

On 22 November 2026 the owner asked whether the dashboard could carry an on/off button, in the market filter box of the Positions tab, that makes the filter live when switched on and returns the bot to today's log-only behaviour when switched off. A read-only check of the code says it can be done. **Nothing was built and nothing changed.** The owner will decide later whether to launch it. This part records what was agreed and what the check found, so that the work can be picked up.

**Agreed with the owner on 22 November 2026.**

- The button sits at the right of the box's title row, not as a fifth chip beside the four markets.
- A switch takes effect at the next trading run (23:35 UTC, or the 10:00 London catch-up), so up to about 15 hours after the tap. The owner accepts that delay.
- If a market has no index reading while the filter is on, the buy goes through and a Telegram message says so. This matches the backtest, which never blocked a buy for a missing index, and it stops a data fault from freezing all buying.
- If the button is launched, point 1 of the proposed wording above becomes "the filter stays log-only unless the owner switches it on with the button". The other four points stand.

**What on and off would do.**

- **On:** no new buy in a market whose home index is below its 100-day average. A skipped candidate uses no slot, no cash and no currency conversion, and the slot goes to the next candidate.
- **On never sells anything.** Exits are not gated, and a BUY order already at the broker still fills.
- **Off:** today's behaviour. It does not buy back what was skipped.
- A switch timed by hand was never backtested. The backtests ran the filter always on, and always-on failed the six-test bar (3 of 6 tests passed).

**What would have to be built:** about 8 code files (one of them new), about 7 test files with 30 to 40 new cases, and 3 documents.

- **A new phone command,** `FILTER: ON` and `FILTER: OFF`, read by `execution/ib_commands.py` like the other commands and stored in a file on the VM beside the earmark marker.
- **A live mode in `execution/ib_bot.py`.** Today `MARKET_FILTER = "shadow"` is a constant, any value other than "off" runs as log-only, and a test pins that. The real skip belongs in the entries loop of `run()`, before the currency conversion, the order, the cash reservation and the slot.
- **The same skip in the Telegram digest** (`execution/daily_signal.py`), in the same release. Otherwise the digest lists buys the bot did not send.
- **The page:** the button, and three separate facts beside it: sent from this phone, stored on the VM, used by the last run.

**Traps the check found.**

- The new command must be added last in the command pattern, and every kind of command must be named explicitly. Otherwise a `FILTER` issue is read as an EARMARK with no amount and clears the earmark, or a SELL loses its quantity.
- The code that reads the switch runs before the exit loop, so it must never fail. On any doubt it falls back to log-only.
- Three places in `ib_bot.py` test for the literal word "shadow". Left alone, a live mode would never load the index readings.
- A tap that is not delivered (an expired token, the VM down, an issue older than 48 hours) must show as a warning on the page, and every accepted switch should send a Telegram message.

**The plan, if it is launched:** three releases, each reviewed and pushed only on the owner's approval.

1. The switch on trial: the button, the stored setting and the display, with no change to trading.
2. The live skip, built and tested but locked.
3. One line that unlocks it.

### The earmark: money only passing through

The earmark keeps the operator's pass-through HKD out of NetLiq and out of the bot's spending. Each month end a GBP deposit is converted to HKD, earmarked the same day, and withdrawn early the next month. Counted as capital, it would inflate NetLiq on the dashboard and in the day-end history, and its withdrawal would look like a trading loss. While the budget was NetLiq ÷ 15 it also inflated every budget, and while the kill switch was on (until 2026-10-26) that withdrawal tripped it. Today the earmark still decides how much HKD counts as the bot's own (`H − frozen exclusion` below).

The operator sets the marker M, one HKD number, by opening a GitHub issue titled `EARMARK: 23746`. `ib_commands.py` writes it to `/root/excluded_cash`, and `EARMARK: 0` clears it. With H as the HKD cash held and P as the bot's own HKD, `earmark.exclusion()` applies:

| Rule | Exclusion | Used when |
| --- | --- | --- |
| Pocket rule | `min(M, max(0, H − P))`, with P clamped to 0..H | The bot's pocket is known |
| Fallback rule | `min(M, H)` | The pocket is not known |

Both rules cap the exclusion at the HKD actually held. That cap exists because on 2026-08-31 an HK$18,559 marker outlived its withdrawal. NetLiq read 191,875 instead of 210,434, and the kill switch tripped.

### The bot's stamped HKD pocket

The fallback rule cannot tell the operator's HKD from HKD the bot bought for an HK entry. The pocket P counts only executions (fills) that carry the bot's own label. Every bot order sends a client order id starting `mps-`, and IB echoes it back as `order_ref`.

`earmark.bot_pocket()` adds up HKD movements since an anchor time:

| Execution | Counted in P? |
| --- | --- |
| Stamped `mps-`, HKD in or out | Yes, in full |
| Unstamped, HKD out (IB fee sweeps, `FXCONV` rows) | Yes, as a cost |
| Unstamped, HKD in | No, it is the operator's |

The anchor is a UTC minute in `/root/earmark_anchor`. Only a live run that sees HKD cash below 1 writes it. At that moment neither the pot (the operator's pass-through HKD) nor the pocket can exist.

**Worked example**, using the numbers in `test_bot_pocket.py`. The operator marks M = 23,746. The bot then converts USD into 14,500 HKD for an HK buy, stamped `mps-`, and 7 HKD of old change belongs to the operator.

| Situation | H | P | Fallback exclusion | Pocket exclusion | Bot may spend (pocket rule) |
| --- | --- | --- | --- | --- | --- |
| Pot and bot HKD both held | 38,253 | 14,500 | 23,746 | min(23,746, 23,753) = 23,746 | 14,500 |
| Pot withdrawn, marker still set | 14,507 | 14,500 | min(23,746, 14,507) = 14,507 | min(23,746, 7) = 7 | 14,500 |

In the second row the fallback would hide the bot's own 14,500 and understate NetLiq by that much. It would also show nothing spendable, so the bot would convert another \~14,500 of USD into HKD it may never sell back. The pocket rule excludes only the 7.

### When the pocket is not trusted

If P cannot be established, it is None and every reader uses the fallback `min(M, H)`. The fallback errs toward excluding too much, which understates NetLiq but never spends transfer money. The pocket is dropped when:

- no anchor has been written yet;
- stamping is unconfirmed, because no execution anywhere carries an `mps-` reference;
- the canary (a tripwire) fires: a fill on an order the bot submitted came back with a different reference;
- a fill after the anchor has a currency that cannot be priced;
- IB's executions read fails, misses fills already on record, or is empty while IB accepted a bot order in the last 6 days;
- there is a coverage gap, which also deletes the anchor.

A share fill that came back with no currency is "unknown" when its ticker is a number, because it might be a Hong Kong share paid in HKD. The bot first looks for another fill of the same stock in the ledger (by IB's contract id) whose currency is known, to settle it. Since 9 November 2026 the venue table also names Japannext and Chi-X Japan as yen venues, so a Japanese stock's **first** fill on one of them no longer drops the pocket for that run. That is correct, because a yen fill cannot move HKD, but it removes a safety fallback in exactly that case (`test_bot_pocket` t22). The 7272 sale of 9 November was already settled by its 26 October buy, so it changed nothing. This is the release's only change to the trading path.

IB only returns 7 days of fills, so each live run saves them to `/root/earmark_execs.jsonl` and stamps `/root/earmark_covered` after a complete read. A coverage gap means the anchor is over 6 days old (`COVERAGE_MAX_DAYS`) and so is that stamp, or there is none. A missing or damaged executions file also counts once the anchor is that old.

Processes that never read executions (`publish_web.py`, `daily_signal.py`, `ib_commands.py`) use `/root/earmark_pocket.json`, which a live run deletes right after reading IB's executions, before any order. At the end of the run it rewrites the file with P and `pending`, the HKD tied up in working HK buys. Readers use `max(0, P − pending)` and ignore a file older than 36 hours.

### The per-run earmark freeze

The exclusion used for spending is computed once per run and kept in `_EARMARK_RUN`. It is taken after `reserve_working_cash()` has reserved cash for orders left working by earlier runs, and before any conversion. Freezing matters because buying HKD raises H, and a fresh `min(M, H)` would earmark the new HKD and trigger another conversion.

During the run, a filled conversion into HKD grows P by an estimate (`_pocket_add_fill()`), so the next HK candidate sees its own money. When P is known, spendable HKD is `max(0, min(P, H − frozen exclusion) − committed)`, where committed is cash already reserved.

**When P is not known, an HK buy spends no HKD at all** (since 2026-10-26, the owner's reviewer's extra safety). Inside a run `_spendable_base()` is then 0, and the whole order is bought by conversion into HKD. The old fallback spent `H − earmark − committed`, which with the marker at 0 or not yet set is the operator's whole pot. Outside a run (tests, one-off tools) the old formula still applies.

**The bot's own HKD as a funding source** (since 2026-10-26): `_own_base_spendable()` offers `min(P, H − frozen exclusion) − committed × 1.03 − 100` as one more balance a USD, JPY or EUR order may be funded from. It is 0 unless P is known, the exclusion is frozen and `reserve_working_cash()` priced every working order. The 1.03 keeps the stamp duty and fees of working HK buys; the 100 covers fees and interest booked outside executions, which lower H but not P. A filled sale lowers P at once in the run (`_pocket_spend()`, the sale plus 1%), so the next candidate cannot sell the same money twice - out of the pot. An unfilled one reserves its HKD, which the pocket file then reports as pending. Under `--dry` P shrinks in memory only.

### state.json: the bot's memory

`execution/state.json` is a JSON file (plain-text keys and values) in `/root/multi-product-signals` on the VM. It is git-ignored (not tracked), so the hourly `git reset --hard` code refresh leaves it alone.

| Key | Meaning | Example |
| --- | --- | --- |
| `map` | IB symbol → dashboard (Yahoo) symbol | `"1810": "1810.HK"` |
| `pos.<sym>.entry` | Signal price at entry | 52.30 |
| `pos.<sym>.hw` | High-water mark: highest card price seen | 58.10 |
| `pos.<sym>.stop` | Trailing stop, which only moves up | 51.20 |
| `pos.<sym>.entry_date` | Entry day, for the 60-weekday time stop | `"2026-09-03"` |
| `pos.<sym>.adopted` | Day a hand-bought holding was handed to the bot from `execution/adopt.json` (absent on the bot's own buys) | `"2026-10-24"` |
| `_peak_netliq` | The kill-switch peak the last run used - a report only since 2026-10-23, recomputed every run from the history net of `flows`. Not refreshed while the switch is off (since 2026-10-26) | 230661 |
| `_kill_peak_since` | Optional, set by hand: take the kill-switch peak only from this day on, to re-risk after a genuine fall. Inert while the switch is off | "2026-11-02" |
| `_kill_noted` | UTC day the last HALT row was added (none are added while the switch is off) | `"2026-09-10"` |

An entry writes `map` and `pos`, taking `stop` from the signal card. For stocks that is `max(price − 3.5 × ATR, price × 0.88)`, where ATR (average true range) is the stock's typical daily move. Each exit pass raises `hw`, then sets `stop = max(stop, hw − k × ATR)`, with k = 2.0 while price is at least 1.5 ATR above entry, else 3.5.

The code writes `map` and `pos` after every `place()` call, even one IB refused, but the exit loop only walks real IB holdings. A holding with no `map` entry gets no exits at all. That is why `_save_state_on_abort()` saves `state.json` when a live run crashes, while `--dry` (preview mode) writes nothing.

A share the owner buys by hand in IB is such a holding. To hand one to the bot, add it to `execution/adopt.json` with the signal close as `entry` and the signal's cut-loss as `stop` (what the bot's own entry records), the FILL day as `entry_date` (the backtest's bars=0-on-fill-day rule; the bot's own 23:35 UTC buys stamp the signal day, one weekday earlier), and optionally `hw`, then commit and push. The next run's `adopt_holdings()` writes its `map` and `pos` once, before the exit loop, and adds an ADOPT notice to History. It refuses anything not held long, an IB symbol another instrument owns, unusable numbers, and a lot the fills ledger dates more than 10 days from `entry_date`. Only a record of that lot counts as already adopted: `map` and `pos` are never removed after a sale, so an older lot's leftover record is replaced (logged) rather than mistaken for it. MSFT, bought by hand on 2026-10-23 on the strategy's own 22 Oct signal while the false kill switch blocked the bot, was the first: entry 521.08, cut-loss 481.29.

### Where it lives in the code

| File | What to read |
| --- | --- |
| `execution/ib_bot.py` | Settings at the top; `run()` (slots, kill switch, freeze, sizing, value guard); `_free_cash_base()`, `_fundable_base()`, `_own_base_spendable()`, `entry_rank()`, `is_crypto_entry()`, `park_idle_usd()`, `effective_config()`; `lot_size()`, `hk_board_lot()`; `ensure_ccy()`, `_spendable_base()`, `reserve_working_cash()`; `net_liq()`; `_sweep_pocket()`, `_save_state_on_abort()` |
| `execution/earmark.py` | `marker()`, `exclusion()`, `bot_pocket()`, `coverage_gap()`, `publisher_exclusion()` |
| `execution/ib_commands.py` | The `EARMARK:` phone command |
| `data/hk_board_lots.json` | HKEX board lots |
| `engine/config.py`, `engine/production.py` | Slot split on paper; the card's initial stop |
| `execution/test_bot_pocket.py` | The pocket scenarios used above |
| `execution/test_sizing.py`, `test_own_hkd.py`, `test_park.py`, `test_bot_config.py` | The 2026-10-26 rules: free-cash sizing (the HK$19,588 golden), cap, value guard, crypto block, a working buy whose cash cannot be reserved stopping that run's entries (t11), own HKD, SGOV shadow, published config. Also the 2026-10-27 tie-break: ties at 100 go to the higher 90-day momentum, a missing or bad `mom` keeps the old order (t12), and `config` names the new `entry_order` |
| `engine/market_trend.py`, `execution/ib_bot.py` (`MARKET_FILTER`, `market_trend_of()`, `entry_market()`, `shadow_filter_hit()`, `shadow_filter_note()`, `_market_filter_block()`) | The market filter in shadow mode |
| `engine/test_market_trend.py`, `execution/test_market_filter.py`, `test_market_filter_views.py` | Finished bars only; shadow sends the same orders as off; the tag, the record, the published block; the digest line and the page strip |
| `execution/ks_shadow.py`, `execution/ib_bot.py` (`KS_SHADOW`, `ks_shadow_view()`, `ks_shadow_tag()`, `ks_shadow_note()`, `_ks_shadow_block()`), `engine/build_sim_lines.py` (`ks_orders()`, `killswitch_line()`) | The kill switch with a timer in shadow mode, and its line (off the Growth card since 21 Dec 2026) |
| `execution/test_ks_shadow.py`, `execution/test_ks_line.py`, `engine/test_sim_lines.py` (t15-t17) | The replay against the study's own two timers, synthetic and on the repo's history; which run an order belongs to; shadow sends the same orders as off; unknown histories; the published block; the line and the page |
| `engine/filter_lots.py`, `engine/build_filter_backfill.py`, `engine/build_sim_lines.py` (`filter_line()`), `data/filter_backfill.json` | The filter line (off the Growth card since 21 Dec 2026): bot lots and their fills, the past verdicts, the daily figure |
| `engine/test_sim_lines.py` (t7-t14), `execution/test_filter_line.py` | The figure held, sold and never guessed; a day it cannot price left out and stepped across; bot lots only, a refused order never one, not even after its History row rolls off (a fill goes to the order its `order_ref` names); one lot from two records, the History tag after the record rolls; `--first-live` and the unjudged buys; no BTC file needed; a broken record is `null` alone; c = 0 is the account; the committed backfill agrees with the ledger |

## How a trade actually happens

Every order comes from one call to `ib_bot.run()`, which sells what the exit rules condemn, buys what fits, and records the result. Cron (Linux's built-in scheduler) starts that call on the Oracle VM twice a day:

- **23:35 UTC**, all year. This cron line first fetches the newest code (`git fetch`, then `git reset --hard origin/main`) and runs with `HK_ENABLED=1`. On success it touches a marker file, `/root/ran_<UTC date>`.
- **The catch-up, 10:00 London time** (10:00 UTC in winter, 09:00 UTC in summer). It runs `/root/monday_catchup.sh`, which runs every day despite its name. It exits at once if a marker for today's UTC date exists. The 23:35 run's marker normally carries the evening's date, so the next morning's catch-up finds none for its own date and runs as a full second trading run. It does not pull code: it runs the checkout the hourly `:25` publish last reset. It has exported `HK_ENABLED=1` since 2026-10-27 20:51 UTC. A **12:00 London** line runs the same script again as a retry, and it does anything only when the 10:00 run did not succeed.

Each run rebuilds its picture of the account from IBKR, acts, and exits.

Running `ib_bot.py --dry` walks the same path but sends no order and writes no file. That includes `state.json` (the bot's memory file), the dashboard, the FX rate memory and the contract-id cache.

### The run at a glance

```mermaid
flowchart TD
  Z[Take the run lock] --> A[Fetch data.json]
  A --> T[Read market trend: shadow, log only]
  T --> B[Connect over OAuth]
  B --> C[Sweep bot HKD pocket]
  C --> D[NetLiq minus earmark]
  D --> E[Warm FX rate memory]
  E --> F[Kill switch: off]
  F --> Q[Adopt hand-bought holdings from adopt.json]
  Q --> G[Reserve working orders]
  G --> H[Freeze the earmark]
  H --> I[Exit loop: sells]
  I --> J[Entry loop: buys]
  J --> S[SGOV parking report: log only]
  S --> K[Save state.json]
  K --> L[Publish and sweep fills]
  L --> N[Release the run lock]
  Z -. refused after 600s .-> P[Alert and exit 3: nothing read, nothing sent]
  I -. crash .-> M[Save state, re-raise, alert]
  J -. crash .-> M
```

Exits always run before entries, and a run that crashes part-way still saves `state.json` before it stops.

The whole run sits inside the **run lock** (`execution/runlock.py`), taken before the signals are fetched and held until the run returns. That is what stops the phone-command poller from sending a SELL between this run's order-book read and its own exit for the same holding. A live run waits up to 600 seconds for the lock; if it still cannot take it, it alerts and exits having read and sent nothing. `--dry` takes no lock at all. Full description under [Safety nets](#the-run-lock-only-one-program-may-send-orders).

### Step 1: getting ready

Nothing is bought or sold until the account has been read and every earlier order is accounted for.

**Signals and connection.** `get_json(SIGNALS_URL)` downloads `data.json`, the published signal list, and keeps actions marked `BUY` or `BUY/HOLD`. With `IB_BACKEND=web`, `broker.py` (the shim) imitates the old socket library, so the strategy code did not change. OAuth signs each request with cryptographic keys kept in `/root/oauth`, so no login or two-factor prompt is needed.

`connect_or_heal` calls `ib_orders.ensure_session()`, which posts `iserver/auth/ssodh/init` and then reads `iserver/accounts`, up to 4 tries. If that fails, the run raises before anything trades.

**The pocket.** Next, `_sweep_pocket` works out the bot's own HKD, bought to pay for Hong Kong stocks. It reads 7 days of executions (completed trades, also called fills) and credits only HKD bought by orders whose client order id starts `mps-`. If that read looks incomplete, the pocket is treated as unknown.

**NetLiq and the earmark.** `net_liq` reads NetLiq (net liquidation value), what the account would be worth if everything were sold now. The earmark is HKD that is not trading money: the month-end GBP deposit, converted to HKD and earmarked the same day. Until it is withdrawn at the start of the month, the amount in `/root/excluded_cash` is subtracted from NetLiq.

The subtraction is capped at the HKD held, minus the bot's pocket when that is known. So the bot's own HKD stays tradeable, and an unknown pocket errs toward excluding too much.

**FX memory.** IBKR quotes no exchange rates while the currency market is shut, Friday evening to Sunday evening. So `warm_fx_memory` saves each live rate into HKD to `/root/fx_last_good.json`, and a saved rate up to 96 hours old may size an order. A conversion, which moves money, insists on a live rate.

**Kill switch: off since 2026-10-26.** The run logs `kill switch: OFF` and never gates entries on NetLiq's peak (owner decision; `KILL_SWITCH` in the code). When it was on it was a brake on new buys after a large loss: its peak is the account's best day-end value net of recorded deposits and withdrawals, expressed in today's money (see [Safety nets](#safety-nets)). With a peak of HK$230,000 the trigger was 230,000 × 0.92 = 211,600, so NetLiq of 210,000 blocked new buys. Exits still ran, and one HALT row reached the dashboard per UTC day.

**Working orders.** A working order is one IBKR has accepted that has not yet filled or expired. IBKR only takes the cash when a trade settles, so a 23:35 buy still looks like free cash at the next morning's catch-up run.

`reserve_working_cash` therefore reserves quantity × limit price (the most a buy may pay) for each working stock buy. It also reserves the source cash of each working conversion, all in `_FX_COMMITTED`.

If IBKR's order book cannot be read, `openTrades()` raises and the run stops with nothing sent. An empty book reported by mistake would make the bot duplicate live orders.

**A working order of unknown cost blocks entries** (since 2026-10-26). A buy placed by hand in IB as a MARKET order has no limit price, and a conversion's cost can be unknown. `reserve_working_cash` then cannot reserve that money, and records the fact (`_RESERVE_OK` is false). The run sends **no entries at all**; its exits still run, and `state.json` is saved and published as usual. Sizing by free cash ÷ free slots spends every free dollar, so money already claimed by an order of unknown size would otherwise be spent twice. See [Sizing one entry](#sizing-one-entry).

**Earmark freeze.** The earmark is worked out once, after the reservations, and then held for the run. Recomputing it later would count HKD the bot has just bought as earmarked, and the next candidate would convert again.

### Step 2: the exit loop

The bot checks every holding before it buys anything, because a sale frees cash and a slot (one of 15 position places). Each holding passes these gates in order:

1. **Known position.** Its IB symbol must appear in `state["map"]`, which maps IB symbols to Yahoo symbols. Otherwise it is skipped.
2. **No working order.** If an order for that symbol is already live, it is left alone.
3. **Market clock.** `market_decidable(symbol, now)` says no from the local open until 90 minutes after the close (`SESSION_SETTLE_MIN`).
4. **Build stamp.** The card `products/<sym>.json` carries `generated_at`, the time its build started downloading prices. That must be at or after the close + 90 minutes (`_build_behind_close`).
5. **Ratchet and rules**, described below.
6. **Sell** at market.

Gates 3 and 4 exist because Yahoo Finance, the price source, fills today's bar with live prices during trading. A morning dip could otherwise trigger a sale that the close would undo. At 09:00 UTC on a September weekday, New York (05:00) passes, while Frankfurt (11:00) and Hong Kong (17:00, settled at 17:40) do not. At 10:00 UTC in winter Hong Kong (18:00) has settled too, so it passes gate 3; gate 4 normally still stops it, because the newest build started at about 09:05 (the hourly build runs at :05), before the 09:40 UTC settle, unless GitHub ran it 35 or more minutes late. Frankfurt (11:00) passes neither.

A deferred symbol gets no stop update and no rule check. If the newest build is over 26 hours old, one "signals are stale" alert is queued per UTC day. There is no holiday calendar, by choice: a holiday counts as a trading day, which at worst delays a decision by one run.

**The ratchet.** ATR (average true range) is a stock's typical daily price move, and SMA200 is the average of its last 200 closes. The high-water mark `hw` is the highest close since entry, and the stop trails below it:

- `hw = max(old hw, close)`
- `k = 2.0` once the close reaches entry + 1.5 × ATR, otherwise `k = 3.5`
- `stop = max(old stop, hw − k × ATR)`, so the stop never moves down

Worked example: entry 100, ATR 4, stored `hw` 112 and stop 104. Today closes at 103.50, below 106, so `k` is 3.5 and `hw − k × ATR` is 98. The stop stays at `max(104, 98)` = 104, and 103.50 ≤ 104 fires the trailing stop.

| Checked | Rule | Fires when | Logged reason |
| --- | --- | --- | --- |
| 1st | Regime break | close < SMA200 | `regime break (close < SMA200)` |
| 2nd | Trailing stop | close ≤ stop | `trailing stop 104.00` |
| 3rd | Time stop | held ≥ 60 weekdays (`MAX_HOLD_BARS`) | `time stop (60 bars >= 60)` |

**Selling.** An exit is a market order (it fills at whatever price is available) marked DAY (it expires with its session). The clock gate means it is always sent outside the session, so it executes at the next open, as the backtest (a historical test of the rules) assumed. If the rebuilt contract's conid (IBKR's id for one listing) differs from the held one, the bot sells the held conid and alerts.

**Why not sell during the day?** An intraday cut-loss, a stop order resting at IBKR, was tested on 27 Oct 2026 and rejected. It did worse in the live simulator, and about half its sales were shake-outs that closed back above the stop. The numbers are under [Step 5: the exit rules](#step-5-the-exit-rules) and in the [Research decisions log](#research-decisions-log).

**Exit alerts.** The bot reads IBKR's verdict only once, about 3 seconds after sending. `_exit_alerts_sent` alerts when IBKR refuses an exit or an earlier accepted exit never finished; `_exit_alerts_not_firing` alerts when an owed exit lapsed. Alerts are files in `/root/alert_outbox` that `telegram_poll.py` delivers every 2 minutes, and they never change what trades.

### Step 3: the entry loop

Free slots = 15 (`TARGET_POSITIONS`) − stock positions held − working stock buy orders; SGOV never counts. Three things set them to zero for a run: the kill switch (off since 2026-10-26), a working order whose cash could not be reserved (see Step 1), and free cash that cannot be read or is zero (see [Sizing one entry](#sizing-one-entry)). Candidates are tried by tier (E rows before D3 rows), then highest score, then highest raw 90-day momentum (since 2026-10-27), until the slots run out. Each one passes these gates:

0. **Not crypto, not SGOV.** A `-USD` symbol or market CRYPTO is skipped before any IBKR call, with no slot and no state; so is a row for SGOV, the cash-parking ETF.
1. **Qualify.** `to_ib()` builds a SMART-routed stock (IBKR picks the venue) naming its home exchange. `qualifyContracts` then finds the conid through `ib_orders.resolve_conid`. A contract that qualifies as crypto is skipped too.
2. **Not taken.** Skip if the IB symbol is held, has a working order, or was bought earlier this run.
3. **Clock and build.** Same deferral as exits, using `data.json`'s `generated_at`. A deferred candidate uses no slot.
4. **Blocked markets.** Hong Kong if `HK_ENABLED` were 0. That is the code default, but both trading paths set 1: the 23:35 line since 2026-09-12, and the catch-up script since 2026-10-27. London too, because its prices are in pence and would size 100× too small.
5. **Size, fund, price, place**, below.
6. **Market filter, shadow only.** Asked only after every gate above has passed and the order is about to go out: if the candidate's market index is below its 100-day average, the order is still sent, and gets a `shadow market filter: would have skipped ...` log line, a tag on its History row and a row in the shadow record (see [The market filter](#the-market-filter-shadow-log-only)). It decides nothing.

The conid lookup is venue-exact: SAN.MC (Santander, Madrid) may only match Madrid, never Sanofi's SAN in Paris. US names may match any US exchange. CHF, DKK, SEK and NOK have no exchange mapping, so those names never qualify.

**Sizing.** Since 2026-10-26 each position targets free cash ÷ free slots, worked out once per run before the loop, capped at HK$50,000 (`MAX_ORDER_BASE`) and cut to what one currency conversion can pay (see [Sizing one entry](#sizing-one-entry)). Before sizing, the entry is re-priced at IBKR's own quote: more than 10% away from the signal price, it is skipped; otherwise the higher of the two prices is used. Shares = whole part of target ÷ FX rate ÷ that price, rounded down to a board lot (the minimum trading unit). The lot is 100 in Tokyo, HKEX's own table in Hong Kong and 1 elsewhere.

Worked example, made-up numbers: free cash HK$72,000 and 4 free slots give a target of HK$18,000. ACME trades at USD 120.00 (IBKR shows 120.30, within 10%) with USD/HKD at 7.80, so shares = int(18,000 ÷ 7.80 ÷ 120.30) = int(19.2) = 19. The order needs about USD 2,286, about HK$17,830.

**Funding.** `ensure_ccy` must return True before the order goes out.

| Order currency | Cash used first | If short | Amount converted |
| --- | --- | --- | --- |
| USD, EUR, JPY | that currency, minus reservations | convert from ONE other balance, largest value first: another non-HKD balance, or the bot's own stamped HKD | shortfall × 1.02 |
| HKD | the bot's own pocket, minus earmark and reservations; **nothing** when the pocket is unknown | convert into HKD from non-HKD cash | shortfall × 1.03 (`BASE_FUND_BUFFER`) |

The HKD balance is never a source: only the bot's own stamped pocket is, capped by `_own_base_spendable()`, and `_fx_order_pair` and `_fx_order` each refuse any HKD sale above that cap or without one. A conversion is a market order on IDEALPRO, IBKR's currency market, polled 5 times 2 seconds apart. Only `Filled` counts; an unfilled conversion stays working and reserved, and the stock buy waits for a later run.

Example: ACME needs USD 2,286 but only 1,686 is spendable, so 600 is short. With 0.85 EUR per USD, the bot sells 600 × 0.85 × 1.02 ≈ 520 EUR on EUR.USD, aiming to receive 612 USD. The buffer is on both ends of the pair, so it survives whichever currency IBKR orders in.

**Pricing.** A limit order sets the worst acceptable price: a buy never pays more than its limit. `place()` compares the signal price with IBKR's last price, and switches to IBKR's if they differ by over 1%. For an entry it is handed the very quote the value guard checked, so it does not ask IBKR a second time and the limit cannot drift from what was sized. The limit is price × 1.005 for a buy (`LIMIT_BUFFER`), a "marketable" limit meant to fill at the open.

For ACME that is 120.00 × 1.005 = 120.60. The limit is then snapped to a tick, the smallest price step the exchange accepts:

| Currency | Tick rule |
| --- | --- |
| USD | IBKR's `minTick`, usually 0.01 |
| JPY | `jp_tick`: ¥1 up to ¥3,000, ¥5 up to ¥5,000, ¥10 up to ¥30,000 |
| HKD | `hk_tick`, HKEX's table: for example 0.02 from HK$20 to HK$50 |
| EUR | `eu_limit`: the coarsest of `minTick`, the MiFID II RTS 11 floor and IBKR's price band |

The MiFID II RTS 11 floor is the finest tick EU trading rules let any venue use at that price. Say a Xetra signal is 48.17: raw limit 48.41085, floor 0.005, and IBKR's band at 48 says 0.01. The coarsest wins, so the limit is 48.41.

If IBKR still refuses the price step, the shim labels it "Error 110" and `place()` retries. It uses the increment named in IBKR's message or the next coarser step, never resends a refused price, and stops after 6 attempts.

**After placing.** Unless the verdict is `REJECTED`, the cost at the limit, on the higher of the two prices (19 × 120.30 × 1.005 = USD 2,297), joins the reservation. A live run records `state["map"]` and `state["pos"]`: entry price, high-water mark, the signal's stop and today's date. One slot is used whatever the verdict.

### Step 4: save, publish, sweep fills

A live run that finishes writes these, in order:

| Output | Written by | Contents |
| --- | --- | --- |
| `/root/earmark_pocket.json` | `_write_pocket_file` | The bot's HKD pocket, for the hourly publishers |
| `execution/state.json` | `save_state` | Symbol map, stops, entry dates, adopted holdings, and the market filter's last 50 would-have-skipped rows (`_market_filter_skips`). The kill-switch peak is refreshed only while that switch is on |
| `data/bot_state.json` | `publish_state` | Positions, cash, NetLiq, last 100 activity rows, account ids masked as `U***`. Also `config`, the rules this run traded with (since 2026-10-26), and `market_filter`: the shadow filter's mode, the index rows the run read and the last 50 would-have-skipped BUYs (since 2026-10-27). The hourly `publish_web.py` carries both blocks over unchanged |
| `data/stop_history.json` | `stop_history.update` | One row per symbol per day its cut-loss changed, for the holding and disposal charts |
| `data/netliq_history.json` | `publish_state` | Today's NetLiq for the P&L calendar, plus `exc` - the earmarked cash that NetLiq was published NET of. Without it a day whose earmark moved reads as trading profit or loss |
| `data/day_parts.json` | `day_parts.upsert` (hourly publisher only) | What each day's P&L was MADE of: every holding's value in HKD, cash per currency, and the exchange rate each was valued at. Read when a day in the calendar is tapped, and by the position cards (since 2026-11-09) |
| `data/fills_ledger.jsonl` | `fills_capture.capture` | The fills sweep: 7 days of executions, deduplicated by execution id. A fill with no currency takes it from the same stock's earlier rows or its venue, and a row written with a guessed currency is repaired in place (since 2026-11-09) |
| `data/dividends_ledger.jsonl`, `data/tax_report.json` | `flex_dividends`, `uk_cgt` | Dividends and the UK tax report |

Just before saving, the cash-parking report adds one log line, `park (SHADOW - nothing placed): ...`, on what parking idle USD in SGOV would do this run - measured from spendable USD after the entries, keeping 3 slots' worth (see [Idle USD and SGOV: shadow only](#idle-usd-and-sgov-shadow-only)). It places nothing and writes nothing. After writing the files above, the run commits "bot: state update \[skip ci\]" and pushes, so the dashboard can read the new files. A failed stage is logged and skipped rather than crashing the run. A run that dies part-way calls `_save_state_on_abort`, which saves `state.json` (never under `--dry`), publishes nothing and re-raises the error so the crash still shows.

### What happens at the broker

```mermaid
sequenceDiagram
  participant B as ib_bot.py
  participant W as IBKR Web API
  participant X as Exchange
  B->>W: ssodh/init, then accounts
  B->>W: GET account/orders
  B->>W: POST orders (LMT, DAY)
  W-->>B: reply question (sometimes)
  B->>W: POST reply confirmed
  W-->>B: order_id
  B->>W: GET order/status after 3 s
  W-->>B: PreSubmitted
  W->>X: sends order at the open
  X-->>W: filled 15 @ 120.55
  B->>W: GET trades?days=7
```

The bot is never told about a fill as it happens: it has to ask, and a later run's fills sweep picks up the execution.

**Order types.** Entries are limit orders; exits and currency conversions are market orders. Every order is DAY: sent into a shut market, a holiday included, it waits for the next session, then expires. `outsideRTH` is false, so nothing trades pre-market or after hours.

**Reply questions.** IBKR sometimes answers an order with a warning question instead of an order id. `ib_orders.place` posts `iserver/reply/<id>` with `confirmed: true` only if every message in the question matches its allow-list:

- an order sent without market data
- a market order confirmation, including IBKR's mandatory price cap
- an order below the IDEALPRO 25,000 minimum, which every small conversion triggers
- the "percentage constraint" price warning, only for a buy whose limit is within the 0.5% buffer plus one tick

Anything else is declined, and the order counts as refused.

**Statuses.** `ib.sleep(3)` in the shim waits 3 seconds, then checks `iserver/account/order/status/<id>` once.

| IBKR status | Meaning | Shim reports | Bot verdict | Activity row |
| --- | --- | --- | --- | --- |
| (not read yet) | order id received | PendingSubmit | pending | `sent` |
| PreSubmitted | accepted, held until the venue opens | Submitted | pending | `sent` |
| Submitted | working at the exchange | Submitted | pending | `sent` |
| Filled | fully executed | Filled | filled | `filled` |
| Cancelled | withdrawn before filling | Cancelled | REJECTED | `REJECTED` |
| Inactive or Rejected | refused, cannot work | Inactive | REJECTED | `REJECTED` |

Stock rows say `sent`, not `pending`, because the activity log only ever gains rows and no later run revises one. The Positions view shows what actually filled.

**How a refusal becomes REJECTED.** Three routes lead there:

- IBKR's POST fails or returns no order id, so `ib_orders.place` raises `OrderError`.
- An unrecognised reply question is declined, which also raises `OrderError`.
- A later status read returns Cancelled, Inactive or Rejected.

The shim turns the first two into status `Inactive` and keeps IBKR's message in `trade.log`. `_order_verdict` maps Cancelled, ApiCancelled and Inactive to `REJECTED` with that message, and the dashboard row shows it. Each submit, decline and answer is also appended to `/root/orders_ledger.jsonl`, under a client order id such as `mps-123456789-B-20260915233512`.

### Timeline: a US buy at 23:35 UTC, filled at 13:30 UTC

This made-up ACME order is placed on a Tuesday in September, when New York is UTC−4. After the US clock change in November, the open moves to 14:30 UTC.

| Time (UTC) | New York | What happens |
| --- | --- | --- |
| Tue 20:00 | 16:00 | US market closes; today's bar is final. |
| Tue 21:30 | 17:30 | Close + 90 minutes: the US market can now be decided. |
| Tue 22:05 | 18:05 | An hourly GitHub Actions build starts, stamps `generated_at` and publishes ACME as `BUY`. |
| Tue 23:35 | 19:35 | `ib_bot` run: 15 shares sized, USD 1,800 confirmed, BUY 15 LMT 120.60 DAY sent. |
| Tue 23:35 + 3 s | 19:35 | Status PreSubmitted, verdict pending, row `sent`. The run ends by saving ACME's map entry and stop. |
| Wed 09:00 | 05:00 | Second run: the order is working, so ACME is not re-bought, holds a slot and keeps USD 1,809 reserved. |
| Wed 13:30 | 09:30 | Market opens; the order fills if ACME trades at or below 120.60, say 15 at 120.55. |
| Wed 14:25 | 10:25 | Hourly `publish_web.py` can now show 15 ACME on the dashboard. |
| Wed 20:00 | 16:00 | An unfilled DAY order would expire here, freeing the slot and the cash. |
| Wed 23:35 | 19:35 | Next run: ACME is held, so exit rules run on today's close, and the fills sweep records the execution. |

### Where it lives in the code

| File | What it holds |
| --- | --- |
| `execution/ib_bot.py` | `run()`, `run_locked()`, both loops, `place()`, `_order_verdict`, funding, `adopt_holdings`, `effective_config`, the shadow filter (`market_trend_of`, `shadow_filter_hit`, `shadow_filter_note`, `_market_filter_block`), `park_idle_usd`, `publish_state` |
| `execution/runlock.py` | The run lock taken around every live run |
| `execution/gitpush.py` | `push_with_retry()`, used by `publish_state` |
| `execution/stop_history.py` | The cut-loss history written on every publish |
| `execution/kill_switch.py` | The kill-switch peak net of flows, kept while the switch is off |
| `execution/adopt.json` | Hand-bought holdings to hand to the bot |
| `engine/market_trend.py` | `market_trend` in `data.json`, read by the shadow filter |
| `execution/market_clock.py` | `market_decidable`, `last_settled_close`, the session table |
| `execution/broker.py` | Web API stand-in for ib\_async, status mapping, "Error 110" translation |
| `execution/ib_orders.py` | Session setup, conid lookup, order POST, reply questions, status checks |
| `execution/ib_web.py` | OAuth client, NetLiq and position reads, account-id redaction |
| `execution/contracts.py` | Yahoo symbol to IBKR contract and currency |
| `execution/earmark.py` | Earmark and pocket rules |
| `execution/alerts.py`, `execution/telegram_poll.py` | Alert queue and its delivery |
| `execution/fills_capture.py` | Fills sweep into `data/fills_ledger.jsonl` |
| `execution/day_parts.py` | Per-day position values, cash and FX rates for the calendar breakdown (hourly publisher only) |
| `execution/backfill_day_parts.py` | One-off rebuild of the days that predate that file, from the git history of `bot_state.json` |
| `execution/stamp_app.py` | Stamps `docs/index.html` with a content hash, so the dashboard can tell the phone its page is out of date |

## Currencies and funding

The bot may turn other currencies into Hong Kong dollars (HKD), but it must never sell HKD that is not provably its own. The funding code buys only the foreign cash an order needs. It takes that cash from the best single balance - another foreign currency, or since 2026-10-26 the bot's own stamped HKD - and moves nothing until a conversion has actually happened.

### Why HKD is special

The IBKR account is a Hong Kong account. Its base currency (the currency every total is reported in) is HKD, set by `BASE_CCY`, which reads `IB_BASE_CCY` and defaults to `"HKD"`. NetLiq (net liquidation value, what the account is worth if everything were sold) was about HK$222k in late October 2026, the size the October studies start from, and HK$203,620 on 21 November 2026 (`data/bot_state.json`). Since 2026-10-26 each new position is sized at free cash ÷ free slots in HKD, and the HKD balance is not part of that free cash - only the bot's own HKD is.

The HKD cash balance is not trading money. At month end the operator deposits GBP, converts it to HKD the same day and earmarks it (marks it as set aside, see the earmark section). It is withdrawn at the start of the month, so a bot that sold that HKD would be spending the operator's transfer money.

Buying HKD is allowed, and sometimes needed. A Hong Kong stock settles (is paid for) in HKD. A comment in `ensure_ccy` says that without HKD, IB books a negative HKD balance and charges margin interest (interest on borrowed money). The bot buys only the shortfall. Until 2026-10-26 it could never sell HKD back, so HK sale proceeds and the 3% buffer's residue were stranded in HKD for good. Since then (owner decision) it may sell its **own** HKD - the stamped pocket P, see [The bot's stamped HKD pocket](#the-bots-stamped-hkd-pocket) - and nothing else, as one funding source for a USD, JPY or EUR order. That is a narrow path of its own, never `FX_CONVERT=1`.

### The currencies in play

| Currency | Pays for | Status in the code |
| --- | --- | --- |
| HKD | Hong Kong stocks | Base currency. Entries need `HK_ENABLED=1`, which is off by default in the code. The live VM sets it on both trading paths: the 23:35 line since 2026-09-12, the catch-up script since 2026-10-27. Left out of the free cash that sizes entries, except the bot's own stamped HKD |
| USD | US stocks | Traded. Crypto entries are blocked since 2026-10-26 |
| JPY | Tokyo stocks | Traded |
| EUR | Euro exchanges | Traded |
| GBP | London stocks | Entries skipped: London quotes in pence, so the order size would come out 100x too small. Left out of the free cash that sizes entries (the month-end pass-through), still a funding source |
| CHF, DKK, SEK, NOK | Swiss and Nordic stocks | Refused at contract lookup: `ib_orders._CCY_EXCHANGES` has no exchanges for them |

### Two switches

FX (foreign exchange) means converting one currency into another. Environment variables (settings passed to the program when it starts) control what FX the bot may do.

| Setting | Default | Meaning |
| --- | --- | --- |
| `FX_CONVERT` | `0`, off since 2026-07-30 | `1` lets `convert_into` pay for foreign cash with HKD, with no pocket or earmark check, and lifts the order-level HKD guard. **Never the way to spend the bot's own HKD**: it would pay every shortfall from the operator's HKD too |
| `FX_FUND_NONBASE` | `1`, on | Cover a shortfall from ONE other balance: a non-HKD one, or the bot's own stamped HKD |
| `BASE_FUND_BUFFER` | `1.03` | Multiplier on an HKD shortfall (the operator's number, 2026-09-12) |
| `OWN_BASE_FUND` | `True`, a code flag (2026-10-26) | The bot's own HKD may be one of those sources. `False` is the rollback |

With the defaults, a USD, JPY or EUR order that is short gets funded from another foreign balance or the bot's own HKD, whichever single balance is worth most. An HKD order always takes its own branch, whatever the switches say. With both switches off, `ensure_ccy` returns True and leaves any shortfall to IB.

### The funding path

The entry loop sizes an order, rounds it down to a board lot (the smallest bundle of shares the exchange trades), then calls `ensure_ccy(ib, ccy, need_base, dry)`. Funding happens only after the order is known to be placeable. On 2026-09-04, three Tokyo names each converted about US$1,847, but only one became an order.

```mermaid
flowchart TD
  A["Entry sized, lot-rounded"] --> B{"Enough spendable cash?"}
  B -->|yes| P["Place stock order"]
  B -->|no| C{"Conversion already working?"}
  C -->|yes| S["Skip entry this run"]
  C -->|no| D["Next balance by value: non-HKD, or the bot's own HKD"]
  D -->|none left| S
  D --> E{"Live rate, balance enough?"}
  E -->|no| D
  E -->|yes| F["_fx_order_pair picks side"]
  F --> G["_fx_order: guards, send"]
  G --> H{"Filled within ~10 s?"}
  H -->|yes| P
  H -->|rejected| D
  H -->|still working| R["Reserve source cash"]
  R --> S
```

Every "no" ends with the entry skipped, never with an under-funded order, and the signal is read again at the next run.

1. `ensure_ccy` works out spendable cash. For HKD, `_spendable_base` takes the cash held, minus the earmark and minus cash already promised to orders, capped at the bot's own pocket - and inside a run whose pocket is unknown it is 0 (since 2026-10-26), so the whole order is bought. For other currencies, `_spendable` takes the balance minus promised cash.
2. `fund_from_nonbase(ib, ccy, short, dry, buffer)` stops at once if a conversion into `ccy` is already on its way. It lists every balance except HKD and the target, net of reserved cash. For a non-HKD target it adds the bot's own HKD as one more source, worth `_own_base_spendable()` (0, and so absent, unless the pocket is known, the earmark frozen and every working order reserved). Then `_source_rank` sorts them by value in HKD, largest first.
3. For each source it needs a live rate from `fx_rate_live`. It computes `need_src = short x rate x buffer` and `need_dst = short x buffer`, and skips any balance that cannot pay it: `need_src`, or on a BUY-side pair `need_src` x 1.05 plus the HK$16 fee (`_fx_cash_needed()`). The HKD source travels on as `base_sell_cap`, the most it may sell.
4. `_fx_order_pair` finds IB's spot pair (a pair traded for immediate delivery) and chooses the side.
5. `_fx_order` sends a market order (trade now at the best available price) and waits for a fill (the trade actually executing). A filled sale of the bot's own HKD lowers the pocket at once (`_pocket_spend()`).

The entry loop has already cut the order to what one pass of this can pay: the cash in the order's currency plus the most payable single source, after IB's hold and fee on a BUY-side pair, divided by its buffer (`_fundable_base()`).

If an order is rejected, the loop tries the next balance. If it is accepted but unfilled, the loop stops, so two balances are never converted for one shortfall.

### Pair orientation

A pair such as USD.HKD prices the first currency (the base) in the second (the quote). IB lists each pair one way round only, so getting HKD with USD could be a SELL or a BUY. `_fx_order_pair` reads the pair's symbol from `ib_orders.fx_pair_conid`, which asks IB's `/iserver/currency/pairs`.

| Conversion | IB pair | Side | Amount ordered |
| --- | --- | --- | --- |
| USD to HKD | USD.HKD | SELL | `qty_src`, in USD |
| JPY to HKD | HKD.JPY | BUY | `qty_dst`, in HKD |
| USD to EUR | EUR.USD | BUY | `qty_dst`, in EUR |
| USD to JPY | USD.JPY | SELL | `qty_src`, in USD |
| JPY to USD | USD.JPY | BUY | `qty_dst`, in USD |
| The bot's own HKD to USD (since 2026-10-26) | USD.HKD | BUY | `qty_dst`, in USD; the HKD it pays must fit `base_sell_cap` |
| Any other HKD to anything | any | Refused | nothing |

Only the base end is ever ordered, so both ends must carry the buffer. Before dc1e520, only `qty_src` did. The code comments cite a BUY of 1,539 EUR.USD on 2026-09-12: exactly the shortfall (33 x 48.17 − 51 EUR held). The fixed code would buy 1,569.

### IB's hold on a BUY-side conversion

Since the 2026-11-05 release, the funding checks allow for extra cash IBKR wants to see before it accepts a market conversion that BUYS the pair's base and pays in its quote. That covers USD to EUR, JPY to USD, JPY to HKD and the bot's own HKD to USD, the BUY rows in the table above. Only the checks change: what a conversion orders and reserves does not, and SELL rows are untouched.

**What happened.** At 23:35 UTC on 2026-11-03 the bot tried to buy 11 SAP.DE with USD 2,065 and EUR 485 held. It sent BUY 1,824 EUR.USD, which costs USD 2,041. IBKR refused: "INSUFFICIENT CASH [-79.76 USD]". The stock order never went out and the slot went to APA next morning. With the book full, each exit frees one slot sized to all free cash, so a last slot can ask for nearly a whole balance.

**The numbers.** `IB_FX_BUY_HOLD = 1.05` and `IB_FX_FEE_BASE = 16.0` (HKD, about USD 2) sit at the top of `ib_bot.py`. `_fx_buys_pair_base()` says which side a conversion is on, from a fixed table, so no new Web API read can skip a plain US entry. `_fx_cash_needed()` is the check, and `_fx_payable_base()` is the same sum run backwards for the sizing clamp. On the 3 Nov book the order is now cut to 10 SAP.DE and BUY 1,613 EUR.USD, which leaves about USD 260.

| Evidence for the 5% | What it shows | Its limit |
| --- | --- | --- |
| IBKR's "Configuring Your Account" page | States a 5% cash cushion on market, relative and VWAP orders | The sentence is in the Cash account stocks row, not the forex rows, and this account's type is unconfirmed |
| The 3 Nov refusal | 2,065 − 1,824 × 1.11893 × 1.05 − 2 = −79.97, against IBKR's −79.76. The implied hold is 1.048 to 1.051 | One reading. A fixed reserve of about USD 102 fits the same sum, and so does 95% of the balance |
| A LYNX help page | Says about 102% on a market conversion | It would leave −18.75, so it does not fit this account |
| SELL 466 of EUR 485 on 2026-11-04 | A SELL used 96.1% of its balance | Shows no 5% on the SELL side, as the rule assumes |

That the hold applies to any BUY-side pair other than EUR.USD is **inferred**. No bot order has tested USD.JPY, USD.HKD or HKD.JPY near its limit. An order sized at 1.05 is accepted up to a true hold of about 1.056. If IBKR's hold were higher, the order would be refused as it is today; if there were none, those orders would simply be about 5% smaller than they needed to be.

**What the long test found.** The fix **fails** the do-no-harm bar set before the runs, against a simulated bot that gets refused the way the real one did: 9 of 20 cells at HK$222k, and 3 to 11 across seven nearby starting amounts. That is about −0.3 points a year and −0.8 on the worst fall in the monthly group, the only group where the gap repeats. It is level with the simulator's own baseline (1 of 20), which is what every earlier study assumed, because that simulator never modelled a refusal.

The gap comes from refusals nobody chose as a rule, 86-90% of them JPY or HKD to USD, which have no live evidence behind them. One trade, 6976.T in April to June 2026 (+265-285%), explains the growth gap in the fresh groups: a refused US order left the yen free to buy it. Without that stock, the growth gap is −0.32, +0.29, +0.71 and −0.10 points across the four groups. The monthly worst-fall gap stays at about −0.74 without it, but one reviewer found it falls to −0.08 with March 2023 and April 2025 cut out. All of this is simulated on today's stock list. The owner decided with those figures in front of them.

The rollback is `IB_FX_BUY_HOLD = 1.0` and `IB_FX_FEE_BASE = 0.0`.

### Buffers

| Target currency | Multiplier | Reason given in the code |
| --- | --- | --- |
| HKD | x1.03 (`BASE_FUND_BUFFER`) | A price tick between the conversion and the stock order must not leave the buy a few dollars short |
| Any other | x1.02 | A small buffer for slippage and fees |

Slippage is the gap between the expected price and the fill price. The stock order's limit (the highest price it will pay) is also set 0.5% above the signal price (`LIMIT_BUFFER = 0.005`), and the buffer covers that too.

### Three guards against selling HKD

Each guard works on its own. The code says this is deliberate: removing one in an edit must not quietly widen what HKD may be sold. Since 2026-10-26 they allow exactly one thing through: the bot's own stamped HKD, up to the cap `_own_base_spendable()` worked out, for a USD, JPY or EUR order.

| # | Where | Rule | Lifted by a switch? |
| --- | --- | --- | --- |
| 1 | `fund_from_nonbase` | The HKD balance is never a funding source; only the bot's own HKD is, for a non-HKD order, worth `_own_base_spendable()` (0 unless the pocket is known, the earmark frozen and every working order reserved) | `OWN_BASE_FUND=False` removes the own-HKD source |
| 2 | `_fx_order_pair` | Refuses any conversion whose source is HKD, unless `base_sell_cap` was passed and covers it | No |
| 3 | `_fx_order` | Refuses SELL HKD.xxx or BUY xxx.HKD before building the contract, unless the source named is HKD and the HKD it spends fits `base_sell_cap` | `FX_CONVERT=1` lifts it entirely - never do that |

### A conversion must fill

`_fx_order` returns True only when IB reports `Filled`. It checks every 2 seconds, five times, about 10 seconds in all. `Cancelled`, `ApiCancelled` and `Inactive` count as rejected, and anything else counts as pending, including an unreadable status.

Pending never counts as money received. A declined confirmation prompt returns False. Under `--dry`, nothing is sent and it returns True, so a preview can show the stock order that would follow.

### Tracking money already promised

IB lowers the cash balance only when an order settles, not when IB accepts it. Without tracking, two orders could spend the same dollars. The code notes five runs between Friday 23:35 UTC and Monday's Tokyo open, and each could stack another conversion.

| Registry | Holds | Written by | Read by |
| --- | --- | --- | --- |
| `_FX_PENDING` | Pair ids (conids, IB's contract numbers) with an unfilled conversion | `_fx_order` | `_fx_already_working` |
| `_FX_PENDING_CCY` | Target currencies with money on the way | `_fx_order`, `reserve_working_cash` | `fund_from_nonbase` |
| `_FX_COMMITTED` | Cash per currency promised to unfilled orders | `_fx_order`, entry loop, `reserve_working_cash` | `_spendable`, `_spendable_base`, `fund_from_nonbase` |

All three are emptied at the top of `run()`. `reserve_working_cash` then rebuilds them from IB's open orders with status PendingSubmit, PreSubmitted, Submitted or ApiPending. A stock BUY sent in this run reserves shares x price x 1.005. One left over from an earlier run reserves quantity x its limit price.

`_fx_already_working` also blocks a second order on the same pair. If the order book cannot be read, it assumes an order is working. When a conversion into HKD fills mid-run, `_pocket_add_fill` adds it to the bot's HKD pocket. The next Hong Kong candidate in that run then spends it rather than converting again.

### Weekend rates: sizing yes, converting no

IB's `/iserver/exchangerate` returns nothing while the FX market is shut, from Friday evening to Sunday evening. Friday and Saturday runs used to skip every non-HKD entry, even US stocks already covered by USD cash.

Now `fx_rate` saves each live rate to `/root/fx_last_good.json`, on live runs only. With no live rate, it uses a saved one up to 96 hours old (`FX_STALE_MAX_H`) and marks the pair stale. At the start of each run, `warm_fx_memory` looks up USD, EUR, JPY and GBP against HKD, plus every held and candidate currency.

| Use | Function | Saved rate allowed? |
| --- | --- | --- |
| Size an entry | `fx_rate` | Yes |
| Rank funding sources | `fx_rate`, via `_source_rank` | Yes |
| Convert currency | `fx_rate_live` | No |
| GBP rate for the tax ledger | `fx_rate_live` | No |

On a Saturday, a US buy covered by USD cash goes ahead on Friday's rate. A JPY buy that needs a conversion is skipped. With `FX_CONVERT=1`, `ensure_ccy` also refuses to convert when the rate is stale.

### IB's own sweeps

IB sometimes converts small amounts by itself. The fills ledger shows US$2.00 sold for HKD at 21:15 on 2026-09-06, the same minute as the bot's 1,847 USD-to-JPY conversion. A test models such a sweep as 2 USD turned into HKD to pay a HK$15.67 commission.

These rows lack the `mps-` tag that every bot order carries. `earmark.bot_pocket` treats untagged HKD coming in as the operator's money and ignores it. Untagged HKD going out, including IB's `FXCONV` conversions, is charged to the bot's pocket, so a sweep never makes transfer money look spendable.

### Worked example

A Hong Kong buy of 100 shares at HK$141.00 needs HK$14,100. The account holds HKD 7, USD 4,558 and JPY 83,346, and the bot's pocket is unknown, so none of the 7 HKD is provably its own. The made-up rates are HK$7.80 per USD and 20.25 JPY per HKD.

| Step | Function | Result |
| --- | --- | --- |
| 1 | `_spendable_base` | 0 HKD spendable: inside a run with the pocket unknown, no HKD is spent (since 2026-10-26; it used to be all 7) |
| 2 | `ensure_ccy` | Short the whole 14,100. Calls `fund_from_nonbase` with buffer 1.03 |
| 3 | `_source_rank` | USD is worth HK$35,552 and JPY HK$4,116, so USD goes first |
| 4 | `fund_from_nonbase` | `need_src` = 14,100 ÷ 7.80 x 1.03 = 1,862 USD. `need_dst` = 14,523 HKD |
| 5 | `_fx_order_pair` | Pair USD.HKD, with USD as base and source: SELL 1,862 |
| 6 | `_fx_order` | Guard 3 passes, because USD is sold and HKD received. The market order is sent |
| 7a | Filled | About HK$14,530 held. The BUY prices at 141.00 x 1.005 = 141.705, snapped to the 0.10 HK tick: limit **141.70**, so 100 shares cost HK$14,170 |
| 7b | Not filled in 10 s | USD 1,862 reserved and HKD marked in flight. The entry is skipped, and JPY is not tried |

In case 7b, the next run's `reserve_working_cash` reserves the 1,862 USD again while the order is still working. If JPY were the only source, the pair would be HKD.JPY with HKD as base. The order would be BUY 14,523 HKD.JPY for about 294,091 JPY, so the bot logs the JPY shortfall and skips the entry.

The other direction, since 2026-10-26: a US buy is USD 1,700 short, and the bot's own pocket holds HK$14,500 of an HKD balance of 14,507 (7 is the operator's). Its own HKD is worth 14,500 − 100 = 14,400 as a source, and it is the largest, so the bot buys 1,700 × 1.02 = 1,734 USD on USD.HKD for about 13,525 HKD, inside the cap. Once filled, the pocket drops by 13,525 × 1.01 = 13,661 at once, so a second candidate in the same run sees only the 739 left and cannot reach the operator's 7.

### Idle USD and SGOV: shadow only

Cash waiting for a slot earns nothing at IBKR HK at this account's size. SGOV is a US exchange-traded fund that holds short-dated US Treasury bills, so parking idle US dollars in it would earn a little interest. Since 2026-10-26 the bot only reports what it would do (`PARK_MODE = "shadow"`). After the entry loop it writes one log line, for example (27 Oct 2026):

`park (SHADOW - nothing placed): spendable USD 6,393 after entries, keep 8,893 (3 slots of 23,255 HKD), SGOV held 0 -> nothing to park or unpark`

The rules it reports on:

- It keeps 3 slots' worth of USD unparked (`PARK_BUFFER_SLOTS`). A slot here is the larger of this run's per-slot size and NetLiq ÷ 15.
- It parks only an excess of at least US$1,000 (`PARK_MIN_USD`).
- It unparks only once spendable USD falls below half the buffer.

It places nothing. SGOV never takes a slot, is never a stock entry, and never enters `state["map"]`.

**The buffer was tested on 2026-10-27** in the live simulator (D3+E1 with the tie-break, HK$222k). Buffers of 3 and 2 slots came out about equal. A 1-slot buffer and no buffer at all both lose: parked cash is usually needed within days, and each SGOV round trip costs more than those days of interest. At today's size, parking is worth about HK$5 a year, so a live mode is not built and is low priority. If it is ever built, it should:

- keep 3 slots;
- park only above a yield floor of about 1%;
- count parked SGOV as cash when sizing (today `_free_cash_base` leaves it out);
- sell SGOV to fund buys.

Today's bot does neither of the last two (see the [Research decisions log](#research-decisions-log)).

### Where it lives in the code

| File | What it holds |
| --- | --- |
| `execution/ib_bot.py` | `BASE_CCY`, `FX_CONVERT`, `FX_FUND_NONBASE`, `BASE_FUND_BUFFER`, `IB_FX_BUY_HOLD`, `IB_FX_FEE_BASE`, `_fx_buys_pair_base`, `_fx_cash_needed`, `_fx_payable_base`, `OWN_BASE_FUND`, `fx_rate`, `fx_rate_live`, `warm_fx_memory`, `_fx_already_working`, `_own_base_sale`, `_fx_order`, `_pocket_add_fill`, `_pocket_spend`, `convert_into`, `fund_from_nonbase`, `_source_rank`, `_fx_order_pair`, `reserve_working_cash` (and `_RESERVE_OK`), `_spendable`, `_spendable_base`, `_own_base_spendable`, `_free_cash_base`, `_fundable_base`, `ensure_ccy`, `park_plan`, `park_idle_usd`, `run()` |
| `execution/ib_orders.py` | `fx_pair_conid`, `fx_quote_ccy`, `_CCY_EXCHANGES` |
| `execution/broker.py` | `Forex`, rate quotes from `/iserver/exchangerate` |
| `execution/earmark.py` | Earmark and pocket rules, handling of untagged sweeps |
| `execution/contracts.py` | `currency_of` |
| Tests | `test_hkd_funding.py`, `test_fund_buffer.py`, `test_fx_weekend.py`, `test_bot_pocket.py`, `test_own_hkd.py`, `test_sizing.py`, `test_park.py` |

## Market rules the bot respects

The bot acts on a market only once its daily price is final, and sends only prices, share counts and listings the exchange accepts. Each rule was added after breaking it cost a refused order, a decision on half-finished data, or nearly the wrong company.

### Deciding only on a finished bar

A **bar** is one day's price summary for a stock: open, high, low and close. Every exit and entry rule is judged on the **close**, the last price of the **session** (the hours the exchange is open). While a market trades, Yahoo Finance fills today's bar with the live price, so a card built mid-session holds an unfinished bar.

That caused real mistakes. On 15 and 16 Sep the 09:00 UTC run read cards built at 07:35 UTC, about 35 minutes into Europe's session. A **trailing stop** (a sell level that follows the price upward) could fire on a morning dip that the close then undid.

`execution/market_clock.py` fixes this with `MARKET_SESSIONS`, one row per **Yahoo suffix** (the ticker ending that names the exchange, such as `.HK`). Each row holds a time zone plus the local open and close, Monday to Friday. `market_decidable(ysym, now_utc)` says "not decidable" only on a local weekday between the open and the close plus `SESSION_SETTLE_MIN = 90` minutes.

The 90 minutes cover three delays. They are the closing auction (a final matching round, 16:00-16:10 in Hong Kong), Yahoo publishing late, and the hourly signal build at :05. When a market is not decidable, the bot logs a line and moves on:

- **Exits**: no rule is checked, and no stop is **ratcheted** (moved up to lock in gains).
- **Entries**: the BUY is skipped without using a position slot, and a later run re-reads it.

Crypto (`-USD`) and any suffix missing from the table are always decidable. The run reads the clock once, into `decide_now`, so a run that crosses a boundary cannot judge one market two ways.

### The build stamp: is the data new enough?

The clock alone is not enough, because GitHub Actions builds can start late or be skipped. From 28 Aug to 14 Sep, on 12 of 14 weekdays, the newest build the 09:00 run saw started around 04:45 UTC. That is mid-session in Tokyo.

So every build stamps `data.json` and each `products/<sym>.json` card with `generated_at`. It is the UTC time the price **download started**, written like `2026-09-17T08:06:00Z`. If the start is unknown, `engine/build_dashboard.py` falls back to the build time and prints a `!!` warning.

`last_settled_close(ysym, t)` returns the newest weekday close + 90 minutes at or before `t`, in UTC. `_build_behind_close` in `ib_bot.py` defers the market if the build started before that instant. Entries use `data.json`'s stamp; exits use their card's stamp, else `data.json`'s.

- A stamp without a time zone is rejected: `parse_generated_at` returns None rather than guess.
- With no usable stamp, markets are judged on the clock alone, and the run logs this once.
- A deferral is only logged. If the newest build is over 26 hours old (`STALE_SIGNALS_ALERT_H`), one "Signals are stale" alert is queued per UTC day.
- Since 2026-11-17 a deferral on a build from before a close that the 22:40 UTC request should already have covered is also said, once per market and close: the [after-close update alarm](#the-after-close-update-alarm).

**Worked example.** At the 09:00 UTC run on Thursday 17 Sep, Tokyo's bar is final from 17:00 JST (15:30 close + 90 min), which is 08:00 UTC. A build that started at 04:45 UTC is too early, so Japan waits for the 23:35 run. One that started at 08:06 UTC is fine.

```mermaid
flowchart TD
    A["Run at 23:35 UTC or the catch-up, 10:00 London"] --> B["decide_now: one clock read"]
    B --> C{"Weekday, open to close+90?"}
    C -- yes --> D["Defer and log"]
    C -- no --> E{"Build started after settle?"}
    E -- yes --> F["Evaluate exits and entries"]
    E -- no --> G{"Newest build over 26 h old?"}
    G -- yes --> H["Queue one stale alert a day"]
    G -- no --> D
    H --> D
```

Every held symbol and every BUY candidate passes this gate on its own market's clock, and crypto passes straight through.

### What each daily run decides

**UTC** is the world reference clock, which never shifts for summer. The table uses 16-17 Sep 2026; winter times are in brackets where they differ.

| Market | Bar final from (UTC) | 23:35 UTC run | Catch-up run, 09:00 UTC (10:00) |
| --- | --- | --- | --- |
| US | 21:30 (22:30) | Decides today's close; 19:35 in New York | Decides that same close, before the New York open: again, or for the first time when the 23:35 run deferred it because no build started between the close + 90 min and 23:35 |
| Hong Kong | 09:40 | Decides; 07:35 next day in HK, before the open | Defers; 17:00 in HK, bar final from 17:40. In winter it is 18:00 in HK, past the settle on the clock, but the build in hand normally started at about 09:05 UTC, before the settle, so it still defers unless GitHub ran that build 35+ minutes late. The 12:00 London retry, which runs only when the 10:00 run did not succeed, is past it on any build. The catch-up script has set `HK_ENABLED=1` since 2026-10-27, so it may place new HK buys; before that it could not |
| Japan | 08:00 | Decides; 08:35 next day in Tokyo, before the open | Decides, if the build started at or after 08:00 |
| Traded euro venues and London | 17:00 (18:00) | Decides | Defers; mid-session locally |
| Crypto | Always | Decides | Decides |

`execution/README.md` sums up the catch-up run the same way: US and Japan decided, Europe deferred, and Hong Kong deferred - in summer by the clock; in winter the clock passes it at 10:00 UTC, but the build stamp normally still defers it (the build in hand started at about 09:05, before its 09:40 settle), so in practice Hong Kong is decided at 23:35. The 23:35 run sits before both Asian opens, so its orders wait for the next session.

The winter US close is tight. It settles at 22:30 UTC, so only a build starting after that qualifies for 23:35. Until November 2026 that was left to the hourly cron, and GitHub fires it only 3 to 6 times a day: on the 11 weeknights from 2 to 16 November only 3 had a build in the window, and on the others the US waited for the catch-up run (10:00 UTC in winter), which decides it on that close. Since 2026-11-17 the VM asks for that build itself at 22:40 UTC - see [The 22:40 post-close build](#the-2240-post-close-build).

The nightly Telegram digest (`daily_signal.py`) imports the same clock and build check. It lists a deferred symbol under "decided after the close" instead of as a SELL or BUY.

### The 22:40 post-close build

**The problem.** The 23:35 UTC run needs a build that started after each market's close + 90 minutes. For the US that is 22:30 UTC in winter and 21:30 UTC in US summer. The build workflow (`.github/workflows/daily.yml`) is scheduled at :05 every hour, but GitHub fires it only 3 to 6 times a day, and the VM's own commits carry `[skip ci]`, so they never start one. So on most nights no build started between 22:30 and 23:35: the 23:35 run deferred every US exit and entry to the 10:00 London catch-up, and the 23:40 digest printed `BUY: none` with the names under "decided after the close". On the 11 weeknights from 2 to 16 November 2026 only 3 had a build in the window.

**The window.** 22:30 to 00:00 UTC is the only time of day when the US, Europe, Hong Kong and Japan are all closed and settled: the US settles last (22:30 UTC in winter) and Tokyo opens at 00:00 UTC. A build that starts in it holds a finished bar for every market.

**The fix (owner's decision, 17 November 2026).** `daily.yml` also builds on every push to `main`, with no paths filter. So at 22:40 UTC, Monday to Friday, a VM cron line runs `execution/post_close_build.py`. It writes one small tracked file, `data/post_close_build.json`:

```json
{"requested_at": "2026-11-17T22:40:03Z", "for_close": "2026-11-17", "reason": "post-close signals build"}
```

and commits **only that file**, as `ib-bot`, in a commit whose message has **no** `[skip ci]`, then pushes it with `gitpush.push_with_retry`. GitHub starts a build within a minute or two; its price download starts after 22:30, so its `generated_at` counts as post-close everywhere.

| UTC (winter) | What happens |
| --- | --- |
| 22:30 | The US close + 90 minutes: the last market settles |
| 22:40 | VM cron: `post_close_build.py` pushes the request |
| about 22:42-22:55 | GitHub's push build: prices downloaded, cards built, Pages deployed (builds take about 3 minutes, 2 to 11) |
| 23:35 | The trading run reads that build: the US, Europe, Hong Kong and Japan are all decided |
| 23:40 | The digest lists the US BUYs and SELLs normally |
| 00:00 | Tokyo opens; the window closes |

What the program guarantees:

- **Once a day.** If `origin/main` already holds today's request (made after today's US settle), it does nothing. Two copies at once are kept apart by a lock file in the checkout's `.git` folder.
- **Weekends and too early.** It does nothing on Saturday or Sunday (UTC), or before today's US close has settled, so a hand run in the afternoon cannot use up the day's request.
- **One file only.** `git commit --only` commits that path alone; other modified, staged or untracked files in the VM checkout are left as they were.
- **Never raises.** It logs to `/root/post_close.log` and exits 1 on a failure; `--dry` writes, commits and pushes nothing.

**Checked in `daily.yml`.** A push build skips the universe refresh and the `persist` job (both run only on the 00:20 cron or a manual run), so it commits nothing. `concurrency: cancel-in-progress` replaces an hourly run already going at 22:40 with the push build, and an hourly run fired during the push build replaces that one; either way the build that survives started after 22:30 and has finished long before 23:35. GitHub reads `[skip ci]` from the newest commit of a push, which is the request.

**US summer and holidays.** In US summer the close settles at 21:30 UTC, so 22:40 is 70 minutes late and the build is still post-close (an hourly build after 21:30 would also do). There is no market calendar, by design: on a US holiday the request still goes out and the build finds no new bar, which costs one spare build and nothing else.

**On the VM since 17 November 2026.** The cron line was installed that day at 08:59 UTC, from the owner's Oracle Cloud Shell, with the one-line command in [DEPLOY.md](DEPLOY.md) ("The 22:40 post-close build request"); `execution/vm_ops/crontab.reference` shows it as its ADDED block. The VM already held the release (`27d26744`). The command printed `INSTALLED` and left the old crontab in `/root/crontab.bak-20261117T085926Z-3180193`. A dry run just after it answered "refused: too early", which is right before the US close has settled.

It has run every weekday since. The repo holds one request commit for each of 17, 18, 19 and 20 November, at 22:40 UTC, and at each of those 23:35 runs the US was decided the same night. The alarm below went live earlier the same day, with the deploy itself, because the VM pulls `ib_bot.py` on its own: the `:25` line every hour, and the 23:35 line just before it trades. The install, check and removal commands stay in DEPLOY.md as the record of how it was done.

### The after-close update alarm

When a run defers a holding or a BUY candidate because the newest build started before its market's settled close, and the 22:40 request for that close has had 30 minutes to build (`POST_CLOSE_GRACE_MIN`), `ib_bot.py` queues one Telegram message per market and close (`_post_close_alarm`). The markets are the US, Hong Kong, Tokyo and Europe. Every European exchange, London included, counts as one market, so a missed European evening gives one message that lists the stocks, not one per exchange.

- **Plain**, when the next scheduled run can still decide that close: *"After-close update missing: the newest signals build started Mon 16 Nov 20:17 UTC, before the US close of Mon 16 Nov settled (22:30 UTC). US buys and sells wait for the next run (Tue 10:00 UTC): 1 holding(s) not checked for exits (AAPL); 1 buy candidate(s) waiting (NVDA)."*
- **Louder**, when it cannot: *"US close of Mon 16 Nov is being MISSED: ... By the next run (Tue 23:35 UTC) a later close replaces it or the market is open, so buys signalled on this close are skipped and these holdings are next checked on a later close: ..."*. That is the 10:00 catch-up still on a pre-close build for the US close (the next run, 23:35, judges the next close), or Europe, Tokyo or Hong Kong still behind at 23:35 (their next run finds them open or a later close).

A candidate counts only if the run could otherwise buy it. A London BUY is skipped anyway (LSE prices are in pence and not scaled yet), and so is one that `entry_blocked_reason` refuses, so neither raises the alarm. A London holding does, because its exits stay open. "Waiting" lists every deferred candidate; how many get bought still depends on the free slots. A morning Tokyo or Hong Kong deferral to 23:35 stays routine and is only logged: that close settled after the last 22:40 request. Each message is sent once (`alerts.enqueue`, once per key), on live runs only. It is message only: the orders, the state and the published rows are the same with the alarm switched off, and a failure inside it costs the alarm, never the run (`test_post_close_alarm.py`). The 26-hour stale-signals alert is unchanged.

### Weekends, daylight saving and holidays

- **Weekends**: the weekday test uses the market's own local date. Friday 23:35 UTC is already Saturday in Asia, so Asia is decidable on Friday's bar.
- **Daylight saving time (DST)**, the summer clock shift: sessions are stored in local time and converted with Python's `zoneinfo`. In 2026 the US shifts on 8 Mar and 1 Nov, Europe on 29 Mar and 25 Oct; Hong Kong and Japan never shift.
- **Holidays**: there is no holiday calendar, by the operator's choice. A holiday is treated as a trading day.

The operator's reasoning is that a hand-kept holiday list goes stale, and a stale list could block a real trading day. Without one, an order sent into a shut market simply rests at IB (status `PreSubmitted`) until the next session. At worst, the clock defers a closed market for one run it did not need to.

The missing calendar has two known side effects. A resting limit order was priced from the last close, so it can be stale after a long weekend. The 60-bar time stop counts weekdays, so holidays make it fire slightly early, never late.

Holidays also affect downloads: `yf.download` aligns a batch on the union of its tickers' dates, giving phantom empty rows. `_download_chunks` in `engine/data_fetch.py` therefore never mixes trading calendars in one batch (Euronext Paris, Amsterdam, Brussels and Lisbon share one).

### Tick sizes: legal price steps

A **tick** is the smallest price step an exchange allows; a price between steps is refused. Entries use **limit orders** (buy at this price or better), so their prices must sit on the grid. Stock exits and phone SELLs are **market orders** (fill at the going price), so ticks do not apply to them.

`place()` starts from the signal price, re-based to IB's latest quote if the two differ by more than 1%. A BUY limit is that price × 1.005 (`LIMIT_BUFFER = 0.005`). `snap_to_tick` then rounds it to the nearest multiple of the tick.

IB's `minTick` is only the lowest step of a price ladder, so most markets override it. US limits use IB's `minTick`, which is 0.01 for US stocks and is also the fallback when IB does not answer. London uses `minTick` too, but London entries are skipped anyway. Hong Kong, Japan and the euro venues follow.

**Hong Kong.** The tick is the larger of `minTick` and `hk_tick(price)`, from HKEX's Rules, Second Schedule, Part A. The tick grows with price, and each range includes its upper edge:

| Price (HK$) | Tick |
| --- | --- |
| up to 0.25 | 0.001 |
| over 0.25 to 10 | 0.005 |
| over 10 to 20 | 0.01 |
| over 20 to 50 | 0.02 |
| over 50 to 100 | 0.05 |
| over 100 to 200 | 0.10 |
| over 200 to 500 | 0.20 |
| over 500 to 1,000 | 0.50 |
| over 1,000 to 2,000 | 1 |
| over 2,000 to 5,000 | 2 |
| over 5,000 | 5 |

This is the current, narrower Part A grid. Reviewers have more than once "corrected" it to the older grid (0.02 at HK$10-20, 0.05 at HK$20-100), which would send illegal prices. Real closes settle it: 2269.HK printed 48.84 and 49.18, multiples of 0.02 but not of 0.05.

From `test_hk_market.py`: a HK$47.00 signal gives 47.235, which snaps on 0.02 to **47.24**. A HK$188.80 signal gives 189.744, which snaps on 0.10 to **189.70**.

**Japan.** The tick is the larger of `minTick` and `jp_tick(price)`. It uses the Tokyo Stock Exchange's coarse grid, meant for stocks outside the TOPIX 500 (Tokyo's 500 largest names). The coarse grid is valid for every stock, while IB's own value is often wrong, e.g. 0.1 at ¥24,700.

| Price (¥), up to and including | Tick |
| --- | --- |
| 3,000 | 1 |
| 5,000 | 5 |
| 30,000 | 10 |
| 50,000 | 50 |
| 300,000 | 100 |
| 500,000 | 500 |
| 3,000,000 | 1,000 |
| above 3,000,000 | 5,000 |

Made-up example: a ¥2,480 signal gives 2,492.4, which snaps on 1 to **¥2,492**.

**Europe.** MiFID II, the EU's market law, includes RTS 11: a tick table split into six liquidity bands. Band 6 (at least 9,000 trades a day) has the finest ticks, and a venue may use that tick or coarser, never finer. `eu_floor_tick` holds band 6, so it is a safe floor, not always the answer.

Some band-6 rows, each range including its lower edge: €10-20 ticks 0.002, €20-50 ticks 0.005, €50-100 ticks 0.01, €1,000-2,000 ticks 0.2. `eu_limit` takes the largest of `minTick`, that floor, and IB's own band at that price (`priceBands`, read from IB's `incrementRules`). If snapping lands across a band edge, it re-snaps on a grid legal on both sides, up to four times.

Live case, 13-14 Sep: BUY 33 BAYN off €48.17 gave 48.41085, sent as 48.4108 on IB's lowest step, 0.0001. Xetra refused it. Now the floor says 0.005 and IB's band at €48 says 0.01, so the first price sent is **€48.41**.

### When the exchange still refuses a price

IB rejects an off-grid price with **Error 110**. The Web API words it differently, so `broker._translate_error` rewrites it into the "Error 110" form the bot checks for. `place()` then makes up to six submissions in total, choosing each retry in `_retry_price`:

1. Use the increment IB named ("minimum price variation of 0.02") if it is coarser than the current tick.
2. Otherwise take the next coarser rung of `0.0001, 0.001, 0.01, 0.05, 0.1, 0.2, 0.5, 1, 5, 10, 50, 100, 500, 1000`.
3. Never resend a price already refused in this call, and stop if the price reaches zero.

From `test_eu_tick.py`: a €30.10 signal gives 30.2505, which the floor snaps to 30.25. IB refuses and names 0.02, so attempt two is **30.26**. The rung walk alone would have jumped to 0.1 and sent 30.30.

### Board lots: legal share counts

A **board lot** is the minimum trading unit; orders must be whole multiples of it. An **odd lot** (a smaller count) does not auto-match on Hong Kong's continuous market and can sit unfilled. `lot_size(ib, contract)` returns the lot, or 0 when it is unknown:

| Market | Lot | Source |
| --- | --- | --- |
| Hong Kong | Per stock, from 10 to 100,000 shares | `data/hk_board_lots.json`, built from HKEX's List of Securities (as at 14/09/2026, equities and REITs) |
| Japan | IB's `sizeIncrement` if above 1, else 100 | TSE has traded in 100s since Oct 2018 |
| Everything else | 1 | IB is not asked |

For Hong Kong, the HKEX file is the only authority; IB is asked just so a disagreement gets logged. IB reported 100 for every stock, while HKEX says 2359 is 100, 2269 is 500 and 1810 is 200. A code missing from the file returns 0, and the entry is skipped.

Outside Hong Kong and Japan, IB's `sizeIncrement` is an order-ticket step, not a minimum. Reading it as a lot once rounded every US order to zero: 20 DXCM shares became `20 // 100 * 100 = 0`.

Sizing is `shares = int(notional / rate / price)`, then rounded down with `shares // lot * lot`. Since 2026-10-26 `notional` is the run's **free cash ÷ free slots**, capped at HK$50,000 (`MAX_ORDER_BASE`) and cut to one funding pass, and `price` is the higher of the signal price and IBKR's quote (it was NetLiq ÷ 15, capped at HK$20,000). Every lot skip happens before any currency is converted. The larger slots make HK names with HK$15-20k board lots buyable where NetLiq ÷ 15 could not hold one lot.

**Worked example** with made-up prices and rate, and IBKR's quote equal to the signal. Free cash ÷ free slots gives a `notional` of HK$19,588, under the HK$50,000 cap.

- Japan at ¥2,480, 0.0530 HKD per yen: 19,588 / 0.0530 / 2,480 = 149 shares, rounded down to **100**.
- 2269.HK at HK$48.80: 19,588 / 48.80 = 401 shares, rounded down to **0**. The log says "1 board lot (500 sh \~24,400 HKD) exceeds the position size".

Two notes on Hong Kong. New HK entries need `HK_ENABLED=1`. The 23:35 line has set it since 2026-09-12 and the catch-up script since 2026-10-27; exits are never blocked. The comment beside that switch, the NOTE at the end of `contracts.py` and the README's "known refinements" predate `hk_tick` and `lot_size`, so they wrongly say HK ticks or lots are not handled.

### Contract lookup: trading the right listing

A **contract** is IB's description of one instrument, and a **conid** is IB's unique ID number for it. One ticker can mean different companies on different exchanges, so the bot looks up the conid on one named exchange and refuses to guess.

**Step 1: `contracts.to_ib(sym)`** strips the suffix (`0700.HK` becomes `700`, `SAP.DE` becomes `SAP`) and attaches the venue and currency from the summary table below. Plain tickers become US stocks, and `-USD` becomes crypto on PAXOS. Any other form with `.`, `=`, `^` or `-` (indices, futures, FX) returns None and is never traded.

Every stock contract uses exchange `SMART` (IB's router picks where to execute), with the listing venue as `primaryExchange`. Orders routed straight to one exchange are refused on this account (Error 10311, seen on SBF).

**Step 2: `broker.IB.qualifyContracts`** calls `ib_orders.resolve_conid` with that venue. It searches `/iserver/secdef/search?symbol=...`, keeps rows with a stock section, and compares each row's `description` (its listing exchange) with `_VENUE_LISTINGS`. No match, or more than one, raises an error, and the entry is skipped as "IB could not qualify".

- **US is the exception.** `to_ib` stamps NASDAQ even on NYSE stocks, so `_listing_venue` sends no venue for USD. The lookup then needs exactly one row among NYSE, NASDAQ, ARCA, AMEX, BATS, IEX and PSE.
- **Unmapped venues are refused** before the cache or network is touched. EBS (CHF), CPH (DKK), SFB (SEK) and OSE (NOK) are left out on purpose. LSE is mapped only so a held London position can be sold.
- **Results are cached** in `/root/conid_cache.json`, under keys such as `SAN|EUR|STK|BM`. A `--dry` run reads the cache but never writes it.

The order itself (`ib_orders.place`) sends only the conid to `/iserver/account/<id>/orders`. The conid alone decides what is bought.

**Same-ticker collisions.** SAN.MC is Santander in Madrid (BM), and SAN.PA is Sanofi in Paris (SBF); both are "SAN" in EUR. The old currency-only lookup matched Sanofi for SAN.MC. A review reproduced the damage: the limit re-based to Sanofi's \~€76, turning 129 shares sized at €12.14 into a \~€9,900 order against \~€1,566 funded.

The resolver now separates them, but the bot still keys positions by the bare IB symbol. Two guards cover this, and also DG/DG.PA, MC/MC.PA and 1928.HK/1928.T:

- An entry is skipped if its IB symbol is held, working or entered this run under another listing ("IB symbol SAN is already taken by SAN.MC").
- An exit compares the held conid with the card's. On a mismatch the Web API backend sells the held conid and raises an alert.

```mermaid
flowchart TD
    A["BUY candidate"] --> Y{"Crypto or SGOV?"}
    Y -- yes --> X["Skip entry, log reason"]
    Y -- no --> B["to_ib: build IB contract"]
    B --> C{"Exactly one listing found?"}
    C -- no --> X
    C -- yes --> D{"Clock and build checks pass?"}
    D -- no --> X
    D -- yes --> V{"IBKR quote within 10% of signal?"}
    V -- no --> X
    V -- yes --> E{"Board lot known?"}
    E -- no --> X
    E -- yes --> F{"At least one whole lot?"}
    F -- no --> X
    F -- yes --> M{"Currency funded?"}
    M -- no --> X
    M -- yes --> G["Limit = price x 1.005"]
    G --> H["Snap to market tick grid"]
    H --> I["Send limit order"]
    I --> J{"Error 110 and tries left?"}
    J -- yes --> K["Retry at named/coarser tick"]
    K --> I
    J -- no --> L["Record the result"]
```

An entry passes these gates in this order. The `HK_ENABLED` switch and the London pence skip sit between the clock check and the quote check. The one-funding-pass cut sits between the quote check and the lot check, and the HK$50,000 × 1.01 value backstop between the lot check and funding.

### Market summary

| Yahoo suffix | IB venue | Currency | Session, local time (Mon-Fri) | Tick rule | Lot | Traded? |
| --- | --- | --- | --- | --- | --- | --- |
| none (e.g. AAPL) | NASDAQ hint; NYSE, NASDAQ, ARCA, AMEX, BATS, IEX, PSE accepted | USD | 09:30-16:00 | IB `minTick` (0.01) | 1 | Yes |
| .HK | SEHK | HKD | 09:30-16:10, incl. closing auction | `hk_tick` | HKEX file, per stock | Yes (`HK_ENABLED=1` at both live trading runs) |
| .T | TSEJ | JPY | 09:00-15:30 | `jp_tick` | IB if above 1, else 100 | Yes |
| .DE | IBIS (Xetra) | EUR | 09:00-17:30 | `eu_limit` | 1 | Yes |
| .PA / .AS / .BR | SBF / AEB / ENEXT.BE | EUR | 09:00-17:30 | `eu_limit` | 1 | Yes |
| .MC / .MI / .VI | BM / BVME / VSE | EUR | 09:00-17:30 | `eu_limit` | 1 | Yes |
| .HE | HEX | EUR | 10:00-18:30 | `eu_limit` | 1 | Yes |
| .LS | BVL | EUR | 08:00-16:30 | `eu_limit` | 1 | Yes |
| .L | LSE | GBP | 08:00-16:30 | IB `minTick` | 1 | Entries skipped (prices in pence); held positions can exit |
| .SW / .CO / .ST / .OL | EBS / CPH / SFB / OSE | CHF / DKK / SEK / NOK | 09:00-17:30 / 09:00-17:00 / 09:00-17:30 / 09:00-16:20 | `eu_limit` (unused) | 1 | No: the resolver refuses them |
| -USD | PAXOS | USD | Always open | IB `minTick` | 1 | No: entries blocked since 2026-10-26 (PAXOS is not offered by IBKR HK) |

### Where it lives in the code

| File | What it holds |
| --- | --- |
| `execution/market_clock.py` | `MARKET_SESSIONS`, `SESSION_SETTLE_MIN`, `market_decidable`, `last_settled_close`, `parse_generated_at` |
| `execution/ib_bot.py` | `_build_behind_close`, `_stale_signals_alert`, `place`, `min_tick`, `hk_tick`, `jp_tick`, `eu_floor_tick`, `eu_limit`, `_retry_price`, `lot_size`, `hk_board_lot`, `HK_ENABLED` |
| `execution/contracts.py` | `to_ib`, `currency_of`, the `_EU` suffix map |
| `execution/ib_orders.py` | `resolve_conid`, `_CCY_EXCHANGES`, `_VENUE_LISTINGS`, conid cache |
| `execution/broker.py` | `qualifyContracts`, `_listing_venue`, `reqContractDetails` (minTick, price bands), `_translate_error` |
| `execution/daily_signal.py` | The digest's use of the same clock and build check |
| `engine/build_dashboard.py`, `engine/data_fetch.py` | The `generated_at` stamp; per-calendar download batches |
| `.github/workflows/daily.yml` | Hourly build, cron `5 * * * *` |
| `data/hk_board_lots.json` | HKEX board lots |
| `execution/test_market_clock.py`, `test_hk_market.py`, `test_eu_tick.py`, `test_lot_size.py`, `test_symbol_collision.py`, `test_conid_resolver.py` | Tests that pin these rules down |

## Safety nets

Every failure this system has hit, or that a reviewer could reproduce, now has a named guard that either blocks it or makes it loud. Some guards stop a bad order. Others turn a silent failure into a Telegram alert, or make sure a crash never leaves the bot's memory half-written.

### The nets at a glance

| Risk | What could go wrong | The net that catches it | File |
| --- | --- | --- | --- |
| IB refuses an order | Refusal recorded as "sent", bot believes it acted | Missing `order_id` raises `OrderError`, read as `REJECTED` | `ib_orders.py`, `broker.py`, `ib_bot.py` |
| Price off the exchange's tick grid | Entry refused ("Error 110") | Retry at IB's stated step, at most 6 sends | `ib_bot.py` |
| Exit refused, expired or lapsed | Position held with no working stop, nobody notices | Alert spool, refusal episodes, `exit_attempts` memo | `alerts.py`, `ib_bot.py`, `telegram_poll.py` |
| Phone SELL on top of a bot exit | Same shares sold twice, account ends short | Net against working SELLs and a fresh positions read | `ib_commands.py` |
| Two order-senders running at once | The morning catch-up run and the 10-minute poller each send a SELL for the same holding | One OS file lock, `/root/mps_run.lock`; the poller skips its turn | `runlock.py`, `ib_bot.py`, `ib_commands.py` |
| Power cut or kill mid-write | `state.json` or `commands_done.json` left half-written and unreadable | Temp file, flush, `fsync`, `os.replace` | `ib_bot.py`, `ib_commands.py` |
| The whole trading run dies | No exits, no ratchets, and only a traceback in `bot.log` | "Trading run DIED" alert, once per UTC hour | `ib_bot.py` |
| A held position has no product card | Bot silently stops managing it: no stop, no regime exit, no time stop | "no product card for it (404)" alert, once per symbol per day | `ib_bot.py` |
| The phone-command poller cannot read GitHub | A tap says "SELL sent" and nothing is ever sent | "Phone commands are NOT being read" alert, once per outage | `ib_commands.py` |
| A state push is refused | The run's PLACED and REJECTED rows are wiped by the next `:25` reset | `push_with_retry()` rebases onto origin and pushes again | `gitpush.py` |
| The VM stops publishing altogether | Every alert channel is on the VM, so a dead VM is silent | GitHub Actions checks `bot_state.json` age each build and messages Telegram | `.github/workflows/daily.yml` |
| A new PyPI release breaks the build | Untrusted code reaches the job that builds what the bot trades on | Pinned, hashed lock installed with `--require-hashes` | `requirements-ci.txt`, `daily.yml` |
| Crash in the middle of a run | A filled order has no stops | `_save_state_on_abort()` saves `state.json` | `ib_bot.py` |
| Bot's own HKD cannot be measured | Earmarked transfer money treated as trading money | Fall back to `min(marker, HKD held)`. An HK buy then spends no HKD (the whole order is bought by conversion), and the bot's own HKD is not offered as a funding source (since 2026-10-26) | `earmark.py`, `ib_bot.py` |
| A preview changes live files | Phantom positions, fake dashboard rows | `--dry` writes nothing | `ib_bot.py` |
| A working order of unknown cost | A hand MARKET buy (no limit price) or an unpriceable conversion leaves cash unreserved, and free-cash sizing spends it twice | No entries that run (`_RESERVE_OK`); exits still run, state is saved and published | `ib_bot.py` |
| Deep drawdown | Bot keeps buying into a crash | Kill switch blocks entries 8% below peak - **off since 2026-10-26** (owner decision); each new position's stop at most 12% under entry, the trailing stops and the 60-bar time stop remain | `ib_bot.py` |
| Bad price, big order | A wrong signal price becomes a huge order (IBKR's value warning is auto-confirmed) | Re-priced at IBKR's quote; skipped beyond 10%; sized at the higher price; never above HK$50,000 × 1.01 | `ib_bot.py` |
| Crypto through PAXOS | An order IBKR HK cannot fill uses a slot | Crypto rows skipped before any IBKR call | `ib_bot.py`, `daily_signal.py` |
| Hidden VM override | A leftover env var silently overrides a code default | Every live run publishes its effective rules as `config` in `bot_state.json` | `ib_bot.py`, `publish_web.py` |
| Signal build stops | Decisions on old prices | Market deferral, plus alert after 26 h | `ib_bot.py`, `market_clock.py` |
| Bot sells HKD that is not its own | Operator's monthly transfer money converted away | Three separate guards (`fund_from_nonbase`, `_fx_order_pair`, `_fx_order`) refuse every HKD sale except the bot's own stamped HKD, capped at `_own_base_spendable()` (since 2026-10-26); `FX_CONVERT` stays 0 | `ib_bot.py` |
| Account number leaks | Public repo links positions to a real account | `redact()` and `scrub()` write `U***` | `ib_web.py`, `ib_orders.py`, `publish_web.py` |
| A test touches live files | Test run erases real records on the VM | `/root` audit guard in `run_all_tests.py` | `run_all_tests.py`, `testenv.py` |
| A fix hides a new bug | New failure goes live | Board review before and after deploy | commit history |

### IB refusals: no order id means REJECTED

An order is an instruction to the broker to buy or sell. When Interactive Brokers (IB) accepts one, it answers with an `order_id`. When it refuses, it may answer with only an error message, and no order exists.

`ib_orders.place()` used to return normally without an id. Two BAYN buys were refused that way on 2026-09-13/14, yet the dashboard showed "sent". Now `place()` raises `OrderError("order not accepted: ...")` whenever the id is missing.

The adapter in `broker.py` catches that error and marks the trade `Inactive`. `ib_bot._order_verdict()` reads `Cancelled`, `ApiCancelled` or `Inactive` as `REJECTED` and keeps IB's message. An unreadable status counts as `pending`, never `filled`, and a stock order still waiting is recorded as `sent`.

IB can also reply with a warning question instead of an id. Only an allow-list is confirmed: `SUPPRESSIBLE_TEXT` in `ib_orders.py`, matched on the warning's words. Matching on the question's id cannot work, because the Web API sends a random id rather than a code like `o163`; a SNOW sell was declined that way on 2026-09-03. The "percentage constraint" price warning is accepted only for a buy whose limit the bot has already bounded. Any other question is declined and the order counts as refused.

### The Error-110 retry

A tick is the smallest price step a stock may trade in, such as 0.01 EUR. A limit order (buy at this price or better) priced between ticks is refused, which IB's old socket API called "Error 110". The Web API has no such number, so `broker._translate_error()` rewrites "price does not conform" text into an Error 110 message.

`place()` then retries, with at most 6 sends in total. `_retry_price()` uses the step IB named in its refusal, or else the next coarser rung of a ladder (0.0001, 0.001, 0.01, 0.05, 0.1 ... 1000). It never resends a refused price or sends one at zero or below, and the dashboard row records the last price actually sent.

Example from `test_order_reject.py`: a BAYN buy goes out at 48.415 EUR. IB answers "minimum price variation of 0.01". The second send is 48.41, which is legal, so the order stands. Stock exits are market orders (no price), so this retry matters for entries.

```mermaid
flowchart TD
    A[Limit order sent] --> B{order_id returned?}
    B -->|yes| C[Status polled]
    C -->|otherwise| D[Row: sent or filled]
    C -->|Cancelled or Inactive| G
    B -->|no| E[OrderError raised]
    E --> F[Trade marked Inactive]
    F --> G[Verdict: REJECTED]
    G --> H{Error 110, under 6 sends?}
    H -->|yes| I[Retry at coarser tick]
    I --> A
    H -->|no| J[Row: REJECTED]
```

A refusal takes the same road whether IB refuses at submission or cancels the order moments later.

### Refused and unfinished exit alerts

An exit is a sell that closes a position (shares the account holds). A refused exit leaves money exposed, and it used to show only as a dashboard row. BEN's trailing-stop exit was refused five times over about 35 hours before a manual rerun sold it.

Detection and delivery are split on purpose. Only `ib_bot` and `ib_commands` see IB's verdict, but a Telegram call inside a trading run can hang for 30 seconds. So they drop a small JSON (plain-text data) file into a spool (a folder used as a queue), `/root/alert_outbox`, and `telegram_poll.py` sends it.

- **`alerts.enqueue(key, text, once)`** writes one file per key and never raises. Queuing the same key twice leaves one file. With `once=True` the key is remembered for 14 days, so a failure repeated every 10 minutes alerts once.
- **Episodes** (`exit_episodes.json`). A symbol's first refusal sends a full alert with the exit rule and IB's words. Each later run adds one short "still refused - attempt N" line, until the position is gone or the exit lapses.
- **The exit-attempts memo** (`/root/exit_attempts.json`). After every live exit the bot records time, status, quantity and reason. The next run compares that record with what it finds.
- **The drain.** Every 2 minutes, before anything else, `telegram_poll` calls `alerts.drain()`. It HTML-escapes the text (so IB's own markup cannot break the message), packs alerts into messages of at most 3,800 characters, and deletes a file only after Telegram accepts it.

```mermaid
flowchart TD
    A[Exit rule fires] --> B[SELL at market]
    B --> C{IB verdict}
    C -->|REJECTED| D[Refusal episode alert]
    C -->|sent| E[Memo records the exit]
    E --> F{Next trading run}
    F -->|position gone| G[Memo cleared quietly]
    F -->|order still working| H[Skipped, no alert]
    F -->|rule fires again| I[Unfinished-exit alert]
    F -->|rule cleared| J[Lapsed-exit alert]
    D --> K[(alert_outbox spool)]
    I --> K
    J --> K
    K --> L[telegram_poll, every 2 min]
    L --> M[Telegram message]
```

Each exit ends in one of four outcomes at the next run, and every alert reaches the phone through the spool.

All of this is alert-only. The `_alert()` wrapper swallows any error, so a broken spool costs an alert, never a trading run. Re-sending a lapsed exit stays the operator's decision; the lapsed alert says "Sell by hand if you still want out".

### Phone SELL netting

The dashboard's Sell button opens a GitHub issue titled like `SELL: DELL 4`. `ib_commands.py` checks issues every 10 minutes. It acts only on an exact title from the repo owner (`btctree`) that is under 48 hours old.

The danger is a working order: one IB has accepted but not yet filled. It does not reduce the position until it fills. A 23:35 UTC bot exit waits for the market open, so a morning tap could send a second full sell and leave the account short (owing shares it never had).

So each poll reads the working SELL orders first, then the positions (`fresh_positions()` flushes IB's cache first), once each. Shares available = held − full size of every working SELL − SELLs already sent this poll. A working SELL of unknown size counts as covering everything.

Worked example: the account holds 100 DELL and a bot exit of 60 is working. A tap on `SELL: DELL` (meaning all) sends 40. A second tap in the same poll finds 100 − 60 − 40 = 0, sends nothing, and alerts that a sell is already on its way out.

- If either read fails, nothing is sent, the command stays open for the next poll, and one alert goes out.
- The command is saved as done in `/root/commands_done.json` straight after the order and before any alert, so a crash cannot re-send it.
- A SELL that IB refuses is alerted and not retried; the operator taps again.

The code errs toward selling too little. Its reasoning: under-selling costs one more tap, while over-selling opens a short that nothing ever closes.

### The run lock: only one program may send orders

Netting (above) protects one poll against orders it can see. It cannot protect against orders that do not exist yet.

Two programs on the VM send orders. One is `ib_bot.py`: the 23:35 UTC run, and the 10:00 London catch-up with its 12:00 London retry. The other is `ib_commands.py`, the phone-command poller, every 10 minutes. Cron starts the catch-up and the poller in the same minute, because both fire on the hour. Each reads the order book once, then acts. So this sequence was possible, and a board review reproduced it on 2026-09-21, when the catch-up still ran at 09:00 UTC:

1. 09:00:01 — the trading run reads the book. DELL: 100 held, nothing working.
2. 09:00:05 — the poller reads the book. Still nothing working; the run has not sent anything yet.
3. 09:00:20 — the run sends its trailing-stop exit, SELL 100 DELL.
4. 09:00:25 — the poller sends the owner's tap, SELL 100 DELL.

Both fill at the open. The account is now **short 100 shares** — it owes shares it never had — and no exit path in the system ever closes a short. Nothing in the netting could see it: neither read included the other's order.

`execution/runlock.py` fixes it with one operating-system file lock on `/root/mps_run.lock` (`MPS_LOCK_FILE` repoints it for tests). One holder at a time, and the operating system releases it automatically when the holder's process ends — so a crashed or killed run can never leave the account locked.

| Who | How long it waits | What happens if it cannot get the lock |
| --- | --- | --- |
| `ib_bot` live run (`run_locked()`) | up to 600 s (`RUN_LOCK_WAIT_S`) | Logs, sends a "Trading run SKIPPED" alert naming the lock holder, and exits with code 3 (`RUN_LOCK_EXIT`). Nothing was read and nothing was sent |
| `ib_commands` poll | 0 s — one try | Logs "trading run in progress - commands left pending for the next poll" and returns. Its commands are **not** marked done, so the next poll runs them |

The asymmetry is deliberate. The trading run waits, because skipping it means a day with no exits in some markets. The poller does not wait, because a trading run can hold the lock for minutes; skipping a turn costs at most 10 minutes, and the next poll reads a book that already contains the run's exits, so the netting above then withholds whatever they already sell.

Two details worth knowing:

- The run takes the lock **before** it reads the signals or connects to IB, and holds it until `run()` returns — exits, entries, `save_state` and `publish_state` all inside. Nothing inside `run()` may take it again: it is an OS lock on an open file, and a second `hold()` in the same process would fail against the first.
- `--dry` takes no lock at all. It sends and writes nothing, and a preview must not hold up a real run or the poller.

`execution/gitpush.py` reuses the same primitive on a separate file inside the checkout's `.git`, so two publishers cannot rebase over each other.

### Atomic writes: no half-written memory

`state.json` is the bot's memory, and `/root/commands_done.json` is the list of phone commands already carried out. Both used to be written in place. A power cut, an out-of-memory kill or a Ctrl-C part-way through left a truncated file, and neither file has a backup.

The consequences are not symmetrical, which is why both were fixed:

- a torn `state.json` loses the `map` and `pos` entries, and the exit loop silently skips any holding with no `map` entry — the position runs with no stop at all;
- a torn `commands_done.json` is never read as empty (that would replay every SELL of the last 48 hours), so it raises instead, and the poller stops until someone repairs it by hand.

Both are now written the same way: to a temp file in the same folder, then `flush()`, then `os.fsync()`, then `os.replace()`. `os.replace` is atomic, so a reader sees either the whole old file or the whole new one. The `fsync` makes the new bytes survive a power cut that happens between the write and the replace. The write still raises on failure — losing the memory quietly would be worse than stopping.

The alert spool (`alerts.py`), the cut-loss history (`stop_history.py`) and the exit-attempts memo use the same temp-plus-replace pattern.

### Three alerts for silence

Every alert in the older list fires when something the bot *did* goes wrong. The 2026-09-21 board review looked for the opposite case: things that go wrong quietly, with the dashboard still looking healthy. Three came out of it.

**1. A trading run that dies.** Before this, a run that raised — IBKR's `ssodh/init` failing four times at 23:35, say — left a traceback in `/root/bot.log` and nothing else, and `bot.log` is only readable over SSH. The hourly publisher and the nightly digest use different endpoints, so they stayed green: the dashboard looked fresh, and the digest still listed `SELL XYZ @ MKT` for an exit that was never sent. Europe and Hong Kong get one decision a day, so a breached stop there waited a day at least.

`main()` now wraps the live run. Any exception queues `_run_died_alert`, **once per UTC hour**, and the original exception is re-raised so the traceback and exit code are unchanged. The owner receives:

> ⚠️ Trading run DIED at 23:35 UTC (IbWebError: ...). Exits, stop ratchets and entries did not all complete, so a SELL listed in the digest may NOT have been sent - check the dashboard's History. Nothing retries before the next scheduled run. Traceback: /root/bot.log.

**2. A held position whose product card 404s.** GitHub Pages republishes the whole `docs/` folder each build, so a card the engine did not build that hour is simply gone — Yahoo stops returning data after a rename (SQ became XYZ), or `analyze()` raised on that one name. The exit loop skipped such a holding with no log line and no alert, and the bot quietly stopped managing it: no trailing stop, no regime break, not even the 60-bar time stop, which needs only a price.

`_card_missing_alert` now fires **once per symbol per UTC day**:

> ⚠️ XYZ: the signal build has no product card for it (404). The bot is NOT managing this position (22 held under IB symbol XYZ): no trailing stop, regime break or time stop until a card is published again. Likely a Yahoo rename or an analyze() failure - fix the symbol in state['map']['XYZ'] or exit by hand. Repeated once a day while it lasts.

This is not the same as the stale-build alert. A stale build means *every* market is deferred; a missing card means one name is unmanaged while everything else looks normal.

**3. The phone-command poller cannot read its work.** If the poll failed before it knew its command list — GitHub returned 403 or 5xx, or `commands_done.json` could not be read — nobody was told. The old `alert_unrun` looped over an empty list, the poll logged "skipped" and exited 0, and the phone had already said "SELL sent". A tap then expired after 48 hours, unexecuted and unannounced.

`alert_poll_failed` covers that case, and it is deliberately quiet for a blip and loud for an outage. `/root/commands_poll_ok` is touched by every poll that *does* know its list. Nothing is sent until that stamp is `POLL_ALERT_AFTER_S` = 1,800 s (30 minutes) old, and then one alert, keyed on that stamp, so the next outage — after a good poll has moved the stamp — is announced again:

> ⚠️ Phone commands are NOT being read: the GitHub issues could not be fetched. Error: ... Last poll that read them: 2026-09-22 08:10 UTC. A SELL, EARMARK or REFRESH tapped now is NOT executed until this clears, whatever the phone said. Polls retry every 10 minutes; a command is dropped 48 h after the tap. This alert is sent once per outage.

When the failure was the done-list rather than GitHub, the text instead names `/root/commands_done.json` and says to repair it by hand as a JSON list of issue numbers, and not to delete it.

All three go through the same spool and the same 2-minute `telegram_poll` drain as every other alert, so a Telegram outage delays them but does not lose them.

### A run that died still gets its orders onto the dashboard

An aborted run used to lose its activity rows. It had placed orders, but `publish_state` never ran, so the PLACED, REJECTED and HALT rows existed only in that process's memory.

Those rows are now carried in `state["_unpublished_activity"]` — which the abort save does write — and the next live run picks them up and publishes them. So an order the bot really sent still reaches the History tab, a run late.

### Only a real tick refusal re-sends an order

When IBKR refuses a price for sitting off the venue's legal price step, it answers with its error 110, and the bot retries at a coarser price. Until 2026-09-21 it decided that by looking for `110` *anywhere* in the refusal text — and IB echoes the order back in its messages, so a date, a contract id, an order id, a quantity or a price containing `110` read as a tick refusal too. Each such refusal was re-sent under a new order id at a coarser price, up to six times. The dangerous case is a refusal that was really a timeout on an order IB had in fact accepted: the retry is then a second live order.

`execution/ib_bot.py` now matches the shape of the message instead: `re.match(r"Error 110, reqId -?\d+: ", err)`. Only ib_async's own price-increment refusal starts that way, and the web backend translates a genuine one into the same shape (`broker.py` `_translate_error`). Everything else — "order not accepted: …", "POST … failed: …" — is passed through unchanged and can no longer be read as a tick problem. A test sends six refusals that contain `110` for other reasons and checks that exactly one order goes out.

### The digest asks for the right price card

The nightly digest prices each holding from the dashboard's own product card. It built the file name itself, and got it wrong for anything with a dot in its symbol: it asked for `DBK.DE.json` where the build publishes `DBK_DE.json`. Every dotted holding 404'd and fell back to a Yahoo quote with no ATR and an unadjusted 200-day average, which could make the digest print a regime-break SELL the bot would never make — and each one added a line to a Problems list capped at 8, pushing real problems off it.

`daily_signal.py` now carries its own copy of the naming rule (`safe_name`, dots to underscores; a copy rather than an import, because the digest must never import `ib_bot`), and a test asserts a dotted holding is priced from its card with no "used Yahoo" line.

### Publishers retry a refused push

Both VM publishers (`ib_bot.publish_state` and `publish_web.py`) commit on top of the last `git reset --hard origin/main` and then push. That reset is the `:25` publish line's own; for the 23:35 trading run it is the fetch and reset its cron line does just before starting; the catch-up runs on the `:25` reset. Until 2026-09-21 that push was one attempt, with no fetch and no rebase.

When origin had moved in between — the operator deploying, the daily universe commit — the push was refused as non-fast-forward. The only trace was `state publish 'push' skipped` in `bot.log`, and the next `:25` reset threw the local commit away. `publish_web` then rebuilt `bot_state.json` from origin's copy, which never had that run's rows, so the run's whole activity record was gone for good.

`execution/gitpush.py` `push_with_retry()` now: pushes; on refusal runs `git pull --rebase --autostash origin main` to replay the commit on top of origin, and pushes again, up to 3 pushes in all. It never raises — publishing is best effort — and it never returns with a rebase in progress, which matters more than it sounds:

> `git reset --hard origin/main` does **not** end a rebase. HEAD stays detached, the rebase stays "in progress", and every later plain `git push` fails with "You are not currently on a branch" — every publish, every hour, until somebody logs in.

So a rebase that stops on a conflict is aborted at once and the push given up (a conflict means a data file was edited on GitHub by hand, which is a human's call); a pull cut off by its timeout is aborted the same way; and a rebase found *already* in progress on entry — left by a publisher killed mid-pull — is cleared with `rebase --quit`, keeping the caller's fresh commit, with `main` put back onto it.

The whole push-and-rebase runs under a file lock inside the checkout's `.git`, because a long trading run and the `:25` publish can overlap.

### The VM-liveness watchdog on GitHub

Every Telegram message comes from the VM. So if the VM itself is dead — instance stopped, cron gone, disk full, IB session dead — the owner hears nothing at all, and meanwhile no stops and no exits are running. Silence is the one failure the VM cannot report.

The watchdog therefore lives on GitHub, outside the VM. On **every** run of `daily.yml`, before anything that can fail and before any `pip install`, a short standard-library Python step reads the `updated` field of `data/bot_state.json` and compares it with now. The VM republishes that file hourly at `:25`, so more than **3 hours** old means at least two missed publishes. Over the limit, it writes a GitHub Actions warning and sends one Telegram message:

> VM SILENT: bot_state.json was last published 2026-09-22 04:25 UTC (5 h ago). The VM's hourly publish has stopped - check the VM, its cron, the disk and the IB session. Stops and exits may not be running.

It can never fail the build: `continue-on-error: true`, a 2-minute timeout, every error caught, and `exit 0` on every path. If the Telegram secrets are missing it prints "secrets not set - warning only" and stops there. A send failure prints only the exception *type*, never its text, because the text could carry the request URL and the bot token with it.

### A crashed run still saves state

`state.json` is the bot's memory. Its `map` links each IB symbol to its signal symbol, and `pos` holds entry price, high-water mark (highest price since entry), stop and entry date. The exit loop silently skips any holding with no `map` entry, so that position gets no stops.

The file used to be written only at the end of a run. A crash after an order went out lost that order's entry, and the filled position ran unprotected. Now `run()` catches every exception, including Ctrl-C, calls `_save_state_on_abort()`, logs `!! run aborted`, and re-raises.

It skips the save when `state.json` was never loaded, so a corrupt file stays on disk for repair. It publishes nothing, since the crash may be the network. Separately, `_drop_pocket_file()` deletes the HKD pocket file before any order, so a dead run leaves no stale pocket behind.

### Pocket coverage fallbacks

The operator's month-end GBP deposit is converted to HKD and earmarked with a number in `/root/excluded_cash`. Earmarked cash is taken out of NetLiq (net liquidation value: the account's worth if everything were sold now), because it is about to be withdrawn. The bot also buys HKD to fund Hong Kong orders; that is its "pocket", found from fills carrying its `mps-` order stamp. Since 2026-10-26 it may also sell that pocket, and nothing else of the HKD, to fund a USD, JPY or EUR order.

`earmark.exclusion()` applies one rule, with H = HKD held, M = marker and P = pocket:

| Pocket known? | HKD excluded from NetLiq |
| --- | --- |
| Yes | min(M, H − P), with P kept between 0 and H |
| No (fallback) | min(M, H) |

Example: M = 20,000, H = 26,000, P = 8,000. With the pocket, 18,000 is excluded. The fallback excludes 20,000, understating NetLiq by 2,000 but never treating transfer money as tradable.

`_sweep_pocket()` reports the pocket as unknown, so the fallback applies, when:

- IB's executions (fills) cannot be read, or the read misses fills the ledger or VM cache already hold;
- the read is empty although IB accepted a bot order in the last 6 days (`COVERAGE_MAX_DAYS`);
- coverage has a gap: the anchor is over 6 days old and no complete read is on record within 6 days, so the anchor is deleted;
- there is no anchor (a start line, set only by a live run that sees HKD below 1);
- IB has never echoed the `mps-` stamp, or a bot order's fill came back without it (the "canary").

Programs that cannot read IB fills (`publish_web.py`, the digest, `ib_commands.py`) read `earmark_pocket.json` instead. They fall back too when that file is missing, unconfirmed or over 36 hours old.

While the pocket is unknown, a trading run is also more careful with HKD itself. An HK buy spends none of the HKD held (the whole order is bought by conversion), and the bot's own HKD is not offered as a funding source.

### --dry mode

`python3 ib_bot.py --dry` previews a run against the live account. It makes every decision and prints every order, but `place()` returns before sending anything.

It writes nothing: no `state.json`, no dashboard commit, no alert, no exit memo, no pocket file or anchor, no contract-id cache update, no remembered FX rate, and no market-filter record (its shadow lines are only logged). It records no position for orders it never sent. `--publish-only --dry` does nothing at all and says so.

One caveat in the docstring dates from the IB Gateway era. The gateway self-heal in `connect_or_heal()` runs before the dry check, so a dry run against a wedged gateway could still restart it.

### Kill switch

**Off since 2026-10-26** (owner decision, by the code flag `KILL_SWITCH` in `ib_bot.py` and `daily_signal.py` - never by `DAILY_LOSS_KILL=0`, which would block entries on every day that is not a new high). The run logs `kill switch: OFF`, writes no HALT row, and the digest says "Kill switch: off". Research found that the rule as coded freezes entries for good after a genuine fall (see the [Research decisions log](#research-decisions-log)). The per-country market filter that might one day take its place has run in shadow, log only, since the 2026-10-27 deploy; a live mode is not built (see [The market filter](#the-market-filter-shadow-log-only)). So does, from the 2026-11-05 build, the kill switch with a 20-weekday timer that the 5 November study tested (see [The kill switch with a timer](#the-kill-switch-with-a-timer-shadow-log-only)). The code is kept whole; what follows describes it when switched on.

A drawdown is a fall from the account's highest value. Each run recomputes that peak from `data/netliq_history.json`: the best day-end *trading wealth* (NetLiq minus the net money paid in so far, from `flows`), plus the net money in today. If NetLiq falls more than 8% below it (`DAILY_LOSS_KILL = 0.08`), new entries are blocked. `state.json`'s `_peak_netliq` is now only a report of the peak used.

Example: peak 230,000 HKD gives a limit of 230,000 × 0.92 = 211,600. A run reading 210,000 logs `KILL-SWITCH`, sets its free slots to 0, and adds one HALT row per UTC day to the dashboard. NetLiq here is measured after the earmark, so a deposit waiting to leave does not lift the peak.

Exits always run. Before 2026-08-06 the switch stopped exits too, and a withdrawal froze the bot silently from 2026-08-03 to 08-06. Deposits and withdrawals are handled by their `flows` entries, dated the day the money moved; after a GENUINE loss, resuming before the account recovers is a human decision, made by setting `_kill_peak_since` (see the runbook).

Two caps sit beside it: `MAX_ORDER_BASE = 50000` HKD per order (20000 until 2026-10-26), and `TARGET_POSITIONS = 15`.

### Stale-signal alert

GitHub Actions builds signals hourly and stamps each build with `generated_at`, the time it started. `market_clock.py` decides a market only after its close plus 90 minutes (`SESSION_SETTLE_MIN`), and only from a build that started after that moment. Otherwise that market's exits, stop updates and entries wait, with a log line.

Waiting is routine. At the 10:00 UTC catch-up the newest build normally started at about 09:05, before Hong Kong's close settles at 09:40 UTC, and GitHub sometimes starts builds late. So `_stale_signals_alert()` fires only when the newest build is over 26 hours old (`STALE_SIGNALS_ALERT_H`), once per UTC day, on live runs. A missing post-close build has its own message since 2026-11-17: [the after-close update alarm](#the-after-close-update-alarm). Separately, the dashboard shows a red "Bot data Xh old" banner when the bot's published state is over 2 hours old.

### Account-id redaction

IBKR account ids look like `U` followed by digits. Every order goes to a web address containing the id, so error text carried it. Nine rows of the public `data/bot_state.json` from 2026-09-01 to 09-03 showed the live id.

`ib_web.redact()` replaces any known id, and any `U` followed by 5 or more digits, with `U***`; it never raises. `OrderError` and `IbWebError` redact when created, and `broker._translate_error()` redacts again. Both publishers run `scrub()` over every activity row on every write, which cleaned the old rows; git history was deliberately not rewritten.

### Test suites and the /root guard

The repo has 46 "golden" test suites (as of 2026-10-27): 42 `execution/test_*.py` files, plus 4 in `engine/`: `test_data_fetch.py`, `test_market_trend.py`, `test_model_d3e1.py` and `test_sim_lines.py`. Most replay a real failure against a fake IB, and each ends by printing a line starting `ALL` and ending `PASS`. `run_all_tests.py` finds them by globbing both folders, so the number rises on its own whenever a suite is added — check it against what the run prints, not against this page.

On the VM, the live files sit under `/root`. A review found that `test_bot_pocket.py`, run as root there, would have erased every owed-exit record. Now each suite runs in its own Python process under an audit hook (a callback Python fires on file access): any `/root` access is blocked and fails the suite (exit 3), as does a module still pointing at `/root` (exit 4).

A self-check first proves the guard fires. `testenv.isolate()` points 19 `MPS_*` path settings at a temp folder before any bot module loads. The runner refuses to run from a checkout under `/root` (exit 2), so on the VM tests run from a `git archive` export (a clean copy of committed code) in `/tmp/mps-test`.

```bash
PYTHONIOENCODING=utf-8 IB_BACKEND=web python run_all_tests.py
```

### Board reviews

Every change is reviewed by a board before it is deployed and again after. The board is a team of AI reviewer agents run as one workflow: reviewers split by area of the change, then sceptics who try to refute each finding. A small or display-only change gets one sceptic per finding. A change to the trading path, money movement or the publishers gets more: one traces the code end to end, another asks whether the problem can really happen on the live VM and whether it is an approved decision. A finding counts as confirmed only when it survives. The operator approves which confirmed findings get fixed, and the fixes are re-checked before the push.

The trail the process leaves in `dc1e520`:

- Each fix lived on its own `fix/*` branch, merged into `integration/review-2026-09-17`, then into `main`.
- Comments cite the finding by name, such as `board review 2026-09-17, "The pocket never checks for gaps in coverage"`.
- Each finding became a golden test, and each `--dry` test is paired with a live control so a broken test harness cannot pass.
- The merge commit lists the approved findings by letter: A B C D G H J L.

The process pays for itself. The `/root` guard exists because a board review caught the test leak. The kill switch's withdrawal flaw was "board-predicted" on 2026-08-01, days before it froze the bot.

### Where it lives in the code

| File | Safety nets |
| --- | --- |
| `execution/ib_orders.py` | `place()` raises on a missing `order_id`; question allow-list; `OrderError` redaction |
| `execution/broker.py` | `placeOrder()` marks refusals `Inactive`; `_translate_error()` makes Error 110 and redacts |
| `execution/ib_bot.py` | `place`, `_retry_price`, `_order_verdict`, `_exit_alerts_*`, `save_state` (atomic), `_save_state_on_abort`, `_sweep_pocket`, `_fx_order`, `reserve_working_cash` and `_RESERVE_OK` (no entries when a working order is unpriced), the value guard, kill switch and `--dry` in `run()`, `_stale_signals_alert`, `run_locked`, `_run_died_alert`, `_run_lock_alert`, `_card_missing_alert`, `effective_config` |
| `execution/kill_switch.py` | The peak net of flows, kept while the switch is off |
| `execution/runlock.py` | `hold()` — one OS file lock for everything that sends orders |
| `execution/gitpush.py` | `push_with_retry()` — rebase onto origin and push again; never leaves a rebase in progress |
| `execution/alerts.py` | `enqueue`, `exit_refused` episodes, `drain` |
| `execution/telegram_poll.py` | `drain_alerts()` every 2 minutes |
| `execution/ib_commands.py` | `working_sells`, `fresh_positions`, `_on_its_way_out`, done-before-alert ordering, `_save_done` (atomic), `alert_poll_failed` |
| `.github/workflows/daily.yml` | VM-liveness watchdog; hashed `--require-hashes` install; build job with no push token |
| `execution/earmark.py` | `exclusion`, `coverage_gap`, `bot_pocket`, `published_pocket` |
| `execution/market_clock.py` | `market_decidable`, `last_settled_close` |
| `execution/ib_web.py`, `execution/publish_web.py` | `redact`, `scrub` |
| `execution/run_all_tests.py`, `execution/testenv.py`, `test_*.py` | audit guard, path isolation, golden tests |
| `docs/index.html` | "Bot data Xh old" banner |

## The dashboard and Telegram

The operator watches and steers the live system from two places: a phone web page called the dashboard, and a private Telegram chat. The dashboard mostly shows files that other programs publish, but three of its buttons send commands back to the trading server. Telegram brings a nightly action digest, reports on request, and alerts when an order goes wrong.

### Where the page gets its numbers

The dashboard is one file, `docs/index.html`, made of HTML and JavaScript with no server behind it. GitHub Pages hosts it at `btctree.github.io/multi-product-signals`, and a phone can pin it to the home screen as "Signals". Every number on the page comes from a JSON file (a plain-text data file) that the browser downloads.

**If a change does not appear, the page itself is cached.** Pages serves it with `Cache-Control: max-age=600` and the home-screen app keeps its own copy, so a deploy can sit unseen behind an old page while the owner looks straight at it. Neither of the page's own refreshes helps: "Refresh now" and pull-to-refresh refetch the DATA, and the stale JavaScript that renders it keeps running. The page therefore compares the build stamp inside the document it is RUNNING against the one the server serves, and offers a reload when they differ. The stamp is a hash of the page's own bytes, written by `execution/stamp_app.py`, and a test fails if `index.html` changes without it - so the check cannot quietly stop working. Two things it deliberately does NOT do: baseline against the server at startup, which would record whatever the server has now as "my version" and make an already-stale page look current forever; or compare ETags, which Pages derives from mtime and size, so an unchanged page would raise the banner after every hourly build. To force it by hand, open the site in Safari with a query string (`?v=2`) - a different URL cannot be served from the cached entry.

Signal files are rebuilt every hour by GitHub Actions (`daily.yml`, cron `5 * * * *`) and served by Pages. Account files live in the repo's `data/` folder and are read from `raw.githubusercontent.com`. That way a fresh push from the VM shows up without waiting for the next Pages build.

| File | Written by | Used for |
| --- | --- | --- |
| `docs/data.json` | `engine/build_dashboard.py` (hourly Action) | header stats (`headline`, from `data/model_headline.json`), Actions cards (each with `mom`, raw 90-day momentum), Search list, last prices, `market_trend` for the Market filter strip |
| `docs/products/<sym>.json` | same | price chart, 200-day average, exit banners |
| `docs/sim_lines.json` | `engine/build_sim_lines.py` (hourly Action, after the dashboard build; never committed) | nothing since 21 Dec 2026 (it fed the Growth card's Sim lines, now taken off); the bot never read it. It can be retired |
| `data/growth_sim_v19.json`, `data/growth_sim_d3e1.json`, `data/growth_sim_d3e1_mf.json` | `.github/workflows/growth-sims.yml` (nightly, add-only; committed with `[skip ci]`) | the Growth card's three model lines, simulated from 20 Jul 2026 with HK$208,327 - display only, the bot never reads them |
| `data/model_headline.json` | a research run, committed (computed 2026-10-26) | the header chips and the Actions note's stocks-only figure, via `data.json` `headline` |
| `data/filter_backfill.json` | `engine/build_filter_backfill.py`, by hand (committed, reviewed like code) | not read by the page: `build_sim_lines.py` combines it with the bot's shadow record to make the filter line in `docs/sim_lines.json`; see [The market filter](#the-market-filter-shadow-log-only) |
| `execution/adopt.json` | the owner, by hand (committed) | the starting cut-loss of a hand-bought holding handed to the bot, shown until the bot's next run publishes its own |
| `data/bot_state.json` | `publish_web.py` (hourly at :25) and `ib_bot.publish_state` (after trading runs and phone commands) | net worth, cash, earmark card, bot positions, bot orders |
| `data/fills_ledger.jsonl` | `fills_capture.py`, called by `publish_state` | "FILLED @ price" badges, the buy date and days held on a position card, the trades on a Calendar day |
| `data/tax_report.json` | `uk_cgt.py`, called by `publish_state` | Tax mode |
| `data/netliq_history.json` | both publishers, one value per UTC day; flows by hand | Calendar |
| `data/day_parts.json` | `publish_web.py` only | What a day's P&L was made of, when you tap a day; since 2026-11-09 also IB's own price and exchange rate for each holding's Total P&L and Today on the position cards |
| `data/stop_history.json` | both publishers, via `stop_history.py`; backfilled to 2026-07-20 | The cut-loss drawn as it actually moved, on a holding's chart and on a disposal's |
| `data/dividends_ledger.jsonl` | `flex_dividends.py`, called by `publish_state` | Dividends on a position card, and the Tax tab's dividend section |

The page refreshes itself every 5 minutes (`liveTick`). Since 2026-09-22 that tick fetches **`data.json` first and then `bot_state.json`**, and re-renders the Actions and Positions cards from both. It used to fetch only the bot state, so the net-worth figure at the top moved while the Last price, P&L, total and exit hint on every card below it stayed frozen at whatever the page had when it opened — a phone app resumed hours later paired the morning's prices with a fresh NetLiq. A failed or garbled fetch keeps what is already there. Since 2026-11-09 the page also fetches `day_parts.json` again whenever the bot state is newer, and swaps it in only when the fetch succeeds, so the cards' Total and Today follow each hourly publish. "Refresh now" at the top, or pulling the page down from its top edge, reloads everything at once.

The page also checks its own build stamp every 10 minutes and offers a reload when the served page differs from the one running (see the caching note above). With a saved GitHub token (see Phone controls), Refresh also asks the VM for a live IB snapshot, due within about 10 minutes.

A bar at the bottom switches between five tabs: Actions, Positions, History, Calendar and Search.

### Header and Actions tab

The header shows the product name, the build date and — since 2026-09-22 — which backtest the chips describe, then four chips: Win rate, CAGR, Max DD and Universe. CAGR is compound annual growth rate, and Max DD (maximum drawdown) is the worst fall from a peak.

**Since 2026-10-26 those three chips read the research engine's D3+E1 figure, not anything the bot has earned or can earn as it runs.** It is a 51.6% win rate, 31.8% CAGR and −28.7% max drawdown, from `data/model_headline.json`. The same file says HK$150k grew to HK$3.55M over 11.5 years; that line is no longer printed in the header, to keep it short on a phone. The figure's `basis`, printed with it, says what it is: "research engine: 70% stocks + 30% crypto (crypto on hold) · 15 slots · HK$50k cap". The crypto sleeve is on hold and the bot trades stocks only. The stocks-only figure of the same run is 22.5% / −26.9%, and the Actions note prints it.

**What the live bot can expect is lower again.** A simulator of its own rules gives about 17-19% a year, but on today's stock list, which flatters every past year. On real index members at the time, the same simulator gives about 5%. Plan on about 7-12% a year, with a worst fall of −30% to −40%: see [What to plan on](#what-to-plan-on). The step-by-step walk from 31.8% down to 17-19% is under ["Two different backtest numbers"](#two-different-backtest-numbers-and-which-one-the-page-shows), and the crypto sleeve's on-hold decision is in the [Research decisions log](#research-decisions-log).

From 2026-09-22 to 2026-10-26 the chips read the exit-timing arm "E", the bot's own rules (51.6% / 30.1% / −28.5%, HK$2.86M over 11.2 years). Arm E is still the fallback, with basis "the bot's own exit rules", if the headline file is missing or `MODEL = "E"`. Failing that, `build_dashboard.py` uses the revalidation row with basis "validated engine". The revalidation figures quoted elsewhere in this wiki for the *rules* (52.5% / 30.8% / −29.0%, HK$3.04M) are a **different measurement** again; see ["Two different backtest numbers"](#two-different-backtest-numbers-and-which-one-the-page-shows).

The Actions tab lists today's buy candidates (the `actions` field, at most 20) in the bot's own order: every E (dip) row before any D3 row, each by score, high first. Equal scores keep the build's file order, which since 2026-10-27 is raw 90-day momentum, high first. The engine sorts this way before it cuts the list to 20. Each card shows the market, the regime (a trend label such as "Downtrend"), price, confidence, entry, target, cut-loss (the stop-loss price) and the engine's reasons.

A note under the list explains the ranking:

- **Score:** 90-day momentum scaled to 0-100, with full marks at +50%.
- **An E BUY** is a short oversold dip in an uptrend with a score above 60. On US names it must also show growing trailing-year earnings per share in SEC filings (E1). The note says so plainly when the build could not fetch SEC data, which means E1 was not applied.
- **A D3 BUY** is a strong uptrend that pulled back to the 0.618 level of its last swing, held above 0.886 and closed back above 0.618.
- **The header's figures** are the research engine's and include the 30% crypto sleeve that is on hold; the stocks-only figure of the same run is printed beside them.

**Tap a card for the chart behind the signal** (added 2026-09-23). The card states a verdict; the sheet shows the picture the verdict came from:

- price with its 50-day and 200-day averages, and a marker at **every** crossing of the 200-day inside the drawn window;
- each entry rule with the number it was actually measured on — RSI(3), 90-day momentum with its score and the gate of 60, distance from the 52-week high, ATR as a percent of price;
- the cut-loss arithmetic: close − 3.5 × ATR against the 12% floor, whichever is higher (crypto uses 4 × ATR and no floor).

On a **D3** card the rule rows are D3's own:

- above the 200-day average, with the 50-day above the 200-day;
- 90-day momentum over +30%;
- ATR over 1.2% of price;
- the swing high of the last 40 days, at least 10% above the swing low before it;
- the 5-day low within 1% of the 0.618 level and above the 0.886 floor;
- the close back above 0.618, and up on the day.

The chart then draws the 0.618 and 0.886 levels. A **US dip** also shows the E1 row, "US earnings filter (E1): trailing-year EPS growing". It reads growing or falling; a dip kept for lack of evidence reads "no usable filings, kept" or "SEC data not fetched this build, kept".

Everything on the sheet is recomputed **in your browser** from the same published closes the engine used (`products/<sym>.json`, adjusted for dividends and splits), with the formulas of `engine/indicators.py`: rolling means for the averages, Wilder smoothing at alpha 1/3 for RSI(3) — including the engine's own rule that a window with no down-day reads 50, not 100 — close ÷ close-90-bars-back for momentum, and the highest close of the last 252 bars for the 52-week high. So the sheet cannot drift from the card it was opened from. ATR(14) needs daily highs and lows, which are not published, so the sheet uses the ATR the build wrote onto the card.

Two guards came out of its board review and are worth knowing, because they change what you see:

- the sheet uses the card **you tapped**, kept by symbol in `SIG_CARDS`, not a rebuilt stub — an earlier version silently stripped the verdict and the cut-loss box;
- the ATR arithmetic is only spelled out when the card carries an entry, because the engine issues a real trade stop only together with one: on a WATCH or AVOID card the "stop" field holds the 200-day line instead. Judging by arithmetic alone claimed an ATR stop on 16 published cards where the two happened to land within a cent of each other. A tolerance (`SIG_TOL`, 0.006) then decides whether the recomputed number really reproduces the published one; beyond it the sheet says where the number came from instead of inventing a formula for it.

The green BUY box on a card ("tap = bought") only records a trade you made by hand. It stores the trade in this phone's browser storage (`localStorage` key `mps_positions`) and places no order. A coverage card at the bottom counts the monitored products in each market.

### Positions tab

This tab is the live account view, built mostly from `bot_state.json`. From top to bottom:

- **Stale-data banner.** A red card when the `updated` time is more than 2 hours old. It warns that the VM or the IB link is probably down and exits may not be running.
- **Account net worth.** `netliq` in HKD, the sync time, and "excl. N HKD earmarked" when `excluded_cash` is not zero. NetLiq (net liquidation value) is what the account would be worth if everything were sold now. Since 2026-11-09 a line under it reads, for example, "Today +2,845 HKD (+1.35%) · breakdown ›". It is the Calendar's own cell for the newest day, worked out the same way from the same file, and a tap opens that day's sheet (see [Calendar tab](#calendar-tab)). When the newest day is not today it names the day, such as "Sun 8 Nov".
- **Market filter · log only** (decided 2026-10-26, live since the 2026-10-27 deploy). A small strip of four chips, US / HK / JP / EU: ▲ green when the home index closed above its 100-day average, ▼ red when below, with the % against the average and the bar date (one date in the corner when all four share it, else one per chip). It reads `data.json` `market_trend` from the newest build, else the `markets` the bot read on its last run (`bot_state.json` `market_filter`). The note says the bot still buys in every market, and how many orders the filter would have skipped so far. Hidden when the bot runs with `MARKET_FILTER = "off"`. See [The market filter](#the-market-filter-shadow-log-only).
- **Growth vs S&P 500.** Lines from the same days, all starting at 0%: this account's TIME-WEIGHTED growth and SPY's price return, with the Dow Jones (DIA) and the Nasdaq-100 (QQQ) beside them, over All / 6M / 3M / 2M / 1M. The table above the chart is its legend: one row per line, tapped to show or hide it. Time-weighted means each day's return is measured against the capital actually at work that day and the days are chained, which is the only way a deposit or withdrawal cannot masquerade as performance - raw first-vs-last is not comparable to an index, and the 2026-08-02 withdrawal of 32,000 alone turns a +8.7% run into +4.5%. SPY is used because its card is already published for the Search tab, so the card needs no new data anywhere. A day joins the chart only once BOTH sides have closed, judged from the price file's own build stamp: the dashboard build is hourly and Yahoo fills the in-progress bar with the live price, so mid-session the newest day would otherwise compare two different moments.
  **Model lines** (owner's decision 21 Dec 2026: "keep this account / v19-cap30-live / D3+E1 / D3+E1 with market filter, all sim model simulate from Jul till up-to-date everyday"), under their own header "Models — simulated from 20 Jul with your starting money, not real money, not traded", solid, each a row in the table that shows or hides it like the others. Each starts in cash with HK$208,327, the account's NetLiq at the close of 20 Jul 2026 (its first day on the chart), makes its first trades after that close, and then follows its own rules every day on its own engine and costs:
  - "V19-Cap30-Live", blue - V19's own engine (`engine/v19_runtime`, imported, never edited) with its account emptied to cash at the 20 Jul close, exactly as `prove_own_account.py` does it; its first trades fill at the 21 Jul open from the 20 Jul signals.
  - "D3+E1", lime - the nightly D3+E1 job's frozen simulator of the bot's rules (15 slots, two runs a weekday, IBKR costs, the HK$50,000 order cap, the E1 earnings filter), started on 21 Jul so its first buys fill at the 21 Jul open from the 20 Jul US close.
  - "D3+E1 with market filter", rose - the same, plus the 100-day market filter: no new buy in a market whose home index closes below its 100-day average. This is the model with the filter, not the account with buys taken out.
  - **Add-only.** The lines are kept in `data/growth_sim_v19.json`, `data/growth_sim_d3e1.json` and `data/growth_sim_d3e1_mf.json` (schema `growth_sim/1`, rules in `engine/growth_sims/growth_log.py`). A stored day is never worked out again: each night adds only the new days, chained from the last stored value with the run's own day moves (value on day d = last stored value × run on d ÷ run on the last stored day). When the re-run's past differs from the kept line, the footnote says by how much, and the kept days still do not change.
  - **Never past a refused close.** A line is never brought past the last close its model's own nightly job published (`data/v19_target_book.json`, `data/d3e1_shadow_curve.json`, `data/d3e1_mf_shadow_curve.json`). That job commits only after its data checks pass, but its price store can be saved on a night it refused; so a refused night adds nothing here, and the next good night catches up. Each D3+E1 line waits only for its own curve, so a night the job refuses only the market-filter curve still brings the plain D3+E1 line up to date.
  - **On the page.** The files are read raw from GitHub, like the Model tab's. A missing file shows "building", a bad one a quiet "malformed" note and no line, a failed fetch "could not be fetched: try again". A day's value is the last row on or before it (a weekend or holiday carries the day before), and nothing is drawn after the last row. Each window rebases each line to 0% on its first day. "You vs it" compares on the model's own last drawn day. The models never change profit, net worth or your worst dip. The footnote names each engine, the add-only rule and when each file was started, and the caveat that the models pick from today's stock list, chosen with hindsight. A line more than 6 weekdays behind the account is said to be behind, with a hint to reload the page.
  - **Taken off on 21 Dec 2026** (owner's request): "Sim: 70% you + 30% crypto trend", "Sim: you + M1 Bitcoin slot", "Sim: you with market filter (shadow)", "Sim: you + kill switch (log only)", "Original model (D3+E1)" and "Original model with market filter". The Sim lines were the account with some bot buys taken out and ended at the switch to V19 (15 Dec); the Original model lines were the 2015 backtest, rebased, plus the forward log. A phone that had hidden one of them ignores that stored key. `engine/build_sim_lines.py` still builds `docs/sim_lines.json` every hour, but nothing reads it now. The Model tab still shows the 2015 backtests and forward logs.
  - **First figures** (local proof on the local price stores, D3+E1 with E1 off, so a check only; the nightly job's own figures replace them): from 20 Jul, V19-Cap30-Live +1.8% to 18 Dec, D3+E1 -1.1% and D3+E1 with market filter -0.6% to 14 Dec, against the account's +0.3% to +0.4% (time-weighted) over the same days.

  **The notes fold away** (owner's request, 2026-11-09). The explanations under the chart - the two caveat rows in the table, "Tap a row" and the long footnote - sit behind one "+ Show notes" button and are hidden by default; "− Hide notes" folds them again. The text stays in the page, only hidden, and the tap does not redraw the chart. The choice is kept on that phone in `localStorage['mps_bench_notes']`; a private window or blocked storage keeps the notes folded.
- **Cash on hand.** Every currency balance in `cash`, rounded, largest first. A negative balance (money owed to the broker) shows in red.
- **HKD — not trading capital.** The earmark card, described below.
- **Holdings summary** (since 2026-11-09). Under the "Investment positions" heading, one card adds up the bot's holdings: what they are worth in HKD, their Total P&L and their Today, each the sum of the cards below, then "IB prices at HH:MM UTC" and "Sold today: ..." for holdings sold that day (a holding the bot still holds is never named there). This Today covers the holdings only; the account's own Today under net worth also holds sales, currency moves, fees and dividends, and "breakdown ›" opens the sheet that names each.
- **Sort buttons.** Four pills above the cards: **Newest**, **Oldest**, **Best P&L**, **Worst P&L** (added 2026-09-24). Newest first is the default. The choice is kept on that device in `localStorage['mps_pos_sort']`, so the phone opens the way it was left; an unknown value falls back to Newest. A card's age is the buy date described below, so a holding the fills ledger has not caught up with has no date and is treated as the newest thing there — it leads under Newest and trails under Oldest. Since 2026-11-09 Best and Worst sort a bot card by the very % its Total P&L shows. A row with no P&L yet always trails. Ties keep IB's own order, because the sort is stable.
- **Holding cards.** One per position. Since 2026-11-09 a bot card reads, from top to bottom:
  - the symbol, the company name, what the holding is worth in HKD, and "N shares · CCY";
  - two tiles, **Total P&L** and **Today**, both in whole HKD with a sign and a % (when the newest day is not today, the second tile is named for that day, such as "Sun 8 Nov"). **Total** is the gain since the buy: IB's own value of the holding, from the newest `day_parts.json` row (the same publish as net worth), minus IB's average cost (the fill price plus the buy fee), both at that row's exchange rate. Because both sides use today's rate, the % is the share price's own move, the number the cut-loss works on; currency moves are a line of their own on the Calendar. When IB's snapshot does not yet hold the bot's current number of shares, the card uses the hourly price and marks the figure "≈"; with no exchange rate it shows the amount in the stock's own currency. **Today** is that holding's own line on the Calendar's day sheet for the newest day, so the card and the sheet can never disagree. A trade the fills ledger does not hold yet is estimated, never printed as the holding's whole value (COP, bought on 9 November, would otherwise have read +12,837): shares bought are costed at IB's average cost and shares sold at yesterday's value, so the trade itself adds nothing until it is recorded. The figure is then marked "≈" and the tile says "trade record not in yet". A holding not yet in IB's snapshot, or whose trade could not be valued, shows "—" with a short note saying which;
  - three tiles: **Paid (avg)**, **Price now** and **Cut-loss**, with how far below the price the cut-loss sits ("8.0% below"). The cut-loss is green when it is at or above what was paid, because hitting it would then lock in a gain, and red when it is below;
  - "If the cut-loss is hit: about ±N HKD", what a sale at the cut-loss would make or lose, with "a gain locked in" or "about break-even" when that applies. **Once the price is at or under the cut-loss**, the tile shows the cut-loss in red with "at or under it", and the line changes to "If it is still there at the bot's next run, the bot sells at the market price, not at the cut-loss: at today's price about ±N HKD". The bot checks the close and sells at the market price at its next run, not at the cut-loss, so the line gives the sale at today's price (the Total), never the cut-loss figure. CRM on 7 November read about −1,033 at its cut-loss, and sold on 9 November for about −1,330;
  - one line such as "Bought 29 Oct · held 7 of max 60 trading days · paid 0.4% below the signal". The gap to the signal is the execution, and it runs to -1.7% on this book. A hand-bought holding handed to the bot says "Bought by you ..., run by the bot", and "partly sold, see History" appears when part of the lot is gone;
  - dividends received, in HKD, and the total "with them" (below);
  - the exit banner, which says what the bot will do, and the red "Sell on IB" button.

  The **days held** are counted the way the bot counts them for its 60-day time stop: weekdays after the day the bot PLACED the buy, read from the date stamped in the order's `mps-` reference. A 23:35 UTC US buy or a 10:00 London Tokyo buy fills on the next weekday, so counting from the fill read one day short (VEEV 4 instead of 5, 4661.T 7 instead of 8, on 9 November). A hand buy, an order with no stamp, or a stamp that does not fit the fill counts from the fill day. One known gap: in British summer time a 23:35 UTC order is 00:35 in London, so if the VM's clock is set to London such a buy would again read one day short. The page cannot tell, because the bot does not publish its entry date.

  One footnote under the cards says that amounts are in HKD at today's exchange rate, that the % is the share price move, that Total is against what was paid with the buy fees, and that Today matches the holding's line when you tap today on the Calendar. "≈" marks an estimate.

  There is NO target on a bot card: `engine_rr` replaced the fixed target with a chandelier trailing stop ("let winners run"), `ib_bot` has no take-profit exit, and no bot position carries the field, so the row was permanently blank. The cut-loss takes its place. A position recorded by hand on the phone keeps the older card, which DOES carry a target. `entry` on a bot row is IB's own cost basis; `sig_entry` is what the engine proposed.

  The **buy date** ("Bought 29 Oct") is not published with a position, so it is derived from `data/fills_ledger.jsonl`: the first buy of the lot still held, the same rule `ib_bot` uses to age a position for its 60-bar time stop. It is kept on the row as `since` and never written into `entry_date`, which belongs to positions recorded by hand on the phone.

  **Tap a card** for that holding's chart. Since 2026-10-24 it carries the same lines as a signal's chart: price, with the 200-day and 50-day averages and dots where price crossed the 200-day; the cut-loss as it actually moved, and the entry line; and the lot's own buy and sell marks. The window runs from 20 sessions before the buy, or the last 60 sessions if that reaches further back, to the last close. Above the chart sit a "Now" block and what the engine saw on the signal close, the bar before the buy; a hand buy is named as such. The 200-day is the line the strategy is built on - it only buys a dip while price is above it - so the gap between the two says whether the reason for owning the thing still holds. A hand-bought holding just handed to the bot shows its starting cut-loss from `execution/adopt.json` until the bot's next run publishes its own.

#### Dividends on a card, and the ex-date gate

The P&L on a card is the **price move only** — that is IB's own figure. On an ex-dividend day the price drops by roughly the dividend, so the card reads as a loss while the cash that caused it appears nowhere. Since 2026-09-22 each bot card carries a "💰 Dividends received" row: the net dividends (after withholding tax) on the lot still held, plus the total the two make together ("with them"). Since 2026-11-09 both are in HKD, at the same rate as the card's Total; with no rate known the dividends stay in the position's own currency.

Only dividends the **current lot actually earned** are counted, and that needs a date test. A share is quoted ex-dividend from a date — the ex-date — and whoever holds it on that day gets the payment, which can arrive months later. A lot bought **on or after** the ex-date is not entitled: that dividend belongs to the lot that was sold. So the page gates each payment on its ex-date against the holding's entry date, rather than on the payment date, which can be three months later for a Japanese year-end dividend.

`flex_dividends.py` has recorded `ex_date` since 2026-09-21. Rows older than that have none and fall back to the pay date, exactly as before — with one exception: a withholding-tax row, which follows the dividend it was taken from, so tax is never charged to a lot the dividend itself was not credited to.

Ticking **"Ex Date"** in the IB Flex query is what puts that field in the statement; `DIVIDENDS_SETUP.md` describes the query. Without it, new rows arrive with no ex-date and stop appearing on the cards.

#### The cut-loss as it actually moved

Tapping a holding used to draw the cut-loss as one flat line at today's level, because only the current stop is published. The trailing stop only ever ratchets up, and the owner could not see when it was raised, or how far it had travelled from where it started.

Every step was already on record — the VM commits `data/bot_state.json` roughly hourly — so `execution/stop_history.py` keeps it in one file the page can read, `data/stop_history.json`:

```json
{"updated": "2026-09-25 09:00 UTC",
 "stops": {"FFIV": [["2026-07-23", 352.9], ["2026-07-24", 353.495828],
                    ["2026-07-27", 357.26332249999996], ["2026-08-06", 360.1743075]]}}
```

Deliberately small: **one row per symbol per day its stop changed**. A value equal to the last recorded one is not a change and is not stored; two changes on one day collapse to that day's last value, which is what a daily chart of closes can show; and a symbol keeps its rows after it is sold, so a re-bought lot is charted from its own entry date. Both publishers write it on every publish, capped at 800 rows per symbol.

Where the history came from: `execution/backfill_stop_history.py` walked the repo's own hourly commits of `bot_state.json`, oldest first, and folded each one through the same `record()` function — so not one value was invented. It **rebuilds** the file each time rather than appending, because folding old commits into an existing file compares every old value against the newest one already stored, reads each as a change, and appends it with a past date: the rows come back doubled and out of order. As of the 2026-09-25 09:00 UTC publish the file holds **302 change rows across 36 symbols**, reaching back to **2026-07-20**.

On the chart the cut-loss is drawn as a step line that climbs on the days it was raised, and the sheet adds a "Cut-loss raised N times" row. Three honesty rules came out of its board review:

- rows from before the current lot belong to a previous holding of the same symbol and are cut off at the entry date — URI and PANW were sold and re-bought, and the old lot's stops appeared over a window ending before the new buy;
- the starting level is only claimed when a row sits **on** the entry date. Otherwise the sheet says "where it stood before *date* is not on record", because the history begins 2026-07-20;
- a raise dated after the last published close cannot be on the line yet, so a note says so.

A `stop_history.json` that is present but unreadable is **left alone for repair**, never overwritten and pushed — overwriting it would replace every recorded change with today's single row.
- **Investment positions.** One card per holding, then Export backup and Import buttons for trades stored on the phone.

Bot holdings come from `positions` and carry an AUTO tag. Rows named after a currency (HKD, USD, JPY and so on) are hidden, because they are cash, not investments. A third source, the `positions` field of `data.json`, is empty in the live build because `data/positions.json` is not in the repo.

| Bot card field (since 2026-11-09) | Where it comes from |
| --- | --- |
| Paid (avg) | `avg_cost`, IB's cost basis (fill price plus commission); if missing, the signal price `entry`, labelled "Paid (est.)" |
| Price now | IB's own value of the holding in the newest `day_parts.json` row, per share; if that row does not hold the bot's current quantity, `index[].price` in `data.json` (the hourly card price), marked "≈" |
| Total P&L | (Price now − Paid) × shares × that row's exchange rate, in HKD; the % is Price now ÷ Paid − 1 |
| Today | the holding's line on the Calendar's day sheet for the newest day (`dayBreakdown`), in HKD |
| Cut-loss | `stop`, the bot's trailing stop from `execution/state.json` (or the starting one from `execution/adopt.json` until the bot takes over) |

A card recorded by hand on the phone keeps the older fields: Entry, Last (the hourly card price), P&L as Last ÷ Entry − 1 and (Last − Entry) × qty in the holding's own currency, and a Target.

Each card then loads that product's card file and may add a banner. A red SELL banner appears when the price is under the SMA200 (the average close of the last 200 days), or at or below the stop. An amber "Raise your stop to \~X" appears when price − k × ATR is above the current stop. On a bot card (since 2026-11-09) the banner says what the bot will do instead: "At or under its cut-loss: the bot sells this at its next run", "Below its 200-day average: the bot sells this at its next run if it is still below then", or "The bot should lift this cut-loss to about X at its next run; nothing for you to do".

ATR (average true range) is the size of a typical daily move. k is 2.0 once the price is 1.5 ATR above the signal price, and 3.5 before that. The banners are advice only and place nothing.

Bot cards carry a red "Sell on IB" button. Cards recorded by hand get "Record sell" and "Remove" instead.

#### The earmark card

Each month end the operator deposits GBP and converts it to HKD the same day, then withdraws it at the start of the month. That money is not trading capital, but it sits in NetLiq, which the dashboard and the P&L calendar show (until 2026-10-26 the bot also sized each position at NetLiq ÷ 15; it now sizes from free cash, which leaves the HKD balance out except its own). The earmark is one number in `/root/excluded_cash`: how much HKD to leave out.

The card shows three lines:

- **HKD balance**: `cash.HKD`.
- **Bot's own HKD — stays in the pool**: `earmark_bot_hkd`, shown only when known.
- **Earmarked — excluded from the pool**: `excluded_cash`.

The bot's own HKD, called the pocket, counts only executions that carry the bot's order-id prefix `mps-`. `earmark.py` caps the exclusion, so a forgotten marker cannot shrink NetLiq for ever:

- pocket confirmed: exclusion = min(marker, HKD held − pocket);
- otherwise: exclusion = min(marker, HKD held).

Two amber warnings can appear:

- **Marker above the exclusion.** "Your marker is X but only Y of the HKD here is yours… send 0 to clear it." This is normal if the GBP has not converted yet.
- **1,000 HKD or more unmarked.** "N HKD is NOT earmarked, so it counts in net worth and P&L. The bot does not size on or spend HKD that is not its own (since 26 Oct). Earmark it if it is passing through." Unmarked HKD now changes only what the page shows as net worth and profit, never what the bot buys.

Below the lines sit an amount box and a Set button, which sends the EARMARK command. Entering 0 clears the marker. The note under them says the same thing: what you earmark is left out of net worth, what you do not is counted, and either way the bot sizes and spends only its own HKD.

Worked example (made-up numbers). On 30 September the account holds HK$26,000, of which 5,000 is the bot's pocket, and the operator sets 21,000. Exclusion = min(21,000, 26,000 − 5,000) = 21,000, so a raw NetLiq of 236,000 is published as 215,000.

On 2 October the 21,000 is withdrawn. HKD held is now 5,000, so exclusion = min(21,000, 5,000 − 5,000) = 0, and published NetLiq stays near 215,000. The card now warns that the marker is 21,000 while none of the HKD is the operator's, which prompts a 0.

### History tab

Two chips at the top switch between Activity and Tax.

**Activity** shows the newest 40 rows of one list, newest first. It merges the bot's own orders (up to 100 rows in the `activity` field of `bot_state.json`) with the stock trades the owner placed by hand in IB. Each bot row is one order: action, symbol, quantity, time, "market order" or the limit price, and the reason. BUY is green, SELL red and currency conversions (FX) amber.

- **✋ YOU, IN IB** (since 2026-10-23) marks a hand trade, taken from `data/fills_ledger.jsonl`. It is a fill whose order reference is not the bot's `mps-` stamp, shown as one row per order, FILLED at its average price. Such trades are recorded from 17 Sep 2026, and hand currency conversions are not listed. A hand fill can never mark a bot order as filled.
- **ADOPT** is a notice row: a hand-bought holding handed to the bot through `execution/adopt.json` (the first was MSFT, bought by hand on 2026-10-23). From then on the bot manages its cut-loss and exits.
- **Tap a row for its chart** (since 2026-10-24). A buy, sell or ADOPT row opens the holding's chart while the shares are held, and the whole-trade sheet (below) once they are sold. HALT notices and currency conversions are not tappable.

The stored status is what IB said seconds after the order was placed, and it is never rewritten. The page works out what happened next, from IB's fills and from the holdings published every hour (see below the table).

| Badge | Stored status | Meaning |
| --- | --- | --- |
| SENT | `sent` (older rows: `ok`) | Reached IB and not known to have traded yet. Most orders go in before their market opens; the row says at which close it ends |
| FILLED @ price | `sent` | Traded, from IB's own fills |
| FILLED ≈ price, or FILLED with no price | `sent` | The hourly holdings already show the trade; IB's fill is not in the ledger yet. The price is the holding's average cost, shown only when the whole holding came from this order |
| PART-FILLED | `sent` | Only some of it traded |
| ✕ NOT FILLED | `sent` | Its market closed and nothing traded, so IB ended the day order |
| ⏳ NOT FILLED | `pending` | FX only: the conversion had not filled after about 10 seconds, so no stock order used it |
| FILLED | `filled` | Already filled when IB was checked, seconds after placing |
| REJECTED | `REJECTED` | IB refused it; "IB said:" gives the reason |
| no badge | `notice` | An information row, such as HALT ENTRIES when the kill switch blocks new buys |
| "filter would have skipped" (an extra amber label) | `shadow` field set | A BUY the market filter would have stopped - its home index was below its 100-day average. The filter is log only (decided 2026-10-26, live since the 2026-10-27 deploy), so the order was sent anyway. The page's own legend still says "since 26 Oct" |
| "kill switch would have blocked" (an extra cyan label) | `shadow_ks` field set | A BUY sent while the kill switch with a timer would have blocked new buys. It is log only (built 2026-11-05), so the order was sent anyway |
| status not recorded | none | The oldest rows, written before statuses existed |

The kill switch is a guard that blocks new buys once NetLiq falls 8% below its recorded peak. Exits still run. It is off since 2026-10-26, so no new HALT rows appear; old ones stay as history.

Stock rows are then checked against `fills_ledger.jsonl`. Each fill is credited to the most recent order with the same symbol and side, placed up to 7 days earlier, in the same currency. There is 1 hour of slack for hand-entered times, and real orders win over hand-entered rows.

Example (made-up): "SELL 10 ABC" shows SENT at 23:35. Next day the ledger holds fills of 6 at 50.10 and 4 at 50.00. The row becomes "FILLED @ 50.06", since (6 × 50.10 + 4 × 50.00) ÷ 10 = 50.06; with only the 6 it would read "PART-FILLED 6/10".

**Between two ledger updates** (built 2026-12-18). The ledger grows only when the bot itself connects to IB: the 23:35 UTC run, the catch-up runs and a phone command. Until then the page compares the shares held with what the ledger's fills add up to. A gap is a trade the ledger has not recorded yet, and it goes to the open order that could have made it. Example: the ledger holds no TBF fills and the account holds 259 TBF, so the order for 259 sent the night before reads "FILLED ≈ 25.85".

- An order is called NOT FILLED from 20 minutes after its market's close, when no gap is left in that stock.
- Nothing is claimed, and the row stays at SENT, when the gap could be something else: a share split, shares bought by hand at a price above the order's limit, or a buy and a sale of the same stock open together.
- There is no holiday calendar. An order waiting over a market holiday reads NOT FILLED until it trades at the next open.
- An order cancelled by hand in IB also reads NOT FILLED; the page cannot tell it from one that ran out.

A phone sale shows the reason "sell button (your phone)", and a market-at-open exit shows its price as "MKT-open". IB's error text is HTML-escaped before display. Each publish also runs `ib_web.scrub`, which turns any account id (U plus 5 or more digits) into `U***`, because the repo is public.

Below the bot orders come "My recorded trades (this device)" and "Backtest trade history". The second lists the latest 80 trades from the 11-year backtest, labelled "validation, not live fills".

**Tax** reads `data/tax_report.json` and prepares UK capital gains tax (CGT, tax on profits from selling). Chips pick a UK tax year, such as 2026/27. The summary shows disposals (sales), total proceeds and gains, losses and the net result.

Two bars measure the year. One compares proceeds with £50,000, the trigger for the SA108 capital-gains pages of a tax return. The other compares the net gain with the £3,000 annual exempt amount.

Each disposal names its UK matching rule: same day, 30 day, S104 pool (the running average cost of the shares), or LIFO (latest earlier buy first, for a fund that is not an HMRC reporting fund). A fund sale also shows its HMRC status and how its gain is taxed; amber notes mark points for the accountant. Red pills flag estimated cost or proceeds, a missing GBP rate, or an unknown cost. An amber "PROVISIONAL until" pill covers the 31 days in which a buy-back can still change the match.

Further cards list open positions at cost, offshore income gains, reporting funds' excess reportable income, dividends against the £500 allowance, interest from bond funds, and currency conversions. A button exports three CSV files for an accountant.

#### Tap a disposal for the whole trade

A tax card says what a sale earned. Since 2026-09-25, tapping one shows what the trade **looked like**, entry to exit, on one chart: price with its 50-day and 200-day averages, the buy and sell marked, and the published cut-loss stepping up behind the price until the exit. Everything on it is published data — the product card's closes, `data/fills_ledger.jsonl` and `data/stop_history.json`. Nothing is reconstructed from a rule.

Beside the chart the sheet states what the engine measured on the **signal close** — the bar *before* the fill — because the engine decides on a close and acts at the next open, so the close that bought the position is the one before the buy mark. Then the exit-day facts: the close on the sale day (or the last published close before it, named), where price stood against its 200-day average, and the cut-loss in force with how many times it was raised while held.

The awkward part is naming the product. The tax report and the fills ledger speak **IB's** symbol (`DBK`, `5301`, `MC`), while the price cards are named the way the rest of the site is (`DBK.DE`, `5301.T`, `MC.PA`). An exact match on the index is not proof: **IB's "MC" is LVMH in Paris here and Moelis & Company in New York, and both are in the index** — the LVMH disposal opened Moelis's chart until a board review caught it on 2026-09-25. So every candidate is weighed and the **sale's own currency** decides between them (`CCY_MARKET` maps EUR → EU, JPY → JP, HKD → HK, USD → US, and so on). Anything still ambiguous gets no chart at all, and says so, rather than showing the wrong company.

Four cases the sheet handles out loud rather than quietly getting wrong:

- a **partial** sale uses its own fills, walking the ledger to the sale day, so it reports the lot it actually closed rather than one re-bought the same day;
- a lot carried in before the records began (16 such rows in `data/fills_ledger.jsonl`, dated 2024-01-01 and marked `source: "estimate"` / flag `seed`; the page finds them by that mark, not by the date) carries a placeholder opening cost, not a purchase, and the sheet says the lot "was carried in with an estimated opening cost, not bought on a signal this record can show";
- an entry older than the card's 500 published bars, or missing from the ledger, gets the window before the sale instead, and the sheet says which;
- a cut-loss far outside the prices drawn — a stop recorded against an estimated opening cost — is dropped rather than flattening the chart, and trades before 2026-07-20 are told plainly that no published cut-loss history covers them.

A buy or sell on a day with no published close (2026-09-22 is missing from every US card) is marked on the last close before it.

### Calendar tab

The Calendar shows daily trading P&L (profit and loss) in HKD from `netliq_history.json`. Its `series` holds one NetLiq per UTC day, overwritten by every publish, so the last publish before midnight UTC sets the day's value - with one exception: the 23:35 UTC trading run leaves today's figure alone when the hourly publisher wrote it within the last two hours together with that day's breakdown (`ib_bot._publisher_row_stands`, from 2026-10-23). Before that the trading run overwrote the 23:25 reading ten minutes later, so a day's total and its breakdown came from two different moments. Its `flows` list holds deposits (positive) and withdrawals (negative), entered by hand.

For each recorded day the page works out:

- day P&L = today's NetLiq − the previous recorded NetLiq − flows dated after that day, up to today. **The change in earmarked cash (`exc`) takes no part in this**, nor in any other P&L figure on the page: not the Calendar, not the day sheet's total, not the "vs S&P 500" card, not the live profit figure. The day sheet does *print* it, as a note of its own ("Earmarked cash changed by N HKD"), so the movement is visible without ever entering a total;
- day % = day P&L ÷ (previous NetLiq + those flows);
- month % = every daily (1 + return) multiplied together, minus 1, so money moving in or out does not distort it.

**Why the earmark is left out**, since this was changed twice. Both publishers write a NetLiq that is *already* net of earmarked cash. The owner's monthly pass-through — GBP deposited, converted to HKD and earmarked the same day, withdrawn early the next month, neither leg entered in `flows` — therefore leaves that published figure flat, and the P&L reads correctly as nothing happening. An experiment on 2026-09-19 added the day's change in `exc` back, on the theory that the earmark was hiding a real movement. It was not: the deposit was painted as a green gain of about 18,559 HKD and the withdrawal as a red loss of the same size, neither of which was ever made or lost. That was removed on 2026-09-22 and is now locked down by `test_dashboard_0921.py`. A day on which the earmark moved still gets the ⇄ flow mark, so the step is visible without being counted.

**Tap a day** and the page breaks that number down: every holding's contribution, the trades made in the window, commissions, dividends, one line per currency for the exchange-rate effect, and whatever is left over as its own named line rather than smeared into the biggest mover. On days recorded before 2026-10-23 the closing figure could be read minutes after the breakdown; that gap is known exactly (each breakdown stores the NetLiq it was taken at) and shows as "Moved after the breakdown". What remains is labelled for what it is: "Rounding" under 10 HKD (balances are stored to the whole unit), "Released from the earmark" / "Moved into the earmark" on a day the earmark changed (1 Oct: 22,436 earmarked, 22,400 withdrawn, the 36 left became trading money), "Rebuild difference" on a rebuilt day, and "Unexplained" only for anything else. Every day recorded live is accounted for to within rounding (`test_day_close.py`).

**The newest day is still moving.** It is re-read every hour, so its sheet says which moment it shows: "so far today, as of 17:25 UTC" (since 2026-11-09). The line goes once the day's 23:25 UTC snapshot is in. An older day whose last snapshot was taken before 23:00 UTC says "breakdown as of" that time instead.

**A day's sheet never prints a wrong-currency or unrecorded trade as profit** (since 2026-11-09). On 9 November the day's total (+2,845) was right, but its breakdown showed 7272.T at +1,333,207, "Unexplained" at −1,333,086, and COP and CRM at about +12,800 and −11,700. Two faults caused it, and the sheet now handles both, plus a third found on the way:

- **A trade booked in the wrong currency.** The 7272 sale filled on Japannext, a venue the bot's table did not know, so the fills ledger guessed USD and the page valued 171,100 yen as 171,100 dollars (see [Step 1: capturing fills](#step-1-capturing-fills)). Now a fill whose currency was guessed takes the currency of the holding it traded, and a recorded currency that disagrees with the holding is checked against the holding's own value per share. The fee follows, unless IB named its own currency. The trade then says "currency taken from the holding", and 7272.T reads −45 (closed), with commissions of −6.80. As a last guard, a traded holding whose line is bigger than the whole holding is worth (the worst real line is 0.24 times; this bug was 156.65 times) is kept out of the movers and the total and named "Trade not valued", as is a fill with no currency to value it in.
- **A trade the ledger does not hold yet.** Fills reach `data/fills_ledger.jsonl` only when the bot itself publishes: after the 23:35 UTC run, the 10:00 London catch-up, or a phone command. COP was bought and CRM sold at the US open, so the 17:25 UTC snapshot already held the change while the ledger had no trade, and each read as its whole value. A holding whose shares moved with no trade on record is no longer a mover. For each currency, the page estimates those trades from the holdings plus that currency's cash change beyond every recorded event (trades, fees, conversion legs, dividends), and prints one line: "COP bought · CRM sold +207, today's trades, estimated from the USD cash change - exact after the bot's next run (about 10:00 UK time or 23:35 UTC)". It books the estimate only when every holding in that currency is priced and the estimate is no bigger than a tenth of those trades' value plus 50 HKD. Otherwise nothing is booked, the line says "trade records not in yet", and the leftover is labelled "Trades not yet recorded" on the newest day, or "Trades not recorded" on an older one. The list of the day's trades shows them as "trade record pending".
- **Currency conversions.** A day's conversions used to count only through their fees, so on 4 November selling EUR before the rate fell left 10.39 HKD unexplained. Conversion legs are now valued at the snapshot rates, inside that currency's exchange-rate line. This applies only between two live snapshots, and only to currencies held at a snapshot; applied everywhere, it made the month-end GBP pass-through days worse by up to 211 HKD. On 4 November the EUR rate line is now +22.36 and the 3.13 left is "Rounding". No other day moves by more than 0.3 HKD.

After these fixes, 9 November's leftover is −0.02 HKD in the tests' replay of the real snapshots. Display only: nothing on the sheet is read by the bot.

It reads `day_parts.json`, which carries per day each holding's value in HKD, the cash in each currency, and the rate each was valued at. Three things about it are worth knowing, because each was got wrong first:

- **Days are matched by the SNAPSHOT TIMES, not the calendar date.** A day's row is written by whichever publish ran last that day, which can be 07:20 UTC, so windowing trades by date charges a fill to a snapshot taken before it happened.
- **Rows before 2026-09-19 are REBUILT, not measured**, from the git history of `bot_state.json` plus the published closes and that day's real exchange rate (Yahoo's `<CCY>HKD=X`, the same feed the engine already uses - cross-checked at 7.8441 against IB's own 7.8451). IB never published a per-holding mark for those days and its historical bars are not reachable from the publisher, which needs a brokerage session `publish_web` must not open. So the holdings are SCALED to add up to exactly what IB valued the account at that day: the day's TOTAL is the broker's own figure, and only each holding's SHARE of it is apportioned by its published close. The dashboard undoes that scaling before differencing two days, so a holding's line is its real close-to-close move and the scaling appears as its own "price source" line - each day carries a different scale factor, and differencing the scaled values booked the change in scale onto every holding.
- **One day bridges the two eras** and says so: nothing on it is a market move, only the difference between published closing prices and the broker's own marks, which disagree because IB prices the closing auction and after-hours trade.

Example (made-up numbers): Monday ends at 210,000, and Tuesday ends at 238,500 after a 25,000 deposit. Tuesday's P&L is 238,500 − 210,000 − 25,000 = +3,500. Its return is 3,500 ÷ 235,000 = +1.49%.

The grid runs Monday to Sunday, with green and red cells and a small two-way arrow on days with a flow. Arrows beside the month name move back and forward. The header shows the month's total, its % and the number of green and red days.

### Search tab

Search filters every monitored product by symbol or name, with chips for market and for signal (BUY, WATCH, HOLD, AVOID). Up to 400 rows are drawn at once. Tapping a row shows a chart of about 500 daily closes with the 200-day average, above that product's card.

If a search of two or more characters finds nothing, an "Add SYM to monitoring" button appears. It opens a GitHub issue titled `ADD: SYM`, which `.github/workflows/add-product.yml` handles. The workflow accepts only the repo owner, at most 20 adds a day, and symbols with at least 20 daily Yahoo bars in the last 6 months.

### Phone controls: from a tap to an order

Three buttons act on the account: Sell on IB, the earmark Set, and Refresh now. The page cannot reach the VM directly. Instead, each button opens a GitHub issue (a titled note on the repo) whose title is the command, and the VM reads the issues.

Opening an issue needs a GitHub token, a password-like key for GitHub's API. On first use the page guides the operator to make a fine-grained token for `multi-product-signals` only, with just "Issues: read and write". The token is stored only in that phone's browser (`mps_gh_token`). Set and Add delete it if GitHub rejects it (HTTP 401 or 403).

| Button | Issue title | Handled by |
| --- | --- | --- |
| Sell on IB | `SELL: DELL 100` (the quantity held) | `ib_commands.py`, VM cron every 10 min |
| Set (earmark) | `EARMARK: 21000` | `ib_commands.py` |
| Refresh now, token saved | `REFRESH` | `ib_commands.py` |
| Add to monitoring | `ADD: SYM` | `add-product.yml` on GitHub |

The public repo lets `ib_commands.py` read recent issues without logging in. It asks GitHub for the OWNER's issues only (`creator=`) and keeps paging until they run older than `MAX_AGE_H`, up to `MAX_PAGES` - a window in TIME, not a single page. It acts on an issue only when all four hold:

- the title matches the whole command pattern, so "SELL: NVDA when it hits 200" is ignored;
- the author is `btctree` with the OWNER role; anyone else is logged as REJECTED;
- the issue is less than 48 hours old;
- its number is not yet in `/root/commands_done.json`.

Commands run oldest first. EARMARK writes the number to `/root/excluded_cash`, and `earmark.py` applies the cap later. REFRESH is only marked done, because any poll with commands ends by publishing `bot_state.json` fresh from IB.

A SELL is netted against shares already on their way out. The poll reads IB's working orders once (accepted but unfilled: PendingSubmit, PreSubmitted, Submitted or ApiPending). It then reads positions once, after clearing IB's cached copy.

If either read fails, nothing is sent and a "PHONE SELL waiting" alert goes out once. The next poll tries again.

Available = shares held − full size of working sells − sells this poll already sent. The poll places a market order (sell at the best price on offer) for the smaller of the requested and available amounts. It is a DAY order, so IB cancels it if it is still unfilled when the session ends.

The issue number is saved to `commands_done.json` before the next command runs, so a crash cannot repeat a sale. Alerts are queued only after that save. A workflow that would comment on and close SELL issues, `sell-ack.yml`, is uncommitted and not part of the deployed code.

Example (made-up): you hold 100 DELL. The 23:35 run's exit, SELL 100, is PreSubmitted, meaning accepted and waiting for the open. You tap Sell, which sends `SELL: DELL 100`.

Available is 100 − 100 = 0, so nothing is sent and Telegram reports a sell already working. Had that exit been for 40 shares, the poll would sell 60.

```mermaid
flowchart TD
  A["Tap Sell on IB"] --> B["Confirm dialog"]
  B --> C["Token from phone storage"]
  C --> D["Issue: SELL: DELL 100"]
  D --> E["ib_commands.py, every 10 min"]
  E --> F{"Owner, under 48 h, new?"}
  F -- no --> G["Ignore or log REJECTED"]
  F -- yes --> H["Read working sells once"]
  H --> I["Read fresh positions once"]
  I --> J{"Shares left to sell?"}
  J -- no --> K["Mark done, queue alert"]
  J -- yes --> L["DAY market SELL at IB"]
  L --> M["Save commands_done.json"]
  M --> N["Push bot_state.json"]
  K --> N
  N --> O["Row in History tab"]
```

The tap never talks to IB itself: GitHub holds the request, and the VM's 10-minute poller checks it, nets it, places it and republishes the page's data.

### Telegram

**Every routine message comes from the VM**, using the bot token and chat id in `/root/telegram.env` (file mode 600, readable only by root). Three kinds arrive: the nightly digest, `/update` replies and alerts.

There used to be a fourth. The hourly GitHub build had a step that pushed the top 8 BUY signals through `engine/notify_telegram.py`. It had never actually sent anything, because the repo secrets did not exist; when they were added on 2026-09-22 for the liveness watchdog, its first message arrived in an older, different format beside the digest, and the owner asked for the messages as they were. **That step was removed on 2026-09-22** (commit `9efc03d`, "ci: no Telegram signals push from the hourly build"). `engine/notify_telegram.py` is still in the repo, but nothing runs it. If you are reading an older description of the system, ignore any "daily signals push" from GitHub.

One message does still come from GitHub, and only one: the **VM-liveness warning**. It is described in full under [Safety nets](#the-vm-liveness-watchdog-on-github). In short — a step at the top of every `daily.yml` run reads `data/bot_state.json`'s `updated` field, and if it is more than **3 hours** old sends exactly one message:

> VM SILENT: bot_state.json was last published 2026-09-22 04:25 UTC (5 h ago). The VM's hourly publish has stopped - check the VM, its cron, the disk and the IB session. Stops and exits may not be running.

It fires on every build while the condition lasts, so it repeats — a handful of times a day rather than hourly, because GitHub skips scheduled runs under load (the history sampled for this wiki showed 6 to 8 a day, not 24). There is no "once per outage" suppression on this one — it lives outside the VM and has nothing to remember state in. It is the only message that can reach the phone when the VM is dead, which is exactly when every other channel goes quiet.

#### The nightly digest

`daily_signal.py` runs once a day. Its crontab line is `40 23` in the VM's London-timed section: 23:40 London, which is **22:40 UTC in summer** (BST) — before the 23:35 trading run — and **23:40 UTC in winter** (since 25 Oct 2026), five minutes after it. (The module's own docstring says 23:40 UTC, which holds in winter only; see [the VM's schedule](#the-scheduled-jobs).) It is read-only: it places no orders and never imports `ib_bot.py`. It replays the bot's rules and lists what the bot would do.

It reads the book (positions, cash and NetLiq) live from IB over the Web API. If that fails it uses `/root/manual_state.json`, then `data/bot_state.json`. Exit decisions use the Pages card prices, while valuation uses Yahoo quotes that include trading before and after the session.

| Part | Contents |
| --- | --- |
| NET WORTH | Est. NetLiq (IB's NetLiq minus the earmark), positions and cash, "Since last digest", "Since launch" net of flows, unrealised P&L |
| SELL | `SELL SYM qty @ MKT` with the reason: below SMA200, trailing stop hit, or held 60+ weekdays |
| BUY | `BUY SYM shares @ LMT price`, with score and HKD size, then one line on the sizing: "sized: free cash ~HK$X / N free slot(s) = HK$Y each, cap HK$50,000 (est. - working orders not netted)" |
| DECIDED AFTER THE CLOSE | markets not judged yet, grouped by reason |
| POSITIONS | price, headroom above the stop, unrealised %, a warning mark on exits; tightest stop first |
| Notes | where the book came from, kill switch state, the market filter line (`Market filter (log only): US above (+0.3%) · HK below (-6.6%) · ...` from `data.json` `market_trend`, since the 2026-10-27 deploy - information only, the BUY list is not filtered), earmark, "exits are market-at-next-open" |
| Problems | up to 8 data failures |

Since 2026-10-26 the digest replays the bot's entry rules as they now are. It takes only BUY and BUY/HOLD rows, in the bot's order (tier, then score, then 90-day momentum since 2026-10-27; it used to take every row in file order), and never lists crypto or SGOV. A BUY line needs a free stock slot out of 15 (SGOV held is not one). The kill switch is off here too (`KILL_SWITCH`, the same flag as the bot's), and the Notes say "Kill switch: off". Size = min(free cash ÷ free slots, HK$50,000), converted to the stock's currency and rounded down to whole shares. Free cash is the cash IB reports in every currency but HKD and GBP, plus the bot's own HKD from the pocket file; a balance with no rate is left out (a problem line says so), and a candidate whose currency has no rate is reported rather than sized at 1.0. It is an estimate: the digest sees no working orders, so their cash and slots are not netted, and it does not apply the bot's one-funding-pass cut or IBKR-quote check.

Japan rounds down to 100-share lots. Hong Kong buys appear only with `HK_ENABLED` switched on, which is off in the code. The nightly digest's cron line sets it to 1. The `/update` replies are built inside `telegram_poll.py`, whose cron line does not set it, so in a reply an HK BUY shows as a Problems line, "HK entries are switched off", rather than a BUY line. That affects the report only; both trading runs do buy HK. The limit (the highest price the order may pay) is price × 1.005.

Example (made-up): 13 positions are held, so 2 slots are free, and IB reports USD 5,000, JPY 100,000 and HKD 22,000 that is the operator's. At USD/HKD 7.80 and JPY 150 per USD, free cash is 39,000 + 5,200 = HK$44,200, or HK$22,100 a slot. A US signal at $120 gets 22,100 ÷ 7.80 ÷ 120 = 23.6 shares, printed as `BUY XYZ 23 @ LMT 120.6`.

"DECIDED AFTER THE CLOSE" comes from `market_clock.py`. On a local weekday, a market cannot be judged from its open until 90 minutes after its close, because its daily bar is still moving. It is also held back when the newest build's `generated_at` (when its price download began) is earlier than that market's last close plus 90 minutes.

Example: New York closes at 16:00 EDT (20:00 UTC), so its bar settles at 21:30 UTC. At 22:40 the clock allows US decisions. But if the newest build began at 18:32Z, every US name is listed under "newest build started 18:32Z, before its close settled".

Those names get no SELL or BUY line. Held ones appear after "held:", and candidates after "buy signals:", 8 names and then "+N more".

Every dynamic value is HTML-escaped. If Telegram still refuses the formatting, the same text is sent again once as plain text. Messages longer than 3,900 characters are split at line breaks.

With V19 live, the line under the heading says that the bot sends the orders itself. (Under the old D3+E1 model it still says "Manual mode — IB gateway down", text from the August 2026 gateway outage that prints even when the book is read live.)

**Orders that are still waiting (since 20 December 2026).** The SELL and BUY lists show only what the last run sent. An order from an earlier run that had not filled yet now has its own list, "SENT EARLIER, STILL WAITING AT THE LAST CHECK". Before this, the BIL order of Friday 18 December was in Friday's message and missing from Saturday's, although the same order was still waiting for Monday's open. The list comes from the bot's last run, so in the hours after a market opens an order on it may already be filled; POSITIONS shows that. Orders the owner places by hand are not listed, because the file behind the message is public. Only the scheduled run saves `/root/daily_signal_prev.json`, the baseline for "Since last digest".

#### /update on demand

`telegram_poll.py` runs every 2 minutes. It first sends any queued alerts, then fetches messages newer than the offset saved in `/root/telegram_offset.json`. Anyone can find the bot, so messages from any chat other than `TELEGRAM_CHAT_ID` are logged and ignored.

The words `update`, `u`, `status`, `refresh` or `start`, with or without a slash, trigger a report. Several at once get a single reply. The reply is the digest report headed "UPDATE — 17 Sep 10:15 UTC", and it does not move the baseline.

For example, at 10:15 UTC on a Thursday a held `DBK.DE` sits under "Europe/Berlin session 09:00-17:30 is still open or settling (local Thu 12:15; its bar is final from 19:00)". A lock file, `/tmp/mps_tg_poll.lock`, stops two polls from overlapping.

#### Alerts

Programs that place orders never call Telegram themselves. A slow send could delay orders, and IB's error text contains HTML. Instead `alerts.py` drops a small file in `/root/alert_outbox`, and `telegram_poll.py` sends it within about 2 minutes, deleting the file only once Telegram accepts it.

| Alert begins | Raised by | When |
| --- | --- | --- |
| EXIT REFUSED by IB | `ib_bot.py` | IB refuses an exit; later runs send one short "exit still refused - attempt N" |
| the exit IB accepted … did not complete | `ib_bot.py` | an exit sent earlier is still held and had to be sent again |
| … never completed, and its condition has cleared | `ib_bot.py` | the exit rule stopped firing; the bot keeps the holding |
| Signals are stale | `ib_bot.py` | the newest build is more than 26 h old; once per UTC day |
| After-close update missing | `ib_bot.py` | a holding or BUY candidate deferred on a build from before its settled close, after the 22:40 request was due; the next run can still decide it; once per market and close, Europe being one market (since 2026-11-17). A candidate the run would skip anyway (London, or one `entry_blocked_reason` refuses) does not count |
| **… close of … is being MISSED** | `ib_bot.py` | the same, when the next run cannot decide that close; once per market and close |
| … two instruments share one IB symbol | `ib_bot.py` | a card symbol and the held position are different contracts |
| **Trading run DIED** | `ib_bot.py` | the live run raised at all; once per UTC hour |
| **Trading run SKIPPED** | `ib_bot.py` | the run could not take the run lock within 600 s; once per UTC hour, names the lock holder |
| **the signal build has no product card for it (404)** | `ib_bot.py` | a HELD position has no card, so it is unmanaged; once per symbol per UTC day |
| PHONE SELL REFUSED by IB | `ib_commands.py` | IB refused a phone sale; it is not retried |
| PHONE SELL did nothing | `ib_commands.py` | no held position matches the symbol |
| PHONE SELL not sent | `ib_commands.py` | working or same-poll sells already cover the holding |
| PHONE SELL waiting | `ib_commands.py` | working orders or positions could not be read; once per command |
| Phone command did not complete | `ib_commands.py` | the poll crashed; retried for 48 h, alerted once |
| **Phone commands are NOT being read** | `ib_commands.py` | GitHub issues or the done-list unreadable for over 30 minutes; once per outage |
| **VM SILENT** | `daily.yml` on GitHub | `data/bot_state.json` more than 3 h old — the only message that survives a dead VM |

### Where it lives in the code

| File | Role |
| --- | --- |
| `docs/index.html` | the whole dashboard: tabs, earmark card, fill matching, calendar maths and the day sheet (`dayBreakdown`), the position cards' Total and Today (`posTotal`, `posTodayOf`), phone buttons |
| `engine/build_dashboard.py` | writes `docs/data.json` and `docs/products/<sym>.json` with `generated_at` |
| `execution/publish_web.py` | hourly read-only publish of `bot_state.json` (carrying `config` and `market_filter` over), `netliq_history.json`, `day_parts.json` and `stop_history.json` |
| `engine/build_sim_lines.py`, `engine/filter_lots.py` | `docs/sim_lines.json`: the old Simulated lines (no page reads it since 21 Dec 2026) |
| `engine/growth_sims/` (`config.py`, `growth_log.py`, `run_v19_growth.py`, `run_d3e1_growth.py`) | the Growth card's three model lines, `data/growth_sim_*.json`, nightly by `growth-sims.yml` |
| `engine/market_trend.py` | `market_trend` in `data.json`: the Market filter strip and the digest's filter line |
| `data/model_headline.json` | the header's research figures and the stocks-only sentence |
| `execution/stamp_app.py` | the page's build stamp, behind the reload offer |
| `execution/day_parts.py` | the Calendar's tap-a-day breakdown |
| `execution/ib_bot.py` | `publish_state`, activity rows and statuses, exit alerts |
| `execution/ib_commands.py` | SELL, EARMARK and REFRESH issues |
| `execution/earmark.py` | marker, pocket and exclusion cap |
| `execution/daily_signal.py` | the nightly digest and the shared report builder |
| `execution/telegram_poll.py` | `/update` replies and alert delivery |
| `execution/alerts.py` | the alert outbox |
| `execution/post_close_build.py` | the 22:40 UTC request for a post-close signals build (`data/post_close_build.json`) |
| `execution/market_clock.py` | market hours table and the 90-minute settle rule |
| `execution/ib_web.py` | live IB reads and account-id redaction |
| `execution/stop_history.py`, `execution/backfill_stop_history.py` | the published cut-loss history the holding and disposal charts draw |
| `.github/workflows/daily.yml`, `add-product.yml` | hourly signal build (with the SEC step for E1, secret `SEC_USER_AGENT`, and the old Simulated-lines build, unread since 21 Dec 2026), VM-liveness message, one-tap adds |
| `.github/workflows/growth-sims.yml` | the Growth card's three model lines, nightly, add-only (since 21 Dec 2026) |
| `engine/notify_telegram.py` | the removed CI signals push — present in the repo, run by nothing |

## Platform part 1: GitHub

GitHub is the system's shared filing cabinet, signal factory, website host and phone-to-bot mailbox, all in one public repository. Every program lives there, and the Oracle VM takes its code from it.

### Git and GitHub in plain words

Git is a tool that records snapshots of a folder over time. Each snapshot is a commit (a saved change with a message, author and time). The folder plus its whole history is a repository, or repo.

A branch is a parallel line of commits, used to work on a change without touching the main line, `main`. Merging joins a branch back into `main`. Pushing uploads new commits to the shared copy; pulling downloads them.

GitHub is a website that hosts that shared copy, here `github.com/btctree/multi-product-signals`. The repo is public, so anyone can read it. The system also uses three GitHub extras: Actions, Pages and Issues.

### What is in the repo

| Path | What it holds | Written by |
| --- | --- | --- |
| `engine/` | Signal factory: price download, indicators, the D3+E1 model, the SEC earnings step, market trend, simulated lines, dashboard builder | Operator |
| `execution/` | Trading bot, phone-command poller, publishers, Telegram tools, tests | Operator |
| `execution/adopt.json` | Holdings the owner bought by hand in IB and handed to the bot to manage (MSFT since 2026-10-23) | Operator |
| `execution/vm_ops/` | VM shell scripts, plus `crontab.reference` and `monday_catchup.sh`: the live text read on 2026-10-27 (refresh them after any change on the VM) | Operator |
| `docs/` | Dashboard page `index.html`, icons, app manifest | Operator |
| `docs/data.json`, `docs/products/`, `docs/sim_lines.json` | Built signal files, and the Growth card's simulated lines | Actions; never committed |
| `data/universe.json`, `company_names.json`, `backtest_trades.json` | Watch list (993 symbols on 17 Sep 2026, 992 on 27 Oct), names, backtest trades | Actions, daily |
| `data/bot_state.json`, `netliq_history.json`, `day_parts.json`, `stop_history.json`, `fills_ledger.jsonl`, `tax_report.json`, `dividends_ledger.jsonl` | Live positions, cash, NetLiq series, day breakdowns, cut-loss history, fills, tax | VM |
| `data/model_headline.json`, `exit_timing_test.json`, `revalidation.json` | Research results; the header reads the first, with the second as its fallback | Operator, by hand |
| `data/sec_cik.json`, `hk_board_lots.json` | SEC company numbers for the E1 step; HKEX board lots | Operator |
| `data/filter_backfill.json` | The market filter's verdict on every bot BUY before it went live (`first_live` 2026-10-27 21:00 UTC) | Operator, by hand (`engine/build_filter_backfill.py`) |
| `data/prices/`, `data/sec/` | 10 years of daily prices as CSV; SEC earnings facts for the day's US dips | Rebuilt each run; never committed |
| `.github/workflows/` | `daily.yml`, `add-product.yml` | Operator |

NetLiq (net liquidation value) is what the account would be worth if everything were sold now. The `.gitignore` file lists what git must never store: built dashboard data (`docs/data.json`, `docs/products/`, `docs/sim_lines.json`), the SEC facts in `data/sec/`, `execution/state.json`, `IB KEY/`, `oauth_keys/`, `*.pem` and chat backups. The top-level `README.md` describes a superseded strategy and says so in its own banner.

### GitHub Actions: the signal factory

GitHub Actions lends short-lived Linux computers, called runners, that run scripts when something happens. The instructions are a workflow, written in YAML (an indented settings format). The main one, `daily.yml`, is named "Signals + dashboard (hourly)".

| Trigger | Setting | Meaning |
| --- | --- | --- |
| Hourly schedule | `cron: "5 * * * *"` | Minute 5 of every hour, UTC |
| Daily schedule | `cron: "20 0 * * *"` | 00:20 UTC; adds the universe refresh |
| Manual | `workflow_dispatch` | Run button on GitHub; treated as daily |
| Push | `branches: [main]` | Every new commit on `main` rebuilds and redeploys |

A cron string has five fields: minute, hour, day of month, month, weekday; `*` means "every". A run counts as daily when `github.event.schedule == '20 0 * * *'` or it was started by hand. That test still works when GitHub starts the job late.

#### Two jobs, and why the build one cannot push

Since 2026-09-22 the workflow is split into two jobs, and the split is a safety measure, not tidiness.

The workflow's top-level permission is `contents: read`. The **build-deploy** job holds `contents: read`, `pages: write` and `id-token: write` — it may read the repo and publish the website, and nothing else. It also checks out with `persist-credentials: false`, so no git credential is left lying on the runner.

The reasoning, written into the file: that job runs third-party PyPI code (yfinance and everything it pulls in) and builds the `data.json` the bot trades on, and whatever lands on `main` is what the VM runs an hour later. A token that could push would join those two facts together.

The one thing that does need to be written — the daily commit of the universe and name cache — happens in a separate **persist** job that installs nothing and runs no repo Python. It is the only job with `contents: write`. The build job hands it the three files as an uploaded artifact; the persist job downloads them **outside** the checkout, copies in only those three names, and only when each parses as valid JSON, then commits.

`concurrency: group: signals` with `cancel-in-progress: true` lets a new run cancel an older one still running. Both jobs run on `ubuntu-latest`; build-deploy runs in the `github-pages` environment.

The steps, in order:

1. `actions/checkout@v4` copies the repo onto the runner, with `persist-credentials: false`.
2. **VM liveness** — before anything that can fail and before any `pip install`, a short standard-library Python script checks how old `data/bot_state.json` is and messages Telegram if it is over 3 hours. `continue-on-error`, 2-minute timeout; it can never fail the build. (See [Safety nets](#the-vm-liveness-watchdog-on-github).)
3. `actions/setup-python@v5` installs Python 3.12, with `cache: pip` keyed on `requirements-ci.txt`.
4. `pip install --require-hashes -r requirements-ci.txt` — the pinned, hashed lock (below), **not** `requirements.txt`.
5. `python data_fetch.py` downloads daily prices from Yahoo Finance, 80 symbols per batch, one trading calendar per batch.
6. Daily only: `update_universe()` refreshes the watch list, `data_fetch.py` runs again for new names, and `export_backtest_trades.py` runs. A failed refresh warns and keeps the old list.
7. **SEC earnings facts (E1)**, since 2026-10-26. `python sec_fetch.py` fetches SEC EDGAR earnings-per-share facts for that hour's US dip BUYs only (about 3 a day) into the git-ignored `data/sec/`. It is `continue-on-error` with a 3-minute timeout, and the script always exits 0. If it fails, or the repo secret `SEC_USER_AGENT` is unset, no request is made and every US dip is kept - the plain E rule.
8. `python build_dashboard.py --names` writes `docs/data.json` (header figures, the `model` report, `market_trend`) and one card per symbol in `docs/products/`.
9. Daily only: upload `universe.json`, `company_names.json` and `backtest_trades.json` as the artifact `daily-data`, retained 1 day. Its artifact id is the job output the persist job keys on.
10. **Simulated lines (display only)**, since 2026-10-26. `python build_sim_lines.py` writes `docs/sim_lines.json`, the Sim lines on the Growth card (no page reads it since 21 Dec 2026: the Growth card's Sim lines were taken off; it can be retired). `continue-on-error`, 3-minute timeout; the bot and the digest never read it.
11. `configure-pages@v5`, `upload-pages-artifact@v3` (path `docs`) and `deploy-pages@v4` publish the website.
12. **persist job**, daily runs only: checkout, download the artifact, copy in the three files if each is valid JSON, then `git add`, commit as `daily: universe + name cache [skip ci]`, `git pull --rebase origin main`, push.

There is no Telegram signals step any more; it was removed on 2026-09-22 (see the Telegram section).

The persist job's condition is `!cancelled() && (daily cron || manual) && handoff != ''`. That keeps the old ordering's behaviour: the files used to be committed *before* the Pages deploy, so a failed deploy still let them through, while a build that failed before the hand-over produces no artifact and skips the job entirely.

The refresh only grows the list; a symbol leaves only after 5 daily checks in a row find very low trading volume. It reads `data/bot_state.json`, pushed by the VM, so a live holding is never removed. The pull before the push in step 12 is needed because the VM pushes every hour, so the runner's copy is usually behind.

Every card and `data.json` carry `generated_at`, the UTC time the price download started, like `2026-09-17T04:56:24Z`. The bot decides a market only on a build that started after that market's close plus 90 minutes (`market_clock.py`).

#### The hashed dependency lock

The build used to install whatever `yfinance`, `pandas` or `numpy` release PyPI served that hour, in the same job that builds the file the bot trades on. A bad or hijacked release would have reached the account through the signals.

`requirements-ci.txt` closes that. Every package is pinned with `==` and carries **every** sha256 PyPI lists for that exact version — all platforms, so whichever wheel pip picks still matches — and CI installs it with `--require-hashes`. A new or re-uploaded release cannot reach the build without a commit to that file, and a file whose hash does not match stops the install before any of it runs. It holds 23 pinned packages: the full set the runner resolved from `requirements.txt` on 2026-09-21, resolved for Python 3.12 on Linux only. `add-product.yml` installs from the same lock, the same way.

`requirements.txt` stays as it was, a three-line human-readable list of floors (`yfinance>=0.2.40`, `pandas>=2.0`, `numpy>=1.24`), and it is what the desktop and the VM's python3.11 test export install. **The two files can drift**, and only the lock affects CI: after changing `requirements.txt`, regenerate the lock — its own header says how — or the build keeps running the old pins.

### "Hourly" in practice

GitHub does not promise to start scheduled jobs on time. Its run history for 5 to 16 September 2026 shows 6 to 8 scheduled runs a day, not 24. Runs took 2 to 11 minutes, about 3 typically.

From 10 to 17 September the daily-refresh commits landed between 04:44 and 05:10 UTC, about four and a half hours after 00:20. `market_clock.py` notes that on 12 of 14 weekdays from 28 Aug to 14 Sep, the 09:00 UTC run saw a build from about 04:45. That is why the bot checks `generated_at` instead of trusting the schedule.

From 1 to 11 November 2026 only 3 of 11 nights had a build that started between the US settle (22:30 UTC) and the 23:35 run. Since 2026-11-17 the VM requests that build itself with a push at 22:40 UTC ([The 22:40 post-close build](#the-2240-post-close-build)).

### GitHub Pages: the website

GitHub Pages hosts static websites (plain files, no server program) free for public repos. The last three steps upload the built `docs/` folder as an artifact, a bundle of files, and publish it at `https://btctree.github.io/multi-product-signals/`.

Because `docs/data.json` and `docs/products/` are git-ignored, hourly price churn never bloats the history. The dashboard, `ib_bot.py` (`SIGNALS_URL`) and the Telegram digest (`daily_signal.py`) all read signals from that address. Card file names swap dots for underscores, so `0700.HK` becomes `products/0700_HK.json`.

Live account data takes another road. The dashboard reads `bot_state.json`, `netliq_history.json`, `day_parts.json`, `stop_history.json`, `tax_report.json`, `fills_ledger.jsonl`, `dividends_ledger.jsonl` and `execution/adopt.json` straight from `raw.githubusercontent.com`, the raw-file address of `main`. A VM push therefore reaches the phone without any Pages rebuild. Only the signal files and `sim_lines.json` (the Growth card's simulated lines) come from Pages, rebuilt every hour.

### Bot state commits and "\[skip ci\]"

The VM keeps a clone (full local copy) of the repo at `/root/multi-product-signals`. After writing its files it runs `git add`, `git commit` and `git push` as author `ib-bot`.

| Writer | Commit message | Files |
| --- | --- | --- |
| `publish_web.py`, hourly at :25 | `bot: state update (web api) [skip ci]` | `bot_state.json`, `netliq_history.json`, `day_parts.json`, `stop_history.json` |
| `ib_bot.py` `publish_state()`, after trading runs and phone commands | `bot: state update [skip ci]` | Those, plus fills, tax and dividend ledgers |
| `daily.yml` **persist job**, author `signals-bot` | `daily: universe + name cache [skip ci]` | `universe.json`, `company_names.json`, `backtest_trades.json` |
| `post_close_build.py`, 22:40 UTC Monday to Friday (since 2026-11-17; its cron line was installed that day at 08:59 UTC) | `signals: post-close build request for <date>` - **no** `[skip ci]`, on purpose: this push is what starts the post-close build | `post_close_build.json` only |

Both VM publishers push through `execution/gitpush.py` `push_with_retry()` rather than a bare `git push`. A push refused because origin moved in between — the operator deploying, the daily universe commit — is replayed onto origin with `git pull --rebase --autostash origin main` and pushed again, up to 3 pushes. Before 2026-09-22 that refusal was silent and the next `:25` `git reset --hard` threw the commit away, taking the run's whole activity record with it. Full description in [Safety nets](#publishers-retry-a-refused-push).

`[skip ci]` in a commit message tells GitHub not to start push-triggered workflows. Without it, each of the 217 `ib-bot` commits between 10 and 17 September would have started a rebuild. GitHub reads it from the newest commit of a push, which is why the 22:40 request, alone at the top of its push, starts a build. A `--dry` run writes nothing, so it never commits or pushes.

Being public is why account-id redaction exists. `ib_web.scrub()` replaces the IBKR account number with `U***` in every activity row. Nine rows from 1 to 3 September had leaked it; each rewrite cleans them, but git history keeps old copies.

### Issues as a phone command channel

An issue is a numbered post on a repo, normally a bug report. Here each dashboard button creates one through GitHub's API (its interface for programs), and the title is the command.

| Title | Dashboard control | Handled by | Effect |
| --- | --- | --- | --- |
| `SELL: SYM` or `SELL: SYM QTY` | Sell button | `ib_commands.py` on the VM | Market sell, capped at shares held minus sells already working |
| `REFRESH` | Pull-to-refresh | `ib_commands.py` | Republishes live account state |
| `EARMARK: AMOUNT` | Earmark card | `ib_commands.py` | Sets the HKD amount excluded from NetLiq; `0` clears it |
| `ADD: SYM` | Add button | `add-product.yml` on Actions | Adds a symbol to the watch list |

`ib_commands.py` runs every 10 minutes and reads recent issues without logging in. The title must match its pattern exactly. The author must be `btctree` with GitHub's `OWNER` label, and the issue must be under 48 hours old (`MAX_AGE_H`).

**Why it pages rather than reading one batch.** The dashboard's refresh used to open a `REFRESH` issue every single time, so the repo's last 100 owner issues were all `REFRESH` - 38 of them inside one rolling 48-hour window. Reading a single 30-item page meant a SELL held pending (the order book unreadable, positions not flushable) could be pushed off that page by the owner's own refreshes and then never fetched: never executed, never aged out, never recorded, and never alerted, because the alerts only fire for commands that are IN the fetch. The poll looked healthy throughout. Two changes close it - the fetch is bounded by `MAX_AGE_H` instead of a page size, and the dashboard no longer opens a request the VM cannot act on yet (it reads commands every 10 minutes, so a second ask inside that window is noise).

Commands run oldest first, and handled issue numbers go into `/root/commands_done.json`. Nothing closes these issues, so they pile up: GitHub counted 593 open on 17 September. A local `sell-ack.yml` would close SELL issues, but it was never committed, so GitHub never runs it.

Worked example, with made-up numbers: at 07:52 UTC the operator taps Sell for 40 DELL, creating issue #612 `SELL: DELL 40`. At 08:00 the poller finds 60 DELL held and a 25-share SELL still working (sent, not yet filled) from 23:35.

It sends a market SELL (at the best available price) of min(40, 60 - 25) = 35. It then records #612 as done and pushes `bot: state update [skip ci]`. `add-product.yml` also woke for #612 and was skipped.

`add-product.yml` starts on every new issue but is skipped unless the title starts `ADD:` and the author is the repo owner. When it does run, it:

- refuses with a comment if more than 20 `ADD:` issues were opened today, this one included;
- checks the symbol against `[A-Z0-9^=.\-]{1,15}` and needs 20+ days of Yahoo prices in 6 months;
- appends it to `data/universe.json`, commits `add product on request (#N)` and pushes;
- comments "Processed" and closes the issue.

That push uses the run's built-in token, and GitHub does not start workflows from such pushes. Run history agrees: the 18 August add at 03:14 UTC waited for the 03:53 scheduled build. So the comment's "within a few minutes" can be an hour or more.

### Secrets

A secret is a password-like value kept out of the code. Only names appear here.

| Name | Stored in | Used for |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | GitHub repo Actions secrets | **The VM-liveness message only.** Added 2026-09-22 (the multi-product bot's own token) and tested. They are read by the liveness step of `daily.yml`; when they are absent it prints "secrets not set - warning only" and the build carries on |
| `SEC_USER_AGENT` | GitHub repo Actions secrets | The name and contact address SEC EDGAR asks every client to send. Read only by the E1 step of `daily.yml` (`engine/sec_fetch.py`, since 2026-10-26). A secret rather than a variable because the repo, and so its build logs, are public; GitHub masks it there. When it is unset no SEC request is made, every US dip is kept, and the build log warns |
| `GITHUB_TOKEN` (`github.token`) | Made by GitHub for each run | Checkout and issue comments everywhere; the daily push **only** in the persist job, which is the one job granted `contents: write`. The build job's copy is read-only |
| `mps_gh_token` | Phone browser storage (`localStorage`) only | Fine-grained token (a key limited to chosen repos and rights), set up for Issues read/write on this repo only |
| `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` | `/root/telegram.env` on the VM | Digest, `/update` and alerts. Note the different name from the GitHub secret |
| IBKR OAuth files | `/root/oauth/` on the VM | Key-based login to the IBKR Web API |
| The operator's own GitHub token | The laptop's git credential store | Pushing to `main`. It needs the **`workflow` scope** to push anything under `.github/workflows/`; that scope was added 2026-09-22 |

If GitHub rejects the phone token (401 or 403), the earmark and add controls delete it so it can be re-entered. The credential the VM uses to push is not in the repo, so its type is unknown here.

### How a code change reaches production

```mermaid
flowchart TD
  A[Edit on desktop] --> B[Commit on a fix branch]
  B --> C[Board review]
  C --> D[Merge into integration]
  D --> E[Merge into main]
  E --> F[git push]
  F --> G[Push build: daily.yml]
  G --> H[Pages gets new signals]
  F --> I[VM :25 hard reset]
  I --> J[Cron runs new code]
  J --> K[Board review after deploy]
```

Pushing to `main` is deploying: GitHub rebuilds the website from the push, and the VM runs the same commit after its next hourly reset.

The "board" is a panel of AI review agents that checks every change before merging and again once it is live. Commit `dc1e520` shows the path: fix branches such as `fix/eu-tick-bands` merged into `integration/review-2026-09-17`, then into `main`.

It was pushed at about 09:57 UTC on 17 September, and its push build ran from 09:57 to 10:03. The 10:25 reset then put it on the VM, ahead of the 23:35 trading run.

The October 2026 releases took a shorter path. A release branch (`release/2026-10-26`, then `release/2026-10-28`) collected the reviewed work, merged `origin/main` into itself to pick up the VM's state commits, and was pushed to `main` as a fast-forward. The first went live on 26 October at about 10:51 UTC (`0d96763d`), the second on 27 October at about 20:49 UTC (`63feabac`). On their merges (`0d96763d`, and `b6145324` just under `63feabac`) the FIRST parent is the release side, not the old `main` - see the revert warning in [Deploying a code change](#deploying-a-code-change).

`git reset --hard origin/main` makes every tracked file match GitHub exactly and throws away unpushed local edits. Git-ignored files such as `execution/state.json` survive. `earmark.py` records the cost: fills-ledger rows the VM failed to push are wiped by that reset.

The live crontab (the VM's schedule table) is in the repo as `execution/vm_ops/crontab.reference`, the text read from the VM on 2026-10-27. Its header says to refresh it after any change on the VM, and to dump the real one with `sudo crontab -l` again before any edit or rebuild.

### Where it lives in the code

| File | Role |
| --- | --- |
| `.github/workflows/daily.yml` | Build, VM-liveness check, daily refresh, Pages deploy, separate persist job |
| `requirements-ci.txt` | The pinned, hashed lock CI installs; its header says how to bump it |
| `.github/workflows/add-product.yml` | `ADD:` issues |
| `engine/data_fetch.py`, `engine/universe.py`, `engine/build_dashboard.py` | Steps the build runs |
| `engine/sec_fetch.py` | The E1 SEC earnings step (`SEC_USER_AGENT`) |
| `engine/build_sim_lines.py` | The display-only Sim lines step, writing `docs/sim_lines.json` (unread since 21 Dec 2026) |
| `.github/workflows/growth-sims.yml` | The Growth card's model lines, nightly, add-only |
| `execution/ib_commands.py` | `SELL`, `REFRESH`, `EARMARK` poller |
| `execution/publish_web.py`, `execution/ib_bot.py` (`publish_state`), `execution/gitpush.py` | VM state commits and the rebase-and-retry push |
| `execution/ib_web.py` (`scrub`) | Account-id redaction |
| `docs/index.html` (`sendSell`, `setEarmark`, `requestAddAuto`, `getGHToken`) | Issue creation on the phone |
| `.gitignore` | What never enters the repo |

## Platform part 2: the Oracle VM

All the live trading programs run on one small rented Linux computer in Oracle's cloud, and a timer called cron starts them. Your laptop can stay off. New code arrives from GitHub every hour, and a set of files on that computer holds the bot's memory from one run to the next.

### What a VM is

A VM (virtual machine) is a slice of a large data-centre server that acts like a computer of its own. You rent it, log in over the internet, and it runs day and night. `oracle_launch.sh` created this one as `multi-product-bot`, on Oracle's "Always Free" shape `VM.Standard.E2.1.Micro`: x86, 1 GB of memory, Oracle Linux 9.

Memory is the tight spot. `setup_vm.sh` notes that only about 500 MB is usable, so on machines under 1,500 MB it adds a 4 GB swap file (disk space used as spare memory). It also turns off the crash-dump reserve and the Oracle Cloud Agent, which it says uses about 150 MB.

Every job runs as `root`, the Linux administrator account. That is why the bot's private files live in `/root`. It is also why you need `sudo` (run as administrator) to read them.

### What cron is

Cron is the Linux service that starts programs at set times. Each line of its table (the crontab) has five time fields, then a command. `25 * * * *` means minute 25 of every hour, `*/10 * * * *` means every 10 minutes, and `40 23 * * *` means 23:40 every day.

Crucially, **cron runs those fields in whatever timezone the crontab says**. A line `CRON_TZ=Europe/London` at the top of the file makes every line below it London time, and London time moves twice a year. That is not a detail on this VM: it is the single most important thing to know about its schedule.

### The clock change on 25 October 2026: fixed

> **The root crontab on this VM sets `CRON_TZ=Europe/London`, so its times are LONDON times, not UTC.** Confirmed from Oracle Cloud Shell on 2026-09-22.

Until 2026-09-25 the trading run's line was `35 0 * * *` in that London section — 00:35 London, which was **23:35 UTC** while British Summer Time (UTC+1) lasted. That line is history: the fix below replaced it.

**When UK clocks went back on Sunday 25 October 2026, London time became UTC, and that line would have fired at 00:35 UTC.** That is 09:35 in Tokyo, **inside the Japanese trading session**. `market_clock.py` refuses to decide a market while its session is open, so on weekdays every `.T` holding would simply have been deferred: no exit, no stop ratchet, no entry for Japan on the evening run. Hong Kong opens at 01:30 UTC, so it would still have been judged, but the margin would have shrunk from two hours to under an hour.

**Fixed on 2026-09-25.** The trading line alone is now bracketed in a UTC section of the crontab, so it lands at 23:35 UTC all year:

```
CRON_TZ=UTC
35 23 * * * cd /root/multi-product-signals && git fetch origin main -q && ... ib_bot.py
CRON_TZ=Europe/London
```

Nothing else moved: the hourly publish, the 10-minute command poller, the digest and the catch-up runs keep the London times they had. The old crontab was backed up to `~/ct.bak` in Cloud Shell before the change, and the installed file was read back and compared against the intended one.

The shift did apply, on 25 October 2026, to every line still on London time: the digest at `40 23` London moved from 22:40 UTC to 23:40 UTC, and the catch-up lines at `0 10` and `0 12` London (daily, despite the script's name) from 09:00 and 11:00 UTC to 10:00 and 12:00 UTC. They move back an hour when British Summer Time returns (28 March 2027).

### The scheduled jobs

The live root crontab, as read from the VM on 2026-10-27, is in `execution/vm_ops/crontab.reference`, and the catch-up script beside it in `execution/vm_ops/monday_catchup.sh` (refresh both after any change on the VM). This table is drawn from them and from what each program's own code says about itself. Commands run in `/root/multi-product-signals/execution`.

| Job | Crontab line | UTC in summer (BST) | UTC in winter (since 25 Oct 2026) | Pulls new code first? | Python | What it does |
| --- | --- | --- | --- | --- | --- | --- |
| Trading run | `35 23 * * *` (**UTC**, pinned 2026-09-25) | **23:35** | **23:35 — unchanged** | **Yes** — its own `git fetch`, then `git reset --hard origin/main`, then `ib_bot.py` | `python3.11` | Reads signals from GitHub Pages, sells exits, buys entries, saves `state.json`, publishes dashboard state. Log: `/root/bot.log` |
| Deploy and publish | `25 * * * *` | every hour at :25 | unchanged | **Yes** — `git fetch`, then `git reset --hard origin/main` | `/usr/bin/python3` (3.9) | Installs the newest code, then `publish_web.py` reads the account and pushes `bot_state.json`, `netliq_history.json`, `day_parts.json`, `stop_history.json` |
| Catch-up run | `0 10 * * *` and `0 12 * * *` (London), via `/root/monday_catchup.sh` | 09:00 and 11:00 | **10:00 and 12:00** | **No** | `python3.11` | The second trading run. The script's name is historical: the crontab runs it EVERY day, and it exits at once if `/root/ran_<UTC date>` already exists, so the 12:00 line is only a retry for a 10:00 run that failed. The 23:35 run marks the UTC date of its own evening, so the morning's catch-up normally runs. The marker is dated when the 23:35 run ENDS: a run that ends after 00:00 UTC marks the next day, and that morning's catch-up exits at once. It runs with `IB_BACKEND=web` and does not wait for port 4001 (the repo copy in `execution/vm_ops/` is the live text read on 2026-10-27). Its environment had no `HK_ENABLED=1` at the 2026-10-27 10:00 run, so that run could place no new HK buys. The owner added `export HK_ENABLED=1` to `/root/monday_catchup.sh` on 2026-10-27 at 20:51 UTC (line 8, checked with `bash -n`; the old script is kept as `/root/monday_catchup.sh.bak`), so from the 2026-10-28 10:00 run both trading paths carry it |
| Phone commands | `*/10 * * * *` | every 10 min | unchanged | No | `python3.11` (it imports `ib_bot`) | Reads GitHub issues titled `SELL:`, `EARMARK:` or `REFRESH` from owner `btctree`, under 48 h old, then acts and republishes |
| Digest | `40 23 * * *` (London) | 22:40 | **23:40** | No | `/usr/bin/python3` (3.9) | Sends the Telegram digest and moves the P&L baseline. Its line also sets `HK_ENABLED=1`, so the digest's BUY list includes Hong Kong |
| Telegram poll | every 2 min | every 2 min | unchanged | No | `/usr/bin/python3` (3.9) | Sends queued alerts first, then answers `/update` from the owner's chat only. Its line sets no `HK_ENABLED`, so an `/update` reply lists an HK BUY as "HK entries are switched off" |
| Post-close build request (ADDED 2026-11-17, owner's approval; installed on the VM that day at 08:59 UTC, and it has run every weekday since) | `40 22 * * 1-5` (**UTC**, its own `CRON_TZ=UTC` bracket at the end) | 22:40, Mon-Fri | 22:40, Mon-Fri | Not as a deploy: it fetches to check for today's request, and a refused push replays the request onto `origin/main` (`pull --rebase`), which brings newer code into the checkout, as for the other publishers | `/usr/bin/python3` (3.9) | `post_close_build.py` pushes `data/post_close_build.json` without `[skip ci]`, so GitHub builds signals after every market has settled. Log: `/root/post_close.log`. See [The 22:40 post-close build](#the-2240-post-close-build) |

**Only the `:25` line and the 23:35 trading line pull code.** The 23:35 line runs its own `git fetch` and `git reset --hard origin/main` just before `ib_bot.py`; everything else runs whatever is in the checkout at the time. That is why a deploy reaches the VM at the next `:25` and not before — and it is why the morning catch-up run on a deploy day can still be running yesterday's code: `monday_catchup.sh` does no `git fetch` at all. It happened on 2026-09-22.

**The digest's time, stated plainly.** The digest's line is `40 23` in the London section: 23:40 London, which is **22:40 UTC in summer** (BST) — *before* the 23:35 trading run, not after it — and **23:40 UTC in winter**, five minutes after it. `execution/daily_signal.py`'s own docstring says "cron, 23:40 UTC", which is right in winter only: it was written before the `CRON_TZ` line was found. The crontab is the thing that actually starts the program. Either way the digest is read-only and replays the same rules, so its SELL and BUY lists are still the right ones to check against History the next morning — just understand that in summer you are reading what the run is *about* to do rather than what it just did.

```mermaid
flowchart LR
  GH["GitHub repo, main"] -->|":25 git reset --hard"| CO["VM code checkout"]
  PAGES["GitHub Pages signals"] --> BOT["ib_bot.py 23:35 UTC and 10:00 London"]
  CO --> BOT
  BOT -->|"OAuth"| IB["IBKR Web API"]
  BOT --> FILES["/root state files"]
  BOT --> OUT["/root/alert_outbox"]
  OUT --> POLL["telegram_poll.py, 2 min"]
  POLL --> TG["Telegram on phone"]
  DIG["daily_signal.py 23:40 London"] --> TG
  ISS["GitHub issues from phone"] --> CMD["ib_commands.py, 10 min"]
  CMD -->|"OAuth"| IB
  IB -->|"OAuth reads"| PUB["publish_web.py :25"]
  PUB -->|"git push"| GH
```

Code comes down from GitHub every hour, the bot and the phone poller trade over OAuth, and results go out by Telegram and git push.

Why two trading runs: `market_clock.py` decides a market only once its close is 90 minutes past, and only on a signal build that started after that. At 23:35 UTC the US, Europe, Japan and Hong Kong can all be decided. At the catch-up run (10:00 London) the US and Japan can and Europe cannot. Hong Kong in practice waits for the evening run. At 09:00 UTC in summer the clock holds it back; at 10:00 UTC in winter the clock allows it, but the build in hand normally started at about 09:05, before its 09:40 UTC settle - the hourly build is scheduled at :05, so only a build GitHub ran 35 or more minutes late lets the catch-up decide Hong Kong. The 12:00 London retry, which runs only when the 10:00 run failed, is past the settle on any build. Those are the only times `HK_ENABLED=1` on the catch-up matters; it has been set there since 2026-10-27 20:51 UTC.

Two Python versions exist on purpose. The digest and the poller run on the system's Python 3.9, which has no broker library. So `market_clock.py` and `alerts.py`, which they import, use only the standard library and 3.9 syntax.

Five things to know before touching the schedule:

- **The repo copies.** `execution/vm_ops/crontab.reference` and `execution/vm_ops/monday_catchup.sh` hold the live text read from the VM on 2026-10-27 (Cloud Shell: `ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo crontab -l'`), each under a header saying how to read it. The script copy also carries `export HK_ENABLED=1` in a block marked APPLIED: the owner added that line on the VM at 20:51 UTC the same day, after the reading (line 8, checked with `bash -n`, the old script kept as `/root/monday_catchup.sh.bak`). `execution/setup_vm.sh` is still stale (IB Gateway era) and points to them. Read the live ones again before any edit or rebuild.
- **`IB_BACKEND=web` is required.** `broker.py` defaults to `socket`, the dead IB Gateway connection.
- **Rollback switches are environment variables** (settings passed on the command line). The README warns they must be added to every line that runs `ib_bot.py`. The same goes for `HK_ENABLED=1`: both trading paths, the 23:35 line and the catch-up script, should carry it. The published `config` shows which environment each run had: each live run overwrites it, and its `at` names the run. The 2026-10-26 23:35 run showed `HK_ENABLED` "1" under `env`; the 2026-10-27 10:00 catch-up showed `hk_enabled` false and no `HK_ENABLED`, so it could place no new HK buys. The owner added `export HK_ENABLED=1` to the catch-up script at 20:51 UTC on 2026-10-27. The 2026-10-28 10:00 catch-up was the first catch-up to publish `hk_enabled` true.
- **The clock change was handled for the trading run on 2026-09-25.** The crontab carries `CRON_TZ=Europe/London`, and the trading line was then `35 0 * * *`, which would have fired at **00:35 UTC from 25 October 2026**, inside the Tokyo session. It is now `35 23 * * *` inside a `CRON_TZ=UTC` bracket (see above). Every other line kept London time and moved an hour later in UTC on 25 October.
- **Weekends.** Both runs are daily. The crontab read on 2026-10-27 (now `execution/vm_ops/crontab.reference`) has `monday_catchup.sh` on two *daily* lines despite its name, as the 2026-09-22 reading had; and since the 23:35 run marks only its own UTC date, the catch-up normally runs every morning as a second trading run. The marker is dated when the 23:35 run ENDS, so a run that ends after 00:00 UTC marks the next day, and that morning's catch-up exits at once.
- **Only `:25` and the 23:35 line pull code.** If you deploy and then wonder why the next run behaved like the old version, check whether that run's cron line does a `git fetch` first. The catch-up's does not.

### Leftovers from the IB Gateway era

Until August 2026 the bot reached IBKR through IB Gateway, a desktop program kept logged in on the VM. IBKR made passkey 2FA (approving each login on your phone) compulsory on 2026-08-24. Gateway cannot complete that login unattended, so the bot moved to OAuth, and these scripts lost their purpose.

| Script | Reference schedule | What it did |
| --- | --- | --- |
| `ensure_gateway.sh` | every 15 min | Restarted Gateway if port 4001 was down, but never 23:30-07:00 London |
| `weekly_reauth.sh` | Mon 08:25 London | Forced a fresh login so the 2FA push came at a sensible hour |
| `reauth_check.sh` | daily 08:30 and 09:30, Mon 11:00 London | Called `sunday_reauth.sh` for a new push if still logged out |
| `monday_catchup.sh` | 10:00 and 12:00 London, daily despite the name | Runs `ib_bot.py` if today's `/root/ran_<UTC date>` marker is missing |

The schedules are the live crontab's (read 2026-10-27), which still starts the first three. `monday_catchup.sh` is no leftover: it is still the catch-up trading run, with `IB_BACKEND=web` and no wait for port 4001, and the repo copy is now its live text. `setup_vm.sh` and `oracle_launch.sh` are also from that era: they install a paper Gateway on port 4002, schedule a `--dry` run and never install `ibind`. Rebuilding from them would not give you today's VM.

### Files the bot keeps under /root

JSON is a plain-text data format. A `.jsonl` file holds one JSON record per line. "Mode 600" means only root can read or write the file.

| Path | Written by | Purpose |
| --- | --- | --- |
| `/root/multi-product-signals/` | git, at the hourly reset | The code, plus tracked data files the dashboard reads |
| `.../execution/state.json` | `ib_bot.py` live runs, also when a run aborts | The bot's memory. `pos` holds each holding's high-water mark `hw`, trailing `stop`, `entry` and `entry_date`. `map` links IBKR tickers to Yahoo symbols. `_market_filter_skips` keeps the last 50 BUYs the shadow market filter would have skipped. `_unpublished_activity` carries the orders of a run that died until the next live run publishes them. `_peak_netliq` and `_kill_peak_since` belong to the kill switch: while it is off (since 2026-10-26) the peak is not refreshed and `_kill_peak_since` does nothing |
| `/root/excluded_cash` | Phone `EARMARK:` command, or by hand | One HKD figure: cash passing through, not trading capital. Set the day the month-end GBP deposit becomes HKD; clear it once the money leaves |
| `/root/earmark_anchor` | A live run that finds HKD cash under 1 | The UTC minute from which the bot's own HKD "pocket" is counted |
| `/root/earmark_pocket.json` | End of each live run | `p` (bot's own HKD), `pending` (HKD owed to working HK buys), `confirmed`, `anchor`, `at`. Other programs trust it for 36 h |
| `/root/earmark_execs.jsonl` | Live runs | Copy of every execution (fill) IBKR returned, kept 8 days |
| `/root/earmark_covered` | Live runs | Time of the last complete executions read. An anchor older than 6 days is trusted only while this is fresh |
| `/root/orders_ledger.jsonl` | `ib_orders.py` | Append-only log of order events (`submit`, `submitted`, `declined`) with the `mps-` order id |
| `/root/conid_cache.json` | `ib_orders.py`, never on `--dry` | Symbol and venue mapped to IBKR's contract id (conid) |
| `/root/fx_last_good.json` | Live `ib_bot.py` runs | Last live exchange rate per currency pair, with its time |
| `/root/exit_attempts.json` | `ib_bot.py` | Exits owed, sent or refused; read only by the alert code |
| `/root/alert_outbox/` | `ib_bot.py`, `ib_commands.py` | One `a-*.json` per queued alert, plus `once_registry.json` and `exit_episodes.json` |
| `/root/commands_done.json` | `ib_commands.py` | GitHub issue numbers already handled, so a tap never sells twice. Written atomically (temp, `fsync`, `os.replace`). **Never treat it as empty** if it is unreadable — that would replay every SELL of the last 48 h; repair it by hand as a JSON list of issue numbers |
| `/root/mps_run.lock` | Whoever holds it | The run lock. Only one program may send orders at a time. Its single line names the holder, its process id and the UTC time it took the lock, which is what the "Trading run SKIPPED" alert quotes. Safe to look at; do **not** delete it while a run is going |
| `/root/commands_poll_ok` | `ib_commands.py`, every poll that knows its command list | A timestamp stamp file. Its age is what decides whether a poll failure is a blip or an outage worth alerting about (30 minutes) |
| `/root/telegram.env` | Operator, mode 600 | `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID` |
| `/root/oauth/` | Operator, mode 600 | IBKR OAuth credentials and keys |
| `/root/bot.log` | The trading run's cron line | Everything the trading run prints |
| `/root/ran_<UTC date>` | The 23:35 line and `monday_catchup.sh`, on success | Marks that a trading run finished on that UTC date; the catch-up exits at once when today's exists. Dated when the run ENDS |
| `/root/monday_catchup.sh`, `.bak` | Operator | The catch-up trading run (repo copy in `execution/vm_ops/`). The `.bak` is the script as it was before `export HK_ENABLED=1` was added on 2026-10-27 |
| `/root/publish.log`, `/root/commands.log`, `/root/daily_signal.log`, `/root/tg.log`, `/root/watchdog.log` | Their cron lines | Output of the hourly publisher, the phone poller, the digest and the Telegram poller; the catch-up writes one start line per run to `watchdog.log` |
| `/root/post_close.log` | The 22:40 UTC line (installed 2026-11-17 at 08:59 UTC) | What `post_close_build.py` did each weekday: `requested`, `already requested`, `refused` or `FAILED` |
| `/root/crontab.bak-<UTC time>-<pid>` | The install command of 2026-11-17 | The crontab as it was before the 22:40 line was added; `sudo crontab <that file>` restores it. The install of 2026-11-17 at 08:59 UTC wrote `/root/crontab.bak-20261117T085926Z-3180193` |

Smaller files sit there too. `telegram_offset.json` holds the last Telegram message handled, and `daily_signal_prev.json` holds the digest's P&L baseline. `manual_state.json` is an optional hand-kept list of positions, and `flex.conf` is an optional dividend-report config. `/tmp/mps_tg_poll.lock` stops two polls overlapping.

A worked example of `fx_last_good.json`, with made-up numbers: the Friday morning catch-up run reads USD/HKD at 7.79 and stores it. IBKR quotes no FX (currency exchange) rates from Friday evening to Sunday evening. On Saturday the bot values its cash at the remembered rates and sizes a US buy as free cash ÷ free slots, say HK$57,332 ÷ 4 = HK$14,333, or about US$1,840 at 7.79. The rate may be up to 96 h old, but only for sizing. Anything that moves money asks for a live rate and refuses the old one.

### How code is deployed

Pushing to the `main` branch on GitHub deploys the code. A commit is a saved snapshot of files, and a push uploads commits to GitHub. At :25 every hour the publish job runs `git fetch origin main`, then `git reset --hard origin/main`, which makes every tracked file on the VM match GitHub exactly.

- **Hand edits vanish.** Any change to a tracked file on the VM is undone within the hour. Repairs to tracked data such as `data/fills_ledger.jsonl` must be committed and pushed.
- **Ignored files survive.** `.gitignore` lists `execution/state.json`, and the reset never touches files in `/root` outside the checkout.
- **Unpushed commits are lost.** `earmark.py` notes that fills-ledger rows can vanish this way, which is one reason the VM keeps `earmark_execs.jsonl`.

The VM's own commits use the name `ib-bot` and end in `[skip ci]`. That tag stops GitHub Actions rebuilding on each one; the build workflow otherwise runs on every push to `main`.

Example: a fix is pushed at 14:10 UTC. The 14:25 job resets the checkout and runs the new `publish_web.py` straight away. The 14:30 phone poll uses the fix, and the 23:35 run is its first trade. That speed is why a multi-agent review "board" checks every change before it is pushed and again after deploy.

**The trap:** a push at 09:50 does *not* reach the 10:00 catch-up run (in summer, 08:50 and 09:00). Only the `:25` line fetches for the catch-up (the 23:35 line fetches for its own run only); `monday_catchup.sh`, which is what produces the 10:00 and 12:00 London runs, pulls nothing. On 2026-09-22 the 09:00 UTC run went out on the previous day's code for exactly this reason, and its own push was then refused as non-fast-forward. If a deploy matters for the next run, push before the `:25` that precedes it.

### How the VM talks to IBKR: OAuth

The bot uses IBKR's Client Portal Web API, a set of web addresses that programs call to read an account and place orders. It signs in with OAuth 1.0a: instead of a password, the VM signs every request with a private key it holds. No login screen and no phone approval are involved, so 2FA rules cannot stop it.

`/root/oauth/` holds `oauth.env` (`IB_CONSUMER_KEY`, `IB_ACCESS_TOKEN`, `IB_ACCESS_TOKEN_SECRET`) and two RSA private keys, `private_signature.pem` and `private_encryption.pem`. It also holds `dhparam.pem`, from which `_dh_prime_hex()` pulls a Diffie-Hellman prime (a number used to agree a shared session secret). `ib_web.client()` loads all of these into `IBIND_OAUTH1A_*` variables and builds one `ibind.IbkrClient(use_oauth=True)` per process.

`ibind` is a Python library for this API. It is not in `execution/requirements.txt`, which lists only `ib_async` and `requests`. How it was installed on the VM is not recorded.

| Address family | What it needs | Used for |
| --- | --- | --- |
| `portfolio/...` | The access token alone | Positions, cash and NetLiq (the account's total value) |
| `iserver/...` | A brokerage session from `ensure_session()`: POST `iserver/auth/ssodh/init`, then GET `iserver/accounts`, up to 4 tries 3 s apart | Orders, trades, contract search |

If the session dies mid-run, `_post()` sets it up again once. The code is split for safety. `ib_web.py` only reads, `ib_orders.py` places orders, and `broker.py` makes the Web API look like the old `ib_async` library, so `ib_bot.py` barely changed.

The repo is public, so account ids must never be published. `ib_web.redact()` replaces anything shaped like `U1234567` with `U***` before messages reach the published files.

### How the operator reaches the VM

Oracle Cloud Shell is a terminal inside the Oracle web console, already signed in as you. `oracle_launch.sh` ran there, created the SSH key pair `~/mp_vm_key` (SSH is secure remote login), and gave the VM the public half. The private key therefore exists only in Cloud Shell's home folder, not on the desktop.

```bash
ssh -i ~/mp_vm_key opc@<vm-public-ip>
sudo bash -c 'cd /root/multi-product-signals/execution && IB_BACKEND=web python3.11 ib_bot.py --dry'
```

`opc` is Oracle Linux's default user and can use `sudo`. `--dry` places nothing and writes nothing: no `state.json`, no dashboard commit, no conid cache update. It still reads the live account.

The operator's notes add two practical points. The console's Run Command feature does not work here, and `setup_vm.sh` turns off the Oracle Cloud Agent that feature needs. Multi-line pastes into the VM's shell arrive garbled, so pipe scripts over `ssh` from Cloud Shell instead.

### Running tests on the VM safely

`run_all_tests.py` runs all 51 test suites, 46 in `execution/` and 5 in `engine/` (the count at `18e7e6f9`, 9 November 2026; 46 at `63feabac`), each in its own process. It globs both folders, so that number rises whenever a suite is added — trust what the run prints, not this page. An audit hook (a Python feature that sees every file access) blocks any path under `/root` and fails that suite. `testenv.isolate()` also points all 19 `MPS_*` path variables at a temporary folder before any bot code loads.

The guard exists because `test_bot_pocket.py` once ran a real `ib_bot.run()` against `/root/exit_attempts.json`. Run as root on the VM, it would have wiped every record of owed exits.

On the VM the checkout itself sits under `/root`, and its `state.json` is the live one. So the runner refuses there with exit code 2 and prints this instead:

```bash
rm -rf /tmp/mps-test && mkdir -p /tmp/mps-test && git -C /root/multi-product-signals archive HEAD | tar -x -C /tmp/mps-test && cd /tmp/mps-test && PYTHONIOENCODING=utf-8 IB_BACKEND=web python3.11 execution/run_all_tests.py
```

`git archive` exports only committed files, so untracked live files such as `state.json` stay behind. The engine suites - `engine/test_data_fetch.py`, `engine/test_model_d3e1.py`, `engine/test_sim_lines.py` and `engine/test_market_trend.py` - need pandas and numpy under python3.11, which the VM lacks. Install them in the export first, or treat the desktop run as the check for those suites.

### Where it lives in the code

| File | What it covers |
| --- | --- |
| `execution/vm_ops/crontab.reference` | The live root crontab, as read from the VM on 2026-10-27, under a header on how to read it (refresh it after any change on the VM), plus the 22:40 UTC block ADDED 2026-11-17 |
| `execution/vm_ops/monday_catchup.sh` | What actually runs the second trading run, as read on 2026-10-27. Reads `/root/ran_<UTC date>`, pulls no code; its old port 4001 check is gone (the Web API has no local listener). Its `export HK_ENABLED=1` was applied on the VM at 20:51 UTC that day |
| `execution/vm_ops/*.sh` | Gateway-era watchdog and re-login scripts, plus the catch-up script above |
| `execution/runlock.py` | `/root/mps_run.lock` — the one lock everything that sends orders takes |
| `execution/gitpush.py` | The publishers' rebase-and-retry push |
| `execution/post_close_build.py` | The 22:40 UTC post-close build request, the ADDED block of `crontab.reference` (2026-11-17) |
| `execution/oracle_launch.sh`, `execution/setup_vm.sh` | VM creation, SSH key, first-boot install (Gateway era) |
| `execution/README.md` | Run modes, rollback switches, test command |
| `execution/ib_web.py`, `execution/ib_orders.py`, `execution/broker.py` | OAuth client, order placement, `IB_BACKEND` switch |
| `execution/earmark.py`, `execution/alerts.py` | Earmark files, alert queue |
| `execution/market_clock.py` | Why there are two trading runs |
| `execution/run_all_tests.py`, `execution/testenv.py` | The `/root` test guard |
| `.gitignore` | Keeps `state.json` out of git |

## Code walkthrough

Every important file belongs to one of eight layers, and data moves through them in a loop: prices in, orders out, results back. The signal factory runs on GitHub's servers. Everything else runs as root on the Oracle VM, started by cron (the Linux scheduler that launches programs at set times).

```mermaid
flowchart LR
  Y["Yahoo Finance prices"] --> F["Signal factory: engine/"]
  F --> P["GitHub Pages JSON"]
  P --> B["Bot brain: ib_bot.py"]
  B --> K["Broker layer: broker.py"]
  K --> I["IBKR account"]
  B --> S["Alerts spool"]
  S --> T["Telegram"]
  B --> U["Publishing: bot_state.json"]
  U --> D["Dashboard: index.html"]
  D --> C["Commands: GitHub issues"]
  C --> K
  U --> X["Tax ledgers"]
```

The factory and the VM never call each other; they meet only through files published on GitHub.

### Signal factory

The factory turns free daily prices into one card per ticker: a small JSON file (plain-text data) holding a verdict, a stop and the reasons. `daily.yml` runs it at :05 every hour, at 00:20 UTC for the daily refresh, on every push to `main`, and on demand.

| File | Purpose | Key functions | Reads → writes | Run by |
| --- | --- | --- | --- | --- |
| `.github/workflows/daily.yml` | Hourly build and deploy | jobs: `build-deploy` (VM-liveness check, hashed install, download, refresh universe, SEC earnings step, build, Sim lines, deploy) and `persist` (the daily commit, the only job that may write) | repo → Pages copy of `docs/` | GitHub Actions, Python 3.12 |
| `requirements-ci.txt` | The pinned, hashed lock CI installs | 23 packages, `==` plus every sha256 | none | `pip install --require-hashes` |
| `engine/config.py` | Every strategy number | `MODEL = "D3E1"` (rollback `"E"`), `PROD`, `D3`, `E1`, `SEC`, `CRY_TREND`, `SCORE_ENTRY_GATE = 60`, `COST_BP` | none | imported |
| `engine/data_fetch.py` | Downloads about 11 years of daily bars | `fetch_all`, `_download_chunks`, `_fill_last_close`, `download_started` | `data/universe.json` → `data/prices/*.csv`, `_download_started.json` | workflow step |
| `engine/universe.py` | The watch list and its upkeep | `market_of`, `update_universe`, `prune_dead`, `held_from_bot_state` | Yahoo, `data/bot_state.json` → `data/universe.json` | workflow, build |
| `engine/indicators.py` | Indicator maths on past data only | `sma`, `rsi`, `atr`, `roc`, `add_features` | none | imported |
| `engine/scoring.py` | The 0-100 score | `momentum_score` (live), `composite` (rejected), `band` | none | imported |
| `engine/production.py` | One price history → one card | `analyze` (writes `score`, raw 90-day momentum `mom`, and `tier` 1 on a D3 card), `_crypto_card`, `action_rank`, `scan_actions` (tier, then score, then `mom`, sorted before the top-20 cut) | none | imported by build |
| `engine/model_d3e1.py` | The D3 pullback signal and the E1 earnings filter | `d3_last`, `e1_decision`, `card_e1`, `facts_for` | `data/sec/` | imported by build |
| `engine/sec_fetch.py` | SEC EDGAR EPS facts for the day's US dips only; always exits 0 | `us_dips`, `fetch`, `main` | SEC, `data/sec_cik.json` → `data/sec/` (git-ignored) | its own workflow step |
| `engine/market_trend.py` | Each market's index against its 100-day average, finished bars only | `market_trend`, `trend_row`, `last_finished_day` | index price files → `data.json` `market_trend` | imported by build |
| `engine/build_sim_lines.py` | The old display-only Sim lines' data (no page reads it since 21 Dec 2026) | `trend_sleeve`, `m1_slot`, `filter_line`, `build` | prices, M1's public record, `bot_state.json`, fills ledger, `day_parts.json`, `netliq_history.json`, `filter_backfill.json` → `docs/sim_lines.json` | its own workflow step |
| `engine/filter_lots.py` | Bot BUY lots, and what the market filter would have left out | `bot_orders`, `match_lots`, `filter_series` | activity rows, fills ledger | imported by the Sim lines and the backfill |
| `engine/build_filter_backfill.py` | The filter's verdict on every past bot BUY | `judge`, `build`, `main` (`--download`, `--prices`, `--first-live`) | git history of `bot_state.json`, Yahoo → `data/filter_backfill.json` | by hand, never in CI |
| `engine/build_dashboard.py` | Writes what the bot and phone read | `main`, `generated_at`, `build_name_map` | prices, `data/*.json` → `docs/data.json`, `docs/products/<sym>.json` | workflow (`--names`) |
| `engine/company_names.py` | Curated display names | `CURATED` | none | imported |
| `engine/export_backtest_trades.py` | Latest 200 backtest trades | `main` | prices → `data/backtest_trades.json` | daily refresh |
| `engine/engine_rr.py` | The validated backtest engine | `run`, `summarize`, `gate` | prices | export script |
| `engine/notify_telegram.py` | Top 8 BUY signals to Telegram | `send`, `main` | `docs/data.json` → Telegram | **Nothing. Its workflow step was removed on 2026-09-22** |
| `engine/report.py` | Legacy report; the workflow uses one helper | `load_positions` | `data/positions.json` | daily refresh |
| `.github/workflows/add-product.yml` | Adds a ticker from an `ADD: SYM` issue | inline Python, 20 adds a day | Yahoo → `data/universe.json` commit | GitHub, owner's issues only |
| `.github/workflows/growth-sims.yml` (since 21 Dec 2026) | The Growth card's three model lines, brought up to date each night | jobs `v19` and `d3e1` (read-only token; they RESTORE the V19 book job's and the D3+E1 job's newest caches, never save or build one, and download no prices; the D3+E1 one may ask SEC for an E1 filing copy that is due, as the D3+E1 job does, with the same `SEC_USER_AGENT`), then `commit` (main only, the only job with write access: checks each file against the committed copy with `growth_log.py check`, commits only the three files with `[skip ci]`, 3 push tries) | the two jobs' caches and committed books/curves → `data/growth_sim_{v19,d3e1,d3e1_mf}.json` | GitHub Actions, after each run of `V19 target book` and `D3+E1 shadow curve (original model)` (GitHub reads these names as patterns, so the workflow writes the second with its `+` escaped, `'D3\+E1 ...'`; unescaped, it never matched on 21-22 Dec 2026), on a push of `engine/growth_sims/**` or the workflow, by hand, and 04:15 UTC Tue-Sat as a backstop. It never touches the live V19 book job, the bot or the Model tab |
| `engine/growth_sims/run_v19_growth.py`, `run_d3e1_growth.py` | Run each model from 20 Jul with HK$208,327 and extend its file | `main`, `default_end` | caches → a new file outside `data/` | the job above; exit 0 written or nothing new, 2 refused, 1 error |
| `engine/growth_sims/growth_log.py`, `config.py` | The add-only rules and the fixed start (20 Jul 2026, HK$208,327) | `merge`, `problems`, `published_close`, `check` | files | standard library only |

An SMA200 is the average of the last 200 daily closes. Price and the 50-day average both above it mean an uptrend. RSI(3) is a 0-100 gauge of the last three days, where low means oversold, and ATR (average true range) is the typical daily move.

`_download_chunks` puts at most 80 tickers in one Yahoo request and never mixes trading calendars. A mixed batch once gave US names a fake empty bar on a day only Hong Kong traded. `generated_at` stamps every file with the UTC time the download started, which the bot checks later.

These files are not on the hourly path: `run_daily.py`, `run_daily.bat`, `strategy.py`, `backtest.py`, `position_cli.py`, `analyze_rr.py`, `fx_contribution.py`, `options_model.py`, `gen_expanded_universe.py`, `build_filter_backfill.py` (run by hand), and since 2026-09-22 `notify_telegram.py` as well. They belong to the older manual product and to research. One research file is live anyway, in two places: `export_backtest_trades.py` (daily) and `build_sim_lines.py` (hourly) both import `research_r7_trend.run_trend`, the first for the crypto trade list, the second for the 70/30 crypto trend row of `docs/sim_lines.json` (still built, no longer drawn since 21 Dec 2026).

### Broker connection

Four modules stand between the strategy and IBKR, and `broker.py` hides which connection is in use. With `IB_BACKEND=socket`, the code default, it re-exports the `ib_async` library, which needs a logged-in IB Gateway program. With `IB_BACKEND=web`, the live setting, it rebuilds the same objects over IBKR's Web API using OAuth (signed requests, no password prompt).

| File | Purpose | Key functions | Reads → writes | Run by |
| --- | --- | --- | --- | --- |
| `execution/broker.py` | Makes the Web API look like `ib_async` | class `IB`: `accountValues`, `positions`, `qualifyContracts`, `placeOrder`, `openTrades`, `reqExecutions`; `_listing_venue`, `_translate_error` | none | imported by bot, commands |
| `execution/ib_web.py` | Read-only account calls; account-id redaction | `snapshot`, `positions`, `netliq_and_cash`, `account_id`, `redact`, `scrub` | `/root/oauth/` keys | imported by bot, publishers, digest |
| `execution/ib_orders.py` | The write half: orders | `resolve_conid`, `fx_pair_conid`, `place`, `poll_status`, `trades`, `open_orders`, `make_coid` | → `/root/conid_cache.json`, `/root/orders_ledger.jsonl` | via `broker.py` |
| `execution/contracts.py` | Yahoo ticker → IB contract | `to_ib`, `currency_of` | none | imported |
| `execution/venue_ccy.py` | Which currency a fill on a given venue is in, because IB's trades feed sends none (since 2026-11-09; the table used to sit inside `broker.py`, which keeps `_EXCH_CCY` as another name for it). An unknown venue gives "" and never a guess; SMART and the multi-currency European venues are never listed | `EXCH_CCY`, `ccy_for` (the venue, then IB's listing exchange) | none, no imports | imported by `broker.py` and `fills_capture.py` |
| `execution/vm_ops/*.sh`, `crontab.reference` | Gateway-era watchdog and re-login (`ensure_gateway.sh`, `weekly_reauth.sh`, `reauth_check.sh`, `sunday_reauth.sh`); the live catch-up run (`monday_catchup.sh`) and the live crontab, as read 2026-10-27 | none | `/root/watchdog.log` | the first four from the Gateway era; the last two are the live record |
| `execution/oracle_launch.sh`, `setup_vm.sh` | One-time VM creation and install | none | none | by hand |

A conid is IBKR's number for one instrument on one exchange. `resolve_conid` accepts only a listing on the venue named in `_VENUE_LISTINGS`, so SAN.MC (Santander, Madrid) cannot turn into Sanofi in Paris. US lookups are the exception: `to_ib` stamps NASDAQ on every US stock, so `_listing_venue` passes no venue.

According to the `ib_web.py` header, the socket connection stopped working when IBKR forced passkey 2FA on 2026-08-24. `setup_vm.sh` labels itself stale; `crontab.reference` now holds the live crontab as read on 2026-10-27.

### Bot brain

The brain decides and trades, and nearly all of it is one file — 2,967 lines on 2026-09-25, 4,064 at `63feabac`. `ib_bot.main` calls `run_locked()`, which takes the run lock and then calls `run()`; `run()` adopts any hand-bought holding listed in `adopt.json`, handles exits first, then entries, then saves `execution/state.json` and publishes. Exits read each held ticker's card. Entries read the `actions` list in `data.json` in the bot's own order: tier (E dips 0, D3 pullbacks 1), then score, then raw 90-day momentum (`entry_rank`, since 2026-10-27). Crypto and SGOV rows are refused before any IBKR call, and the size of every entry is worked out once per run: free cash ÷ free slots, capped at HK$50,000.

| File | Purpose | Key functions | Reads → writes | Run by |
| --- | --- | --- | --- | --- |
| `execution/ib_bot.py` | One trading run | `main`, `run_locked`, `run`, `adopt_holdings`, `entry_rank`, `reserve_working_cash`, `_free_cash_base`, `net_liq`, `place`, `ensure_ccy`, `fund_from_nonbase`, `_fx_order`, `lot_size`, `hk_tick`, `jp_tick`, `eu_limit`, `park_idle_usd`, `shadow_filter_hit`, `effective_config`, `_sweep_pocket`, `_save_state_on_abort`, `publish_state`, `publish_only` | Pages JSON, IB, `adopt.json` → `execution/state.json`, `data/bot_state.json`, `/root/exit_attempts.json`, git push | cron 23:35 UTC, and the catch-up at 10:00 London |
| `execution/kill_switch.py` | The kill switch's peak, net of recorded deposits and withdrawals; shared with the digest (not called while `KILL_SWITCH` is False) | `check`, `peak_today`, `peak_for_report` | `data/netliq_history.json` | imported by bot and digest |
| `execution/adopt.json` | Hand-bought holdings the owner hands to the bot | none (data) | read by `adopt_holdings` | committed by hand |
| `execution/market_clock.py` | Is a market's daily bar finished? | `MARKET_SESSIONS`, `market_decidable`, `last_settled_close`, `parse_generated_at` | none | imported by bot and digest |
| `execution/earmark.py` | One rule for HKD that is not trading capital | `marker`, `set_marker`, `exclusion`, `bot_pocket`, `publisher_exclusion` | `/root/excluded_cash`, `/root/earmark_*` | imported by bot, publishers, digest, commands |

`state.json` maps IB symbols to Yahoo tickers and keeps each position's entry, high-water mark (highest price seen) and stop. A tick is the smallest legal price step, and `jp_tick`, `hk_tick` and `eu_limit` snap every limit price onto one.

`market_decidable` refuses a market from its local open until 90 minutes after its close (`SESSION_SETTLE_MIN = 90`). `_build_behind_close` also demands a build that started after that settled close. So the catch-up run decides US and Japan but defers Europe. Hong Kong it defers in summer (09:00 UTC) on the clock; in winter (10:00 UTC) the clock passes it, but the build in hand normally started at about 09:05, before its 09:40 UTC settle (the hourly build is scheduled at :05), so it is still deferred unless GitHub ran that build 35 or more minutes late.

Each operator rule has a named home in the code.

| Rule | Enforced in |
| --- | --- |
| Never sell HKD that is not provably the bot's; buying HKD is fine | `fund_from_nonbase` skips the HKD balance as a source and offers only the bot's own pocket, capped (`_own_base_spendable`, since 2026-10-26); `_fx_order_pair` and `_fx_order` refuse any HKD sale without that cap or above it (unless `FX_CONVERT=1`, which stays off) |
| Spend no HKD on an HK buy that is not provably the bot's | `_spendable_base` is 0 inside a run whose pocket is unknown (since 2026-10-26) |
| Shortfall × 1.03 for HKD, × 1.02 otherwise | `BASE_FUND_BUFFER = 1.03`; `fund_from_nonbase(buffer=1.02)`; both sides of the pair carry it |
| A BUY-side conversion must also fit IBKR's hold, so the order is cut rather than refused | `IB_FX_BUY_HOLD = 1.05`, `IB_FX_FEE_BASE = 16.0`; `_fx_cash_needed()`, `_fx_payable_base()` |
| A conversion must fill before sizing on it | `_fx_order` returns True only on a fill; if `ensure_ccy` returns False, the order is skipped |
| No holiday calendar | `market_clock` treats a holiday as a trading day; the order waits |
| GBP entries skipped | entry loop: London quotes in pence, so sizing would be 100 times too small |
| CHF, DKK, SEK, NOK not traded | `ib_orders._CCY_EXCHANGES` has no entry, so lookups refuse |
| HK entries | `HK_ENABLED`, default `0` in code; `1` on both VM trading paths: the 23:35 line since 2026-09-12, the catch-up script since 2026-10-27 20:51 UTC |
| No crypto entries (PAXOS is not offered at IBKR HK) | `is_crypto_entry`: a `-USD` or CRYPTO row is refused before any IBKR call, with no slot and no state |
| Entry order: tier, then score, then raw 90-day momentum | `entry_rank`, the same key as the engine's `production.action_rank` and the digest's `entry_rank` |
| Skip an entry whose IBKR quote is more than 10% from its signal | `ENTRY_MOVE_MAX` in the entry loop |
| A working order whose cash cannot be reserved blocks every entry that run | `_RESERVE_OK` after `reserve_working_cash`; exits still run |
| SGOV is never a stock slot or a `map` entry | slot count and entry loop; `park_idle_usd` only logs (`PARK_MODE = "shadow"`) |
| The market filter never changes an order | `MARKET_FILTER = "shadow"`: `shadow_filter_hit` only logs, tags History and records |
| Month-end GBP deposit, earmarked in HKD | `earmark.exclusion` = min(marker, HKD held minus the bot's own HKD) |

### Safety and alerts

A refused order used to show up only as a dashboard row, and nobody noticed. Now the program that placed the order drops a small file into a spool (a folder of messages waiting to go out), and a poller sends it. Keeping these two jobs separate means a slow Telegram call can never delay a trade.

| File | Purpose | Key functions | Reads → writes | Run by |
| --- | --- | --- | --- | --- |
| `execution/alerts.py` | The alert spool; never raises | `enqueue`, `exit_refused`, `drain`, `clear_episodes`, `close_episode` | → `/root/alert_outbox/a-*.json` | called by bot, commands |
| `execution/runlock.py` | One OS file lock for everything that sends orders; never raises for contention | `hold(who, wait_s, path)` | `/root/mps_run.lock` (`MPS_LOCK_FILE`) | `ib_bot.run_locked`, `ib_commands.main`, `gitpush` |
| `execution/telegram_poll.py` | Delivers alerts; answers `/update` | `main`, `drain_alerts`, `get_updates` | outbox, `/root/telegram.env` → Telegram, `/root/telegram_offset.json` | cron every 2 min |
| `execution/daily_signal.py` | Read-only digest replaying the bot's rules, its entry order and sizing included | `build_report`, `entry_rank`, `market_filter_line`, `send_message`, `esc`, `split_message` | Web API, Pages cards, `state.json`, `bot_state.json` → Telegram, `/root/daily_signal_prev.json` | cron, `40 23` London (22:40 UTC in summer, 23:40 UTC in winter) |

`ib_bot.py` also holds the hard limits. `MAX_ORDER_BASE = 50000` caps any one entry at HK$50,000 (20,000 until 2026-10-26), and the order value guard skips an entry whose IBKR quote is more than 10% from its signal price. The 8% kill switch (`DAILY_LOSS_KILL = 0.08`, which blocked new entries once NetLiq - the account's value if everything were sold - dropped 8% below its peak) is kept in the code but off since 2026-10-26 (`KILL_SWITCH`). Exits always run.

`daily_signal.esc` HTML-escapes every value that changes from run to run, and a Telegram parse error triggers one plain-text resend. The digest runs on the VM's Python 3.9 and never imports `ib_bot`. That is why `market_clock.py` uses the standard library only.

### Publishing

Two programs write the same file, `data/bot_state.json`, and the phone reads it straight from raw.githubusercontent.com. It holds NetLiq, cash per currency, positions, the last 100 activity rows, and two blocks only a live trading run writes: `config` (the rules it ran with) and `market_filter` (the shadow filter's record). The hourly publisher carries both over untouched.

| File | Purpose | Key functions | Reads → writes | Run by |
| --- | --- | --- | --- | --- |
| `ib_bot.publish_state` | Full publish after a run | snapshot, NetLiq series, fills, dividends, tax report | IB → `data/bot_state.json`, `data/netliq_history.json`, ledgers, commit and push | end of a live run; `ib_commands.py` |
| `execution/publish_web.py` | Hourly read-only refresh; never imports `ib_orders` | `build`, `main` (`--dry`, `--backfill`) | Web API, `state.json` → `bot_state.json`, `netliq_history.json`, `day_parts.json`, `stop_history.json`, push | cron hourly at :25 |
| `execution/gitpush.py` | The publishers' push: replays onto origin and retries; never raises, never leaves a rebase in progress | `push_with_retry`, `_push`, `_abort`, `_clear_stranded` | the checkout → origin/main | `ib_bot.publish_state`, `publish_web.main` |
| `execution/stop_history.py` | One row per symbol per day its cut-loss changed | `read`, `record`, `save`, `update` | `bot_state.json` positions → `data/stop_history.json` | both publishers |
| `execution/backfill_stop_history.py` | One-off: recovers the cut-loss path from the repo's own hourly commits | `main` (`--dry`, `--ref`) | `git log`/`git show` of `data/bot_state.json` → `data/stop_history.json` | by hand |
| `execution/day_parts.py` | What each day's P&L was made of, for tapping a Calendar day | `build_row`, `rates_from_ledger`, `upsert` | positions, cash, rates → `data/day_parts.json` | `publish_web.py` only |
| `execution/backfill_day_parts.py` | One-off: rebuilds `day_parts.json` for days before it existed | `main` (`--write`) | git history of `bot_state.json`, product cards | by hand |
| `execution/stamp_app.py` | Stamps `index.html` with a content hash, so the page can offer a reload when the server has a newer copy | `compute`, `main` (`--write`) | `docs/index.html` | by hand; `test_commands` fails on a stale stamp |
| `docs/index.html` (+ `manifest.webmanifest`) | The phone dashboard, installable as a home-screen app | `boot`, `loadBot`, `renderActions`, `renderPositions`, `posTotal`, `posTodayOf`, `renderBench`, `exitAlert`, `renderHistory`, `loadCal`, `dayBreakdown`, `refreshParts`, `forceRefresh` | Pages `data.json`, cards and `sim_lines.json`; repo `bot_state.json`, `netliq_history.json`, `day_parts.json`, `stop_history.json`, `tax_report.json`, `fills_ledger.jsonl`, `dividends_ledger.jsonl`, `execution/adopt.json` | your browser |

The dashboard has five tabs: Actions, Positions, History, Calendar and Search. Positions shows a red banner when `bot_state.json` is over 2 hours old, and measures P&L against IB's `avg_cost`. It also holds the "Market filter · log only" strip and the Growth vs S&P 500 card. That card has range buttons All, 6M, 3M, 2M and 1M; a tap on a table row hides that line. Beside the account it draws the S&P 500, the Dow Jones and the Nasdaq-100 for comparison, and two simulated lines that are display only: "you with market filter (shadow)" and "you + kill switch (log only)", both ended at the switch to V19 (15 Dec 2026), then the original model's two lines ("Original model (D3+E1)" and "Original model with market filter": backtest to 15 Dec, forward log from 16 Dec). The "70% you + 30% crypto trend" and "you + M1 Bitcoin slot" lines were taken off on 21 Dec 2026. `exitAlert` uses the same trailing-stop maths as the bot and, like the bot, starts from the signal price.

Both publishers run `ib_web.scrub` on every write, because the repo is public and old rows once carried the account number. Neither overwrites an unreadable `netliq_history.json`, whose hand-entered deposits and withdrawals cannot be rebuilt.

### Commands

The phone controls the VM through GitHub issues, the repo's to-do tickets, used here as a message box. The dashboard creates an issue with a token stored only on that device, and the VM polls for it.

| File | Purpose | Key functions | Reads → writes | Run by |
| --- | --- | --- | --- | --- |
| `execution/ib_commands.py` | Runs `SELL: SYM [QTY]`, `REFRESH`, `EARMARK: AMOUNT` | `fetch_commands`, `main`, `working_sells`, `fresh_positions`, `_on_its_way_out` | issues, IB → market SELL, `/root/commands_done.json`, `/root/excluded_cash`, then `publish_state` | cron every 10 min |
| `docs/index.html` buttons | Create the issues | `sendSell`, `setEarmark`, `forceRefresh`, `requestAddAuto` | → GitHub issues API | your tap |
| `.github/workflows/sell-ack.yml` | Comments on and closes a `SELL:` issue | inline script | issue → comment | an untracked desktop copy only, still not in the repo at `63feabac`, so GitHub never runs it |

`fetch_commands` accepts only titles that match a command exactly, from `btctree` with owner status, and drops issues older than 48 hours. A phone SELL subtracts any sells already working at IB or sent earlier in the same poll. So a tap while a bot exit is still pending cannot sell the same shares twice.

### Tax

The tax files follow UK (HMRC) rules, so every fill is stored with a GBP exchange rate. They run inside `publish_state` as three separate steps, and a failure in one never stops the next.

| File | Purpose | Key functions | Reads → writes | Run by |
| --- | --- | --- | --- | --- |
| `execution/fills_capture.py` | Appends executions with GBP rates; fills in a missing share currency and repairs guessed rows in place (since 2026-11-09) | `capture`, `fill_row`, `known_ccys`, `_heal_guessed_ccy` | IB executions → `data/fills_ledger.jsonl` | `publish_state` |
| `execution/venue_ccy.py` | The venue → currency table the fills sweep and its repair use | `ccy_for` | none | imported |
| `execution/flex_dividends.py` | Dividends from IB Flex statements | `capture_if_configured`, `parse_cash_transactions`, `gbp_rate_on` | `/root/flex.conf`, IB Flex, ECB rates → `data/dividends_ledger.jsonl` | `publish_state` |
| `execution/uk_cgt.py` | UK capital-gains matching | `compute`, `build_report`, `dividends_section` | both ledgers → `data/tax_report.json` | `publish_state` |
| `execution/repair_fx_ccy.py` | One-off fix for FX rows booked as USD | `main` (`--apply`) | `data/fills_ledger.jsonl` | by hand |

`uk_cgt.compute` matches a sale to same-day buys, then buys in the next 30 days, then the Section 104 pool (the UK average-cost pool).

### Tests

Each suite holds golden tests: functions named `t1_...`, `t2_...` that lock in exactly what the code must do. `run_all_tests.py` runs every suite in its own interpreter and fails any suite that touches `/root`, where the live files are. `testenv.isolate` points every `MPS_*` path at a temp folder before a bot module is imported.

| Suite | Proves |
| --- | --- |
| `test_alerts.py` | refused or unfinished exits and failed phone sells reach the spool, once |
| `test_bot_pocket.py` | the bot's own stamped HKD is told apart from the operator's; a Japanese stock's first fill on Japannext reads "no HKD effect", not "unknown" (t22, the one trading change of 9 November) |
| `test_commands.py` | command grammar, owner-only rule, oldest-first order, and the page's build stamp matches its content (`stamp_app.py`) |
| `test_adopt.py` | a hand-bought holding in `adopt.json` is seeded once, only while held, never over another instrument or from a broken or stale line, and `--dry` publishes nothing; the page never lets the owner's own fill mark a bot order filled |
| `test_day_close.py` | the bot keeps the hourly publisher's day-end NetLiq row when a recent one exists, so a Calendar day and its breakdown come from the same moment; every live day is accounted for to within rounding; since 2026-11-09 each day-sheet guard (currency taken from the holding, "Trade not valued", trades not yet recorded) and a replay of 9 November from the real snapshots and ledger rows, before and after the repair and after the 23:35 sweep (t3); "Trades not yet recorded" is accepted on the newest day only (t4) |
| `test_growth_card.py` | the Growth vs S&P 500 card renders under node: ranges, show/hide rows, the three model rows and lines from `growth_sim/1` files (building, malformed and fetch-error rows; weekends, holidays and a missing day; rebasing per window; "You vs it" on the model's last day), the account, S&P and profit the same to the cent with or without them, old stored keys ignored, no Sim, Original model or kill switch text |
| `test_kill_switch.py` | the kill-switch peak is net of recorded deposits and withdrawals, a late entry heals itself, a real 8% fall still blocks, and the bot and the digest both go through the same rule. The kept code stays tested while the switch is off |
| `test_trade_charts.py` | the holding chart and a tapped Activity row draw price, averages, cut-loss and entry over the right window, under node |
| `test_conid_resolver.py` | a symbol resolves on its own exchange or not at all |
| `test_digest_html.py` | the digest is valid HTML, split under Telegram's cap, still delivered on errors |
| `test_dashboard_0921.py` | the dashboard's own arithmetic, run in a node VM against a stub DOM: no P&L figure adds the day's earmark change back |
| `test_day_parts.py` | the per-day breakdown the Calendar sheet reads; conversions count in the day's total and not-yet-recorded trades are kept out of the movers (t6) |
| `test_fills_ccy.py` | a fill's currency (since 2026-11-09): the venue table knows Japannext and Chi-X Japan (JPY), the US-only venues and EBS in CHF, agrees with `contracts.py` and `ib_orders`, and never maps SMART or IDEALPRO; a missing currency comes from the same stock's earlier rows, then the venue; the repair rewrites only the guessed line, every other line byte for byte, and can run twice; the bot's HKD pocket is the same before and after the repair on the real ledger; the tax report then values the 7272 sale |
| `test_position_cards.py` | the Positions tab (since 2026-11-09), on the real 9 November rows: Total in HKD from IB's own mark and cost, Today equal to the day sheet's line, the summary equal to the sum of the cards, net worth's Today equal to the Calendar cell, days held counted like the bot, the line at or under a cut-loss, escaping, nothing breaking when data is missing, the `day_parts` refresh, and the Growth card's notes folded by default and remembered. Without node only the wiring checks run |
| `test_digest_divadj.py` | the digest reads each holding against its OWN card, or prices it from Yahoo — never against the previous symbol's card (the file name is historical) |
| `test_dividends.py` | dividend parsing and the UK dividend section |
| `test_dry_run.py` | `--dry` changes no file, queues no alert, pushes nothing |
| `test_gitpush.py` | a push survives an origin that moved, and never leaves the checkout mid-rebase. Real git against a temporary bare repo, no network |
| `test_post_close_build.py` | the 22:40 request (since 2026-11-17): refused at weekends and before the US settle without touching git; once a day; only `data/post_close_build.json` committed, as `ib-bot`, with other modified, staged and untracked files untouched; no skip token in the message; `--dry` changes nothing; failures exit 1 and never raise; a racing index lock is waited out; Python 3.9 syntax. Stubbed git, then real git against a temporary bare repo, no network |
| `test_post_close_alarm.py` | the after-close alarm (since 2026-11-17), through `run()`: a pre-close build at 23:35 gives one plain alert per market naming holdings and candidates; a fresh build none; the catch-up still behind gives the louder one once; routine waits stay quiet; US summer and a Friday close; a London or blocked candidate raises none, a London holding does; five European exchanges behind one evening give one Europe alert; the same orders, state and publish with the alarm off; a failing alarm costs only the alarm; `--dry` queues nothing |
| `test_earmark.py` | the earmark is capped at the HKD actually held |
| `test_eu_tick.py` | EU limits start on a legal RTS 11 tick (the EU price-step rule) and retry at IB's stated tick |
| `test_fund_buffer.py` | conversions deliver shortfall × buffer on either pair side |
| `test_fx_weekend.py` | a weekend run may size on a remembered rate but never converts on one |
| `test_hk_market.py` | HKEX board lots and the spread table give legal HK orders |
| `test_hkd_funding.py` | an HKD order buys only the shortfall × 1.03 and never sells HKD |
| `test_own_hkd.py` | the bot sells only its own stamped HKD, capped, and the pocket shrinks in-run; an unknown pocket spends no HKD |
| `test_sizing.py` | free cash ÷ free slots (the HK$19,588 golden), one-pass cut, HK$50k cap, value guard, crypto block, tier order, ties at 100 by momentum |
| `test_park.py` | SGOV shadow: logs only, never a slot or a map entry |
| `test_bot_config.py` | the effective rules reach `bot_state.json` `config`, carried by both publishers |
| `test_market_filter.py` | the market filter in shadow sends the same orders, sizes, state, slots and exits as with it off; it only logs, tags the History row and keeps the last 50 in `state.json`; a malformed `market_trend` is unknown; the `market_filter` block is carried by both publishers |
| `test_ks_shadow.py` | the kill switch with a timer: the replay blocks exactly the runs the 5 November study's simulator blocks, and trips and resets where its real-account reading does, with flows and missing rows, also on the repo's history; the trip day's 23:35 run and the last day's catch-up are blocked; shadow sends the same orders, sizes, state, slots and exits as off; an unusable history is unknown; the block is carried by both publishers |
| `test_ks_line.py` | the kill switch line is off the Growth card (21 Dec 2026): nothing of it is left on the card and the page no longer reads `kill_switch_shadow`; the History "kill switch would have blocked" label stays |
| `test_market_filter_views.py` | the digest's market filter line (its BUY list not filtered) and the page's strip and History label, escaped and 320px-safe (page text checks) |
| `test_filter_line.py` | the old filter Sim line is off the Growth card (21 Dec 2026); the card's market-filter line is "D3+E1 with market filter" from its own file, and the two D3+E1 files cannot swap names; the History "filter would have skipped" label and the Model tab's filter line stay. Without node only the wiring checks run (set `MPS_NODE` to node's path) |
| `test_digest_entries.py` | the digest's BUY list follows the bot's filter, order (the momentum tie-break included), sizing and kill-switch flag |
| `test_lot_size.py` | board lots for Japan and HK; US never asks IB for a lot |
| `test_market_clock.py` | each market is decided only on a finished, freshly built bar |
| `test_order_reject.py` | an IB refusal counts as rejected, and the tick retry recovers |
| `test_phone_sell.py` | a phone SELL never re-sells shares already being sold |
| `test_redact.py` | the account number never reaches a published file |
| `test_netliq_history.py` | the daily NetLiq series and its hand-kept flows |
| `test_root_checkout.py` | the runner refuses a checkout under `/root` |
| `test_run_abort.py` | a run that dies after an order still saves `state.json` |
| `test_runlock.py` | the lock is exclusive within one process and across processes, is released even when the holder is killed, a live run holds it for all of `run()`, and the poller skips its turn rather than queueing |
| `test_stop_history.py` | the cut-loss history never invents a step: a repeated value is not a change, two changes on one day are one row, and a torn write costs neither the publish nor the file |
| `test_symbol_collision.py` | two listings sharing one IB symbol never share a position |
| `test_uk_cgt.py` | same-day, 30-day and Section 104 matching |
| `test_uk_funds.py` | funds: reporting vs non-reporting, offshore income gains, latest-buy-first matching, excess reportable income, interest payouts |
| `engine/test_data_fetch.py` | batches never invent a price bar; Tokyo's missing close still gets filled |
| `engine/test_model_d3e1.py` | D3 and E1 match the research bar for bar; a vetoed US dip is a WATCH; exits read the same fields whatever the model; `scan_actions` and the top-20 cut follow tier, score, then momentum |
| `engine/test_market_trend.py` | `market_trend` uses finished index bars only (the bot's settle rule), below = close under its 100-day average, and a market with bad or missing data is left out without failing the build |
| `engine/test_growth_sims.py` | the model lines' files and job: 20 Jul and HK$208,327 are the account's first chart day and NetLiq; add-only (a committed row never changes, a night adds only new days chained from the last row, a no-op night writes nothing); the check refuses bad files; a line never passes the close its model's job published; the workflow restores caches only, holds the write token only in its commit job, and commits only the three files (its commit step run end to end against a local origin) |
| `engine/test_sim_lines.py` | the Simulated lines' data: M1 long only and one HK session late, complete days only, fail soft; the filter line's figure (held, sold, a partial position, a day it cannot price left out and only a hole at the end stopping it, the intraday newest day not warned about, nothing skipped = zeros), bot lots only (a REJECTED or hand-marked tagged order never claims a hand fill), one lot from the backfill and the shadow record, the History tag once the 50-row record has rolled, the full-record warning, the unjudged buys and `--first-live`, the filter line built without the BTC file, a broken record gives `filter: null` and leaves the other lines alone, and the committed `data/filter_backfill.json` agrees with the ledger and its own numbers |

Run the suites from `execution/` with `PYTHONIOENCODING=utf-8 IB_BACKEND=web python run_all_tests.py`. A clean run ends with `ALL N SUITES PASS`. On the VM, run them from a `git archive` export in `/tmp/mps-test`, never from the live checkout.

Many suites exist because the multi-agent board review reproduced a bug. The dc1e520 changes are covered by `test_alerts`, `test_eu_tick`, `test_bot_pocket`, `test_conid_resolver`, `test_symbol_collision`, `test_run_abort`, `test_phone_sell` and `test_fund_buffer`. Also `test_market_clock`, `test_data_fetch`, `test_digest_html` and `test_redact`. The 2026-09-22 fix round added `test_runlock`, `test_gitpush` and `test_dashboard_0921`, and the cut-loss history of 2026-09-24 added `test_stop_history`. The October work added `test_kill_switch`, `test_adopt`, `test_day_close` and `test_growth_card` (23 Oct), and `test_trade_charts` (24 Oct). The 2026-10-26 release added `test_sizing`, `test_own_hkd`, `test_park`, `test_bot_config`, `test_digest_entries`, `engine/test_model_d3e1` and `engine/test_sim_lines`. The 2026-10-27 release added the market filter's `test_market_filter`, `test_market_filter_views`, `engine/test_market_trend` and `test_filter_line`. The 5 November work added `test_ks_shadow`, `test_ks_line` and `engine/test_forward_scoreboard`, the 2026-11-09 release added `test_fills_ccy` and `test_position_cards`, and the 2026-11-17 work added `test_post_close_build` and `test_post_close_alarm`.

One honest caveat: eight suites run the page's own script under node: `test_adopt`, `test_dashboard_0921`, `test_day_close`, `test_filter_line`, `test_growth_card`, `test_ks_line`, `test_position_cards` and `test_trade_charts`. Where `node` is not on the PATH (all but `test_dashboard_0921` also accept its path in `MPS_NODE`), they check only the page text and report the rest as skipped. On such a machine they pass while proving less than it looks like they do.

Suites that no longer exist are worth knowing about too, because the work they covered was **dropped, not shipped**: there is no `test_div_adjust.py` and no `execution/div_adjust.py`. The dividend-following cut-loss is parked on a branch (see ["A dividend-adjusted stop was written, tested and dropped"](#a-dividend-adjusted-stop-was-written-tested-and-dropped)). Despite its name, `test_digest_divadj.py` is not about it — the file name is historical, and the suite tests that the digest prices each holding from its own product card.

### Follow the data: one ticker end to end

This example follows SAP.DE, a German share priced in euros. The numbers are made up but realistic.

1. **Yahoo to CSV.** The 22:05 UTC build downloads SAP.DE in a batch of `.DE` names and saves `data/prices/SAP_DE.csv`.
2. **CSV to card.** `production.analyze` sees close 188.40 above its SMA200, RSI(3) 18, 90-day momentum +34% and ATR 4.10. That is a dip BUY (tier 0) with score `momentum_score(0.34)` = 68, `mom` 0.34, and stop max(188.40 − 3.5 × 4.10, 188.40 × 0.88) = 174.05. E1 does not apply: SAP.DE is not a US name.
3. **Card to Pages.** `build_dashboard.py` writes `docs/products/SAP_DE.json` and lists SAP.DE under `actions` in `data.json`, in the order tier, score, then `mom`, stamped 22:05Z. The same build publishes `market_trend` for the four home indexes.
4. **Clock check.** At 23:35 UTC it is 01:35 in Berlin, before the open, so `market_decidable` passes. The build started after the last settled close (17:30 plus 90 minutes, Berlin time), so `_build_behind_close` passes too.
5. **Sizing.** Free cash HK$57,332 over 4 free slots = HK$14,333 per position, under the HK$50,000 cap (since 2026-10-26; it used to be NetLiq ÷ 15). IBKR's quote, 188.40, matches the signal. At 9.10 HKD per EUR that is int(14,333 ÷ 9.10 ÷ 188.40) = 8 shares, or €1,507.20.
6. **Funding.** With €400 spendable, the shortfall is €1,107.20. `fund_from_nonbase` buys €1,107.20 × 1.02 = €1,129 with about US$1,321 on EUR.USD and waits for the fill.
7. **Order.** `place` sets the limit at 188.40 × 1.005 = 189.342 and snaps it to a 0.02 tick, giving 189.34. The DAY order waits at IB until Xetra opens (07:00 UTC in summer, 08:00 UTC in winter). If the Euro Stoxx 50 closed below its 100-day average, the shadow market filter logs "would have skipped SAP.DE" and tags the History row, and the order goes out exactly the same.
8. **State.** `run` records `map["SAP"] = "SAP.DE"` and `pos["SAP.DE"]` with entry 188.40, high-water mark 188.40 and stop 174.05. `publish_state` pushes a "BUY 8 SAP" activity row for History.
9. **Dashboard row.** At 07:25 UTC `publish_web.py` reads the filled position into `bot_state.json`. The Positions tab shows "auto-traded on IB · EUR", with P&L measured against `avg_cost`.
10. **Later runs.** The next morning's catch-up run sweeps the fill into `data/fills_ledger.jsonl` for the tax view. If SAP.DE later closes at 197, above entry + 1.5 ATR, the stop rises to 197 − 2.0 × 4.10 = 188.80.

### Conventions

| Convention | Meaning |
| --- | --- |
| `MPS_*` env vars | Override each default path under `/root`, e.g. `MPS_REPO`, `MPS_ALERT_DIR`, `MPS_EARMARK_DIR`, `MPS_CONID_CACHE`, `MPS_LOCK_FILE`, `MPS_COMMANDS_POLL_OK`; `testenv.PATH_VARS` lists all 19 |
| `IB_BACKEND` | `socket` (code default) uses `ib_async` and IB Gateway; `web` uses OAuth and ignores `IB_HOST`/`IB_PORT` |
| `CONFIRM_FIRST` | Default `1`: `confirm()` waits for Enter before each order; `0` runs unattended |
| `--dry` | `ib_bot.py` and `publish_web.py` compute and print but write nothing: no state, push, conid cache or alert |
| `--publish-only` | `ib_bot.py` connects, runs `publish_state`, trades nothing; with `--dry` it does nothing |
| Other knobs | `TARGET_POSITIONS=15`, `MAX_ORDER_BASE=50000`, `DAILY_LOSS_KILL=0.08` (unused while `KILL_SWITCH = False`), `LIMIT_BUFFER=0.005`, `MAX_HOLD_BARS=60`, `FX_CONVERT=0`, `FX_FUND_NONBASE=1`, `BASE_FUND_BUFFER=1.03`, `HK_ENABLED=0` (both VM trading paths set 1); code flags `KILL_SWITCH=False`, `OWN_BASE_FUND=True`, `PARK_MODE="shadow"`, `MARKET_FILTER="shadow"`, constant `ENTRY_MOVE_MAX=0.10`; in the engine, `MODEL="D3E1"` (`engine/config.py`). The values a live run actually used are in `data/bot_state.json` `config` |
| Secrets | Never in the repo: `/root/oauth/`, `/root/telegram.env`, `/root/flex.conf` |

One caveat sits in the `ib_bot.py` header. On the socket backend, `connect_or_heal` runs before `--dry` takes effect, so a dry run can still kill a frozen Gateway.

**Where it lives in the code:** `engine/` (signal factory), `execution/` (VM programs and tests), `docs/index.html` (dashboard), `.github/workflows/` (cloud jobs). Start reading at `build_dashboard.main` and `ib_bot.run`.

## UK tax pipeline

The system keeps its own UK tax records by logging every fill and dividend with a sterling (GBP) value. The operator is a UK tax resident with a Hong Kong account, and HMRC (the UK tax authority) wants figures in pounds. None of this is tax advice; the dashboard itself says an accountant must check the figures.

### The flow at a glance

The pipeline runs inside `publish_state()` in `ib_bot.py`. That happens at the end of each trading run (23:35 UTC and the catch-up at 10:00 London) and after `ib_commands.py` handles a phone command. The hourly `publish_web.py` does not run it, and `--dry` skips it entirely.

```mermaid
flowchart TD
  P["publish_state() runs"] --> F["fills_capture.capture()"]
  P --> D["flex_dividends capture"]
  IB["IB trades, last 7 days"] --> F
  Q["Live IB FX quote"] --> F
  F --> L1["fills_ledger.jsonl"]
  X["IB Flex statement"] --> D
  E["ECB rate on payment day"] --> D
  D --> L2["dividends_ledger.jsonl"]
  L1 --> U["uk_cgt.build_report()"]
  L2 --> U
  U --> T["tax_report.json"]
  T --> G["git commit and push"]
  G --> W["Dashboard Tax tab"]
  W --> C["3 CSV exports"]
```

Two ledgers feed one report, which the bot pushes to GitHub for the dashboard to read. Each stage sits in its own `try/except` (error catcher), so a failed fills sweep cannot block the dividend sweep or the report.

### Step 1: capturing fills

A fill (or execution) is one real trade at the broker: some shares at one price. IB can split one order into several fills, as CRL's 8-share sale on 2026-09-11 arrived as 7 + 1. `fills_capture.capture()` calls `reqExecutions()`, which reads the Web API's `/iserver/account/trades?days=7`.

That endpoint often returns an empty list on a session's first call, so `ib_orders.trades()` tries up to 3 times. Each fill becomes one line of `data/fills_ledger.jsonl`. JSON Lines means one self-contained JSON record per text line, so new records are simply appended.

| Field | Meaning | Real example |
| --- | --- | --- |
| `execId` | IB's unique id for the fill | `000295b5.6aa8d41b.01.01` |
| `date`, `ts` | UTC day and minute | `2026-09-15`, `2026-09-15 07:02` |
| `symbol`, `con_id`, `exchange` | ticker, IB contract id, the venue it executed on (not always the home exchange) | `DBK`, `14121`, `IBIS` |
| `sec_type` | `STK` shares, `CASH` currency conversion | `STK` |
| `side` | `BOT` bought, `SLD` sold | `BOT` |
| `qty`, `price`, `ccy` | shares, price each, trade currency | `46.0`, `33.64`, `EUR` |
| `commission`, `commission_ccy` | broker fee and its currency | `3.0`, `EUR` |
| `gbp_rate`, `gbp_rate_commission` | pounds per 1 unit of `ccy` | `0.856465` |
| `source` | `api`, `estimate` or `manual` | `api` |
| `flags` | warnings about the row, such as `rate_missing`, `ccy_guessed`, `ccy_inferred` or `ccy_repaired` | `[]` |
| `order_ref`, `order_id` | who placed the order | only if the backend sends them |

`_append()` reads every `execId` already stored and writes only new ones. This dedupe (dropping duplicates) makes the sweep safe to repeat, because each 7-day window overlaps the previous one.

`order_ref` is IB's echo of the client order id the bot sends, which starts `mps-`. `earmark.bot_pocket` uses it to tell the bot's own HKD conversions from the operator's month-end one, and since 2026-11-09 the position cards read the order date stamped in it to count days held. The tax engine ignores it.

**Where a fill's currency comes from** (since 2026-11-09). IB's trades feed sends no currency at all, so it has to be worked out, in this order:

1. The Web API shim in `broker.py` looks up the venue the fill executed on in `execution/venue_ccy.py`, then IB's listing exchange for the contract, if the feed sends one.
2. If that gives nothing, `fill_row` takes the currency of an earlier ledger row for the same stock (the same `con_id`), else asks the venue table again, and flags the row `ccy_inferred`.
3. Only when both fail is the row booked as USD and flagged `ccy_guessed` (see Step 2).

Why it matters: an order sent through SMART, IB's router, can fill on an alternative venue rather than the stock's home exchange. On 9 November 2026 the bot's sale of 100 shares of 7272 (Yamaha Motor) at 1,711 yen filled on Japannext, which the table did not list. The row was written as a guessed USD fill, so the Calendar showed a HK$1.33 million gain and the tax report could not value the sale. The table now lists Japannext and Chi-X Japan as yen venues, the US-only venues a SMART order can fill on as dollar venues, and Copenhagen, Stockholm and Oslo in their own currencies. Swiss EBS is fixed to francs; it was listed as euros. SMART itself is a router, not a venue, and is never listed, because SMART fills arrive in several currencies.

**Repairing a guessed row in place.** After each sweep, `_heal_guessed_ccy()` looks at every share row still flagged `ccy_guessed`. If another row of the same stock with a known currency (for 7272, its 26 October buy on the Tokyo exchange) or the venue table now knows its currency, it rewrites that one line:

- the currency, and the fee's currency with it;
- the GBP rate the same day's sweep stamped on another row of that currency (for 7272, 0.00471524, from the 9 November USD.JPY conversion beside it). With no such row it uses a live rate only if the repair runs on the fill's own date. Otherwise it leaves the rate empty and flags `rate_missing`, rather than pass off another day's rate as that day's;
- the flags: `ccy_guessed` goes (and `rate_missing` too, when a rate was found), and `ccy_repaired` is added.

Every other line stays byte for byte as it was. The row is rewritten rather than corrected by a new line, because the dashboard and `ib_bot.ledger_entry_date` read every line, so a correction line would count the sale twice. A row it still cannot place is left alone and logged with its venue: "currency unknown - add the venue to execution/venue_ccy.py".

The same-stock lookup reads the ledger on its own, so a damaged ledger costs only that lookup: the sweep goes on with the venue table alone. The bot's HKD pocket comes out the same before and after the repair on the real ledger (`test_fills_ccy.py`).

Automatic capture began on 23 July 2026. Earlier trades are 16 seeded `source: "estimate"` rows built from IB average cost, flagged `seed`. Three trades placed by hand during the August gateway outage were added in a data commit as `source: "manual"`.

### Step 2: valuing everything in pounds

For fills, `ib_bot.py` passes `fx_rate_live(ib, ccy, "GBP")`. It reads IB's live quote (the midpoint of buy and sell prices) for the pair, its inverse, or a cross through USD. A rate remembered from an earlier run is refused, because it could be days old.

With no live rate, `gbp_rate` is `null` and the row is flagged `rate_missing`. A fill whose currency cannot be worked out (Step 1) is booked as USD, flagged `ccy_guessed`, and deliberately given no rate. `uk_cgt.py` treats any row without a `gbp_rate` as unvalued. Once the repair in Step 1 knows the real currency, the row takes the rate the same day's sweep used for that currency, and the sale is valued from then on: the tests expect the 7272 sale of 9 November to show proceeds of £806.78 and a loss of £27.86.

The rate is the quote when the sweep runs, not at the minute of the fill. A US fill at 14:30 UTC normally gets the 23:35 run's rate, the same UTC day. The dashboard's phrase "transaction-date rates" is true only in that sense.

Dividends use the ECB (European Central Bank) reference rate for the payment date, from frankfurter.dev with frankfurter.app as backup. Rows whose lookup fails are flagged `rate_missing`, and `_backfill_missing_rates()` retries them on later sweeps.

`repair_fx_ccy.py` was a one-off fix for an early bug. IDEALPRO (IB's currency venue) fills arrive with no currency, so they were guessed as USD. A 10 USD conversion into 1,562 JPY was booked as 1,562 USD, worth £1,155.37.

The script finds each CASH row's quote currency (the pair's second currency) from its conid via `ib_orders.fx_quote_ccy()`. It deletes the wrong rate rather than invent one, adds `rate_missing` and `ccy_repaired`, and writes only with `--apply`. Three ledger rows carry those flags today.

### Step 3: UK share matching

Capital gains tax (CGT) is charged on the profit when you dispose of (sell) an asset. UK law does not let you choose which purchase a sale came from. `uk_cgt.compute()` applies HMRC's identification rules per symbol, in strict order:

| Order | Rule | Sale is matched against | Label |
| --- | --- | --- | --- |
| 1 | Same day | buys of that symbol on the same day | `same_day` |
| 2 | 30-day ("bed and breakfast") | buys in the 30 days after the sale, earliest first | `30_day` |
| 3 | Section 104 pool | all older shares at their average cost | `s104_pool` |

"Bed and breakfast" means selling to book a loss and buying straight back; the 30-day rule matches the sale to the buy-back instead. The Section 104 pool is a running total of shares held and their combined GBP cost.

- Each buy enters at price plus its commission, converted at that buy's own rate.
- The same-day pass runs for every sale before any 30-day pass, a board-review fix from 2026-09-11.
- Fills of one symbol sold on one day merge into one disposal in `_merge_same_day()`.
- A sale under 31 days old gets `provisional_until` (sale date + 31 days), since a buy-back could still change it.
- Selling more shares than the ledger holds creates an `unmatched` slice with unknown cost.

**Worked example (made-up numbers).** ACME trades in USD, with a $1 fee on every trade.

| Date | Trade | GBP per USD | GBP figure |
| --- | --- | --- | --- |
| 2026-05-04 | buy 100 @ $10.00 | 0.80 | cost £800.80 |
| 2026-06-01 | buy 50 @ $14.00 | 0.78 | cost £546.78 |
| 2026-07-10 | sell 120 @ $15.00 | 0.76 | proceeds £1,368.00, fee £0.76 |
| 2026-07-10 | buy 20 @ $15.20 | 0.76 | cost £231.80 |
| 2026-07-25 | buy 30 @ $13.00 | 0.77 | cost £301.07 |

The 120 shares sold match in three slices. Same day: 20 shares costing £231.80. 30-day: 30 shares costing £301.07.

The last 70 come from the pool of 150 shares costing £1,347.58, so 70 × £8.9839 = £628.87. Gain = £1,368.00 − £0.76 − £231.80 − £301.07 − £628.87 = **£205.50**. The pool keeps 80 shares at £718.71, and running these rows through `uk_cgt.compute()` gives exactly these figures.

### Funds (ETFs): HMRC reporting and non-reporting funds

Since 21 Dec 2026 `uk_cgt.py` taxes a fund sale by the fund's UK status. Every ETF the account can hold is an "offshore fund" for UK tax. An offshore fund is a **non-reporting fund** unless it is on HMRC's list of approved reporting funds (Offshore Funds (Tax) Regulations 2009, reg 4(2)). `execution/uk_funds.py` holds one entry per fund: its ISIN, its IB symbol and currency, its dates on HMRC's list, how its payouts are taxed, and its financial year end.

| Fund status | How a sale is matched | Gain | Loss |
| --- | --- | --- | --- |
| On HMRC's list (GLD, QQQ, SMH, SHY, GDX, IEF, KWEB, PPLT, PALL) when the holding began | same day, 30 days, Section 104 pool (as a share) | capital gain (CGT, SA108) | capital loss |
| Not on the list (TBF, USDU, BIL, SLV, PDBC, TLT, XLK, SGOV, 3042, 3046 and every other ETF) | same day, 30 days, then the **latest earlier buy first**; no pool (TCGA s104(3), s106A(6)); label `lifo` | **offshore income gain**: income tax at the holder's rate, no £3,000 allowance, capital losses cannot reduce it (SA106, "Gains on disposal of holdings in offshore funds") | stays an allowable capital loss (reg 42) |
| On the list now, but the holding has units bought before its listing date (e.g. QQQ before 1 Oct 2024) | `lifo` | the pre-listing units' part of the gain is an offshore income gain, unless they stood at a loss on the day before the listing (reg 17(3)(d), reg 48(5)) or a reg 48 election was made: marked `oig_conditional`, for the accountant; later units' part is a capital gain or loss | capital loss |

The status is judged per **holding**: from when units are held until none are, counted after the same-day and 30-day rules. A holding begun before the fund's listing is matched latest-first; one begun while the fund was listed stays pooled. A round trip closed before a listing does not change how a later holding is taxed. How a holding that spans a listing is matched is not settled, so its sales carry a note: one that takes only later units is a capital gain; one that takes both, or pre-listing lots at a gain and at a loss, is taken lot by lot (a pre-listing lot's gain is the offshore income gain; a lot at a loss gives none and stays a capital loss), and the note gives the other reading, under which the sale is taken as a whole (a net gain is the offshore income gain; a net loss gives none, reg 42). A non-reporting fund's sale is taken as a whole. If its lots were at a gain and at a loss, the note gives the lot-by-lot reading too. Either way the sale carries `oig_other_reading_gbp`, the income gain on the other reading. The year counts such sales (`oig_other_reading`, with `oig_other_reading_gbp` against `oig_other_reading_this_gbp`), and the Offshore income gains card shows both figures. `oig_conditional` counts only sales with an offshore income gain that depends on the units' value on the eve of listing. If a fund leaves HMRC's list, a sale made while it was listed keeps its match. The whole gain on a later sale is an offshore income gain. A reg 100 election (deemed sale and buy-back on that date) makes only the gain up to it a capital gain; the gain after it is still an offshore income gain. The sale is marked for the accountant. So is a holding still open after the date, as the election goes in the return for the tax year that contains it.

- A fund disposal carries `fund` (ISIN, `hmrc` status, list date), `tax_treatment` (`capital_gain`, `capital_loss`, `offshore_income_gain` or `unknown`), `cgt_gain_gbp` (its CGT figure: nil for an offshore income gain) and, where an offshore income gain can arise, `oig_gbp`. `gain_gbp` keeps the computed gain. `fund_note` holds the open points, shown in amber on the Tax tab and in the CSV `note` column.
- The year totals use `cgt_gain_gbp`, so an offshore income gain is in none of the CGT gains. A year with a fund sale adds `fund_disposals`, `oig_disposals`, `oig_gbp` (captured basis), `all_oig_gbp`, `oig_estimated`, `oig_unvalued`, `oig_conditional` and `eri_pending`. Fund sales still count in the disposal count and the SA108 proceeds: HMRC's SA108 notes do not say otherwise, so the accountant should confirm.
- Live fills carry no security name, so funds are known by symbol. An ETF named in the repo's lists but missing from the table (`uk_funds.OTHER_ETFS`, which includes every ETF in the engines' lists, or a seed row whose name says ETF) is treated as non-reporting (the law's default) and flagged `not_in_table`. A traded symbol that is in neither the fund table nor the share lists (`data/universe.json`, `data/company_names.json`) is listed in `check_symbols`, and the Tax tab asks for it to be checked: if it is an ETF it must be added, as until then it is taxed as a share. Its rows in the CSV files say so in the `note` column, payouts included: if it is a bond ETF its payout may be interest. A fund the bot can buy must have an entry: `test_uk_funds.py` t8 checks V19's funds, the SGOV park and the page's fund list, and t16 checks every fund-like name in `company_names.json` and every ETF in `engine/universe.py` and `engine/v19_runtime/engine/universe.py`.
- **Excess reportable income.** A reporting fund's holders at the end of its reporting period are taxed on the income it reports but does not pay out, on the "fund distribution date" six months later, and that amount is added to the units' cost (regs 94, 99). The per-unit figure comes from the fund's yearly UK report and is typed into `execution/uk_fund_eri.json`. `tax_report.json` then carries `eri`: one item per period end at which the account held units, valued, or marked `missing` until it is typed in (`awaiting_report` while the fund's six months to publish have not run out). Units held are counted after the 30-day rule, so a sale just before a period end that is bought back within 30 days still counts (reg 94(3A)). A sale after a period end whose amount is not entered yet carries `eri_pending`: its cost will rise. A dividend-type amount is added to the year's dividend figures (`eri_dividend_gbp`, inside the £500 allowance test), an interest-type one shown with the bond-fund interest; the dividends CSV carries them as `excess_reportable_income` rows. A dividend-type item not yet valued is named under the allowance verdict, which may then be understated. A value in `uk_fund_eri.json` that is not a number is treated as not entered, and the item shows "entry not usable". A file that is not valid JSON is treated as empty; a byte-order mark (which some Windows tools add) is fine. Both are listed in the report's `warnings`, which the Tax tab shows in a "To check" box at the top.
- **Fund payouts.** A fund with more than 60% of its assets in interest-bearing investments pays interest for UK tax, not a dividend (ITTOIA 2005 s378A). Such a payment has `income_type: "interest"` and is totalled apart (`interest_gross_gbp` and friends), outside the £500 dividend allowance. A fund's cash rows group under its table symbol, so IB's `SQQQ.OLD` adjustments meet SQQQ's payments.
- **Refreshing the list.** HMRC updates its list monthly. Download it from gov.uk ("Offshore funds: list of reporting funds"), search each ISIN in `uk_funds.py`, and update `reporting` and `LIST_DATE`. The 4 Dec 2026 list was checked on 21 Dec 2026.
- **Points for the accountant**, marked on the Tax tab: whether a non-reporting fund sale counts in the SA108 disposals and proceeds; whether same-day matching applies to such units; each fund's interest or dividend label (from its published holdings); whether HMRC treats a US trust-form fund's payouts and excess reportable income as dividends or as miscellaneous income (reg 96, HS265: shown on the payout list and in the excess income card); whether SLV, 3042 and 3046 (trusts holding bullion or coins, `transparent: "unclear"`; PPLT and PALL are marked the same but are reporting funds) are transparent funds, on which no offshore income gain arises (reg 29); the conditional, mixed-holding and leaving-the-list cases above. The rates printed are England, Wales and Northern Ireland's; an offshore income gain is non-savings income, so a Scottish taxpayer pays Scottish rates.

**Tax years.** `tax_year_of()` starts each year on 6 April, using the fill's UTC date. A sale on 2027-04-05 is in `2026/27`; one on 2027-04-06 is in `2027/28`.

### What tax\_report.json holds

`uk_cgt.build_report()` writes one JSON file with these top-level keys:

| Key | Holds |
| --- | --- |
| `generated`, `coverage_start` | build time; date of the first non-estimate row (`2026-07-23`) |
| `years` | CGT totals per tax year |
| `disposals` | one record per disposal, with `slices` showing each match |
| `open_positions` | what is left in each pool: `qty`, `cost_gbp`, `estimated` |
| `fx_conversions` | CASH rows with a `gbp_value`, for reference only |
| `dividends` | `payments`, `years`, `allowance_gbp`, `undated_rows` |
| `eri` | only when a reporting fund was held at a period end: `items` and `years` (see Funds) |

Flags decide which totals a disposal joins. `basis_quality: "ESTIMATED"` means a seed row or a missing rate touched it. `proceeds_unvalued` sales are in no GBP total, and `cost_unknown` sales count their proceeds but have a `null` gain.

Each year carries two sets of totals. `proceeds_gbp`, `gains_gbp`, `losses_gbp` and `net_gain_gbp` use captured rows only; the `all_*` versions count every valued disposal. The 2026-09-17 09:00 UTC report shows 20 disposals in 2026/27: captured net gain £203.06, best-estimate net loss £1,107.25.

CASH rows never enter matching. Currency gains on cash are outside CGT for individuals since 6 April 2012 (TCGA 1992 s252), so they are only listed.

### Dividends via the Flex query

Dividends arrive as cash credits, not trades, so the fills sweep never sees them. `flex_dividends.py` pulls them from IB's Flex Web Service, which returns a saved report (a "Flex query") as XML.

| Stage | What the code does |
| --- | --- |
| Config | reads `FLEX_TOKEN` and `FLEX_QUERY_ID` from `/root/flex.conf`; without them it silently does nothing |
| Fetch | `fetch_statement()` sends SendRequest, then polls GetStatement up to 6 times, 5 s to 30 s apart |
| Parse | keeps `CashTransaction` rows typed Dividends (`dividend`), Payment In Lieu Of Dividends (`pil`), Withholding Tax (`wht`); skips SUMMARY rows |
| Id | IB `transactionID`, else a content hash; descriptions pass through `ib_web.redact()` to hide the account number |
| Throttle | one successful sweep per day; at least 3,600 s between failed attempts |

The throttle exists because about 144 requests a day once made the Flex service reply "Too many failed attempts". `DIVIDENDS_SETUP.md` says the hourly publish runs this sweep, but in the current code only `publish_state()` does.

Withholding tax is tax the paying country keeps back before paying you. A payment in lieu (PIL) is a substitute payment made while your shares are lent out. `dividends_section()` attaches each withholding row to the nearest same-symbol payment within 10 days (`WHT_MATCH_DAYS`), else keeps it as a `wht_adjustment`.

The gross dividend is the UK-taxable amount; withholding is shown for Foreign Tax Credit Relief, never subtracted. Say a US stock pays $40.00, $12.00 (30%) is withheld, and the rate is 0.74. Gross is £29.60, withheld £8.88, net £20.72, and £29.60 counts against the £500 allowance (`DIVIDEND_ALLOWANCE_GBP`).

The page warns when US withholding tops 20%. A code comment records every 2026/27 US dividend at 30%, double the 15% treaty rate. The page tells the operator to check the W-8BEN form (the US form claiming treaty residence).

### What the Tax tab shows and exports

The dashboard's History view has two chips, Activity and Tax. Tax mode fetches `data/tax_report.json` from the repo's raw GitHub URL, with one chip per tax year. From top to bottom it shows:

- a banner with the coverage start;
- a summary with a bar against the £50,000 SA108 proceeds trigger and a bar against the £3,000 annual exempt amount;
- a status line, "Likely SA108 filing required" when proceeds pass £50,000 or gains before losses pass £3,000;
- one card per disposal, with rule pills, warning pills and a tap-to-open cost breakdown;
- for a year with a fund sale, an "Offshore income gains" card, and on each fund sale a pill with its HMRC status and treatment;
- open positions at pool cost (a fund with its status and the date first held), any excess reportable income due, the dividend summary, an "Interest from bond funds" summary, the payment list, and currency conversions.

SA108 is the capital gains section of the UK tax return. The annual exempt amount is the gain a person may make each year tax-free.

The "Export for accountant (3 CSV files)" button downloads spreadsheet-ready text files:

| File | Contents |
| --- | --- |
| `uk_cgt_disposals_<year>_<yyyymmdd>.csv` | chosen year's disposals: rules, proceeds, rate, fees, cost, gain, basis quality, provisional date; schema 3 adds at the end `tax_treatment`, `cgt_gain_loss_gbp`, `offshore_income_gain_gbp`, `fund_isin`, `hmrc_status` |
| `raw_trades_<year>_<yyyymmdd>.csv` | every disposal in the report (all years) as SELL rows, plus open pools as HOLD rows; no buys; ends with `fund_isin`, `hmrc_status` |
| `uk_dividends_<year>_<yyyymmdd>.csv` | chosen year's payments in local currency and GBP, status `captured` or `AWAITING_FX_RATE`; ends with `income_type` (`interest` for a bond fund) and `fund_isin` |

### Known limitations

- **Corrected fills.** `uk_cgt.py` reads "later lines win (corrections)", but `_append()` drops any row whose `execId` is already stored. A corrected copy under the same id is lost; one under a new id would count beside the original.
- **Unrated fills stay unrated.** Unlike dividends, nothing re-prices a fill flagged `rate_missing`. It stays out of GBP totals until someone fixes the ledger by hand. The one exception, since 2026-11-09: a row whose currency was guessed and is later repaired takes the rate the same day's sweep stamped on that currency, when there is one, or a live rate if the repair runs on the fill's own day.
- **Same-ticker pooling.** Since the V19 records work, `security_keys()` keeps one ticker apart only where the ledger proves two securities (two currencies, or two contract ids held at once); otherwise matching is by symbol.
- **Fund status is a snapshot.** `uk_funds.py` records HMRC's list as checked on its `LIST_DATE`; HMRC can add a fund later with an earlier start date. Seeded buys (dated 2024-01-01 as placeholders) make any holding-period test on them meaningless.
- **Venue currency map.** Fills carry no currency, so `execution/venue_ccy.py` infers it from the venue (since 2026-11-09; it was `broker._EXCH_CCY`, which is now another name for the same table), and an earlier row of the same stock can answer too. A venue that is in neither still gets a USD guess and no rate until it is added; `bot.log` names it. LSE maps to GBP, but London quotes are in pence and the bot skips GBP entries. The code does not say whether London fill prices would also be in pence.
- **Unpushed rows.** The hourly `git reset --hard` can wipe ledger rows not yet pushed. A later sweep restores them only while the fill is inside IB's 7-day window.
- **No corporate actions.** No code handles share splits, mergers or ticker changes.
- **Hard-coded thresholds.** The £500 allowance lives in `uk_cgt.py`; £3,000 and £50,000 live in the page's JavaScript.

### Where it lives in the code

| File | Role |
| --- | --- |
| `execution/fills_capture.py` | fill sweep, dedupe, estimate seeds, a missing currency filled in (`known_ccys`), guessed rows repaired in place (`_heal_guessed_ccy`) |
| `execution/venue_ccy.py` | the venue → currency table (`EXCH_CCY`, `ccy_for`) |
| `execution/broker.py` | `reqExecutions()` shim, which reads that table (`_EXCH_CCY` is another name for it) |
| `execution/ib_bot.py` | `publish_state()` runs the stages; `fx_rate_live()` |
| `execution/uk_cgt.py` | share matching, dividend totals, `data/tax_report.json` |
| `execution/uk_funds.py`, `execution/uk_fund_eri.json` | each fund's UK status and payout type; excess reportable income typed in from the funds' reports |
| `execution/flex_dividends.py` | Flex pull, ECB rates, `data/dividends_ledger.jsonl` |
| `execution/repair_fx_ccy.py` | one-off FX currency repair |
| `execution/test_uk_cgt.py`, `execution/test_dividends.py`, `execution/test_fills_ccy.py`, `execution/test_uk_funds.py` | golden tests |
| `docs/index.html` | `renderTaxMode()`, `exportTaxCSV()` |
| `DIVIDENDS_SETUP.md` | one-time Flex setup |

## Operating runbook

Day to day, running this system means reading one Telegram message and glancing at two dashboard tabs. You act only when something is flagged. Everything else runs unattended on the Oracle VM (a rented, always-on Linux computer) and on GitHub, and all times below are UTC.

### The daily routine

Cron (the Linux scheduler) starts the VM's programs. GitHub Actions (GitHub's hosted job runner) builds the signals.

| Time (UTC) | What runs | What you look at |
| --- | --- | --- |
| Hourly at :05 | GitHub Actions rebuilds the signals and redeploys the dashboard. Its first step also checks the VM is still publishing | Nothing, unless a build fails or "VM SILENT" arrives |
| Hourly at :25 | VM pulls the latest code — **the only job that does**, apart from the 23:35 line pulling for its own run — then `publish_web.py` refreshes account data | "synced" time on the Positions tab |
| 23:35 | `ib_bot.py` trading run; normally decides every market. Pinned to UTC on 2026-09-25, so the October clock change does not move it | History rows stamped 23:35 |
| 23:40 (22:40 in summer) | `daily_signal.py` sends the Telegram digest. Its crontab line is London time, so in winter it runs five minutes after the 23:35 run, and in BST *before* it | The digest (checklist below) |
| 10:00 (09:00 in summer) | Catch-up trading run, via `monday_catchup.sh` at 10:00 London time; a 12:00 London retry exits at once when the 10:00 run succeeded (marker `/root/ran_<date>`). Decides the US on its previous close - the decision that counts when the 23:35 run deferred the US because no build started between the US close + 90 min and 23:35 - and Japan; defers Europe, which is trading. Hong Kong is in practice left to 23:35: in winter the clock passes it at 10:00, but the build in hand normally started at about 09:05, before its 09:40 settle, unless GitHub ran it 35+ minutes late; the 12:00 retry is past it on any build. On such a run new HK buys also need `HK_ENABLED=1`. The 2026-10-27 10:00 run lacked it; the owner added it to the script at 20:51 UTC that day, so the catch-up carries it from 2026-10-28. Runs whatever code the last :25 left | History rows stamped 10:00 (09:00 in summer) |
| Every 10 min | `ib_commands.py` carries out phone commands, unless a trading run holds the run lock — then they wait for the next poll | Only after you tap a button |
| Every 2 min | `telegram_poll.py` answers `/update` and delivers queued alerts | Any alert |

A market is "deferred" (left for a later run) from its open until 90 minutes after its close. It is also deferred when the newest signal build started before that point. Orders sent at 23:35 wait at IBKR for each market's open: Tokyo 00:00, Hong Kong 01:30, then Europe and the US.

```mermaid
flowchart LR
  A[":05 signal build"] --> B[":25 VM pull + publish"]
  B --> D["23:40 Telegram digest"]
  B --> C["23:35 trading run"]
  D --> E["You read the digest"]
  C --> F["Check Positions, History next morning"]
  E --> F
  C --> G["Orders wait for the open"]
  G --> H["10:00 catch-up: US and Japan"]
```

Builds feed the publishes, the digest and the run. In BST the digest lands just *before* the night's run, so it tells you what the run is about to do; in winter it lands five minutes after it. The History rows the next morning tell you what the run did.

Daily checklist:

- **Digest "Notes".** "Book: LIVE from IB" means IBKR reads work. "Kill switch: off" is normal since 2026-10-26: entries (buys that open positions) are not gated on the NetLiq peak.
- **Published rules.** `data/bot_state.json` `config` holds the rules the last live run used: `sizing` "free_cash/free_slots", `max_order_base` 50000, `kill_switch` "off", `crypto_entries` "blocked", `entry_order` "tier, then score, then 90-day momentum", `park_mode` "shadow", `market_filter` "shadow", `commit` the code it ran, and under `env` only the variables you meant to set on the VM (`HK_ENABLED`, `IB_BACKEND`, `CONFIRM_FIRST`). Each live run overwrites `config`, and its `at` says which run it was. The 23:35 line and the catch-up have separate environments, so check both; both should show `hk_enabled` true. Both checks after the 2026-10-27 release passed: the 23:35 run that evening showed the new `entry_order` and a `market_filter` block, and the 2026-10-28 10:00 catch-up showed `hk_enabled` true (it was false on 2026-10-27, before the owner added `HK_ENABLED=1` to the script). Anything else in `env` - a leftover `MAX_ORDER_BASE` or `DAILY_LOSS_KILL` - is overriding the code; remove it from the crontab.
- **Cash parking.** `/root/bot.log` has one `park (SHADOW - nothing placed)` line per run, saying what it would park or unpark in SGOV. Nothing is placed: a live mode is not built, and it is low priority (see [Idle USD and SGOV](#idle-usd-and-sgov-shadow-only)).
- **Market filter (shadow).** The Positions strip "Market filter · log only", the digest's "Market filter (log only)" line and `/root/bot.log` show each market against its 100-day average. A BUY in a market that is below still goes out; History tags it "filter would have skipped", and the Growth card's "you with market filter (shadow)" line takes it out. Nothing to do: read the record over time before anyone builds a live mode.
- **Digest "Problems".** Each line names a data or connection failure. The tables below explain them.
- **Digest SELL and BUY lists.** They replay the bot's rules offline, so they show what the 23:35 run is expected to send (in BST the digest runs first, at 22:40). Check them against the History rows the next morning. "DECIDED AFTER THE CLOSE" lists names still waiting.
- **Positions tab.** Check for a red "Bot data Nh old" box and for amber warnings in the "HKD — not trading capital" card. Normally there are none.
- **History tab.** The newest rows should have no REJECTED label and no HALT row.

Under the old D3+E1 model, ignore the digest subtitle "Manual mode — IB gateway down": it is fixed text that appears whatever the connection state. With V19 live it is not shown. Send `/update` to the Telegram bot for a fresh report at any time. It does not reset the "Since last digest" figure.

#### Done on 25 September 2026: the October clock change

The VM's crontab runs on `CRON_TZ=Europe/London`. When UK clocks went back on **Sunday 25 October 2026**, the old nightly trading line `35 0 * * *` would have moved from 23:35 UTC to **00:35 UTC**, which is 09:35 in Tokyo — inside the Japanese session. Japanese holdings would then have been deferred on weekdays: no exit, no stop ratchet, no entry.

Fixed: the trading line now sits between `CRON_TZ=UTC` and `CRON_TZ=Europe/London` as `35 23 * * *`, so it lands at 23:35 UTC all year. If you ever rebuild the VM, dump the live crontab first (`sudo crontab -l`) and keep that bracket, and check the digest and catch-up lines at the same time; `execution/vm_ops/crontab.reference` holds the text read on 2026-10-27.

### Month-end deposit: convert, earmark, withdraw, clear

The earmark is an amount of HKD that the bot must not treat as trading capital. It is a single number stored in `/root/excluded_cash` on the VM. Every program subtracts it from NetLiq (net liquidation value: what the account would be worth if everything were sold now).

The subtraction is capped at the HKD actually held, not counting HKD the bot can prove it bought itself. It used to matter twice - each position's budget was NetLiq ÷ 15, and the kill switch stopped buying once NetLiq fell 8% below its peak. Since 2026-10-26 neither reads NetLiq (entries are sized from free cash, which leaves the HKD balance out, and the switch is off), but it still sets the NetLiq on the dashboard and in the P&L calendar.

1. **Month-end, deposit day.** When the GBP lands, convert it to HKD yourself in IBKR. The bot never sells HKD that is not provably its own (only its stamped pocket), but converting into HKD is allowed. Until you convert, the GBP is left out of the cash the bot sizes entries on, though it can still fund a conversion.
2. **Same day, before the next trading run.** On the Positions tab, type the HKD amount (digits only) into the earmark card and tap **Set**.
3. **Within about 10 minutes.** The page has opened a GitHub issue titled `EARMARK: 20900`. `ib_commands.py` writes the number and republishes, and the card shows "Earmarked — excluded from the pool 20,900".
4. **Start of the month.** Withdraw the HKD in IBKR. The capped exclusion shrinks along with the balance, so NetLiq does not drop.
5. **Same day.** Type 0 and tap **Set** to clear the earmark.

Why same day, and before a run? GBP that has not been converted is ordinary non-HKD cash, and the bot may use it to pay for a US or European buy. A marker set before the conversion excludes almost nothing, because it is capped at the HKD held.

Worked example: NetLiq is HK$215,000, and a GBP 2,000 deposit converts at 10.45 into HK$20,900.

|  | Earmarked the same day | Forgotten |
| --- | --- | --- |
| NetLiq on the dashboard and in the Calendar | 215,000 | 235,900 |
| Cash the bot sizes entries on (since 2026-10-26) | unchanged: the HKD balance is left out | unchanged: the HKD balance is left out |
| Positions card | "Earmarked — excluded from the pool 20,900" | amber "20,900 HKD is NOT earmarked" warning |
| After the withdrawal | 215,000, nothing happens | NetLiq drops 20,900, and the Calendar shows a fake loss that day |

Before 2026-10-26 a forgotten earmark also did harm in the bot: each position's budget was NetLiq ÷ 15 (15,727 instead of 14,333), and the kill switch's peak rose to 235,900, so after the withdrawal 215,000 < 235,900 × 0.92 = 217,028 and buying halted.

**Earmark it; do NOT enter it in `flows`.** This is the whole rule, and it is worth being precise about because it was changed and changed back.

The Calendar tab's P&L (profit and loss) subtracts a hand-kept `flows` list in `data/netliq_history.json`. Published NetLiq is *already* net of earmarked cash, so money earmarked on the day it lands never reaches the day-end NetLiq figure at all. It needs **no** `flows` entry, and the dashboard adds **no** part of the earmark change back into any P&L figure. Entering the pass-through in `flows` as well would subtract it twice.

Between 2026-09-19 and 2026-09-22 the dashboard did add the day's earmark change back into its P&L. That turned the monthly pass-through into a fake gain on the deposit day and a fake loss on the withdrawal day, about 18,559 HKD each way. It was removed on 2026-09-22. **Any operating note that tells you to add a pass-through to `flows`, or that describes the earmark change as part of P&L, is out of date and wrong.**

A deposit or withdrawal of genuine trading capital — money that stays in the account and is not earmarked — *does* need a `flows` entry, for example `{"d": "2026-10-01", "amt": -20000, "note": "withdrawal"}`.

| Kind of money | Earmark it? | `flows` entry? | Anything for the kill switch? |
| --- | --- | --- | --- |
| Month-end GBP passing through (deposit, convert to HKD, withdraw next month) | Yes, the same day it becomes HKD; send 0 when it leaves | **No** | No |
| Trading capital added or taken out for good | No | **Yes**, dated the day the money moved | No - the `flows` entry is all it needs (since 2026-10-23) |

The kill switch reads the same `flows`, so nothing else is needed. Check the file with `python -m json.tool data/netliq_history.json`, then pull, commit and push.

### Selling by phone

Each bot position on the Positions tab has a **Sell on IB** button. The first tap asks for a GitHub fine-grained token, a password stored only on that device and limited to Issues read/write on this repository.

```mermaid
flowchart LR
  A["Tap Sell on IB"] --> B["Issue: SELL: DELL 4"]
  B --> D["ib_commands 10-min poll"]
  D --> E["Subtract working SELLs"]
  E --> F["Market SELL at IBKR"]
  F --> G["History row"]
  E --> H["Telegram alert if not sent"]
  F --> H
```

Your tap becomes a GitHub issue, and the VM poller turns it into an order or an alert.

The poller only acts on issues that meet three conditions. The repo owner (`btctree`) opened it, it is under 48 hours old, and its whole title is `SELL: SYM` or `SELL: SYM QTY`. The order is a market order (sell at the best available price), and a closed market holds it until the open.

The quantity is at most the shares held, minus every SELL already working. Example: at 23:35 the bot sent a trailing-stop exit, SELL 4 DELL, which waits for the US open. At 08:00 you tap Sell on DELL. The poll finds 4 shares already on their way out, sends nothing, and Telegram says "PHONE SELL not sent: a sell of 4 DELL is already working".

A sell that IBKR refuses, or that matches no position, is marked done and never retried. Tap again if you still want out.

### What each Telegram alert means

Alerts are first written as files in `/root/alert_outbox`, and the 2-minute poller sends them. A Telegram outage therefore delays alerts but does not lose them.

| Alert starts with | Meaning | What to do |
| --- | --- | --- |
| EXIT REFUSED by IB: SELL 22 XYZ | IBKR refused a bot exit (a sell that closes a position) | Read "IB said". Sell by phone if you want out now |
| XYZ exit still refused - attempt 3 | A later run sent the same exit and it was refused again | Repeated refusals suggest a lasting cause. Sell by hand |
| XYZ: the exit IB accepted at ... did not complete | An accepted exit expired, was cancelled or only partly filled. A new exit was sent | Check History and Positions after the open |
| XYZ: the exit from ... never completed, and its condition has cleared | The exit rule no longer fires. The bot keeps the shares and will not resend | Decide yourself: hold, or sell by phone |
| XYZ exit (...): ... two instruments share one IB symbol | `state.json`'s map points to a different listing than the one held | Compare `state['map']` with the IBKR positions |
| Signals are stale: the newest build started ... | No fresh signal build for over 26 hours | See "A signals build failing" |
| After-close update missing: the newest signals build started ... | The run read a build from before that market's settled close, so its holdings and candidates there wait for the next run, which the message names | Nothing urgent. Check `/root/post_close.log` and GitHub's Actions tab for the 22:40 push build; if a SELL matters now, sell by phone |
| US close of ... is being MISSED | The same close is still undecidable and the next run will judge a later close (or find the market open): buys signalled on that close are skipped, and its holdings are next checked on a later close. Europe is one message for all its exchanges | Check the Actions tab (a failed or missing push build) and `/root/post_close.log`; start a build with **Run workflow** if a run is still ahead; sell by phone if a holding must go |
| Trading run DIED at HH:MM UTC | The whole run raised. Exits, ratchets and entries did not all complete, so a SELL the digest listed may never have been sent | Check History on the dashboard, then `bot.log` on the VM. Nothing retries before the next scheduled run — sell by phone if something needed to go out |
| Trading run SKIPPED at HH:MM UTC | The run could not take the run lock in 600 s. Nothing was read or sent. The message names the lock holder | Another order-sending process is stuck. Check it on the VM; the lock frees itself when that process exits |
| SYM: the signal build has no product card for it (404) | A held position is not being managed at all: no trailing stop, no regime break, no time stop | Usually a Yahoo rename or a failed `analyze()`. Fix the symbol in `state['map']`, or exit by hand. Repeats once a day while it lasts |
| Phone commands are NOT being read | The poller cannot fetch the GitHub issues, or cannot read its done-list. Anything you tap is NOT executed, whatever the phone said | If it names `commands_done.json`, repair that file by hand as a JSON list of issue numbers — do not delete it. Otherwise check GitHub and the VM's network. One alert per outage |
| VM SILENT: bot_state.json was last published ... | Sent by GitHub, not the VM: the VM has not published for over 3 hours. While it is down, no stops and no exits run | Treat as urgent. Check the instance is up, then cron, disk and the IB session. This is the only alert that survives a dead VM |
| PHONE SELL REFUSED by IB | IBKR refused your order, so nothing was sold | Read "IB said". Tap again if wanted |
| PHONE SELL did nothing: no held position matches | That symbol is not held | Check the symbol |
| PHONE SELL not sent: a sell of ... is already working | Working SELL orders already cover the holding | Tap again only if that order ends unfilled |
| PHONE SELL waiting: ... | IBKR positions or orders could not be read. Retried every 10 min for up to 48 h | If it persists, see the OAuth section |
| Phone command did not complete | The poll crashed, often on an IBKR session error. Retried every 10 min for up to 48 h | Same as above |

### Other warning signs

| Where | What you see | Meaning | What to do |
| --- | --- | --- | --- |
| Positions tab | Red "Bot data 3h old" | No account data published for over 2 hours | Usually an IBKR session or VM problem. See the OAuth section |
| History tab | `HALT ENTRIES` row | The kill switch tripped. Exits still run. None appear while the switch is off (since 2026-10-26) | See the kill-switch section |
| History tab | "filter would have skipped" label | The shadow market filter would have stopped this BUY; the order was sent anyway | None. It is a record for the filter study |
| History tab | REJECTED | IBKR refused the order when it was sent | See "A REJECTED row" |
| History tab | NOT FILLED on a currency row | IBKR accepted the conversion but did not fill it, so the buy it was paying for was skipped | Nothing. The next run checks again |
| IBKR app | Order "PreSubmitted" | The order is waiting for a closed market to open | Expected. There is deliberately no holiday calendar |
| Digest Problems | "IB read failed (...) - falling back" | The digest could not read IBKR | See the OAuth section |
| Digest Problems | "HK entries are switched off" | `HK_ENABLED` is 0 for that process. In an `/update` reply this is expected: `telegram_poll.py`, which builds it, runs without `HK_ENABLED`. In the nightly digest it means its cron line lost the setting | For the nightly digest, check `sudo crontab -l` for `HK_ENABLED=1` on the `40 23` line |
| bot.log | "LSE prices are in pence and not scaled yet" | London (GBP) buys are skipped for now | None |
| bot.log | "a working order's cash could not be reserved ... NO entries this run" | A working order has no limit price (a hand MARKET buy), a conversion's cost is unknown, or the order book could not be read, so its cash is unknown. Exits ran and state was saved | Check IBKR's open orders; the next run tries again |
| bot.log | "skip X: IB's quote ... beyond the 10% guard" | IBKR's price and the signal price disagree by more than 10%, so one of them is wrong. Nothing is bought | None, unless it repeats for the same name |
| bot.log | "skip X: crypto is not traded by this bot" | Crypto entries are blocked since 2026-10-26 (no PAXOS at IBKR HK) | None |
| bot.log | "skip X: IB could not qualify" | No listing on that exact exchange. The bot never guesses another one | None. CHF, DKK, SEK and NOK names always stop here |
| bot.log | "!! run aborted (...)" | The run crashed, but `state.json` was saved first | Read the error. The next run carries on |

### Reaching the VM and reading bot.log

The VM's SSH key (the file that unlocks an encrypted remote login) is `~/mp_vm_key` in Oracle Cloud Shell. Cloud Shell is the browser terminal in the Oracle Cloud console. The key is not on the desktop.

Send each command as a single `ssh` line from Cloud Shell. Pasting into an open VM session garbles the text.

```bash
ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo tail -n 150 /root/bot.log'
ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo grep -nE "KILL-SWITCH|REJECTED|run aborted|Traceback" /root/bot.log | tail -n 40'
ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo crontab -l'
```

You need `sudo` (run as administrator) because the jobs run as root and the OAuth keys are in `/root/oauth/`. `/root/bot.log` is the log path used by the repo's cron scripts. `sudo crontab -l` shows the live schedule and log paths. The repo's `crontab.reference` holds the text read on 2026-10-27: after any change on the VM, copy the new text into it.

A healthy 23:35 run looks roughly like this (made-up values):

```text
[bot] signals 2026-10-27: 9 BUY candidates
[bot] rules: 15 slots sized free cash / free slots, cap 50,000 HKD, kill switch off, kill switch with timer 8% / 20 weekdays, log only, crypto entries blocked, cash parking shadow, market filter shadow, HK entries on, FX_CONVERT off
[bot] market filter (SHADOW - log only, every order is sent as without it): US above +0.26% (bar 2026-10-27) · HK below -6.60% (bar 2026-10-27) · ...
[bot] connected via IBKR Web API (OAuth) — LIVE account
[bot] kill switch: OFF (code flag KILL_SWITCH, owner decision 2026-10-26) - entries are not gated on the NetLiq peak
[bot] kill switch with timer (SHADOW - log only, every order is sent as without it): would not block - NetLiq 220,915 is 4.23% below the peak 230,661 (trading wealth, 2026-10-13); the 8% line is 212,208; closes to 2026-10-27
[bot] NetLiq 220915 HKD | 13 positions
[bot] EXIT DELL: trailing stop 118.40
[bot] SELL 4 DELL @ MKT-open (USD)
[bot] sizing: free cash 46,000 HKD (USD 45,100, own HKD 900) / 3 free slot(s) = 15,333 per slot, cap 50,000
[bot] park (SHADOW - nothing placed): spendable USD 6,393 after entries, keep 8,893 (3 slots of 23,255 HKD), SGOV held 0 -> nothing to park or unpark
[bot]   bot state published to dashboard
[bot] done.
```

The `rules:` line is the quickest check of the switches: on the catch-up run it says `HK entries on` only from 2026-10-28.

### Kill switch tripped: what to check, and how to re-risk

**The kill switch is off since 2026-10-26** (`KILL_SWITCH = False` in `ib_bot.py` and `daily_signal.py`), so it cannot trip; this runbook applies only if it is switched back on. The kill switch with a timer runs in shadow only (see [The kill switch with a timer](#the-kill-switch-with-a-timer-shadow-log-only)): its `WOULD BLOCK` log line, its "kill switch would have blocked" History label and the status sentence on the Growth card mean that nothing was blocked, and there is nothing to do. Never switch it off with `DAILY_LOSS_KILL=0` - that blocks entries on every day that is not a new high.

The kill switch blocks new buys when NetLiq is more than 8% (`DAILY_LOSS_KILL=0.08`) below the account's peak. Exits still run. There are three kinds: regime break (a close below the 200-day average), trailing stop (a sell level that rises with the price) and a time stop after 60 weekdays.

You will see `KILL-SWITCH: ... ENTRIES BLOCKED` in bot.log, a `HALT ENTRIES` row in History, and "Kill switch: ACTIVE" in the digest. Each names the NetLiq and the peak it compared.

**Since 2026-10-23 the peak is net of deposits and withdrawals, and recomputed on every run** (`execution/kill_switch.py`, shared by the bot and the digest). It is the account's best day-end *trading wealth* - NetLiq minus the net money paid in so far, from `flows` in `data/netliq_history.json` - expressed in today's money. Nothing is remembered between runs, so there is no stored peak to reset.

1. **A deposit or withdrawal of trading capital tripped it?** Make sure it is in `flows`, dated the day the money actually moved, and push. The next run recomputes the peak and resumes buying. An entry made a day late, or corrected, heals itself the same way.
2. **A genuine loss?** The pause is intentional: buying resumes on its own once the account is back within 8% of its peak. To re-risk earlier, as a deliberate decision, set `"_kill_peak_since": "YYYY-MM-DD"` in `/root/multi-product-signals/execution/state.json` - the peak is then taken only from that day on. Remove the key to go back to the full history.

   Edit `state.json` only while no run is active: a run saves its own copy when it ends and would overwrite your edit. Check first with `ssh -i ~/mp_vm_key opc@<vm-ip> 'pgrep -fa "[i]b_bot.py"'` (prints nothing when idle). A date in the future is refused with a warning, so a typo'd year cannot quietly switch the gate off.

Editing `_peak_netliq` does nothing any more: it is only a report of the peak the last run used. When `data/netliq_history.json` cannot be read the bot falls back to that stored figure and says so loudly in the log.

Example: the account's best day-end value is 230,661 (13 Oct 2026) with net money in of -8,254 HKD; that is the peak in today's money, so buying is blocked below 212,208. A later recorded deposit of 20,000 moves the peak and NetLiq up together, to 250,661 and a trip level of 230,608.

### IBKR OAuth session trouble

The bot talks to IBKR's Web API using OAuth 1.0a. The VM signs every request with private keys stored in `/root/oauth/`, so no password or phone approval is involved. Placing orders also needs a brokerage session (IBKR's trading connection), which the code opens through `ssodh/init`.

The code already retries opening a session 4 times, 3 seconds apart. If the session drops while an order is being sent, it reopens it once.

Signs of a failure:

- bot.log stops after the `signals ...` line with `could not establish a brokerage session` or `OAuth handshake failed`. No order was sent and `state.json` was not touched.
- The Positions tab shows "Bot data Nh old" once 2 hours pass without a publish.
- The digest shows "IB read failed" and "Quantities from bot\_state ... later fills NOT visible".
- Phone taps produce "Phone command did not complete".

What to do:

1. Wait for the next :25 publish. The code notes that IBKR "fairly often" returns a temporary 500 error when a session starts. If the red box clears, you are done.
2. Test a plain read: `ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo env IB_BACKEND=web python3.11 /root/multi-product-signals/execution/ib_web.py'`. It prints NetLiq, cash, positions and the unmasked account number, so keep the output private.
3. If reads work but session start fails with `410`, another process is holding the session. This has happened before: `ib_commands.py` republished on almost every poll, making 126 to 143 state commits a day instead of under 40.
4. If `OAuth handshake failed` continues for hours, the keys or the IBKR consumer key need attention. The repo records no expiry date and no renewal steps for them, so that fix lies outside the code.
5. A missed run costs one run, because the next run re-checks every rule. To act sooner, run `--dry` first, then a live run by hand with `ssh -t` and the same command as step 2, but with `ib_bot.py` in place of `ib_web.py`. Unless you set `CONFIRM_FIRST=0`, every order asks `[y/N]` first.

The scripts in `execution/vm_ops/` (gateway watchdog, weekly 2FA re-login) belong to the old IB Gateway socket connection. So do the Gateway setup steps in `execution/README.md`. That connection stopped working on 2026-08-24, when IBKR forced passkey 2FA (two-factor login).

### A signals build failing

The dashboard and the bot both read signals from GitHub Pages (GitHub's free web hosting). When the "Signals + dashboard (hourly)" workflow fails, Pages keeps serving the last good build and nothing crashes. The bot then defers every market whose last close + 90 minutes came after that build's `generated_at`, the moment its price download started.

For a deferred market there are no exits, no stop updates and no buys, and bot.log says `deferred to a fresh build`. Deferring Japan from the morning catch-up run to 23:35 is routine and raises no alert. Since 2026-11-17 a deferral the 22:40 post-close request should have prevented is said once per market and close ([the after-close update alarm](#the-after-close-update-alarm)). The "Signals are stale" alert only fires when the newest build is over 26 hours old, and at most once per UTC day.

1. Open `https://btctree.github.io/multi-product-signals/data.json` and read `generated_at`. The dashboard header only shows a date.
2. On GitHub, open **Actions**, then the red run, then its failing step (for example "Download prices" or "Build dashboard").
3. Start a new build with **Run workflow**. A manual run also refreshes the product list, and it cancels any run still in progress.
4. If the cause is a code bug, fix it using the deploy steps below.

### A REJECTED row

REJECTED means IBKR refused the order at the moment it was sent. The bot reads IBKR's answer about 3 seconds after sending and never updates the label afterwards. The row shows "IB said: ..." with the account number masked as `U***`.

Some refusals are handled automatically. A price-step refusal (IBKR Error 110) is re-sent at IBKR's stated step or a coarser one, up to 6 attempts in total. Euro limit prices now start on the MiFID II RTS 11 minimum price step, the finest step EU rules allow. IBKR order warnings that are not on the code's allow-list are declined, and those orders also show as REJECTED.

| Row type | What happens next | Your action |
| --- | --- | --- |
| BUY | Nothing this run. The next run re-reads the signal | None, unless the same refusal repeats |
| SELL, bot exit | Telegram alert. Re-sent at the next run only if the exit rule still fires | Check the position, and sell by phone if needed |
| SELL, "sell button (your phone)" | Marked done and never retried | Tap again if you still want to sell |
| FX conversion | The bot tries the next currency balance, otherwise skips the buy. No money moved | None |

### A stale earmark warning

The earmark card shows an amber warning in two cases:

- **"Your marker is 20,900 but only 12 HKD is here."** Either the deposit has already left, so send 0, or the GBP has not been converted yet, which is expected. While the bot's own HKD cannot be confirmed from its stamped fills, the marker also hides any HKD the bot buys for a Hong Kong order, so clear it promptly.
- **"5,000 HKD is NOT earmarked, so it counts in net worth and P&L."** At least 1,000 HKD is not marked. Since 2026-10-26 the bot neither sizes on nor spends HKD that is not its own, so this affects only the net worth and P&L the page shows. If the money is only passing through, earmark it.

bot.log shows the same problem as `earmarked cash marker is ... Either the money has left (clear the marker) or it has not converted yet`. The usual fix is **Set** with 0 on the dashboard. From Cloud Shell, `ssh -i ~/mp_vm_key opc@<vm-ip> 'echo 0 | sudo tee /root/excluded_cash'` writes the file directly.

### Previewing a run with `--dry`

A dry run goes through the whole decision process and prints every order it would send, but sends nothing. It also writes nothing: no `state.json`, no dashboard commit, no contract-ID cache, no remembered FX rate, no alert. Any currency conversion it needs is logged and assumed to have filled, so the preview can carry on.

```bash
ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo env IB_BACKEND=web python3.11 /root/multi-product-signals/execution/ib_bot.py --dry'
```

Example output for a euro buy (made-up values):

```text
[bot]   funding EUR from USD: converting ~1,875 USD for ~1,602 EUR (shortfall 1,571 x 1.02)
[bot]   FX BUY 1602 EUR.USD (USD->EUR)
[bot] BUY 46 DBK @ ~34.32 (EUR)
[bot] --dry: state.json NOT written, nothing published — this run changed no file and pushed no commit
```

How to read it: 46 Deutsche Bank shares need 1,571 more euros, so the bot converts that shortfall plus 2% from USD. A buy priced in HKD would add 3% instead (`BASE_FUND_BUFFER=1.03`) and would never pay with HKD. In a live run, the stock order is only sent after the conversion has filled.

Avoid running it during a trading run or at :25, because competing brokerage sessions have caused `410` failures. `--publish-only --dry` deliberately does nothing.

### Running tests safely

On the desktop, run this from `execution/` in Git Bash:

```bash
PYTHONIOENCODING=utf-8 IB_BACKEND=web python run_all_tests.py
```

It runs 51 test suites at `18e7e6f9` (9 November 2026): 46 in `execution/` plus 5 in `engine/` (`test_data_fetch`, `test_model_d3e1`, `test_sim_lines`, `test_market_trend`, `test_forward_scoreboard`), each in its own Python process. A guard blocks and fails any file access under `/root`, where the VM keeps its live files, and a self-check first proves the guard works. Success ends with `ALL 51 SUITES PASS, none touched /root or left a /root default loaded`. The runner finds suites by globbing both folders, so that number goes up on its own whenever a suite is added - match it against what the run prints, not against this page.

Eight suites are weaker than they look without help: `test_adopt`, `test_dashboard_0921`, `test_day_close`, `test_filter_line`, `test_growth_card`, `test_ks_line`, `test_position_cards` and `test_trade_charts` run the dashboard's own script under node. Where `node` is not on the PATH (all but `test_dashboard_0921` also accept its path in `MPS_NODE`) they check only the page text. Install node if you are changing `docs/index.html`.

On the VM, never run the tests inside `/root/multi-product-signals`: the test runner refuses and exits with code 2. Instead, test a clean copy as root:

```bash
rm -rf /tmp/mps-test && mkdir -p /tmp/mps-test && git -C /root/multi-product-signals archive HEAD | tar -x -C /tmp/mps-test && cd /tmp/mps-test && PYTHONIOENCODING=utf-8 IB_BACKEND=web python3.11 execution/run_all_tests.py
```

The four engine suites also need pandas and numpy for python3.11, which the VM does not have installed. Without them, treat the desktop run as the gate.

### Deploying a code change

Pushing to `main` is deploying. The :25 job runs `git reset --hard` to make the VM's copy match GitHub, which also wipes any uncommitted edit to a tracked file on the VM.

```mermaid
flowchart TD
  A["Branch fix/my-change"] --> B["Edit code and tests"]
  B --> C["run_all_tests.py passes"]
  C --> D["Board review of the diff"]
  D -->|findings| B
  D -->|approved| E["Merge to main, push"]
  E --> F["Actions rebuild signals"]
  E --> G["VM resets at next :25"]
  G --> H["Next run: read bot.log"]
  H --> I["Board review after deploy"]
```

A change can only reach real money after passing the tests and a review, and it is reviewed again after its first live run.

1. **Branch.** `git checkout -b fix/my-change` creates a branch (a separate line of commits). Recent examples: `fix/eu-tick-bands`, merged through `integration/review-2026-09-17`; `fix/2026-09-21`, deployed 2026-09-22; `release/2026-10-26` (`0d96763d`) and `release/2026-10-28` (`63feabac`, live 2026-10-27 at about 20:49 UTC).
2. **Test.** Run the suites until every one passes — 46 of them at `63feabac`, and the run prints the real number.
3. **Board review.** A multi-agent review board reads the diff. Each finding is either fixed or explicitly declined by the operator. The repo contains no script for this step.
4. **Merge and push.** `git checkout main && git pull && git merge --no-ff fix/my-change && git push`. Pull first, because the VM pushes a state commit every hour.
5. **Watch the build.** Your push starts the signals workflow. The bot's own commits contain `[skip ci]`, so they do not start it.
6. **Watch the :25 pull.** `ssh -i ~/mp_vm_key opc@<vm-ip> 'sudo git -C /root/multi-product-signals log --oneline -3'` should show your merge, usually just below a new "bot: state update (web api)" commit.
7. **Watch the next run.** bot.log should say "connected via IBKR Web API (OAuth) — LIVE account", contain no `run aborted`, and end with `done.`. After that run, `data/bot_state.json` `config` should show the rule values you expect. Its `commit` is the VM checkout's HEAD, normally the `bot: state update` commit made just before the run, not your commit itself; check that it contains yours with `git merge-base --is-ancestor <your-commit> <config commit> && echo included`. Then the board reviews the deployed result.

Four traps, all of which have actually happened:

- **Pushing a workflow file needs the `workflow` scope on your GitHub token.** Anything under `.github/workflows/` is refused without it. That scope was added on 2026-09-22.
- **A regenerated token breaks the stored credential.** On 2026-09-23 the laptop's saved GitHub credential stopped being accepted — the personal access token had been regenerated when the `workflow` scope was added, and not updated in the credential store. Non-interactive shells cannot answer the login prompt, so the push simply hangs or fails. Fix the credential, or run the push from your own terminal: `git -C "<repo>" push origin HEAD:main`.
- **Only the `:25` job pulls** (and the 23:35 line, for its own run). A push at 09:50 does not reach the 10:00 catch-up run (in summer, 08:50 and 09:00); `monday_catchup.sh` fetches nothing. Push before the `:25` that precedes the run you care about.
- **A deploy verified on the server can still be invisible on the phone.** The page is served with a 10-minute cache and the home-screen app keeps its own copy. Check the build stamp the page reports, not just that the file changed on GitHub.

To undo a change that was merged ON `main` with `git merge --no-ff` (step 4), run `git revert -m 1 <merge-commit>` and push; the VM picks it up at the next :25. Check the parents first with `git show -s --format=%p <merge-commit>`: `-m` must name the parent that was the old `main`.

**The two October releases were made the other way round.** `origin/main` was merged into the release branch, then `main` was fast-forwarded to it. So on `0d96763d` and `b6145324` the old `main` is parent **2**, and `-m 1` would revert only the VM state commits that merge pulled in (one on `0d96763d`, four on `b6145324`): live data files, and none of the release. Never do that.

To roll back one feature, use its code flag (`KILL_SWITCH`, `OWN_BASE_FUND`, `PARK_MODE`, `MARKET_FILTER` in `ib_bot.py`, with `daily_signal.py` where it has one) or `MODEL = "E"` in `engine/config.py`, committed and pushed. Environment switches such as `MAX_HOLD_BARS=0` are not in the code: set them on every site that runs `ib_bot.py` - the 23:35 crontab line and `/root/monday_catchup.sh`. The rollback table in `execution/README.md` lists each one.

### Where it lives in the code

| File | Role in this runbook |
| --- | --- |
| `execution/ib_bot.py` | Trading runs, kill switch (off), market filter and SGOV shadow logs, published `config`, `--dry`, exit alerts, saving `state.json` when a run aborts |
| `execution/kill_switch.py` | The kill switch's peak net of `flows`, if it is ever switched back on |
| `execution/adopt.json` | Handing a hand-bought holding to the bot |
| `engine/market_trend.py` | The index figures behind the market filter strip and the digest line |
| `execution/vm_ops/crontab.reference`, `execution/vm_ops/monday_catchup.sh` | The VM's live schedule and catch-up script, as read on 2026-10-27 |
| `execution/ib_commands.py` | Phone SELL and EARMARK commands |
| `execution/earmark.py` | Earmark cap and the bot's own HKD |
| `execution/alerts.py`, `execution/telegram_poll.py` | Alert queue, Telegram delivery, `/update` |
| `execution/daily_signal.py` | The nightly digest |
| `execution/publish_web.py` | Hourly dashboard publish |
| `execution/market_clock.py` | Close + 90 min rule and build-freshness check |
| `execution/ib_web.py`, `execution/ib_orders.py`, `execution/broker.py` | OAuth reads, brokerage session, orders |
| `execution/runlock.py` | `/root/mps_run.lock`; why a poll can say "commands left pending for the next poll" |
| `execution/gitpush.py` | The publishers' push; what a "push failed 3 times" line in `bot.log` means |
| `execution/stop_history.py` | `data/stop_history.json`, behind the cut-loss line on the charts |
| `execution/run_all_tests.py`, `execution/testenv.py` | Test runner with the `/root` guard |
| `docs/index.html` | Dashboard warnings, sort buttons, Sell and Set buttons |
| `.github/workflows/daily.yml` | Hourly signal build, VM-liveness message, the daily persist job |
| `requirements-ci.txt` | The hashed lock CI installs; bump it when `requirements.txt` changes |
| `execution/README.md` | Kill-switch reset, flows, test commands |

## Research decisions log

This is what was tested, what was decided and why, newest first, so that a question already answered is not studied again without new evidence. The October 2026 studies ran outside the repo; only their results are kept here.

The decisions use four words:

- **Adopted**: live now.
- **Shadow**: it only logs, tags or draws a line, and never changes an order.
- **On hold**: it passed its tests, but the owner has not switched it on.
- **Rejected**: it failed, and the system stays as it is.

Most October tests used the **live simulator**, a research copy of the bot's own rules (free-cash sizing, the HK$50k cap, the slots, the exits), from a HK$222,000 start. It was run over four groups of start dates: a 2015 start, monthly starts, fresh starts from January 2022, and fresh starts from May 2024. The **research engine** is the faster engine behind the header figure. A "point" is one percentage point of yearly growth (CAGR).

**How to read these results, since 4 November 2026.** The backtest trap review below changed how studies are reported, not what trades:

- **Count the tries.** 976 named variants had been tried by 4 November, on one 2015-26 history, and at least 100 were truly different. Every study states how many it adds and gives a result adjusted for the whole family of tries.
- **An adoption clears the same bar as a rejection,** set before the report is written. D3+E1 did not: it was the best of 16 mixes chosen after the fact.
- **Start groups are about one path.** The 15 starts behave like 1.02 independent ones and the 73 like 1.06, so "15 of 15" is about one observation. Fresh 2022 and 2024 are the end of the same calendar, not new evidence.
- **2006-15 is used.** It has been looked at twice now, so judging a new variant on it counts as another try.
- **Today's stock list flatters everything.** Quote a simulated return only with [What to plan on](#what-to-plan-on) next to it.
- **A rejection says little.** With noise near 2 points a year, a true +1 point edge usually fails.
- **The six-test bar.** It was first written for the 5 November studies and fixed in its present wording for the study of 19 November 2026. Every study since uses it unchanged where it can be applied, on the corrected stock list (the real index members at each date), against the plain live rules. The options study of 21 November could not apply it, because there are no option quotes before 2019. (1) **Do no harm**: in all four 2015-26 start groups the change is no worse than noise on growth, worst fall, growth per point of worst fall (the Calmar ratio), return per unit of day-to-day swing (the Sharpe ratio) and win rate. (2) **Real gain**: its growth gain is above noise in both the 2015 group and the monthly group. (3) **Not luck**: its year-by-year gain over 21 calendar years, 2006 to 2026, stands out (a t of 2 or more) after allowing for every rule, neighbour and placebo tried in the same study. With 50 to 152 series in one study, that needed a raw t of about 3.25 to 3.65, and no rule has passed this test yet. (4) **Beats its placebo**: a placebo takes the same kind of action at random, about as often, and the change must beat it in at least 16 of 20 random versions in both of those groups. (5) **Recent years**: its gain is not negative from the January 2022 starts, nor from the May 2024 starts. (6) **Overall**: from the 2006 starts its gain is not negative and its worst fall is no deeper. **PASS** needs all six. **LEAD** means it meets tests 1 and 2 but not all six. Anything else is a FAIL. The bar is the same for adopting and for rejecting. Noise here is twice the standard error of the middle start's difference: a measure of how far the result moves when the start dates are redrawn.
- **The count of tries now.** By 21 November 2026 it is more than 1,550. It was 976 named variants on 4 November and more than 1,000 by 19 November, and the six studies of 19 to 21 November added 115, 64, 76, 152, 104 and 50. The unit changed on the way. Up to 5 November a try was a named variant, and placebos were not counted. From 19 November the count also includes neighbours (nearby settings shown beside a rule) and every placebo series. So the running total mixes the two, and no exact count exists between 976 and "more than 1,000".

| Date | Idea | What the test found | Decision |
| --- | --- | --- | --- |
| 2026-11-22 | **An on/off button for a live market filter** (owner: could the dashboard switch the filter live, and back to log-only?) | A read-only check of the code: it can be done. The bot has no live mode today, so that has to be built first; the button would use the phone-command channel and take effect at the next trading run, up to about 15 hours after the tap. Switching on never sells anything. Three releases are planned, each with its own review. No backtest was run: a switch timed by hand was never tested, and the always-on filter failed the six-test bar. Adds no tries | **Not built; idea on record.** The design points were agreed on 22 November; the owner decides later whether to launch it. See [the on/off button's record](#the-onoff-button-for-a-live-filter-idea-on-record-22-november-2026) |
| 2026-11-21 | **Route A for the market filter, and can a switch-on rule be read from its log?** The owner chose to keep the filter log-only (21 Nov: "ok route A."). Before the rule that would switch it on was written, two decision rules were tested on the past record: one that judges a half-year of skipped buys, and one that reads a running record of two or three years every 1 May and 1 November | **No rule read from the log-only record passes as a way to decide.** No trading rule was run: the buys of the saved runs were marked skipped or not and valued day by day, which rebuilds the dashboard's filter line for 2006 to 2026. The half-year rule almost never speaks: "unclear" in 99.2% of half-years, because a half-year has a median of 8 skipped buys. The two-year rule decides, but cannot tell the real filter from a filter with no skill. It switched on the real filter in 38.4% of records, the same filter moved in time in 26.0%, and random skipping in 16.3%. From the 2015 starts it switched on the real filter less often than the moved one (21.4% against 29.9%). It dropped the real filter 48.4% of the time, and, counted over both groups of starts, none of 192 settings brings the moved filter's switch-on rate under 10%. The log sees only the skipped buys, while the filter's lead in the long backtest came from other buys that its free slots and cash allowed. This is a finding about the measuring tool, not about the filter. It adds no tries: no trading rule was run, and 201 settings of the two decision rules were scored | **Shadow** stays (owner, Route A); no live mode is built. A five-point wording was proposed on 21 November 2026 and awaits the owner's approval. Under it, a reading of the log would not switch the filter on or drop it. See [Kept log-only, and why the log cannot decide](#kept-log-only-and-why-the-log-cannot-decide-21-november-2026) |
| 2026-11-21 | **World, country and industry filters with the stock signal (study 1121F)**: buy only when three filters all agree with the bot's own signal. World: the S&P 500 is above its 100-day average. Country: the stock's home index is above its own, which is the shadow market filter. Industry: the stock's own market-and-sector group is above its own. Tested as an entry gate (ALL), and as a gate that also sells a held stock when any filter turns off (ALLH), with seven neighbours (owner, 21 Nov: "re-exam the market filter") | **All three main rules fail the six-test bar.** The country filter alone passes 3 of 6 tests again, on the saved runs of study 1120 plus a new 2020 start group (there: +1.72 points a year, worst fall 10.3 points smaller). Its luck score is still t 1.93, with about 3.43 needed. The three filters as a gate pass 2 of 6: no harm, but no real gain (+0.28 points a year from the 2015 starts, inside the noise of 0.49), and they beat random skipping at the same rate in 17 and 15 of 20 versions, where 16 are needed in both groups. Against the country filter alone the gate grows 2.69 and 0.85 points a year less from the 2015 and monthly starts. Also selling when a filter turns off passes 1 of 6: growth is 3.1% and 2.4% a year against the plain rules' 6.2% and 4.9%, about 36% of its closed trades are filter sales, and the win rate falls to 43.5% from 46.4%. The study adds 50 tries (10 rules and 40 placebo series), 54 with the checker's four extra lines | **Rejected**: the world and industry layers and the selling rule; none is built, even in shadow. The country filter stays **Shadow**. This was the filter's fifth look at the same history, so no further backtest of it was suggested. What its live log can and cannot show is in the row above. No trading rule changed |
| 2026-11-21 | **Options on stocks and indexes, in the US and abroad (study 1121O)**. Three parts: 21 index option strategies in the US, the euro area, Germany, Japan and Hong Kong, each against its plain index; 55 real option funds, each against what it holds; and six ways to use options in place of shares on the bot's own US trades, on real closing quotes from 2020: three kinds of bought call, a call spread, a sold put with the cash set aside, and a covered call (owner, 20 Nov: "focus study on options trade in global market on each stock") | **No option use was shown to beat plain holding.** The six-test bar could not be applied, because there are no option quotes before 2019. The plan said so before the run and fixed weaker readings in its place; none was met. Index strategies: 0 of 21 met their reading. In 2015-26 every one outside Hong Kong grew 1.7 to 6.6 points a year less than its index. Buying protection made the worst fall 10 to 21 points smaller and cost growth. Hong Kong has five years of data only. Funds: 44 of 52 like-for-like funds grew less than what they hold, and all 18 single-stock covered-call funds are behind their own share after 30% tax on payouts. On the bot's US trades, 0 of 6 uses beat the shares. From one 2020 start, a call struck near the share price (delta 0.50) lost US$50,409 more than the shares on 366 trades. Before trading costs it made about what the shares made; wide quotes and repeated re-buying cost about US$51,000. The data set forces most of those re-buys, so the size is overstated, but not the sign. Hong Kong, Japanese and European stock options have listed contracts, but their free price history runs 38 days to 13.5 months with no bid and ask, so there is no backtest outside the US. The study adds 104 tries | **Rejected**: nothing met its reading, so shares are kept and no options module is built. Suggested with it: no more option tests on free data. No trading rule changed |
| 2026-11-20 | **A wider market, option strategies and bet sizing (study 1120D)**: 57 designs. Fund mixes picked by a mechanical search of 470,195 mixes that saw only 2006-2019 and was then judged on 2020-2026; published rotation rules and the Nasdaq 100 fund; funds with leverage built in; ten Cboe option-strategy indexes and four put overlays on the bot; and 11 changes inside the bot: 10 ways to size or pace its bets, such as 10 or 20 slots or size by momentum, and IBKR's tiered commission plan (owner, 20 Nov: "try anything, as much as we can") | **0 of 57 pass, and none meets the owner's goal** of at least 10% a year with a worst fall no deeper than 20% in every start group. The Nasdaq 100 fund grew fastest (17.3% a year from the 2015 starts, against the bot's 6.2%) and fell 53% from the 2006 starts. Its luck score, t 2.62, was the best of the study, with about 3.52 needed. The search's picks that held up after 2019 all carry 37.5% to 62.5% Nasdaq, and its "safe" picks made about 2% a year. The two trend-timed leveraged funds grew 13.0% and 16.5% a year from the 2015 starts, with worst falls of −36% and −49% there and −43% and −59% from the 2006 starts. Every Cboe option index grew 1.9 to 6.3 points a year less than plainly holding the S&P 500 from the 2015 starts, for smaller falls. Put protection laid over the bot cost more than it saved: 2.4% a year with a −42% worst fall, against 6.2% and −32%. None of the sizing rules passes: fewer slots deepen the falls, more slots thin out the growth, and the average losing trade stays near 6.6% to 7.0%. In simulation the tiered commission plan would save about HK$965 a year. The study adds 152 tries; the 470,195 search evaluations are counted apart | **Rejected**, all 57. No trading rule changed. Open: a read-only check of how the bot's orders are routed, because the tiered plan may not apply to them |
| 2026-11-20 | **The bot combined with published portfolios (study 1120C)**: seven well-known recipes built from US-listed funds, each alone and as half the money beside the bot. They are a world share fund, the S&P 500 fund, 60% shares with 40% bonds, the Permanent Portfolio, "All Weather", Faber's five-fund trend rule (GTAA5) and Antonacci's Global Equities Momentum. No borrowing, no shorts, no options (owner, 20 Nov: "find a investment combination strategy") | **0 of 14 pass, and none is a lead.** Every one fails "do no harm", "not luck" and "recent years". From the May 2024 starts the bot's own backtest made 22.8% a year, and no portfolio kept up: they were 7.5 to 15.7 points a year behind. The S&P 500 fund grew fastest from the 2015 starts (12.1% a year against the bot's 6.2%) but fell 54% from the 2006 starts, against the bot's 25%. Its luck score, t 2.02, was the best of the study, with about 3.25 needed. The Permanent Portfolio and GTAA5 had the smallest falls (−16% and −10% from the 2015 starts) with no growth gain over the bot. Half the money in the bot is a weaker bot: from HK$111,000 it grows 3.1% a year from the 2015 starts, against 6.2% from HK$222,000, because more lots cost more than a slot and minimum commissions weigh more. From the 2006 starts it was the other way round, so this is not a law. A read-only audit beside the study found that the bot does not borrow by design; three brief HKD debits of HK$15 to HK$30 are on record, from IBKR's conversion fee. The study adds 76 tries | **Rejected**: no trading rule changed. Open for the owner: check whether the IBKR account is a cash or a margin account. The repo cannot tell, and it decides whether a shortfall could ever become a loan |
| 2026-11-20 | **The market filter and the 8% cut-loss, proof run (study 1120)**: the shadow filter exactly as logged (no new buy while the stock's home index is below its 100-day average), the filter with the 8% cut-loss CUT8 on top (CUT8 is explained in the row below), and 50-day and 200-day versions as neighbours (owner, 20 Nov: "proof with backtest, simulation and number please") | **Both fail the six-test bar.** The filter alone passes 3 of 6 tests. The reports of that day called it the strongest result so far. That is a comparison, not a test: on the bar it is a FAIL, not a lead. Growth is 2.92 and 1.67 points a year higher from the 2015 and monthly starts (noise 0.55 and 0.48). Worst falls are 9.3, 9.8 and 12.3 points smaller from the 2015, monthly and January 2022 starts, and the fall is smaller in all 8 named sell-offs. It beats random skipping in 20 and 18 of 20 versions. Group medians from the 2015 starts: 8.9% a year with a −23.2% worst fall, against 6.2% and −32.2%. It fails "do no harm" and "recent years" on the May 2024 starts (1.76 points a year less, noise 1.39), and "not luck": t 1.93, adjusted p 0.61 over the study's 64 series. 2008 (+12.9 points) and 2026 (+14.1) carry much of the gain, and two Tokyo trades of 2025-26 are about half of the end-value gap on the median start. The filter with CUT8 passes 1 of 6 and grows 1.5 to 7.8 points a year less than the filter alone in every 2015-26 group. The study adds 64 tries (4 rules and 60 placebo series) | **Shadow** stays for the filter. The owner was offered Route A (keep it log-only) or Route B (switch it on as a risk control) and chose A on 21 November. **Rejected**: the filter with CUT8, and CUT8 itself. See [The market filter](#the-market-filter-shadow-log-only) |
| 2026-11-19 | **Win and loss study (study 1119; its runs finished on 20 November)**: what separates the live winners from the losers, and can five rules make wins bigger or losses smaller? **FSF15**: set the first cut-loss from the price paid, with a 15% floor. **CUT8**: a first cut-loss no more than 8% below the signal close (today 12%). **LOCK3**: a profit lock; once a trade has been 3 ATR up, sell if it closes 1.5 ATR below its best close. **VOLSZ**: size each buy by the stock's volatility, calm stocks bigger and wild ones smaller, between half a slot and one and a half. **IBS5**: skip a buy whose signal day closed in the upper half of that day's range (owner, 19 Nov: "review all loss trade and review all win trade") | Two months to 19 November: the account −5.62%, the S&P 500 fund −6.06% in HKD over the same days. The live record: 44 closed trades, 21 wins and 23 losses, +HK$3,053. **Nothing known on the signal day separates winners from losers**: of 39 features none is near proof (smallest luck-adjusted p 0.60). The money is won and lost in the exits: winners kept 42% of their best-close gain. **All five rules fail the six-test bar**, each already on "do no harm". CUT8 is the only one with a real gain (+1.03 and +1.39 points a year from the 2015 and monthly starts, worst falls 2.4 to 4.0 points smaller). But its win rate is 2.0 to 3.0 points lower, its luck score is t 0.60, and all of its gain is 2026: +23.9 points that year after −9.6 in 2025, and −0.60 and +0.23 with 2026 left out. FSF15 lowers growth by 0.44 and 0.58 points a year from those starts and makes worst falls 1.7 to 5.9 points deeper. LOCK3 costs 1.91 to 3.79 points a year, because it sells the few large winners early. VOLSZ costs 1.25 to 4.77 points, and IBS5 0.83 to 5.83. The study adds 115 tries (5 rules, 10 neighbours and 100 placebo series) | **Rejected**, all five; no trading rule changed. It closes the first cut-loss lead left open on 28 October. CUT8 was offered as a log-only line, and the offer was withdrawn on 20 November after study 1120 |
| 2026-11-17 | **The 22:40 post-close build request and the after-close alarm** (bug class: ops timing). The owner asked for "the 22:40 update plus the alarm" | The 23:35 run decides a market only on a build that started after its close + 90 min, and the hourly build fires only 3 to 6 times a day; on the 11 weeknights from 2 to 16 November only 3 had a build between the US settle (22:30 UTC) and 23:35, so on the rest every US exit and entry waited for the 10:00 catch-up and the digest showed `BUY: none`. A push at 22:40 UTC starts a build in the only window when every market is closed and settled (22:30 to 00:00 UTC). No backtest: it changes when the data arrives, not what the rules do, so it adds no tries | **Adopted** as an ops fix, built 2026-11-17: `execution/post_close_build.py` (its cron line was installed on the VM that day at 08:59 UTC, and it has run every weekday since) and the message-only alarm (live with release `27d26744`). The review of the first build changed two of the alarm's messages: a candidate the run would skip anyway (London, or blocked) no longer counts, and Europe is one message, not one per exchange. **No trading rule changed.** See [The 22:40 post-close build](#the-2240-post-close-build) |
| 2026-11-09 | **Fill currencies, the day sheet and the position cards**: book a fill on Japannext and other unlisted venues in its real currency and repair the guessed row in place; stop the Calendar's day sheet printing a wrong-currency or not-yet-recorded trade as profit; show Total and Today P&L in HKD on every bot card, and fold the Growth card's notes away (owner, 9 Nov: "7272 giving a million, COP and CRM giving +/- 10k which is no way") | The 7272 sale filled on Japannext, which the venue table lacked, and was booked as USD: the sheet showed 7272.T at +1,333,207 and "Unexplained" at −1,333,086, while the day's total (+2,845) was right. COP and CRM traded at the US open, before the ledger had their fills, and each read as its whole value. In the tests' replay of the real 9 November snapshots the leftover is now −0.02, and 4 November's 10.39 is now 3.13 of rounding. On the real ledger the bot's HKD pocket is the same before and after the repair. The one change on the trading path: a Japanese stock's first fill on Japannext or Chi-X Japan no longer makes the pocket unknown for that run. Not a rule study, so it adds no tries | **Adopted** as a bug fix and a display change (merge `18e7e6f9`). No trading rule changed. See [Step 1: capturing fills](#step-1-capturing-fills), [Calendar tab](#calendar-tab) and [Positions tab](#positions-tab) |
| 2026-11-05 | **Kill switch with a timer**: after a day-end close 8%, 12% or 15% below the peak, no new buys for 10 to 60 weekdays whatever the account does, then the peak resets. 8 timed versions and the existing re-risk rule (8%, 20 days, cleared on recovery), fixed in advance, from HK$222,000 on the corrected stock list, each against 20 placebos with the same blocks at random dates | **8% for 20 weekdays is a lead, not a pass.** It passes do no harm and the real-gain test (+2.4 points a year from the 2015 start, +2.7 on the monthly starts, against noise of 0.8 and 0.3), beats all 20 placebos in both groups, and gains in fresh 2022 (+4.3), fresh 2024 (+13.6) and the 2006 start (+2.3, worst fall 5.1 points smaller). It fails "not luck": adjusted t −0.6 against the 2 needed. More than half its stitched gain (+20.8 of +38.0 points, post hoc) is 2025-26. Worst fall −33.3% against −35.6% from the 2015 start, and −10.8% against −22.2% in fresh 2024. 8% for 40 weekdays and the re-risk rule are leads too; every 12% and 15% version fails do no harm. On the real account the closes to 4 November never reached the 8% line (worst 6.97% below). The study adds 9 tries | **Shadow** (owner, 5 Nov: "agree to run in shadow, also add a line on performance compare chart to show this"): logged, tagged in History, published in `bot_state.json` and drawn as a Sim line. Running since the 2026-11-05 23:35 UTC run; its record shows a trip on that day's close, with a block that runs to 2 December. A live mode is not built ([The kill switch with a timer](#the-kill-switch-with-a-timer-shadow-log-only)) |
| 2026-11-05 | **Can crypto or the stock lists bring the return back?** 11 designs fixed in advance: a Tokyo and Hong Kong lot stretch, no Tokyo, no Europe, a liquid pool, idle cash in an S&P 500 or world fund, a 30% or 10% crypto trend sleeve, the M1 slot, an M1 pot, and BTC held at 5% | All 11 miss the bar, judged on real index members. The four list designs show no real gain. Index parking adds +5 to +7 points a year, which is market exposure rather than edge: the worst fall in the 2006 start goes from −29% to −59%, and SPY alone beat it on growth in 4 of 5 groups. Crypto's gain sits 77-101% in 2015-21. Since May 2024, the only stretch with the real ETF route, the 30% sleeve trails by 7 to 11 points a year and the M1 slot by 2 to 4 | **Rejected** as fixes, and no trading rule changed. Index parking and the M1 and BTC designs stay leads. Of the roughly 20 points from 31.8% to the plan, none comes back on evidence that clears the bar |
| 2026-11-05 | **A free file of dead US companies' prices** (github.com/Johnbrick123/sp500-data): would let a backtest include companies that died | Not usable as it stands. It states no licence. Its prices before 1995, and an unmeasured share of later dead-company prices, are CRSP data copied from a Kaggle upload that names no source. About half of its 99.99% check grades that same file against itself. The work looks careful, and nothing read shows its prices are wrong, but no data was downloaded and no price was checked. Licensed routes: Sharadar, about US$39 for one month, US from 1998 with S&P membership; J-Quants for Japan from May 2008; nothing licensed found for Hong Kong | **Rejected.** Buying a licensed month is the owner's call |
| 2026-11-05 | **Forward scoreboard**: frozen rules against random picks, on data no decision has used | Baseline written with no sessions yet. The first session is 2026-11-06. A review found one real look-ahead (summer FX bars dated a day early) and two smaller faults, all fixed before the first session | **Shadow**, research only. See [The forward scoreboard](#the-forward-scoreboard) |
| 2026-11-05 | **FX hold fix**: cut an order so a BUY-side conversion fits IBKR's hold of about 5%, rather than have it refused (the SAP.DE refusal of 3 November) | No wrong order in 40,000 real-run comparisons, and of the 7 real entry runs since 26 October only the 3 November order changes. It **fails** the do-no-harm bar against a simulated bot that gets refused: 9 of 20 cells, 3 to 11 across nearby starting amounts, about −0.3 points a year and −0.8 on the worst fall in the monthly group. It is level with the simulator's own baseline (1 of 20). The gap comes from accidental refusals, 86-90% of them JPY or HKD to USD with no live evidence, and in the fresh groups from one trade (6976.T) | **Adopted** as a bug fix, on the owner's call, with those figures shown. See [IB's hold on a BUY-side conversion](#ibs-hold-on-a-buy-side-conversion) |
| 2026-11-04 | **Is the backtest in the many-tries trap?** Prompted by an article: [test many no-edge strategies and some will look good by luck](https://cckforever87.com/2026/11/04/not-really-teaching-ep4/) | **Partly.** 976 named variants on one history. D3+E1 was the best of 16 mixes chosen after the fact, adopted 38 hours after a "keep the rules" report with no new data. Its gain over the dips alone is −1.0 to +1.4 points a year on 2006-15, against +4.8 to +11.3 in 2015-26; family-adjusted p about 0.25. The tie-break A was not a best-of-many pick, but cannot be told from a random tie-break on 2006-15. The plain dip trigger shows no edge over random names passing the same tests. The larger fault is not the article's: today's stock list applied to past years takes 17.8% down to 8.5-9.7% on real S&P members | **No rule change.** Reporting rules changed. Plan on 0 to +2 points for D3+E1 and 0 to +0.5 for A. See [What to plan on](#what-to-plan-on) |
| 2026-11-04 | **Real stock lists outside the US**: dated Nikkei 225, Hang Seng, DAX and CAC 40 members, real Tokyo lots, against random twins | No market passes its pre-set bar, though the bar could hardly be passed: a review-sized edge reaches it only 7-12% of the time. All-market growth falls to about 5% a year, worst fall −36% to −42%. Gap to random names about 0 to +1 point a year, range about −3 to +5. Five of six Tokyo entry attempts die because one lot costs more than a slot. Without lots the gap is +2 to +5 points but falls reach −42% to −44%, and that cannot be traded at this size | **No rule change.** An edge is neither established nor shown absent. Dead companies remain unmeasured |
| 2026-11-04 | **D3+E1 re-measured**: stocks only, today's code, with the 200-day staleness guard | The 24 October figure of 0.94 was on the 70/30 blend. On stocks with the guard it is about 0.94 (0.923 on the pre-set seed), so it passes. All of it is D3 (level alone); E1 adds about nothing (+0.05 points). It does not clear 0.90 at the HK$50k cap from a 2015 start (0.57 research engine, 0.89 live simulator) or on real members (0.71 all markets, 0.31 US only). Over half the gain returns with random strong stocks on D3's days, and much of it is early 2021 | **Record corrected.** The live decision is not reopened |
| 2026-11-04 | **Why the account fell**: audit of HK$230,661 on 13 October to HK$213,544 | No leak: every dollar reconciles to the IBKR snapshots. Energy −8,854, IT hardware −8,777, 7733.T and DXCM −2,080, PLTR −1,610, commissions, FX and residual −399, all else +4,602. Roughly: what these rules typically lose in such a market −8,742, this particular book −6,525, the SAP.DE refusal −1,850. Selling on the rules helped: holding the 13 October book would have lost 30,562 on stocks against the actual 16,770 | **No rule change.** One bug fixed (above) |
| 2026-11-04 | **Block a re-buy after a cut-loss**, for 5, 10 or 20 weekdays (VLO, MPC and ZBRA were re-bought within days) | Fails in all four groups at every length: growth −0.5 to −12 points, win rate −0.5 to −1.7. Re-buys within 5 weekdays average +3.1 to +5.3%, above names never cut before. A quick test, with no placebo | **Rejected** |
| 2026-10-28 | **News warnings**: pause new buys, or sell earlier, on news that comes before a fall. 14 rule versions: an analyst downgrade or price-target cut, a peer's results falling 7% or more, an analyst upgrade just before a buy, selling before results in stocks that usually move 8% or more, and a jump in bond yields or oil prices | Of the 14 live losing trades, only Datadog had a warning about the stock that came out two or more sessions early and said which way it would go: two analyst downgrades in July. The rest of the bad news came the same day or overnight. The same kinds of warning also came before many of the 14 winners (insider sales before 9 of 11). In the live simulator over 11 years, 13 of the 14 rules fail the do-no-harm bar. On the monthly starts, the news sells and skips changed growth by −1.4 to +0.2 points a year, with worst falls up to 3.3 points deeper, and the shock exits cut the win rate by 2-6 points. The oil pause (no new buys while Brent is up 15% or more over 10 sessions) passed, but all of its gain is the March-May 2026 oil spike. With 2026 left out, growth on the monthly starts is 16.9% a year with or without it, and its 5- and 20-session versions fail | **Rejected**, all 14. The owner kept today's rules (28 Oct). Re-test only on new evidence, such as oil data from before 2015 or after 2026 |
| 2026-10-28 | **Losing-trade review**: 13 fixes aimed at the live losses: no buys close to results, selling before results, at most 3 or 4 holdings in one sector or 2 in one industry, a breakeven floor once a trade is up 6%, and selling a trade that has not worked after 10 to 20 weekdays | The live record from 20 July to 23 October: 28 trades; 14 won about HK$21.0k and 14 lost about HK$8.6k. In the live simulator the results rules lowered growth by 0.1-7 points a year, because results days are net winners. The sector and industry caps lowered it by 1-6 points, and the breakeven floor was mixed. Selling from 20 weekdays on whenever the close is below the entry price gained 0.5-4.5 points but cut the win rate by 1.6-3.3 points, and its 15- and 30-day versions lost in all four groups, so it is fragile. A later idea, the first cut-loss from the fill price with no 12% floor, made worst falls about 2 points deeper in two groups | **Rejected**, all 13. The owner did not take up a further study of the first cut-loss (28 Oct) |
| 2026-10-27 | **Intraday cut-loss**: a stop order resting at IBKR, moved up with each ratchet, instead of checking the stop on the close and selling at the next open | Live simulator (D3+E1 with the tie-break): −1.25, −0.85, +1.59 and −13.99 points a year in the 2015, monthly, January 2022 and May 2024 groups. Worst falls were 2.5-3.8 points deeper in two groups, and at 0.3% slippage it was worse in all four. About 52% of its stop sales were shake-outs: the price closed back above the stop. The research engine agrees. The September exit-timing study's +2 points held only on the old setup | **Rejected.** Keep the close check and the next-open sale ([Step 5](#step-5-the-exit-rules)) |
| 2026-10-27 | **SGOV buffer**: keep 0, 1, 2 or 3 slots' worth of USD unparked | 3 slots is best and 2 is equal. 0 and 1 lose, because SGOV round trips cost more than the days of interest. Parking itself is worth about HK$5 a year at HK$222k | **Keep 3** (`PARK_BUFFER_SLOTS`). Parking stays in shadow; a live mode is low priority. If it is ever built: a yield floor of about 1%, parked SGOV counted as cash for sizing, and SGOV sold to fund buys ([Idle USD and SGOV](#idle-usd-and-sgov-shadow-only)) |
| 2026-10-27 | **A: break score ties on raw 90-day momentum** | About +1 point a year; it helps in both engines | **Adopted** in the 2026-10-27 release (`63feabac`) |
| 2026-10-27 | **Market filter**: no new buy in a market while its home index is below its 100-day average | Worst falls 3.5-5 points smaller in 3 of the 4 groups, and the return about level; its whole-period gain is two April 2026 trades. The research engine puts it 2-9 points a year behind | **Shadow** since the 2026-10-27 release: logged, tagged in History, drawn as a Sim line. A live mode is not built ([The market filter](#the-market-filter-shadow-log-only)) |
| 2026-10-27 | **Why about 20%, not the header's 30%** | The 31.8% is the research engine with 70% stocks and a 30% BTC/ETH trend sleeve. Stocks only: 22.5%. From HK$222k: 20.5%. With the old file-order tie-break: 19.3%. The live simulator: 16.9% (18.1% with A, 18.8% with A and the filter). The crypto sleeve made about 78% a year in 2015-21, about 11% since 2022 and about 0% since May 2024, with a worst fall of −61% | Explained. The header keeps the research figure and says what it is ([Two different backtest numbers](#two-different-backtest-numbers-and-which-one-the-page-shows)) |
| 2026-10-26 | **Industry trend filter** | Fails | **Rejected.** The country (market) filter stays the candidate, now in shadow |
| 2026-10-25/26 | **M1 Bitcoin slot**: 14 stock slots plus one slot run by the M1 Bitcoin model through the Hong Kong spot Bitcoin ETF 3439, long only, sized at 3 slots of free cash (M1's own exposure, no borrowing) | Passed its tests. Gating M1 on the dashboard's BTC card hurts. Borrowing for leverage was rejected (falls of about −60%), and HKEX has no 2x Bitcoin product | **On hold** by the owner; it was shown as the Sim line "you + M1 Bitcoin slot" until that line was taken off the Growth card on 21 Dec 2026 |
| 2026-10-25/26 | **The 30% crypto trend sleeve** | PAXOS crypto is not offered at IBKR Hong Kong; Hong Kong spot ETFs exist only since 2024; the sleeve has been weak since 2022 | **On hold.** Crypto entries are blocked in the bot |
| 2026-10-25/26 | **The 8% kill switch as coded** (a peak with no reset) | It freezes entries for good after a genuine fall, and every trip in this account's life came from a deposit or a withdrawal, not a loss | **Off** since 2026-10-26; the code is kept ([The kill switch](#the-kill-switch)) |
| 2026-10-24 to 26 | **The D3+E1 model**, with free-cash sizing and the HK$50k cap | D3 alone was only a lead, and E1 alone failed its bootstrap test; together they beat plain E by about 2.5-3 points a year in the live-faithful simulation | **Adopted** in the 2026-10-26 release (`0d96763d`); see [The D3+E1 model](#the-d3e1-model-since-2026-10-26) |
| October 2026 (to 26 Oct) | Fewer slots; 7 bot-design levers; 101 extra score components; options instead of shares; dropping the HK$50k stock cap; the G80e score gate; skipping gap-downs | Fewer slots fail. 0 of the 7 levers pass. No component helps. Options give no gain and are mostly unusable at this slot size. The cap stays, with a slowly rising cap to consider only at about HK$0.4-0.6M. G80e is a shadow-only candidate. The gap-down skip is information only | **Keep as they are.** None built |
| 2026-09-22 | **Dividend-adjusted stop** | Noise with an unstable sign | **Dropped** ([details](#a-dividend-adjusted-stop-was-written-tested-and-dropped)) |
| 2026-07-09 | **Composite score** for ordering | Backtest CAGR fell from 26.7% to 5.1% | **Rejected** ([Step 4: the score](#step-4-the-score)) |

On 27 October 2026 the owner decided to keep the system as it is. On 28 October, after the losing-trade review and the news-warnings study, the owner again kept today's rules. On 5 November the FX funding fix went in, and no trading rule changed after the loss audit and the backtest trap review; the owner agreed to run the kill switch with a timer in shadow, with its own line on the Growth card. On 9 November a fill-currency fix and the new position cards went in, and no trading rule changed. On 17 November the 22:40 post-close build request and its alarm were built and went live the same day, an ops timing fix; no trading rule changed.

From 19 to 21 November six studies ran, with the bot measured on the corrected stock list: the win and loss study, the proof run of the market filter and the 8% cut-loss, the bot beside published portfolios, a wider market with option strategies and bet sizing, options on stocks and indexes, and the three filters together. Nothing passed the six-test bar, and the options study, which could not apply the bar, met none of its own readings. Nothing was built, and no trading rule changed. The market filter alone passed 3 of the 6 tests in both of its studies, and it still fails. On 21 November the owner chose Route A: the filter stays log-only. A test the same day found no rule that can be read from its log to decide whether to switch it on.

Still open:

- The owner's approval of the five-point wording for the market filter, and its two upkeep points ([Kept log-only, and why the log cannot decide](#kept-log-only-and-why-the-log-cannot-decide-21-november-2026)).
- Whether to launch the on/off button for a live market filter ([The on/off button for a live filter](#the-onoff-button-for-a-live-filter-idea-on-record-22-november-2026)). Nothing is built.
- The owner's check of the IBKR account type, cash or margin.
- A read-only check of how the bot's orders are routed, before the tiered commission plan is considered.
- Two optional fixes offered after the 20 November audit: a small HKD float for IBKR's conversion fee, and a fresh read of positions before every sell.
- Read the [forward scoreboard](#the-forward-scoreboard) twice a year; the first reading is due on 1 May 2027.
- A licensed source of dead companies' prices, which is the owner's call. The proposed wording for the market filter names such unused history as where new evidence would have to come from.
- Read the market filter's and the kill switch's shadow records over time.
- SGOV live mode is low priority; the M1 slot and the crypto sleeve stay on hold.

### The forward scoreboard

Added 5 November 2026. It is research only: nothing under `execution/` reads it, so it cannot place, size or skip an order. Every backtest shares one history that decisions have already used. The only data no decision has used is the future, so this replays the frozen rules on it, with a stock list frozen on the same day, so no hindsight can enter.

**It proves little for years.** Even a real gain of 3.5 points a year takes about 18 years to reach the usual strength, and on the same prices, moving the start by about a day moved the live model between +3.6% and +7.7% over 82 sessions. It is mainly a check that the simulator and the real account agree. Each reading prints this.

| Line | What it is |
| --- | --- |
| Live model | D3+E1 with tie-break A |
| D3+E1 without A | The same picks in file order |
| E with A | The dips alone, the old model. Shown in this one table by the owner's exception (5 November) |
| 20 random twins | The same days and number of picks as the live model, random uptrend names from the frozen list |
| SPY, RSP, ACWI | Total return in HKD, for scale |
| The real account | Return net of flows, from `data/netliq_history.json` |

The simulated lines start in cash at HK$222,000 with identical mechanics, including once-per-run sizing and the FX hold. The funds are invested from day one, before withholding on dividends, so the simulated lines start slightly behind them.

**What is frozen.** At commit `aace4aa7`: the stock list (992 tickers in `frozen/list.json`, of which the simulator reads the 882 in the US, Japan, Hong Kong, Europe and crypto: 501, 223, 83, 73 and 2; the other 110 are funds, indexes, currencies and other monitor-only lines), the settings, the simulator and the rule code, with their hashes in `data/forward_scoreboard/frozen/MANIFEST.json`. The first simulated session is 2026-11-06. The runner refuses to go on if a frozen file or an earlier reading has been edited. Fetching, the price store and the table are not frozen, so a display fix does not break the freeze.

**Running it,** from the repo root, after a pull:

```
python engine/forward/run_scoreboard.py
```

Then commit `data/forward_scoreboard/`. It appends one reading and never rewrites an earlier one. After 22:00 UTC a reading includes that day's close; before that, the previous weekday's. A second run on the same close writes nothing. `--pipeline-test 2026-07-14` runs everything on past prices and writes nothing. A desktop reminder asks for a reading each May and November.

**When it stops.** More than 0.5% of downloads failing, more than 5% of the list losing its fresh bars since the last reading, no fresh exchange rate, or no interest-rate series: it prints READING STOPPED and writes nothing, so run it again later. If SEC cannot be reached the reading is still written and says E1 did not run, so those figures are not the live model.

**Dead names.** Each reading stores compact prices in the repo, about 2 MB a year. A name that later vanishes from Yahoo is carried from that store, sold at its last seen price and flagged, so the forward test does not grow its own survivorship bias. A renamed ticker looks the same as a dead one.

**A side finding.** Building this found that the research download scripts dated each Yahoo bar with today's clock offset, so summer exchange-rate bars read in winter are dated a day early, which lets next-day FX reach the simulator. The scoreboard's own code does not, and the live bot does not use those scripts. Earlier studies do carry it. Over one 82-session test it moved the live model's end value by about 1%. It has not been measured over the full history.

## Build your own system

You can build a system like this one in thirteen steps. Each step has a cheap first version, and each comes with a lesson this system learned the hard way. Build the steps in order, try everything with fake money first, and turn every mistake into a written rule plus a test.

The sections named below cover each part of this system in full. This section is the path through them. For what this system runs today, see [What is live now](#what-is-live-now-21-november-2026) in Start here; for the ideas it tested and turned down, see the [Research decisions log](#research-decisions-log).

### The roadmap

```mermaid
flowchart TD
  S1["1 Goals and risk limits"] --> S2["2 Broker and API"]
  S2 --> S3["3 Price data"]
  S3 --> S4["4 Strategy and backtest"]
  S4 --> S5["5 Signal factory"]
  S5 --> S6["6 Paper trading"]
  S6 --> S7["7 Execution bot"]
  S7 --> S8["8 Safety nets"]
  S8 --> S9["9 Dashboard and alerts"]
  S9 --> S10["10 Hosting: Actions + VM"]
  S10 --> S11["11 Tests and reviews"]
  S11 --> S12["12 Go live small"]
  S12 --> S13["13 Operating routine"]
  S8 -.->|"rerun on paper"| S6
  S13 -.->|"every change"| S11
```

Work down the chain. The dotted lines show two loops: the bot and its safety nets go back to paper trading, and every later change goes back through tests and review.

### Step 1: Goals, markets and risk limits

Write down what you want and what you refuse to lose before you write any code. A risk limit is a hard number the system must never cross. Drawdown means the fall from the account's highest value.

Minimum version: a one-page list of limits. Here are this system's limits:

| Limit | Value here | Where it is set |
| --- | --- | --- |
| Worst backtest drawdown allowed | 30% | `MAX_DRAWDOWN = 0.30` in `engine/config.py` |
| Positions held at once | 15 | `TARGET_POSITIONS` |
| Largest single entry | HK$50,000 (since 2026-10-26) | `MAX_ORDER_BASE` |
| Entry whose IBKR quote is far from its signal | skipped beyond 10% | `ENTRY_MOVE_MAX` |
| Stop new buys after a fall from peak | 8%, but switched off since 2026-10-26 | `DAILY_LOSS_KILL`, `KILL_SWITCH` |
| Short selling (betting on falls) | never | `LONG_ONLY = True` |
| Money the bot may never spend or sell | all HKD but its own stamped pocket | three separate functions in `execution/ib_bot.py` |

Lessons from this system:

- **Goals drift unless you make them binding.** The win-rate goal started at 70%. It was lowered to 68%, then 60%, then quietly dropped, and product D ships at 52.5% (`SYSTEMS_OVERFIT_REVIEW.md`).
- **Name the money that is off-limits.** HKD is the operator's monthly transfer money, so "never sell HKD that is not provably the bot's" is enforced in three places (since 2026-10-26 they let through only the bot's own stamped HKD, capped). The month-end deposit is earmarked (left out of the account value) the same day, as "Trading logic: slots, sizing and protection" explains.
- **A narrow start is fine.** Even now, London, Swiss and Nordic stocks are not bought, and crypto entries are refused in the code (since 2026-10-26): IBKR Hong Kong does not offer the PAXOS crypto venue, so the research's crypto sleeve stays on paper.

Checklist:

- [ ] Target return and maximum drawdown written down
- [ ] Position count, per-position cap and kill-switch level chosen
- [ ] Markets and currencies listed, including the ones you skip
- [ ] Money the system may never touch named

### Step 2: Choose a broker and API

A broker holds your account and sends your orders to exchanges. An API (application programming interface) is the set of calls a program uses to read the account and place orders. Choose one that can log in with nobody present and that offers a paper account (a practice account with fake money).

Minimum version: a script that only reads cash, positions and NetLiq (net liquidation value: what the account is worth if everything were sold now). `execution/ib_web.py` is exactly that. It is read-only on purpose, and order placement lives in a separate file, `ib_orders.py`.

Lessons from this system:

- **An unattended login matters most.** The first build used IB Gateway, a desktop program that needed a phone approval every week. IBKR forced passkey 2FA on 2026-08-24, the Gateway could not log in, and the fix only arrived when an OAuth key went live on 2026-08-28.
- **OAuth avoids login screens altogether.** The VM signs each request with key files in `/root/oauth/`, so a future 2FA change cannot lock it out.
- **Every API has quirks that cost money once.** A refusal without an `order_id` was recorded as "sent" for two BAYN buys on 2026-09-13/14. Orders routed straight to one exchange were refused (Error 10311 on SBF), so stocks now use SMART routing, where IBKR picks the venue.

Checklist:

- [ ] Login works with no human and no phone approval
- [ ] Paper account available
- [ ] Read-only code kept separate from order code
- [ ] Refusal, partial fill and "accepted but waiting" responses tested by hand

### Step 3: Get data

A daily bar is one day's open, high, low, close and volume. This system downloads free bars from Yahoo Finance with the `yfinance` library (`engine/data_fetch.py`). Minimum version: download bars, drop empty or zero closes, cache them to CSV, and stamp every output with the time the download started (`generated_at`).

Lessons from this system:

- **The newest bar can be missing.** On 2026-08-31 Yahoo left Tokyo's close empty. The engine read 5301.T at 1,681.5 instead of 1,811.0, and that fake fall caused a false trailing-stop exit. `_fill_last_close()` now repairs only the newest row, and only with proof that the exchange traded.
- **Mixed calendars invent flat days.** `yfinance` lines up a batch on every date any member traded. US stocks batched with Tokyo names got zero-range bars, which cut ATR (typical daily move) by 1/14, or 7.1%, and tightened stops. Batches now never mix trading calendars.
- **Check the units.** London prices are in pence, not pounds. BP.L at 539.7 pence sized to 2 shares, about HK$114 against a HK$14,274 budget, so GBP entries are skipped for now.
- **Beware survivorship bias.** A universe built from today's index members leaves out companies that failed. The dashboard warns that the backtest figures carry this bias.

Checklist:

- [ ] Bars cleaned, cached and stamped with a download-start time
- [ ] Missing and zero prices handled on purpose
- [ ] Price units checked per exchange (pence, lots, currency)
- [ ] Product list's history and bias written down

### Step 4: Design and backtest a simple strategy

A backtest replays your rules over past prices to see how they would have done. Start with one idea and few settings. This system buys a sharp dip inside an uptrend, as "How signals are designed" describes.

Minimum version: decide on a day's close, fill at the next day's open, and charge costs on every buy and sell. Report CAGR (compound annual growth rate), maximum drawdown and win rate. `engine/engine_rr.py` follows exactly these rules.

Three traps ruin backtests:

| Trap | What it is | Defence in this repo |
| --- | --- | --- |
| Look-ahead bias | Using data the rule could not have known yet | `indicators.py` uses past data only; fills happen at the next open |
| Ignoring costs | Commission, spread and stamp duty left out | `COST_BP`: US 0.10%, HK 0.25%, Japan and EU 0.15%, crypto 0.20% per side |
| Overfitting | Tuning settings until they fit the past by luck | Delay test and split-period checks in `SYSTEMS_OVERFIT_REVIEW.md` |

Worked example with made-up numbers: a rule earns +0.6% per trade before costs. In the US, a buy and a sell cost 2 × 0.10% = 0.20%, leaving +0.40%. In Hong Kong they cost 2 × 0.25% = 0.50%, leaving only +0.10%, so most of the edge is gone. That is why a BUY here also needs ATR above 1.2% of the price (`min_atr_pct`).

Lessons from the 2026-07-14 overfit review:

- **Many tries inflate results.** At least 170 to 220 configurations were tested on the same visible years, and the live configuration changed 6 times in 9 days.
- **Returns decayed out of sample.** The rules made 37.8% a year in 2015-20 but 23.7% a year in 2021-26. With an older product list, D made 21.3% a year, and the review expected 15 to 22% a year live.
- **Some checks did pass.** Acting two days late (the T+2 delay test) cut CAGR by only 0.4 percentage points, so the edge is not a timing artefact.
- **Simpler often wins.** A richer composite score cut backtest CAGR from 26.7% to 5.1% and was rejected (see "Conditions and selection").
- **Most new ideas fail, and the headline is not the live figure.** In October 2026 seven bot-design levers, 101 extra score components, a resting intraday stop and an industry trend filter all failed; only the D3+E1 model and a momentum tie-break were adopted. The 31.8% header figure includes a crypto sleeve the bot cannot trade; a simulator of the live rules gives about 17-19% a year. See the [Research decisions log](#research-decisions-log).

Checklist:

- [ ] Main metric and pass rules fixed before testing
- [ ] An untouched test period kept aside
- [ ] Next-open fills and per-side costs in every run
- [ ] Delay test run, with honest discounted figures published next to the headline

### Step 5: The signal factory

The signal factory runs your strategy on fresh data on a schedule and publishes the results as files. Here GitHub Actions (GitHub's hosted job runner) builds at :05 every hour. It publishes `docs/data.json` and one card per product to GitHub Pages.

Minimum version: one scheduled job that writes one JSON file (structured text data). The file lists BUY symbols with price, stop and a `generated_at` stamp. "How signals are designed" and "Platform part 1: GitHub" show the full build.

Lessons from this system:

- **Keep the factory and the bot apart.** They meet only through published files, so a failed build makes the bot wait instead of crash.
- **Schedules are not promises.** On 12 of 14 weekdays from 08-28 to 09-14, the newest build the 09:00 run saw was from about 04:45 UTC. On 15 and 16 September it read cards built 35 minutes into Europe's session.
- **Stamp and check freshness.** `market_clock.py` now decides a market only after its close plus 90 minutes, and only on a build that started after that.

Checklist:

- [ ] Every published file carries a download-start stamp
- [ ] The consumer rejects data built before the market settled
- [ ] Dashboard, digest and bot all read the same files
- [ ] A failed build leaves the last good files in place

### Step 6: Paper trading

Paper trading runs the whole chain against a practice account, so orders are real in form but the money is fake. A dry run is lighter: the bot computes and prints every order but sends and writes nothing (`ib_bot.py --dry`). Minimum version: start with safe defaults and watch the paper orders for days.

The original bot defaulted to the Gateway's paper port 4002 and `CONFIRM_FIRST=1`, which waits for Enter before each order. `execution/README.md` says to watch it "for a few days against paper" and to compare orders with the dashboard. The repo does not record how long the bot actually ran on paper before going live.

Lessons from this system:

- **Paper finds the big bugs.** The bot was added on 2026-07-12. On 2026-07-14 a commit labelled "CRITICAL sizing fix" stopped USD buys being sized 7.8 times too large.
- **"Accepted" is not "filled".** At 23:35 UTC on 2026-09-04, already Saturday in Japan, three conversions and a Tokyo buy were recorded "ok". None of them filled.
- **Reconcile live against the backtest.** The review found no tool comparing live fills with simulated ones and said to build one before scaling. None is in the repo at `63feabac`. The October 2026 studies used a simulator of the live rules kept outside it, which put today's rules at about 18.1% a year from a HK$222k 2015 start (16.9% before the tie-break), against the research engine's 20.5% for stocks alone from the same start.

Checklist:

- [ ] Every paper order matched to its signal by hand
- [ ] A weekend and a market holiday included in the test
- [ ] Filled and merely accepted orders told apart
- [ ] Paper fills compared with the backtest's assumed fills

### Step 7: The execution bot

The bot reads signals and the account, sells exits first, buys entries, then saves its memory. The memory is a state file (`execution/state.json`) holding each position's entry, high-water mark, stop and entry date. See "How a trade actually happens" and "Currencies and funding".

Minimum version, with this system's rules:

| Piece | Rule here |
| --- | --- |
| Free slots | 15 − positions held − working buy orders |
| Candidate order | Tier (dips first, then D3 pullbacks), then score, then raw 90-day momentum (since 2026-10-27) |
| Budget per entry | min(free cash ÷ free slots, HK$50,000), once per run (it was min(NetLiq ÷ 15, HK$20,000) until 2026-10-26) |
| Value guard | Re-price at IBKR's quote; skip when it is more than 10% from the signal price |
| Share count | Rounded down to a board lot (the minimum trading unit) |
| Buy order | Limit order (price cap) at the signal price × 1.005 (IBKR's quote instead when the two differ by over 1%), snapped to a legal tick (price step) |
| Exit order | Market order (best price available), filling at the next open |
| Funding | Convert only the shortfall × 1.03 for HKD, × 1.02 for others; never sell HKD except the bot's own stamped pocket |
| Timing | Decide a market only after its close + 90 min, on a fresh build |
| Crypto | Never entered (since 2026-10-26) |

Lessons from this system:

- **Count working orders as used slots.** On 2026-07-31 a 23:35 buy was still waiting at 09:00, and the bot tried to open a 16th position. Only IBKR's rejection stopped it.
- **Fund only orders you will place.** On 2026-09-04 three Tokyo names each converted about US$1,847, and only one became an order. A conversion must also fill before the stock order is sized on it.
- **A broker's number can mislead.** IBKR reported a size step of 100 for US stocks. Read as a board lot, a 20-share DXCM buy became 20 // 100 × 100 = 0.
- **Look up the exact listing.** SAN.MC (Santander, Madrid) once matched Sanofi in Paris. A review reproduced a roughly €9,900 order against €1,566 of funding.
- **Plan for closed currency markets.** IBKR quotes no exchange rates from Friday evening to Sunday evening, so weekend runs skipped every non-HKD entry. A remembered rate up to 96 hours old may now size an order but never convert money.
- **Save state even when crashing.** A holding missing from `state.json` gets no exits, so `_save_state_on_abort()` saves it before the error is raised again.
- **Know where the bot differs from the backtest.** The research headline (31.8% a year) is 70% stocks plus a 30% crypto trend sleeve; the live bot trades stocks only, in one pool of 15 slots, and blocks crypto. Like for like, the live rules simulate at about 17-19% a year.

Checklist:

- [ ] Exits run before entries
- [ ] Working orders reserve both a slot and their cash
- [ ] Lots, ticks and exact venues checked per market
- [ ] State saved on success and on crash

### Step 8: Safety nets

A safety net either blocks a bad action or makes a failure loud. Minimum version: a dry-run flag that writes nothing, hard caps, and a kill switch on new entries. Guard untouchable money in more than one place, and alert on refused orders. "Safety nets" lists all of this system's guards.

Worked example, for when the switch is on (it is off here since 2026-10-26): the peak, in today's money and net of recorded deposits and withdrawals, is HK$230,000, so the trip level is 230,000 × 0.92 = HK$211,600. A run that sees HK$210,000 blocks new buys, but still runs every exit.

Lessons from this system:

- **A kill switch needs a way back.** Coded as a peak with no reset, the 8% switch would freeze entries for good after a genuine fall, and every trip in this account's life came from a deposit or a withdrawal, not a loss. It is off since 2026-10-26; the code is kept.
- **A bigger cap needs a price check.** When the cap rose from HK$20,000 to HK$50,000, every entry gained a value guard: a quote more than 10% from the signal price is skipped, because one of the two must be wrong.
- **A kill switch must never block exits.** On 2026-08-03 to 08-06 a withdrawal left NetLiq 11% below the old peak. The old code stopped before the exit loop, so every run froze silently for four days.
- **Bookkeeping can fool a cap.** On 2026-08-31 an HK$18,559 earmark outlived its withdrawal. NetLiq read 191,875 instead of 210,434, and the kill switch tripped on a loss that never happened.
- **A public repo leaks.** Nine published rows from 2026-09-01 to 09-03 carried the live account number. Account ids are now masked as `U***` on every write.

Checklist:

- [ ] `--dry` proven to change no file
- [ ] Kill switch gates entries only
- [ ] Untouchable money guarded in at least two places
- [ ] Secrets and account ids kept out of anything published

### Step 9: Dashboard and alerts

A dashboard shows the account; an alert interrupts you. Here the dashboard is one static page, `docs/index.html`, reading published JSON, and Telegram carries a nightly digest plus alerts. Minimum version: a page with a "data is stale" banner, one daily message, and an alert for every refused order.

Lessons from this system:

- **A row nobody reads is not an alert.** BEN's exit was refused five times over about 35 hours, from 2026-09-01 23:35 to 09-03 10:54. It showed only as a REJECTED dashboard row until a manual rerun.
- **Never send messages from inside a trading run.** A Telegram call can hang for 30 seconds, and IBKR's error text contains HTML that breaks formatted messages. The bot drops alert files in a spool (a folder used as a queue), and `telegram_poll.py` sends them every 2 minutes.
- **Phone commands need guards.** A phone SELL acts only for the repo owner and within 48 hours. It subtracts sells already working, so one tap cannot sell the same shares twice.

Checklist:

- [ ] Stale-data banner on the page (here: over 2 hours old)
- [ ] Alerts for refused, unfinished and lapsed exits
- [ ] Message delivery separated from trading
- [ ] Commands limited to the owner, time-limited, and recorded as done

### Step 10: Hosting

Split the work across two hosts. GitHub Actions builds signals for free and never touches the broker. A small always-on VM (virtual machine: a rented slice of a cloud server) runs everything that does, started by cron (the Linux scheduler).

This system uses Oracle's Always Free `VM.Standard.E2.1.Micro`, with 1 GB of memory and 4 GB of swap added by `setup_vm.sh`. Every hour at :25, `git reset --hard origin/main` deploys the newest code. Minimum version: one cron line per program, logs written to files, and secrets readable only by root.

Lessons from this system:

- **Put the real schedule in version control.** Until 2026-10-27 the live crontab was not in the repo and `crontab.reference` was stale; it now holds the live text read that day, and must be refreshed after every change on the VM.
- **A hard reset wipes local edits.** State lives in git-ignored files, and `earmark.py` notes that ledger rows the VM failed to push are lost.
- **Choose run times from market clocks.** The 23:35 UTC run can decide every market, while the morning catch-up decides only the US and Japan. In winter the clock passes Hong Kong at 10:00 UTC, but the build stamp normally still defers it, so in practice Hong Kong is decided at 23:35.

Checklist:

- [ ] Broker keys only on the VM, file mode 600
- [ ] Crontab copy committed and kept current
- [ ] State files survive deploys
- [ ] Run times checked against each market's close + 90 minutes

"Platform part 2: the Oracle VM" covers the files and jobs in detail.

### Step 11: Tests and reviews

A golden test replays a real failure against a fake broker and checks the fixed behaviour. Minimum version: one test for every rule that can lose money, run before every deploy. Here `execution/run_all_tests.py` runs 51 suites (at `18e7e6f9`) and ends with `ALL N SUITES PASS`.

Every change is also reviewed by a multi-agent "board", before deploy and again after. Each finding becomes a test. The dc1e520 merge commit lists the approved findings by letter.

Lessons from this system:

- **Tests can damage production.** The board found that `test_bot_pocket.py`, run as root on the VM, would have erased every owed-exit record. The runner now blocks any `/root` access, and VM tests run from a clean copy in `/tmp`.
- **One bug can hide another.** The pence problem stayed invisible while `lot_size` wrongly returned 100, because 2 // 100 × 100 is 0.
- **Reviews pay off early.** The board predicted the withdrawal flaw in the kill switch on 2026-08-01, two days before it froze the bot.

Checklist:

- [ ] A golden test for every incident
- [ ] Tests isolated from live files
- [ ] Each dry-run test paired with a live control
- [ ] Review before merge and after the first live run

### Step 12: Going live small

Going live small means real money, small caps and one market at a time. This system's switches support that. `CONFIRM_FIRST=1` asks before each order, and `MAX_ORDER_BASE` caps each entry. `HK_ENABLED=0` kept Hong Kong off until its lot and tick rules were coded, and it was switched on on 2026-09-12.

Worked example with made-up prices: free cash ÷ free slots gives HK$14,333 a slot. With `MAX_ORDER_BASE=3000`, 15 full positions use about HK$45,000, 21% of a HK$215,000 account. A US$120 stock at 7.80 HKD per USD gets int(3,000 ÷ 7.80 ÷ 120) = 3 shares.

A US$450 stock gets 0 shares and is skipped. A ¥2,480 Tokyo stock needs 100 shares, about HK$13,000, so small caps also shut out Japan. Choose the cap knowing which markets it excludes.

Lessons from this system:

- **Log fills from day one.** Automatic fill capture only began on 23 July 2026, so earlier trades exist only as estimates in the tax ledger ("UK tax pipeline").
- **Park what you cannot yet do safely.** London (pence) and Swiss and Nordic currencies stay off, and Hong Kong stayed off until HKEX's own lot and tick tables were in the code, rather than trading on guesses.
- **Write down deliberate simplifications.** There is no holiday calendar by choice: an order sent into a closed market simply waits.
- **Run new rules in shadow first.** SGOV cash parking (since 2026-10-26) only logs what it would park; the market filter (since 2026-10-27) logs, tags History and draws a Sim line on the page. Every order goes out unchanged. A live mode is built only after the record has been read.

Checklist:

- [ ] Per-entry cap set low and its excluded markets noted
- [ ] One market enabled first
- [ ] Every live run previewed with `--dry` for the first weeks
- [ ] Fills, fees and FX rates logged from the first trade

### Step 13: The operating routine

A live system needs a short, fixed routine. "Operating runbook" gives the full commands, and this table shows the core.

| When (UTC) | Task | Incident behind it |
| --- | --- | --- |
| Daily after the digest | Read the digest, History and the Positions stale banner | BEN's exit refused unnoticed |
| Month-end deposit day | Convert GBP to HKD and set the earmark before the next run | Unmarked money inflated position budgets until 2026-10-26, and still inflates the NetLiq shown |
| Start of month | Withdraw, then set the earmark to 0 | 2026-08-31 stale earmark tripped the kill switch |
| After moving trading capital | Add a `flows` entry dated the day it moved (the Calendar reads it, and so would the kill switch if switched back on) | 2026-08-03 withdrawal froze the bot; a stale peak blocked buys again in Oct 2026 |
| Every code change | Branch, tests, board review, merge, then read the next run's log | Each fix above |
| After every deploy | Check `data/bot_state.json` `config` from the next 23:35 run and the next catch-up | 2026-10-27: the catch-up ran without `HK_ENABLED=1` |

Checklist:

- [ ] Daily check done and anything flagged acted on
- [ ] Cash movements follow the written procedure
- [ ] Deploys only through tests and review
- [ ] Every new incident becomes a rule, a test and a runbook line

### Where it lives in the code

| Step | Files to study |
| --- | --- |
| 1 Goals and limits | `engine/config.py`, settings at the top of `execution/ib_bot.py`, `SYSTEMS_OVERFIT_REVIEW.md` |
| 2 Broker and API | `execution/ib_web.py`, `execution/ib_orders.py`, `execution/broker.py` |
| 3 Data | `engine/data_fetch.py`, `engine/universe.py` |
| 4 Strategy and backtest | `engine/indicators.py`, `engine/production.py`, `engine/engine_rr.py`, `data/revalidation.json` |
| 5 Signal factory | `engine/build_dashboard.py`, `engine/sec_fetch.py`, `engine/build_sim_lines.py`, `.github/workflows/daily.yml`, `execution/market_clock.py` |
| 6 Paper trading | `execution/README.md`, `--dry` and `CONFIRM_FIRST` in `execution/ib_bot.py` |
| 7 Execution bot | `execution/ib_bot.py`, `execution/contracts.py`, `execution/earmark.py` |
| 8 Safety nets | `execution/ib_bot.py` (`run`, `_save_state_on_abort`), `execution/ib_web.py` (`redact`) |
| 9 Dashboard and alerts | `docs/index.html`, `execution/alerts.py`, `execution/telegram_poll.py`, `execution/daily_signal.py`, `execution/ib_commands.py` |
| 10 Hosting | `execution/oracle_launch.sh`, `execution/setup_vm.sh`, `execution/vm_ops/crontab.reference` (the live crontab, read 2026-10-27), `.gitignore` |
| 11 Tests and reviews | `execution/run_all_tests.py`, `execution/testenv.py`, `execution/test_*.py`, `engine/test_*.py` |
| 12 Going live small | `MAX_ORDER_BASE`, `HK_ENABLED`, `CONFIRM_FIRST` in `execution/ib_bot.py`; `execution/fills_capture.py` |
| 13 Operating routine | `execution/README.md` (kill-switch reset, flows), `data/netliq_history.json` |

## Glossary

This glossary explains, in plain language, every trading, finance, coding and system word used in this wiki. Terms are sorted word by word and grouped under letter headings. Settings and limits are the live values in the code at commit `63feabac` (the release of 27 October 2026), and prices in examples are made up unless an entry says otherwise.

A few words have two meanings, and the entry gives both. For example, "Actions" is a tab on the dashboard and also GitHub's job runner. "Settle" means one thing for a price bar and another for cash.

### Numbers, A and B

| Term | Meaning |
| --- | --- |
| 30-day rule | A UK tax rule that matches a sale with a buy of the same share in the 30 days after it. `uk_cgt.py` applies it after same-day matching. |
| 52-week high | The highest daily close over the last 252 bars, about one trading year. A stock BUY needs a close of at least 88% of it. |
| A (momentum tie-break) | Since 2026-10-27, BUY candidates with the same tier and score are ordered by raw 90-day momentum, highest first, instead of by their place in the universe file. Measured at about +1 point a year. |
| Action | The verdict on a signal card: BUY, BUY/HOLD, WATCH or AVOID. Cards never say SELL, because the bot decides exits itself. |
| Activity row | One line in the dashboard's History tab for an order the bot or the phone sent. Its status comes from IB's first answer and is never updated. |
| After-close update alarm | Since 2026-11-17, a Telegram message when a run defers a market because the newest build started before its settled close, after the 22:40 request for that close was due: "After-close update missing" while the next run can still decide it, "is being MISSED" when it cannot. Message only. |
| Adopt (`execution/adopt.json`) | Handing a holding the owner bought by hand in IB to the bot, so its exit rules manage it. The file gives the entry, cut-loss, high and fill date; the bot seeds it into `state.json` once and writes an ADOPT row. MSFT was the first, on 2026-10-23. |
| Alert outbox | The folder `/root/alert_outbox`, where programs drop one small file per alert. `telegram_poll.py` sends them every 2 minutes and deletes each file once Telegram accepts it. |
| Atomic write | Writing a file by creating a temp copy, forcing it to disk (`fsync`) and then renaming it over the original (`os.replace`). A reader sees the whole old file or the whole new one, never a torn half. `state.json`, `commands_done.json`, the alert spool and `stop_history.json` are all written this way. |
| Allow-list | A fixed list of the only things the code will accept. For example, `ib_orders.py` confirms an IB warning question only if its text is on the list. |
| Analysis only | The label on cards for ETFs, indices, FX, bonds, commodities and leveraged ETFs. The engine analyses them, but they never reach the BUY list. |
| Anchor | The UTC minute from which the bot counts its own HKD pocket, kept in `/root/earmark_anchor`. It is written only by a live run that finds less than 1 HKD in cash. |
| API | Application programming interface: the set of requests one program accepts from another. The bot uses IBKR's Web API and GitHub's issues API. |
| Artifact (GitHub Actions) | A bundle of files that one step of a GitHub Actions job hands to a later step. The build uploads `docs/` as an artifact, and Pages publishes it. |
| ATR (Average True Range) | A product's typical daily price move, averaged over 14 bars, with overnight gaps counted. A stock that usually swings $2.50 a day has an ATR of 2.50. |
| Audit hook | A Python feature that reports every file a program touches. The test runner uses one to fail any test that reaches `/root`. |
| `auto_adjust` | A yfinance option that corrects past prices for splits and dividends. Without it, a 2-for-1 split would look like a 50% crash. |
| `avg_cost` | IB's cost per share for a holding, including commission. The dashboard measures a bot position's P&L against it. |
| AVOID | The card action when a stock closes below its SMA200, or when crypto is not in an uptrend. It means stand aside. |
| Backtest | Replaying the rules over past prices to measure how they would have done. The live "D" rules scored a 52.5% win rate and 30.8% CAGR over 11.2 years on the validated engine; re-measured with the bot's own exit timing they read 51.6% and 30.1% (arm E). Since 2026-10-26 the dashboard header shows a third run instead: the research engine's D3+E1 model with a 30% crypto sleeve, 51.6% and 31.8%. |
| Bar | One day's price summary for one product: open, high, low, close and volume. Every rule in this system is judged on daily bars. |
| Base and quote currency | In an FX pair such as USD.HKD, the first currency (the base) is priced in the second (the quote). A price of 7.80 means one USD costs 7.80 HKD. |
| Base currency | The currency an account reports its totals in. This account's base currency is HKD, set by `BASE_CCY`. |
| Bed and breakfast | Selling a share to book a loss, then buying it straight back. The UK 30-day rule matches that sale to the buy-back instead. |
| Board lot | The smallest bundle of shares an exchange matches automatically, so orders must be whole multiples of it. Tokyo uses 100, and Hong Kong sets a lot per stock, such as 500 for 2269. |
| Board review | A panel of AI review agents that checks every change before it is deployed and again afterwards. Code comments quote its findings by name. |
| Branch | A separate line of commits in git, used to work on a change without touching `main`. Fixes here start on `fix/*` branches. |
| Build | One run of the signal factory on GitHub Actions: it downloads prices, builds cards and publishes them. It is scheduled for :05 every hour, but GitHub often starts it late. |
| Build stamp (`generated_at`) | The UTC time a build started downloading prices, such as `2026-09-17T09:57:32Z`. A market is decided only on a build stamped at or after its close plus 90 minutes. |
| BUY | The card action for a stock that passes the trend, dip and quality tests, or (since 2026-10-26) a D3 pullback that held its 0.618 level, which ranks after every dip. A US dip whose earnings fell (E1) is shown as WATCH instead. The bot treats a BUY as a candidate to buy at the next open. |
| Buy zone | A price shown on a WATCH card when a stock is in an uptrend but has not dipped. It is the lower of the SMA50 and 97% of the current price. |
| BUY/HOLD | The crypto card action when the close is above SMA200 and SMA50 is above SMA200. It means buy if not held, and keep if held. |

### C

| Term | Meaning |
| --- | --- |
| Cache | A saved copy of data, kept so it need not be fetched again. `/root/conid_cache.json` stores contract ids, and price files are reused for up to 20 hours. |
| CAGR | Compound annual growth rate: the steady yearly rate that turns a starting value into an ending value. The validated revalidation reads 30.8% a year (HK$150k to HK$3.04M over 11.2 years); the bot's own exit timing gives 30.1% (HK$150k to HK$2.86M). Since 2026-10-26 the dashboard header shows the research D3+E1 figure, 31.8% (HK$150k to HK$3.55M over 11.5 years), which includes a crypto sleeve the bot does not trade; stocks only it is 22.5%. |
| Canary | A tripwire in `earmark.py`. If a fill from a bot order comes back without the `mps-` stamp, the bot stops trusting its HKD pocket. |
| Capital gains tax (CGT) | UK tax on the profit made when you sell an asset. `uk_cgt.py` works out each sale's gain in pounds. |
| Card | One JSON file per product, `docs/products/<sym>.json`, holding recent prices, the action, the stop and the reasons. The bot, the digest and the dashboard all read cards. |
| Cash parking (SGOV) | Holding idle US dollars in SGOV, a US Treasury-bill ETF. Since 2026-10-26 the bot only logs what it would park (`PARK_MODE = "shadow"`); it is worth about HK$5 a year at HK$222k, so a live mode is low priority. SGOV never takes one of the 15 slots. |
| CASH (`sec_type`) | IB's label for a currency conversion, as opposed to `STK` for shares. The tax report lists CASH rows but never treats them as share sales. |
| Chandelier stop | A trailing stop that hangs a set number of ATRs below the highest close since entry. Here it is 3.5 ATR, narrowing to 2.0 once the close is 1.5 ATR above entry. |
| Client order id | The label the bot attaches to each order: `mps-`, then the conid, B or S, and the UTC time. IB repeats it on fills as `order_ref`. |
| Close | The last price of a trading session. Every entry and exit rule is judged on closes. |
| Closing auction | A final matching round after continuous trading ends, for example 16:00-16:10 in Hong Kong. It is one reason the bot waits 90 minutes after a close. |
| Commission | The broker's fee for a trade. It is counted in `avg_cost` and in the tax figures. |
| Commit | A saved snapshot of changes in git, with a message, author and time. The VM commits `bot: state update [skip ci]` after publishing. |
| Commodity, futures | A commodity is a raw material such as gold, and a futures contract is an agreement to buy or sell one later. Yahoo's `GC=F` is gold futures, which the system only analyses. |
| Composite score | A rejected 0-100 score that mixed points for trend, dip, strength and risk. Ranking candidates by it cut backtested CAGR from 26.7% to 5.1%. |
| `config` (published) | The block in `data/bot_state.json` with the rules the last live trading run used, environment overrides and code commit included. Its `at` names the run; the hourly publisher only carries it over. |
| Confidence | A label on each card. A BUY is High when momentum is above 15% and the price is within 12% of its high, otherwise Medium; WATCH cards show Low or Medium. |
| Conid | IBKR's contract id: one number for one instrument on one exchange. An order names only the conid, so the conid alone decides what gets bought. |
| Contract | IB's description of one tradable instrument: its symbol, type, exchange and currency. `contracts.to_ib()` builds one from a Yahoo ticker. |
| Contract lookup | Finding a contract's conid with `ib_orders.resolve_conid`, on the named exchange only. This stops SAN.MC (Santander in Madrid) matching SAN in Paris (Sanofi). |
| Coverage gap | A situation where the bot cannot prove it has seen every fill since the anchor. The HKD pocket then counts as unknown, and the anchor is deleted. |
| Cron, crontab | Cron is the Linux service that starts programs at set times, and the crontab is its schedule. `25 * * * *` means minute 25 of every hour. |
| Crypto permission | An IBKR account setting needed to trade crypto on PAXOS. IBKR Hong Kong does not offer PAXOS, so the bot refuses crypto entries in code since 2026-10-26; it has never traded crypto. |
| Crypto trend sleeve (70/30) | A research idea: 30% of the account in a BTC/ETH trend rule beside 70% stocks. It gives the header's 31.8% figure, but it is on hold: IBKR Hong Kong has no PAXOS, Hong Kong spot ETFs only started in 2024, and it has been weak since 2022. |
| CSV | Comma-separated values: a plain-text table that spreadsheets can open. Prices are cached as CSV files, and the Tax tab exports three CSV files. |
| Cut-loss | The stop price on a BUY card, where a losing trade would be closed. For a stock it is the higher of close − 3.5 × ATR and 88% of the close. |
| Cut-loss history | `data/stop_history.json`: one row per symbol per day its cut-loss changed, written by both VM publishers and backfilled from the repo's own hourly commits back to 2026-07-20. It is what lets a chart draw the stop stepping up instead of one flat line at today's level. |

### D and E

| Term | Meaning |
| --- | --- |
| D3 | The second entry signal of the D3+E1 model (since 2026-10-26): a pullback in a strong uptrend that held the 0.618 retracement of a recent swing and closed back up. A D3 BUY has `"tier": 1`, so it only fills slots the dips leave. See "The D3+E1 model". |
| Dashboard | The phone web page at btctree.github.io/multi-product-signals, built from one file, `docs/index.html`. It has five tabs: Actions, Positions, History, Calendar and Search. |
| DAY order | An order that expires at the end of its trading session if it has not filled. Every bot order is a DAY order, so no order carries over to another day. |
| Dedupe | Removing duplicates. The fills sweep skips any fill whose `execId` is already in the ledger, so overlapping reads do no harm. |
| Deferred | Left for a later run. A market is deferred during its session and for 90 minutes after its close. It is also deferred when the newest build started too early. |
| Deploy | Putting new code into live use. Here, pushing to `main` deploys, because the VM resets its copy to `main` at the next :25. |
| Digest | The Telegram report `daily_signal.py` sends once a day. Its crontab line is London time, so it lands at 22:40 UTC in summer and 23:40 UTC in winter (the module's own docstring says 23:40 UTC, right in winter only). It shows net worth, the sells and buys the rules call for, and positions. |
| Disposal | The UK tax word for a sale. Each disposal is matched against buys to find its gain or loss. |
| Dividend | Cash a company pays to its shareholders. The system collects dividends from IB Flex statements and values them in pounds. |
| Drawdown, maximum drawdown | A drawdown is a fall from the highest value reached so far, and the maximum drawdown is the worst such fall. Dropping from HK$230,000 to HK$184,000 is a 20% drawdown. |
| Dry run (`--dry`) | Preview mode: the bot makes every decision and prints its orders, but sends none and writes no file. It still reads the live account. |
| DST (daylight saving time) | The summer clock change. US and European sessions shift by an hour in UTC, while Hong Kong and Tokyo never change. **The VM's own crontab runs on London time, so every scheduled job here shifts too** — see the 25 October note. |
| E1 | The earnings filter of the D3+E1 model: a US dip is skipped when trailing-twelve-month EPS, from SEC EDGAR filings dated on or before the signal day, is below the year before. A name that cannot be scored is kept. |
| Ex-date (ex-dividend date) | The date from which a share trades without its next dividend. Whoever holds it on that day receives the payment, even if the cash arrives months later. The position card credits a dividend to a lot only when the lot was bought before the ex-date, so a re-bought lot is not paid for a dividend it did not earn. |
| Exit-timing arm E | The backtest run that measures the strategy with the LIVE bot's exit timing: stop tested on the close, sold at the next open, 60-bar time stop. 51.6% win rate, 30.1% CAGR, −28.5% max drawdown. The dashboard header showed it from 2026-09-22 to 2026-10-26, and falls back to it when `MODEL` is `"E"` or `data/model_headline.json` is missing; it is NOT the same number as the full-ruleset revalidation. |
| Earmark | HKD that is only passing through the account, so it must not count as trading money. It is stored as a single number in `/root/excluded_cash`. Each month-end GBP deposit is converted and earmarked the same day, then withdrawn early the next month. |
| Earmark freeze | The earmark exclusion is worked out once per run and then held fixed. Otherwise, HKD bought during the run would look earmarked and set off another conversion. |
| ECB reference rate | Daily exchange rates published by the European Central Bank. Dividends are valued in pounds at the rate for their payment date. |
| Entry | Opening a position with a buy, or the price that buy was based on. The bot stores the signal price as `entry`. |
| Environment variable | A named setting passed to a program when it starts, such as `HK_ENABLED=1`. Most of the bot's limits can be changed this way without editing code. |
| Error 110 | IB's error code for a price that is not on the exchange's tick grid. The bot retries at IB's stated tick or a coarser one, sending at most 6 times. |
| Escaping | Replacing special characters such as `<` with safe codes, so text cannot break a message's formatting. The digest escapes every value it sends to Telegram. |
| ETF | Exchange-traded fund: a basket of assets that trades like a single share. Leveraged ETFs multiply daily moves, and bond ETFs hold bonds. All ETFs are analysis only here. |
| Euronext | The group that runs the Paris, Amsterdam, Brussels and Lisbon exchanges. They share a trading calendar, so their prices are downloaded in the same batches. |
| Exclusion | The HKD actually taken off NetLiq because of the earmark. It equals the marker, capped at the HKD held minus the bot's pocket when the pocket is known. |
| Execution | IB's word for a completed trade, also called a fill. A single order can produce several executions. |
| Exit | A sell that closes a position. The bot exits on a close below SMA200, a hit trailing stop, or after 60 weekdays held. |
| Exit episode | The alert history of one refused exit. The first refusal sends a full alert, and each later one sends a short "still refused - attempt N". |

### F and G

| Term | Meaning |
| --- | --- |
| Fill | A trade that actually happened at the broker. One 8-share sale arrived as two fills, of 7 shares and 1 share. |
| Fills ledger | `data/fills_ledger.jsonl`, one line per fill with its value in pounds. It feeds the tax report and the dashboard's FILLED badges. |
| Fills sweep | `fills_capture.capture()`, which reads IB's last 7 days of executions and appends any new ones to the ledger. It runs when a live trading run publishes, and after a phone command. Since 2026-11-09 it also fills in a missing share currency from the same stock's earlier rows or the venue, and repairs rows written with a guessed currency in place. |
| Fine-grained token | A GitHub key limited to chosen repositories and permissions. The phone's token only allows reading and writing Issues on this repo, and it stays in that browser. |
| Flex query | A saved IBKR report, delivered as XML by the Flex Web Service. `flex_dividends.py` uses one to fetch dividends and withholding tax. |
| Flows | Deposits and withdrawals of trading capital, typed by hand into `data/netliq_history.json`. The Calendar subtracts them so they do not count as profit. |
| Foreign Tax Credit Relief | UK relief for tax that another country has already withheld. The Tax tab shows withholding for this claim but never subtracts it from the gross dividend. |
| Free slots | Position slots open for new buys: 15, minus stock holdings, minus working stock buy orders (SGOV never counts). The kill switch, off since 2026-10-26, set this number to 0; so, since that day, does a working order whose cash cannot be reserved. |
| FX | Foreign exchange: converting one currency into another. The bot converts only what an order is short, and it never sells HKD that is not provably its own - the HKD balance carries the operator's monthly transfer money. Since 2026-10-26 its own stamped HKD may fund a USD, JPY or EUR order. |
| FX buffer | A little extra added to a conversion, so a small price move cannot leave the order short. It is shortfall × 1.03 into HKD and × 1.02 into other currencies, on both sides of the pair. |
| FX hold | Extra cash IBKR appears to want before it accepts a market conversion that buys a pair's base currency: about 5% over the quote, plus the fee. It is not spent. The bot cuts the order to fit, so the conversion is not refused. See [IB's hold on a BUY-side conversion](#ibs-hold-on-a-buy-side-conversion). |
| Git | A tool that records snapshots of a folder over time. It lets you see, compare and undo every change. |
| `git archive` | A git command that exports only committed files. On the VM, tests run from such a copy in `/tmp/mps-test`, away from the live files. |
| `git reset --hard` | A git command that makes every tracked file match a chosen commit and throws away local edits. The VM runs it against GitHub's `main` every hour at :25. |
| GitHub | A website that hosts git repositories. This system's repo is the public `btctree/multi-product-signals`, which also uses GitHub's Actions, Pages and Issues. |
| GitHub Actions | GitHub's hosted computers, which run scripted jobs on a schedule or when something happens. They build the signals, and they are not the dashboard's Actions tab. |
| GitHub Pages | GitHub's free hosting for static websites, meaning plain files with no server program. It serves the dashboard, `data.json` and the product cards. |
| Golden test | A test that pins down exactly what the code must do, often by replaying a real past failure. `run_all_tests.py` runs 51 suites of them (at `18e7e6f9`, 9 November 2026; 46 at `63feabac`). |
| Grow-only | The universe rule that dropping out of a top-N list never removes a name. A name is removed only after 5 failed volume or data checks in a row. |
| Guessed currency (`ccy_guessed`) | The flag on a fills-ledger row whose currency could not be worked out from the venue or from an earlier row of the same stock, so it was booked as USD with no GBP rate. The Calendar's day sheet then takes the holding's currency instead, and the next sweep repairs the row in place once its currency is known (flag `ccy_repaired`). A currency worked out at capture is flagged `ccy_inferred`. |

### H to K

| Term | Meaning |
| --- | --- |
| HALT row | A dashboard activity row, added once per UTC day while the kill switch is blocking new buys. It has no status badge. None are added while the switch is off (since 2026-10-26). |
| High-water mark (`hw`) | The highest close since a position was bought. The trailing stop hangs below it. |
| HKEX, SEHK | HKEX runs Hong Kong's markets, and SEHK is its stock exchange. The bot takes its Hong Kong board lots and tick sizes from HKEX's own tables. |
| HMRC | His Majesty's Revenue and Customs, the UK tax authority. The tax pipeline follows its rules for matching share sales to purchases. |
| Holiday calendar | A list of the days a market is closed. The system deliberately has none, so an order sent into a closed market just waits as PreSubmitted. |
| HTML, JavaScript | HTML describes a web page, and JavaScript is code that runs in the browser. The dashboard is a single file containing both. |
| IB, IBKR | Interactive Brokers, the broker that holds the account. This is an IBKR Hong Kong account whose base currency is HKD. |
| IB Gateway | IBKR's desktop program for the old socket connection. It could not log in unattended after IBKR made passkey 2FA compulsory on 2026-08-24. |
| IB sweep | A small conversion IB makes by itself, for example US$2 into HKD to pay a commission. Unstamped HKD coming in is ignored, and unstamped HKD going out is charged to the bot's pocket. |
| IDEALPRO | IBKR's currency-exchange venue, where the bot's conversions trade. Orders below its USD 25,000 minimum go through as odd lots, and the bot accepts that warning. |
| Index | A number that tracks a basket of shares, such as the S&P 500 (`^GSPC`). You cannot buy an index directly, so indices are analysis only. |
| Indicator | A number calculated from past prices, such as SMA, RSI or ATR. Each value uses only data up to its own bar. |
| Issue | A numbered post on a GitHub repo, normally a bug report. Here, an issue's title carries a phone command such as `SELL: DELL 4`. |
| Japannext (JPNNEXT), Chi-X Japan (CHIXJ) | Two alternative trading venues for Tokyo shares, where an order IB routes through SMART can fill instead of the Tokyo Stock Exchange. Both trade in yen. The 7272 sale of 9 November 2026 filled on Japannext; since that day `execution/venue_ccy.py` lists both. |
| JSON, JSONL | JSON is a plain-text format for named values and lists. JSONL (JSON Lines) holds one JSON record per line, so new records are simply added at the end. |
| Kill switch | A brake that blocks new buys when NetLiq is more than 8% below its peak, worked out every run net of recorded deposits and withdrawals (since 2026-10-23). With a HK$228,000 peak it trips below HK$209,760, but exits keep running. Off since 2026-10-26 (`KILL_SWITCH`), kept in the code. |

### L to N

| Term | Meaning |
| --- | --- |
| Limit order | An order with a worst acceptable price, so a buy never pays more than its limit. Bot entries are limit orders at the signal price × 1.005. |
| Linux | The free operating system on the VM, here Oracle Linux 9. Its administrator account is called root. |
| Liquidity | How easily something trades without moving its price. The universe drops names whose daily traded value stays very low for 5 checks in a row. |
| Live simulator | A research copy of the bot's own rules (free-cash sizing, the HK$50k cap, slots, exits), kept outside the repo. It put the rules before the tie-break at about 16.9% a year from a HK$222k 2015 start, and today's rules (with A) at about 18.1%, against 20.5% for stocks alone in the research engine from the same start (22.5% from HK$150k). |
| `localStorage` | Storage inside one browser on one device. The dashboard keeps the GitHub token and hand-recorded trades there, never in the repo. |
| Long, short | Being long means owning shares, which profits from a rise. Being short means owing borrowed shares. The system is long-only, and phone sells are capped so they cannot create a short. |
| Look-ahead bias | Using information a trader could not yet have had, which makes a backtest look better than reality. The engine decides on a close and acts at the next open to avoid it. |
| M1 Bitcoin slot | A tested idea: 14 stock slots plus one slot run by the M1 Bitcoin model through the Hong Kong spot Bitcoin ETF 3439, long only. It passed but is on hold; its Sim line was taken off the Growth card on 21 Dec 2026. |
| `main` | The repo's main branch. Whatever is on `main` is what runs live. |
| Margin interest | Interest the broker charges when a cash balance goes below zero. The bot buys HKD before a Hong Kong purchase to avoid it. |
| Market cap | Market capitalisation: the share price times the number of shares. The universe was seeded with each market's largest names by market cap. |
| Market clock | `market_clock.py`, which decides whether a market's daily bar is final. A market cannot be decided from its open until 90 minutes after its close. |
| Market filter | A rule under test: no new buy in a market while its home index (S&P 500, Hang Seng, Nikkei 225, Euro Stoxx 50) closes below its 100-day average. Since the 2026-10-27 release it runs in shadow mode (`MARKET_FILTER`): the bot logs and tags the buys it would have skipped but sends every order. A live mode is not built. |
| Market order | An order to trade immediately at the best available price. Stock exits, phone sells and currency conversions are all market orders. |
| `market_trend` | The key in `data.json` with each market's index against its 100-day average, from finished bars only (`engine/market_trend.py`). Only the shadow filter, the digest and the page read it. |
| Marketable limit | A limit set slightly past the current price, so the order should fill straight away. The 0.5% buffer makes bot entries marketable at the open. |
| Merge | Joining one branch's commits into another branch. Fixes are merged into an integration branch first, then into `main`. |
| MiFID II RTS 11 | EU rules that set minimum price steps by price and by how actively a share trades. The bot uses the finest steps, meant for shares with 9,000 or more trades a day, as a floor for euro limits. |
| `minTick` | IB's smallest price step for a contract. It is only the bottom of a range of steps, so Hong Kong, Japanese and euro limits also check their own tables. |
| MKT-open | How the dashboard shows the price of a market order sent while its market is closed. That order fills at the next open. |
| Model (`MODEL`) | The set of entry signals the engine publishes, set in `engine/config.py`: `"D3E1"` since 2026-10-26, with `"E"` (dips only) as the one-line rollback. |
| Momentum (`mom_90`) | The percentage price change over the last 90 bars. A stock BUY needs more than +30%. Cards publish it raw as `mom` (0.62 = +62%), and since 2026-10-27 it breaks ties between BUYs with the same tier and score. |
| `mps-` | The prefix on every bot client order id. It lets the code tell the bot's own trades apart from IB sweeps and the operator's trades. |
| NetLiq | Net liquidation value: what the account would be worth in HKD if everything were sold now. The bot uses IB's figure minus the earmark: about HK$215k in September 2026, HK$221k on 27 October. |
| Notional | The money value of an order. Each entry's notional is free cash ÷ free slots, capped at HK$50,000 - HK$19,588 on the first run after 2026-10-26. It was NetLiq ÷ 15, capped at HK$20,000. |

### O to R

| Term | Meaning |
| --- | --- |
| OAuth 1.0a | A sign-in method where the VM signs every request with private RSA keys instead of using a password. No login screen or phone approval is involved, so 2FA rules cannot block it. |
| Odd lot | A number of shares that is not a whole board lot. Hong Kong's continuous market does not match odd lots automatically, so they can sit unfilled. |
| Operator | The person who owns and runs the system. Only the operator's GitHub account, `btctree`, can send phone commands. |
| Oracle Cloud Shell | A terminal inside the Oracle Cloud web console that is already signed in. The VM's SSH key is kept only there. |
| Order status | IB's name for an order's current state. PendingSubmit, PreSubmitted, Submitted and ApiPending mean working, and Filled means done. Cancelled, ApiCancelled and Inactive are read as REJECTED. |
| `order_ref` | IB's copy of the bot's client order id, attached to each fill. A value starting with `mps-` marks the fill as the bot's. |
| `outsideRTH` | Short for "outside regular trading hours". It is false on every bot order, so nothing trades before the open or after the close. |
| Pair (FX pair), spot | An FX pair is two currencies quoted against each other, such as EUR.USD; spot means for immediate delivery. IB lists each pair in only one direction, so the bot must choose between BUY and SELL. |
| PAXOS | The crypto venue IB would send Bitcoin and Ether orders to. It is not offered to this IBKR Hong Kong account, which is why the crypto sleeve is on hold. |
| Payment in lieu (PIL) | A payment made in place of a dividend while shares are lent out. It is recorded along with dividends. |
| Peak NetLiq (`_peak_netliq`) | A kill-switch report: the peak the last run used. Since 2026-10-23 it is recomputed from the history net of `flows`, and editing it changes nothing; while the switch is off (since 2026-10-26) it is not refreshed at all. To re-risk after a genuine fall with the switch on, set `_kill_peak_since`. |
| Pence | Hundredths of a pound. London prices come in pence, so the bot skips GBP entries, whose orders would otherwise be sized 100 times too small. |
| P&L | Profit and loss. The Calendar shows daily P&L in HKD with deposits and withdrawals removed, and unrealised P&L is the gain on positions still held. Since 2026-11-09 each bot card shows two in HKD: Total P&L (IB's value of the holding minus its average cost, both at today's rate) and Today (the holding's own line on the Calendar's day sheet). |
| Pocket | HKD the bot bought for itself, counted only from fills stamped `mps-`. It stays available to the bot even while an earmark is set. |
| Poller | A program that keeps checking for new work. `ib_commands.py` checks GitHub issues every 10 minutes, and `telegram_poll.py` checks Telegram every 2 minutes. |
| Position | A holding of one product in the account. The bot holds at most 15 positions. |
| Position slot | One place for one holding, out of 15. A sent order uses a slot, but a skipped candidate does not. |
| Post-close build request | Since 2026-11-17, the VM's 22:40 UTC weekday push of `data/post_close_build.json`, in a commit without `[skip ci]`, so GitHub builds signals after every market has settled and before the 23:35 run (`execution/post_close_build.py`). |
| PreSubmitted | IB's status for an accepted order that is waiting for its venue to open. Orders sent into a closed market, including on holidays, wait here, and that is expected. |
| Price bands (`priceBands`) | IB's list of tick sizes by price for a contract. `eu_limit` takes the coarsest of these bands, `minTick` and the RTS 11 floor. |
| Proceeds | The money received from a sale, before costs. The Tax tab compares a year's proceeds with the £50,000 trigger for filing SA108. |
| Provisional | A tax match that can still change, because a buy-back within 30 days would re-match the sale. The label lasts for 31 days after the sale. |
| Pull, push | Pulling downloads new commits from GitHub, and pushing uploads your own. The VM pushes account files at least once an hour. |
| Python | The programming language nearly all of this code is written in. The VM trades with Python 3.11; the digest, the hourly publisher and the Telegram poller use the system's Python 3.9. |
| Ratchet | A value that can only move in one direction. The trailing stop ratchets upwards: `stop = max(old stop, hw − k × ATR)`. |
| Redaction | Hiding sensitive text before it is published. Any IBKR account id, written as `U` plus 5 or more digits, becomes `U***`. |
| Regime, regime break | The regime is the trend label on a card, such as "Downtrend". A regime break is a close below SMA200, the first exit rule checked. |
| REJECTED | The bot's verdict when IB refuses or cancels an order. The activity row keeps IB's explanation. |
| Reply question | A warning IB sends back instead of an order id, asking for confirmation. The bot confirms only questions on its allow-list, and any other question counts as a refusal. |
| Repo (repository) | A folder together with its full git history. All of this system's code and published data are in one public repo. |
| Reservation | Cash set aside for unfilled orders, tracked in `_FX_COMMITTED`. It stops two orders from spending the same money before IB settles either one. A working order whose cash cannot be reserved stops that run's entries (since 2026-10-26). |
| Resting stop | A stop order left at the broker that sells during the day as soon as the price touches it. Tested in October 2026 and rejected: about half its sales were shake-outs that closed back above the stop. The bot checks the cut-loss on the close and sells at the next open. |
| Root, `/root` | Root is the Linux administrator account, and `/root` is its home folder. Every VM job runs as root, and the live files sit under `/root`. |
| RSI (Relative Strength Index) | A 0-100 measure comparing recent gains with recent losses. Here it covers 3 bars, and a reading below 25 counts as a sharp dip. |
| Requirements lock | `requirements-ci.txt`: every CI package pinned with `==` and carrying every sha256 PyPI lists for that version, installed with `--require-hashes`. A new PyPI release cannot reach the build without a commit, and a mismatched file stops the install. `requirements.txt` stays the short human-readable list for desktop and VM use. |
| Run lock | One operating-system file lock, `/root/mps_run.lock`, that only one order-sending program may hold at a time. A trading run waits up to 600 s for it; the phone-command poller tries once and leaves its commands for the next poll. It exists because the morning catch-up run and the 10-minute poller could each send a SELL for the same holding and leave the account short. The OS releases it when the holder's process ends. |
| Runner | A short-lived computer that GitHub Actions lends for one job. It starts empty, so every build downloads its prices again. |

### S

| Term | Meaning |
| --- | --- |
| S104 pool (Section 104) | A UK tax running total of the shares held and their combined cost. A sale not matched on the same day or within 30 days uses the pool's average cost. |
| SA108 | The capital gains pages of a UK tax return. The Tax tab flags a likely filing when proceeds pass £50,000 or gains before losses pass £3,000. |
| Score | A 0-100 number based on momentum alone: 90-bar momentum ÷ 50%, capped at 100. A +38% move scores 76, and a stock BUY needs more than 60. Every move of +50% or more scores 100, so many BUYs tie; since 2026-10-27 the raw momentum `mom` decides. |
| SEC EDGAR | The US regulator's public database of company filings. The E1 step reads earnings per share from it (`engine/sec_fetch.py`), sending the repo secret `SEC_USER_AGENT` as its name. |
| Secret | A password-like value kept out of the code, such as a Telegram token. GitHub stores some secrets, and the VM keeps others in files only root can read. |
| Session, open | A session is the hours an exchange trades each weekday, and the open is when it starts. Tokyo's session runs 09:00-15:30 local time. |
| Settle | In the market clock, a bar is settled 90 minutes after its close. For cash, a trade settles when the money actually changes hands, which happens later. |
| Shadow mode | A new rule that only reports what it would have done: it logs, tags or draws a line, but never changes an order. The market filter, SGOV parking and the kill switch with a timer run in shadow mode. |
| Shim | A thin layer that makes one interface look like another. `broker.py` makes IBKR's Web API look like the old `ib_async` library. |
| Shortfall | The cash an order is still missing in its own currency. The bot converts the shortfall times the FX buffer, and no more. |
| Signal factory | The `engine/` code that turns daily prices into cards, running on GitHub Actions. It never contacts the broker, and the bot only reads what it publishes. |
| Model line | A line on the Growth vs S&P 500 card (since 21 Dec 2026): V19-Cap30-Live, D3+E1 or D3+E1 with market filter, simulated from 20 Jul 2026 in cash with the account's HK$208,327, add-only, brought up to date each night by `growth-sims.yml` into `data/growth_sim_*.json`. Display only; the bot never reads it. |
| Sim line | (Retired 21 Dec 2026.) A simulated line on the Growth card built from the account with some bot buys taken out: "you with market filter (shadow)", "you + kill switch (log only)", "70% you + 30% crypto trend", "you + M1 Bitcoin slot". `docs/sim_lines.json` is still built hourly but nothing reads it. |
| `[skip ci]` | A tag in a commit message that stops a push from starting GitHub workflows. The VM's state commits carry it. |
| Sleeve | A part of the strategy with its own rules and slots. The research blends 70% stocks with a 30% BTC/ETH crypto trend sleeve; the live bot trades stocks only, in one pool of 15 slots, and the crypto sleeve is on hold. |
| Slippage | The difference between the price you expected and the price you actually got. The buffers and the backtest's costs allow for it. |
| SMA, SMA50, SMA200 | A simple moving average is the plain average of the last N closes, such as 50 or 200. A close above SMA200, with SMA50 also above SMA200, marks an uptrend. |
| SMART routing | IB's order router, which chooses where to execute an order. Bot stock orders use SMART routing and name the stock's home exchange as primary, so a fill can come back from another venue, such as Japannext for a Tokyo share. |
| Spool | A folder used as a queue of messages waiting to be sent. The alert outbox is a spool. |
| SSH | Secure shell: an encrypted way to log in to another computer remotely. The operator reaches the VM from Oracle Cloud Shell with `ssh -i ~/mp_vm_key`. |
| Stale | Too old to trust. Signals over 26 hours old trigger a Telegram alert, and bot data over 2 hours old turns the dashboard red. |
| `state.json` | The bot's memory file on the VM: the symbol map, entry prices, high-water marks, stops, entry dates, the last 50 buys the shadow market filter would have skipped, and the kill switch's peak (not refreshed while it is off). Git ignores this file, so code resets never touch it. |
| Stop, stop-loss | A price at which a position is sold, to limit a loss or protect a gain. The bot checks it against the close and sells at the next open. |
| `sudo` | The Linux command that runs something as administrator. You need it to read the bot's files under `/root`. |
| Survivorship bias | A distortion from testing only on companies that exist today, which leaves out those that failed. The dashboard warns that the backtest figures include this bias. |
| Swap file | Disk space used as extra memory. `setup_vm.sh` adds a 4 GB swap file to the 1 GB VM. |

### T to Z

| Term | Meaning |
| --- | --- |
| Target | An informational profit level on a card: close + 3 × ATR. The actual exit is the trailing stop, not the target. |
| Tax year | The UK tax year, which runs from 6 April to 5 April. A sale on 2027-04-05 falls in the 2026/27 tax year. |
| Telegram | A messaging app. The VM sends the digest, `/update` replies and alerts to the operator's private chat. |
| Tick | The smallest price step an exchange accepts, so a price between steps is refused. In Hong Kong the tick is 0.02 between HK$20 and HK$50. |
| Tier | The kind of BUY row: `0` for a dip (E), `1` for a D3 pullback. Slots are filled by tier first, so D3 only takes slots the dips leave. |
| Ticker, Yahoo suffix | A ticker is a product's trading symbol, and its suffix names the exchange. `0700.HK` is Hong Kong, `7733.T` is Tokyo, and no suffix means US. |
| Time stop | The exit after a position has been held 60 weekdays (`MAX_HOLD_BARS`). Holidays count as days, so it can fire slightly early but never late. Since 2026-11-09 a bot card shows "held N of max 60 trading days", counted the same way, from the day the bot placed the buy. |
| Time-weighted return | A way of measuring growth in which each day's return is worked out against the capital actually at work that day, and the days are chained together. It is the only way a deposit or a withdrawal cannot masquerade as performance, and it is what the "Growth vs S&P 500" card shows for the account. It is not the same as the money-weighted return the owner personally earned, and the S&P side of that card is in USD while the account is in HKD. |
| TOPIX 500 | Tokyo's 500 largest stocks, which trade in finer price steps. The bot uses the coarser steps, which are valid for every Tokyo stock. |
| Trailing stop | A sell level that follows the price up but never moves down. It starts 3.5 ATR below the high-water mark and narrows to 2.0 ATR. |
| TSE | The Tokyo Stock Exchange. It has traded in 100-share board lots since October 2018. |
| Two-factor authentication (2FA) | A login that needs a second proof, such as approving it on your phone. IBKR's passkey 2FA made unattended IB Gateway logins impossible. |
| Universe | The list of products analysed in every build, stored in `data/universe.json`. It contained 993 tickers on 2026-09-17 and 992 on 2026-10-27. |
| UTC | Coordinated Universal Time, the world's reference clock, which never changes for summer. Every schedule in this wiki is given in UTC. |
| Value guard | The check before every entry: the bot re-prices it at IBKR's quote and skips it when that quote is more than 10% from the signal price (`ENTRY_MOVE_MAX`), because one of the two must be wrong. |
| Venue | The exchange where a product is listed or an order executes, such as SEHK or Xetra. A contract lookup must match the exact venue. IB's trades feed names the venue a fill executed on but not its currency, so `execution/venue_ccy.py` maps one to the other. |
| VM (virtual machine) | A rented slice of a data-centre server that works like a computer of its own. This one is a free Oracle Cloud machine with 1 GB of memory. |
| VM-liveness check | A step at the top of every GitHub build that reads how old `data/bot_state.json` is and sends one Telegram message if it is over 3 hours. It lives on GitHub rather than the VM precisely so that it still works when the VM is the thing that has died — every other message in this system comes from the VM. |
| W-8BEN | The US form that claims treaty residence, which lowers the tax withheld on US dividends. The Tax tab asks you to check it when withholding is above 20%. |
| WATCH | The card action for a stock that is not in a downtrend but has not had a qualifying dip, or a US dip vetoed by the E1 earnings filter. The card's reasons say what is missing. |
| Watch pool | A fixed list of 59 extra names (`EXTRA_CANDIDATES`). The daily refresh adds any that show strong momentum or trade near their 1-year high. |
| Web API | IBKR's Client Portal Web API, the web addresses for reading an account and placing orders. The bot uses it through OAuth when `IB_BACKEND=web`. |
| Wilder smoothing | A running average in which each new day gets a weight of 1/n. RSI and ATR both use it. |
| Win rate | The share of closed trades that made money. The validated revalidation of the live rules reads 52.5%; measured with the bot's own exit timing (arm E) it reads 51.6%, and the D3+E1 research figure the header shows since 2026-10-26 is also 51.6% (53.1% stocks only). |
| Withholding tax | Tax a foreign country keeps back before it pays a dividend. A code comment records this account's US dividends withheld at 30%. |
| Workflow | A GitHub Actions script written in YAML. `daily.yml` builds the signals, and `add-product.yml` handles `ADD:` issues. |
| Working order | An order IB has accepted that has not yet filled or been cancelled. It holds a position slot and keeps its cash reserved. |
| Xetra | Frankfurt's electronic stock exchange, written `.DE` on Yahoo and `IBIS` at IB. |
| Yahoo Finance, yfinance | Yahoo Finance is the free source of daily prices, and yfinance is the Python library that downloads them. Each download batch holds up to 80 tickers that share a trading calendar. |
| YAML | An indented, plain-text format for settings. GitHub Actions workflows are written in YAML. |

### Settings and switches

These names appear throughout the wiki. An environment variable can be changed when the program starts, a constant only by editing the code, and a flag on the command line.

| Name | Kind | Default | Meaning |
| --- | --- | --- | --- |
| `--dry` | flag | off | Preview a run: decide and print everything, but send nothing and write nothing |
| `--publish-only` | flag | off | Connect, publish account state and place no trades; together with `--dry` it does nothing |
| `BASE_FUND_BUFFER` | environment variable | 1.03 | Multiplier on an HKD shortfall; other currencies use a fixed 1.02 |
| `IB_FX_BUY_HOLD` | code constant | 1.05 | What a BUY-side conversion must fit under IBKR's cash check; published as `ib_fx_buy_hold` in `config`; 1.0 is the rollback |
| `IB_FX_FEE_BASE` | code constant | 16.0 | The fee in that check, in HKD, about USD 2; 0.0 is the rollback |
| `CONFIRM_FIRST` | environment variable | 1 | Ask `[y/N]` before every order; unattended runs need 0 |
| `COVERAGE_MAX_DAYS` | constant | 6 | Longest gap in fill reads before the HKD pocket stops being trusted |
| `DAILY_LOSS_KILL` | environment variable | 0.08 | Kill switch trips at 8% below peak NetLiq; it never resets daily. Unused while `KILL_SWITCH` is False; never set it to 0 |
| `ENTRY_MOVE_MAX` | constant | 0.10 | An entry whose IBKR quote is further than this from its signal price is skipped |
| `FX_CONVERT` | environment variable | 0 | Set to 1 to let the bot pay for foreign cash with HKD - anyone's HKD; off by operator rule, and never the way to spend the bot's own HKD |
| `FX_FUND_NONBASE` | environment variable | 1 | Cover a shortfall from one other balance: non-HKD, or the bot's own HKD |
| `FX_STALE_MAX_H` | constant | 96 | Oldest remembered FX rate allowed for sizing, never for converting |
| `HK_ENABLED` | environment variable | 0 (1 on both VM trading paths) | Set to 1 to allow new Hong Kong buys; exits always run. The 23:35 line has set it since 2026-09-12, the catch-up script since 2026-10-27 20:51 UTC |
| `IB_BACKEND` | environment variable | `socket` | `web` selects the live OAuth Web API path |
| `IB_PORT` | environment variable | 4002 | IB Gateway port (4001 live); ignored when `IB_BACKEND=web`, the live setting |
| `LIMIT_BUFFER` | environment variable | 0.005 | A buy's limit is the price × 1.005 |
| `MARKET_FILTER` | code flag | `"shadow"` | The market filter: `"shadow"` logs and tags the buys it would have skipped but sends every order; `"off"` silences it; a live mode is not built. Set in `ib_bot.py` and `daily_signal.py` |
| `KS_SHADOW` | code flag | `"shadow"` | The kill switch with a timer (8% / 20 weekdays): `"shadow"` logs and tags the buys it would have blocked but sends every order; `"off"` silences it; any other value runs as shadow; a live mode is not built. Set in `ib_bot.py`, with `KS_SHADOW_TRIP` 0.08 and `KS_SHADOW_DAYS` 20 |
| `MAX_HOLD_BARS` | environment variable | 60 | The time stop, counted in weekdays |
| `KILL_SWITCH` | code flag | False | The 8% kill switch, off since 2026-10-26; `True` in `ib_bot.py` and `daily_signal.py` brings it back |
| `MAX_ORDER_BASE` | environment variable | 50000 | Largest value of one entry, in HKD (a code default since 2026-10-26; was 20000). Leave it unset on the VM |
| `MODEL` | constant (`engine/config.py`) | `"D3E1"` | Which entry signals the engine publishes; `"E"` is the rollback |
| `OWN_BASE_FUND` | code flag | True | The bot may sell its own stamped HKD to fund a USD, JPY or EUR order |
| `OWN_BASE_MARGIN` | constant | 100 | HKD held back from the bot's own pocket for fees booked outside executions |
| `PARK_BUFFER_SLOTS` | constant | 3 | Slots' worth of USD the SGOV shadow log keeps unparked (confirmed by the 2026-10-27 study) |
| `PARK_MODE` | code flag | `"shadow"` | Parking idle USD in SGOV: `"shadow"` logs what it would do, `"off"` is silent; a live mode is not built |
| `MPS_*` | environment variables | paths under `/root` | Override 19 file locations; tests point them all at a temporary folder |
| `MPS_LOCK_FILE` | environment variable | `/root/mps_run.lock` | Where the run lock lives; tests repoint it |
| `MPS_NODE` | environment variable | none | Path to node, for the suites that run the page's script, when node is not on the PATH (all but `test_dashboard_0921`) |
| `POST_CLOSE_GRACE_MIN` | constant | 30 | Minutes after the 22:40 UTC request before the after-close alarm may speak about a close (`ib_bot.py`, with `POST_CLOSE_REQUEST_UTC` = 22:40) |
| `POLL_ALERT_AFTER_S` | constant | 1800 | How long the phone-command poller may fail before it says so — a blip stays quiet, a 30-minute outage does not |
| `RUN_LOCK_WAIT_S` | constant | 600 | How long a live trading run waits for the run lock before giving up with exit code 3 |
| `SEC_USER_AGENT` | Actions secret | unset | The name SEC EDGAR asks clients to send; unset means no SEC request, and every US dip is kept |
| `SESSION_SETTLE_MIN` | constant | 90 | Minutes after a close before a market can be decided |
| `STALE_SIGNALS_ALERT_H` | constant | 26 | Build age, in hours, that triggers the stale-signals alert |
| `TARGET_POSITIONS` | environment variable | 15 | Most stock positions held at once (the slots). Since 2026-10-26 it no longer divides NetLiq: each entry is free cash ÷ free slots |

### Files you will meet

| File | Meaning |
| --- | --- |
| `docs/data.json` | Hourly signal summary: headline backtest figures (the research D3+E1 figure, arm E as the fallback), the `model` report, `market_trend`, up to 20 BUY cards in the bot's order (tier, score, momentum) and one row per product |
| `docs/products/<sym>.json` | One product's card with about 500 recent closes; dots in the file name become underscores, as in `0700_HK.json` |
| `docs/sim_lines.json` | The old Growth card Sim lines, rebuilt hourly by `engine/build_sim_lines.py`; never committed; nothing reads it since 21 Dec 2026 |
| `data/growth_sim_v19.json`, `data/growth_sim_d3e1.json`, `data/growth_sim_d3e1_mf.json` | The Growth card's three model lines from 20 Jul 2026, add-only, written nightly by `growth-sims.yml`; never read by the bot |
| `data/universe.json` | The universe, the list of tickers analysed |
| `data/hk_board_lots.json` | HKEX board lots per Hong Kong stock |
| `data/bot_state.json` | Published account view: NetLiq, cash, positions, the last 100 activity rows, and the `config` and `market_filter` blocks from the last live run |
| `data/day_parts.json` | What each day's P&L was made of, for tapping a Calendar day; written by the hourly publisher |
| `data/dividends_ledger.jsonl` | Every dividend and withholding row from the Flex query, with its pound value |
| `data/filter_backfill.json` | The market filter's verdict on every bot BUY up to the 2026-10-27 deploy (`first_live` 21:00 UTC): 46 orders, 39 lots, 2 skipped (7733 and 7272). Built by hand; display only |
| `execution/adopt.json` | Hand-bought holdings handed to the bot to manage |
| `execution/venue_ccy.py` | Which currency a fill on each IB venue is in, read by the Web API shim and the fills sweep; a venue missing from it leaves the fill guessed and unvalued, unless another fill of the same stock already says its currency |
| `execution/vm_ops/crontab.reference`, `monday_catchup.sh` | The VM's live crontab and catch-up script, as read on 2026-10-27; the crontab copy also carries the 22:40 UTC block ADDED 2026-11-17 |
| `data/post_close_build.json` | The 22:40 post-close build request: `requested_at`, `for_close`, `reason`. Rewritten by the VM each weekday; nothing reads it - the push itself is the point |
| `execution/post_close_build.py` | Writes and pushes that file from the 22:40 UTC cron line |
| `data/netliq_history.json` | One NetLiq value per UTC day, plus the flows entered by hand |
| `data/fills_ledger.jsonl` | Every fill with its pound value, for tax |
| `data/tax_report.json` | UK capital gains and dividend report shown on the Tax tab |
| `data/stop_history.json` | Every change of every holding's cut-loss, one row per symbol per day it moved, back to 2026-07-20 |
| `data/model_headline.json` | The D3+E1 research study of 2026-10-26; what the dashboard header reads |
| `data/exit_timing_test.json` | The exit-timing study; arm "E" is the header's fallback |
| `data/sec_cik.json` | SEC company numbers (CIKs) for the US names, read by the SEC step |
| `data/revalidation.json` | The full-ruleset revalidation; row "D" is the live config, and a different measurement from the header |
| `requirements-ci.txt` | The pinned, hashed lock GitHub Actions installs, and nothing else does |
| `execution/state.json` | The bot's memory on the VM, ignored by git |
| `/root/excluded_cash` | The earmark marker, one HKD number |
| `/root/earmark_pocket.json` | The bot's HKD pocket for programs that cannot read fills; trusted for 36 hours |
| `/root/alert_outbox/` | The alert spool |
| `/root/commands_done.json` | GitHub issue numbers already handled, so a tap never sells twice |
| `/root/mps_run.lock` | The run lock: one order-sending program at a time. Its line names the holder and when it took the lock |
| `/root/commands_poll_ok` | When the phone-command poller last knew its command list; its age decides whether a failure is worth alerting |
| `/root/fx_last_good.json` | The last live FX rate for each currency pair |
| `/root/exit_attempts.json` | Exits owed, sent or refused, read by the alert code |
| `/root/conid_cache.json`, `/root/orders_ledger.jsonl` | Contract ids already looked up; an append-only log of order events |
| `/root/oauth/`, `/root/telegram.env` | Credentials, readable only by root and never stored in the repo |

### Where it lives in the code

| Terms | Files |
| --- | --- |
| Indicators, score, card actions, stops | `engine/indicators.py`, `engine/config.py`, `engine/scoring.py`, `engine/production.py` |
| Universe, prices, build stamp | `engine/universe.py`, `engine/data_fetch.py`, `engine/build_dashboard.py` |
| Slots, sizing, kill switch, FX, ticks, lots | `execution/ib_bot.py` |
| Market clock, settle, deferral | `execution/market_clock.py` |
| Post-close build request, after-close alarm | `execution/post_close_build.py`, `execution/ib_bot.py` (`_post_close_alarm`) |
| Earmark, pocket, anchor, coverage | `execution/earmark.py` |
| Conid, order status, reply questions, OAuth, redaction | `execution/ib_orders.py`, `execution/broker.py`, `execution/ib_web.py`, `execution/contracts.py` |
| Alerts, digest, phone commands | `execution/alerts.py`, `execution/telegram_poll.py`, `execution/daily_signal.py`, `execution/ib_commands.py` |
| Tax terms, fill currencies | `execution/fills_capture.py`, `execution/venue_ccy.py`, `execution/flex_dividends.py`, `execution/uk_cgt.py` |
| Tests and the `/root` guard | `execution/run_all_tests.py`, `execution/testenv.py` |
| D3, E1, model, SEC | `engine/model_d3e1.py`, `engine/sec_fetch.py`, `engine/config.py` (`MODEL`) |
| Market filter, `market_trend`, Sim lines | `engine/market_trend.py`, `engine/build_sim_lines.py`, `engine/filter_lots.py`, `execution/ib_bot.py` (`MARKET_FILTER`) |
| Kill-switch peak, adopt | `execution/kill_switch.py`, `execution/adopt.json` |
| Dashboard, workflows | `docs/index.html`, `.github/workflows/daily.yml`, `.github/workflows/add-product.yml` |
