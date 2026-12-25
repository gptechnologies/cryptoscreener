# ChainIdeas

A persistent multichain pool scanner. Playwright monitors two filtered DexScreener pages and a separate Solana Trending 24H page. GeckoTerminal/CoinGecko supplies historical USD candles, and the DexScreener API supplies market snapshots. Closing the frontend does not stop scanning. Browser discovery can be blocked by upstream challenges, which are reported with backoff.

Use the chain selector below the sidebar Watchlist to toggle the chains to watch. Only **Solana** is enabled by default. The selection saves to the scanner database, applies to all connected screens, and survives restarts. Switching a chain off pauses its intake, candle checks and quotes and hides its rows without deleting saved pools. Switching every chain off pauses monitoring. With Helius discovery, only Solana is available; browser discovery supports the other listed chains. Clearing a screener only removes pools on the selected chains.

## Deploy to an Ubuntu VPS

From a checkout of a pushed commit, run the following on your Mac, replacing `VPS_IPV4` with the server address.

```bash
bash scripts/deploy-ovh.sh VPS_IPV4
```

The VPS downloads that commit from GitHub, backs up any existing deployment, starts the persistent browser and HTTPS scanner, and checks discovery. The Mac checks for a password challenge over HTTPS. [OVH setup and recovery](deploy/OVH_DEPLOY.md) covers first login, updates, and the private browser viewer.

## iPhone Discovery

Open the existing HTTPS scanner address in Safari and use the same website login. To launch directly from the Home Screen, open the root URL, choose Share → Add to Home Screen, enable Open as Web App and tap Add. Access still follows the server's login and network rules. The phone needs an internet connection.

Swipe left or right through New Pair Volume, 24H Trending Pairs, Above 5M VWAP, 5M Highs + Volume, Pinned and Watchlist. Tap Discovery to jump to a list. Watchlist matches the desktop sidebar, including one-hour liquidity passes. Tap a token to copy its contract address or use its chart button for five-minute candles and available actions. Pins and Watchlist additions sync through the server.

The top right menu holds search, pause, sound and chain settings. Search and pause apply to the current list on this device. Changes to watched chains affect the scanner on every device.

## Screener controls

The Volume Screener shows unpinned pools admitted from Chrome and their first-candle verification status. Pinning moves a pool into the Pinned Screener on the right, and unpinning returns it. The scanner updates all active pairs automatically. Pins persist across restarts.

Hover over or open **Discovery** for Workspace and Volume Screener. **Review** contains Trade Examples, Discovery History and Tracked Pools. Click the feed status to see scanner details. Global search is available with Cmd/Ctrl + K. Alerts, shortcuts, chain selection, sound and workspace reset are below the Watchlist.

The **Watchlist** in the sidebar shows manually added pools and pairs that pass the one-hour liquidity check on selected chains. Right-click a verified screener row and choose **Add to Watchlist**, or press W on a focused row. Click a Watchlist row to select it. Shift-click extends a range through the scrolled list. Cmd/Ctrl-click toggles individual rows. Press Delete or Backspace, use the context menu or click Remove to confirm removal. Escape clears selection.

**Workspace** has four screeners. Click a screener name to see its criteria and how pools enter, rank or leave. Click again, click outside or press Escape to close. Search by token, name or address, click a column heading to sort, and click again to reverse it. Each desktop screener remembers its own sort. **Reset sort** restores its default ranking.

**Pause** freezes just that table. On desktop, changing the search or sort also resumes it. On the left, click a token cell's empty space to expand details. On the right, click a signal's token to open its chart. **Clear selected** in either signal table hides the checked pools only in that table until you reload the page.

Hover over a token in the screeners, Watchlist or Discovery History to see up to two hours of five-minute candles. The preview reads local data only. It uses completed five-minute candles or aggregates complete groups of five one-minute candles. Gold dots mark candles built from observed DEX Screener prices. Those candles can miss trades between samples and omit volume. The last data timestamp is Eastern time. Gaps stay empty. The scanner keeps three hours of price samples and archives completed candles returned by normal provider requests going forward.

Both signal tables combine New Pair Volume and 24H Trending Pairs by chain and pool. They exclude unavailable quotes, quotes older than 60 seconds, hidden rows, and entries found only in Pinned or Watchlist. Search and pause affect only the source table's display.

- **Above 5M VWAP** ranks positive percentage gaps between the latest price and estimated rolling VWAP. For pools younger than 24 hours, each increase in DEX Screener 24h USD turnover is divided by the interval's midpoint price to estimate tokens traded. VWAP is total USD divided by total tokens over the last five minutes, prorating the first interval. A pool observed within 45 seconds of creation can use its available history. Gaps over 75 seconds, falling turnover or zero total volume invalidate the estimate. Recent consecutive completed one-minute candles can fill in using each minute's average high, low and close, with the last candle ending within 90 seconds. Hover over the gap to see the source and duration.
- **5M Highs + Volume** requires a price strictly above all previous quotes sampled over a full five minutes, positive five-minute price change, at least $1,000 in five-minute volume and RVOL of at least 2×. RVOL divides five-minute volume by the average five-minute volume during the preceding 55 minutes, shortened to the available pool age. The pool must be at least ten minutes old with a positive baseline. Rows sort by RVOL, then five-minute dollar volume. Highs between samples can be missed.

The **×** beside each pin still removes a single pool. **Clear screener**, **Clear pinned** and **Clear watchlist** now remove only checked rows after confirmation, with the selected count shown on the button. Removing active screener rows deletes their active pool data and suppresses rediscovery while preserving discovery history. Streaming deletion also deletes the underlying Volume/Pinned Screener pools. Watchlist removal leaves screener pools intact and prevents automatic Watchlist re-addition. API clients can use `DELETE /api/rows` with `{ "scope": "unpinned|pinned|watchlist|discovery|streaming", "ids": [1, 2] }`; the response identifies deleted IDs and IDs skipped because table membership changed. Legacy whole-panel endpoints remain available to API clients at `DELETE /api/qualified?scope=unpinned|pinned|all` (default `all`), and single-pool deletion remains at `DELETE /api/qualified/{id}`.

Status labels distinguish **Candles delayed**, **Quotes delayed** and **Discovery blocked**. A healthy discovery page can coexist with delayed first-candle qualification because of indexing or provider limits. Click the feed status for underlying errors. Historical `UNVERIFIED` results and retired RVOL records do not themselves degrade health. New-qualification sound alerts continue; pin changes do not generate alerts.

The [VPS installer](deploy/OVH_DEPLOY.md) backs up existing installations before updating.

## Trending 24H and Watchlist

- When Solana is watched in browser mode, a dedicated Chrome tab reads DexScreener's Solana Trending 24H page about every 60 seconds. Pools must be under 24 hours old when seen. First and last sightings and the **Trending 24H** badge persist after a pool leaves the page. Trending tab health appears separately under Details.
- An unpinned Volume Screener pair moves to **Review → Tracked Pools** when a DexScreener quote reports at least **$1 million in rolling 24-hour volume** and liquidity of at least $5,000. This keeps automatic entries out of the sidebar until you explicitly add them.
- An existing Watchlist pair is removed when a fresh DexScreener quote confirms liquidity below **$5,000**. A missing liquidity reading leaves it on the Watchlist. The removal time, reason, and saved history remain in SQLite.
- Staging rows exit on a confirmed liquidity reading below $5,000, or at one hour of pool age once the candle checks settle. The scanner allows outstanding standard qualification checks and a current quote to complete. If evidence is still unavailable after the ten-minute retry window, it records an unavailable-check exit. Pinned rows stay under manual control.
- Discovery history and its CSV retain each staging exit's UTC timestamp and reason. The Watchlist keeps one entry per chain and pool, including any entries saved under earlier rules. Removing a Watchlist entry prevents automatic re-addition.

## Watchlist Volume Analytics

Expand a Solana pair in Tracked Pools to see volume statistics, relative volume, participation, and variability calculated from stored one-minute USD candles. ChainIdeas keeps the last saved results and shows their refresh age. Rows without enough consecutive completed candles display N/A for the affected metrics. Variability is population standard deviation divided by mean volume.

The background worker requests up to 61 recent candles per pool, including a possible open candle, targets one refresh per minute, and leaves GeckoTerminal capacity for qualification. For additional capacity, set `COINGECKO_DEMO_API_KEY` in `backend/.env` and restart. This key is separate from the existing Pro qualification key. ChainIdeas paces Demo requests across the UTC month and tracks its own request attempts under `watchlist_analytics` in `/health`. If the CoinGecko allowance is shared with other applications, set a smaller `COINGECKO_DEMO_MONTHLY_REQUESTS` for ChainIdeas.

The expanded panel uses the local snapshot. Removing a tracked pair retains its previously saved candles. Active Trending pairs continue collecting independently for VWAP.

## Qualification and updates

- First **1-minute USD candle ≥ $5,000**, OR first **5-minute candle ≥ $10,000**, OR first **1-hour candle ≥ $100,000**. Thresholds remain configurable in `backend/.env`.
- Candles are UTC chart buckets containing the provider's pool creation timestamp, not rolling windows starting when we discover a pool. A forming bar can qualify as soon as its observed volume crosses the threshold. Closed-bar decisions wait an additional minute for indexing/caching.
- Historical requests target that exact first bucket. Missing candles never become zero-volume candles, and a later bar never substitutes for the first one. Missing 1m history still permits a verified 5m/1h signal. Unverifiable pools are retained as `UNVERIFIED`.
- Two Chrome pages follow the watched chains. The 5m page uses age ≤ 5 minutes and rolling 5m volume ≥ $10,000 by default. The 1h page uses age ≤ 1 hour and rolling 1h volume ≥ $100,000 by default. Both use the $5,000 liquidity floor and the ranking and volume minima from `DEXSCREENER_URL`. The worker reads each page on a five-second schedule. A match on either page can enter staging after the app confirms pool identity and checks the $5,000 staging floor.
- Chrome matches appear as **Awaiting first quote** when the filtered browser finds them. The initial DexScreener quote then confirms eligibility and fills in the metrics. The first-candle worker runs independently and updates the same row to **Verified**, **Below first-candle thresholds**, or **Candle data unavailable**. A missing or below-threshold first minute still permits a 5m or 1h pass. Verification outcomes are visible while the pair stays in staging and remain in discovery history. The optional Helius rollback source uses its existing candle qualification path.
- Volume, Trending, Pinned and Watchlist pools refresh automatically. The scheduler targets one second where capacity and provider cache headers allow. Batches hold up to 30 unique pools on one chain. All public DEX Screener calls share a 300 request/minute ceiling. Under contention, Watchlist gets 25% of monitoring capacity and other monitored rows get 75%. Unused capacity is shared. Candidate-only quotes keep a separate 60-second target. The quote timestamp accounts for HTTP Age when supplied. Identical or older source timestamps cannot advance the price history.
- The historical candle RVOL worker remains disabled. The workspace calculates five-minute relative volume from quotes without extra background calls.
- The page loads a compact qualified snapshot independently of discovery. Each table renders at most 50 rows; discovery uses stable cursor pages and is not fetched while hidden. SSE topics refresh only the affected data, and reconnect snapshots/polling recover browser connection interruptions. The header refresh age tracks market/candle success, independently of discovery connectivity. Closing the website does not stop the scanner. Sound requires clicking **SOUND ON** once.
- Newly qualified Solana pools from regular intake queue one liquidity audit. Trending-only candidates use the candle provider and can receive an audit after a regular discovery match. Expand a row to see the saved PumpSwap snapshot and its on-chain evidence. Other Solana programs show **Unsupported**. Set `HELIUS_API_KEY` to run the worker. Audit queue and RPC usage appear under `liquidity_audits` in `/health`.
- The four icons beside Solana pair names summarize withdrawable reserves, creator-controlled withdrawable reserves, the largest owner's share of withdrawable LP, and the next known unlock. Grey indicates pending, incomplete, or unverified evidence. Green, yellow, and red are exposure screening bands. Set `AUDIT_WITHDRAWABLE_THRESHOLDS` (default `10,50`), `AUDIT_CREATOR_THRESHOLDS` (`5,20`), and `AUDIT_LARGEST_OWNER_THRESHOLDS` (`10,30`) to the inclusive green and yellow percentage ceilings. Set `AUDIT_UNLOCK_HOURS` (`24,168`) to the red upper boundary and inclusive yellow ceiling, measured from audit time. A verified absence of a scheduled unlock is green.
- PumpSwap reports include **Can Pool Creator Withdraw Now?** with the verified direct share or a lower bound. The audit values the verified base and quote withdrawal amounts using the closest matching DexScreener quote received within 60 seconds of the audit. Positive claims with missing prices keep their on-chain amounts. The saved report includes the price source and receipt time.

## Coverage

The worker verifies the effective age, liquidity floor, and single volume filter on each page at startup and after reloads. It reports each view's status through `/health`. DOM identifiers are resolved through the public API before canonical admission.

**Discovery** browses the archive across all chains, newest discovery first. Search by symbol, name, token or pool address, chain, or DEX. Click any heading to sort the full result set, and click again to reverse it. The table shows the Eastern discovery timestamp, pool age at discovery, and first recorded quote (24-hour volume, market cap, liquidity, and 5-minute and 1-hour price changes). A dash means the value was unavailable or predates collection of that field. Use **Refresh** to pick up new discoveries.

In **Review → Discovery History**, search by token or pool address and expand the chevron beside a token. **Pair timeline** lists recorded sightings, Volume admission, candle verification, changes to tracking and exits in New York time. Scanner status shows all current memberships, including automatic Tracked Pools separately from manual Watchlist entries. The quote comparison uses the first and last saved observations, which can be historical. An older record may lack an exit reason or later quote. Use `#discovery/solana/<pool-address>` to open a pool directly.

Use **Export history CSV** in Review > Discovery History to download the persistent pool history, including sightings that never qualified and rows removed from the scanner or Watchlist. The first two columns show the discovery date and time in New York, including daylight saving time. `GET /api/discovery-history.csv?from=2026-12-01&to=2026-12-05` limits the export to inclusive UTC dates. Empty fields represent unavailable data. The export distinguishes screener admission from first-candle qualification and records the first Watchlist addition.

Coverage is limited to loaded filtered rows. Indexing delays, pagination/ranking limits and brief appearances can miss qualifying pools, particularly 1m-only qualifiers. Neither these filters nor a 24-hour operational trial establish exhaustive recall. The original UTC candle anchor, exact history requirements and saved evidence remain authoritative.

`SCANNER_SOURCE=helius` retains the previous creation stream and supplemental GeckoTerminal backfill as a rollback source. Neither runs in browser mode. To configure Helius explicitly, run `python3 deploy/configure.py --source helius`, then `SCANNER_SOURCE=helius docker compose --profile public up -d`. Source rollback uses the updated application and migrated database; restoring old application binaries requires the pre-migration database snapshot.

On first upgrade, the scanner creates a consistent `scanner.db.pre-browser.bak` alongside the database before changing identity keys. IDs, evidence, stages and timestamps are retained. Unresolved legacy identities are reported; legacy case-folded ignored keys stay suppression aliases because their original casing cannot be reconstructed. New identities and deletions use exact casing.

## Cost controls

Candle limits apply in both modes. Liquidity audits and Helius rollback discovery share the Helius credit ceilings:

| Setting | Default | Behavior |
| --- | --- | --- |
| `HELIUS_DAILY_CREDITS` | 20,000 | UTC daily local credit ceiling |
| `HELIUS_MONTHLY_CREDITS` | 600,000 | UTC calendar-month ceiling |
| `HELIUS_CREDIT_RESERVE` | 100 | Pause audit RPC and the creation subscription before reaching a ceiling |
| `GECKO_REQUESTS_PER_MINUTE` | 12 | Shared public REST maximum; auto-reduced on 429 |
| `MAX_ACTIVE_CANDIDATES` | 200 | Active evaluation ceiling |
| `CANDLE_QUEUE_CAPACITY` | 200 | Additional admission ceiling, including upgrades retaining the old 5,000 setting |
| `MAX_SCREENING_CANDIDATES` | 10,000 | Pending browser-resolution capacity; Helius total intake capacity in rollback mode |
| `CANDLE_DAILY_REQUESTS` | 20,000 | UTC daily REST request budget, including backfill and throttled requests |
| `CANDLE_MONTHLY_REQUESTS` | 600,000 | UTC calendar-month REST request budget |
| `CANDIDATE_MAX_AGE_HOURS` | 6 | Mark unresolved/unevaluated candidates unknown after this period |

Helius currently documents one credit per delivered parsed notification. Duplicate/undecodable events count too. Budgets persist through service restarts and scoped clearing. At a limit the WebSocket closes, existing quotes/candles keep updating, and discovery resumes when both UTC budgets permit it. No paid fallback or automatic upgrade is used. The legacy all-swap comparison stream is rejected in both modes.

**These counters are estimates for this scanner, not account-wide billing caps.** Leave room for queued/in-flight messages, other applications using the key, UTC calendar versus provider billing-cycle differences, and pricing changes. Configure account-side limits/alerts in Helius as well. The default leaves room within a 1M-credit account, but a busy Solana day may reach the daily cap before midnight. Raising it trades cost for coverage.

Candle workers wait for dispatch capacity before selecting work instead of creating thousands of quota retries. The candle API has shared global pacing, qualification/backfill shares (91.7%/8.3%), with the former RVOL allocation assigned to qualification, response caching and durable cooldowns. A 429 honors Retry-After, halves the effective request rate (floor 2/min), and recovers slowly after successful requests. Rate-limit responses are counted as requests. Even conservative limits can be throttled by the upstream service. Queue delays and stale data remain visible instead of silently presenting them as real time.

The public GeckoTerminal provider remains the default. Candle requests use each pool’s chain, mapping different provider network IDs (for example Ethereum → `eth`). Discovery can cover chains or pools that the candle provider has not indexed; those retain an explicit unverified result rather than fabricated candles. Optional **CoinGecko Pro** support uses the authenticated `/api/v3/onchain` endpoints with the same exact pool/first-bucket verification. To activate an existing paid plan, set `CANDLE_PROVIDER=coingecko`, supply `COINGECKO_API_KEY` privately in the server environment, and set `COINGECKO_REQUESTS_PER_MINUTE` to your plan's allowance. Adjust the daily/monthly request ceilings to your actual credit allocation. Provider usage, caching and cooldowns remain separate; no purchase, automatic upgrade or paid fallback occurs. HTTP failures never expose the credential. Endpoint access and capacity must be verified against your selected plan.

## Operations

The Docker image contains Python 3.12, the built React frontend and Chromium matching Playwright 1.60.0. Headless mode needs no virtual desktop. The VPS installer selects [interactive browser mode](deploy/INTERACTIVE_BROWSER.md), which provides a virtual desktop over a loopback-only SSH-tunneled viewer for manual inspection and challenges. Compose starts with 256 MB shared memory; measure and tune on the actual VPS. Compose runs a single scanner process, persists SQLite/usage/cache in `scanner-data`, rotates logs and restarts after crashes/reboots. Caddy serves HTTPS, password protection and unbuffered SSE. `/healthz` is process liveness; `/health` is feed readiness, usage, coverage and freshness. Never expose raw port 8000 publicly.

To change filters/budgets, edit `backend/.env` on the server and run `sudo docker compose --profile public up -d`. To update code, run the deploy command again from the newer pushed commit. To back up the database, stop the scanner and copy the named `scanner-data` volume. **Do not use `docker compose down -v` unless you intend to erase all state and usage counters.** Keep one process/replica per database. Multiple scanners using one key do not share an account-wide budget automatically.

## Local use and development

The **ChainIdeas.app** Desktop launcher starts the scanner without Terminal. Double-click it to open the scanner page and a separate discovery Chrome window with the DexScreener discovery tabs. Complete any CAPTCHA in the affected discovery tab, then minimize its window. ChainIdeas stays in the Dock; use **Quit ChainIdeas** to stop scanning. Opening it again reopens the scanner page without another backend; discovery reuses its matching tabs. Startup/shutdown errors appear in a dialog. The launcher uses this checkout, so keep the `CryptoScanner` folder in its current location. To rebuild after moving it, run `python3 scripts/build-macos-app.py` and copy `output/ChainIdeas.app` to the Desktop. No shortcut rebuild is needed for normal app code changes. Each launch checks for frontend changes and opens a build-specific URL; frontend HTML is served without caching so Chrome loads the current interface.

The app icon is built from `ChainIdeas App Shortcut Icon.png` in the repository root. Rebuild the launcher after replacing that artwork to update the icon.

For daily use on this Mac, open the `CryptoScanner` folder on the Desktop and double-click **Start Scanner.command**. It starts the backend, serves the built frontend at [http://127.0.0.1:8000](http://127.0.0.1:8000), opens the scanner page in Chrome, and opens a separate discovery Chrome window with the DexScreener discovery tabs using the local settings below. Complete any CAPTCHA in the affected discovery tab. Keep the discovery window open and the Mac awake. You can close the launcher's Terminal window after startup; no editor or manual terminal commands are needed.

Double-click **Stop Scanner.command** to stop scanning. Saved coins and browser profiles are preserved. Clicking Start again while the app is running reopens the scanner page without launching another backend. If startup fails, the launcher leaves the error visible until you press Return.

Python 3.9+ and Node 22+ are required. Initial setup runs automatically when dependencies are missing. Later launches reuse installed Python dependencies and the built frontend; requirements changes trigger a dependency update and frontend changes trigger a rebuild. For manual setup, run `bash scripts/setup.sh`, then `python3 scripts/scanner.py start`. If an earlier login installation has a saved database, the local launcher reuses that data. An explicit `DATABASE_PATH` environment value takes precedence.

For local Chrome, set `SCANNER_SOURCE=browser`, `STREAMING_ENABLED=false`, `BROWSER_CHANNEL=chrome`, `BROWSER_HEADLESS=false` and `BROWSER_CDP_URL=http://127.0.0.1:9222` in `backend/.env`. Chrome starts with a dedicated scanner profile. Startup reuses matching discovery tabs and removes duplicates. Stopping the scanner leaves the tabs available for the next launch. Your normal Chrome session needs no remote-debugging setting changes. Managed headless mode instead uses blank channel/CDP values and requires `backend/.venv/bin/python -m playwright install chromium`.

`Start Scanner.command` and `Stop Scanner.command` manage local startup. `Install Auto Start.command` explicitly installs the macOS login service; rerun installation after code/config changes to refresh that separate runtime copy while preserving its database. The Mac must stay awake to scan locally.

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest backend/tests -q
cd frontend
npm test
VITE_API_BASE_URL= npm run build
```

Vite development proxies to backend port 8000. Production uses the same origin. API routes: `/api/snapshot` (compact qualified rows and health; discoveries omitted by default), `/api/events`, `/api/candidates?limit=50&before=<cursor>` (returns `pairs`, `total`, `next_cursor`), `/api/qualified`, `/health`, `/healthz`; deleting qualified rows uses `/api/qualified/{id}` or `/api/qualified`. Credentials are backend-only.
