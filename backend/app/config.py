from dataclasses import dataclass, field
from pathlib import Path
import os
import re
import sys
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR / '.env')
MIN_LIQUIDITY_USD = 5000
DEFAULT_QUALIFIED_REFRESH_SECONDS = 1
DEFAULT_DISCOVERY_URL = 'https://dexscreener.com/?rankBy=trendingScoreH6&order=desc&maxAge=1.5&min1HVol=100000&min5MVol=10000&profile=0&minLiq=5000&chainIds=solana'
DISCOVERY_FILTERS = {'5m': ('min5MVol', '0.08333333333333333', 300_000), '1h': ('min1HVol', '1', 3_600_000)}


def _number(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _boolean(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "on")


def _audit_thresholds(name, default):
    try:
        return tuple(float(value) for value in os.getenv(name, default).split(','))
    except ValueError:
        raise ValueError(f'{name} must contain two numeric cutoffs') from None


@dataclass(frozen=True)
class Settings:
    scanner_source: str = os.getenv("SCANNER_SOURCE", "browser")
    pumpportal_migrations: bool = _boolean("PUMPPORTAL_MIGRATIONS")
    jupiter_api_key: str = field(default=os.getenv('JUPITER_API_KEY', '').strip(), repr=False)
    helius_daily_credits: int = int(_number("HELIUS_DAILY_CREDITS", 20000))
    helius_monthly_credits: int = int(_number("HELIUS_MONTHLY_CREDITS", 600000))
    helius_credit_reserve: int = int(_number("HELIUS_CREDIT_RESERVE", 100))
    gecko_requests_per_minute: int = int(_number("GECKO_REQUESTS_PER_MINUTE", 12))
    candle_provider: str = os.getenv("CANDLE_PROVIDER", "geckoterminal")
    coingecko_api_key: str = os.getenv("COINGECKO_API_KEY", "")
    coingecko_demo_api_key: str = field(default=os.getenv('COINGECKO_DEMO_API_KEY', '').strip(), repr=False)
    coingecko_demo_monthly_requests: int = int(_number('COINGECKO_DEMO_MONTHLY_REQUESTS', 10_000))
    coingecko_requests_per_minute: int = int(_number("COINGECKO_REQUESTS_PER_MINUTE", 60))
    candle_daily_requests: int = int(_number("CANDLE_DAILY_REQUESTS", 20000))
    candle_monthly_requests: int = int(_number("CANDLE_MONTHLY_REQUESTS", 600000))
    discovery_include_pumpfun: bool = _boolean("DISCOVERY_INCLUDE_PUMPFUN", False)
    discovery_program_ids: tuple = tuple(filter(None, (x.strip() for x in os.getenv("DISCOVERY_PROGRAM_IDS", "").split(','))))
    discovery_quote_mints: tuple = tuple(filter(None, (x.strip() for x in os.getenv("DISCOVERY_QUOTE_MINTS", "So11111111111111111111111111111111111111112,EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v").split(','))))
    max_candidates: int = int(_number("MAX_ACTIVE_CANDIDATES", 200))
    candle_queue_capacity: int = int(_number("CANDLE_QUEUE_CAPACITY", 200))
    max_screening_candidates: int = int(_number("MAX_SCREENING_CANDIDATES", 10000))
    admission_volume_fraction: float = _number("ADMISSION_VOLUME_FRACTION", .8)
    admission_min_liquidity: float = _number("ADMISSION_MIN_LIQUIDITY_USD", MIN_LIQUIDITY_USD)
    admission_min_transactions: int = int(_number("ADMISSION_MIN_TRANSACTIONS_5M", 0))
    candidate_max_age_hours: float = _number("CANDIDATE_MAX_AGE_HOURS", 6)
    chain: str = os.getenv("CHAIN", "solana")
    discovery_url: str = os.getenv('DEXSCREENER_URL', DEFAULT_DISCOVERY_URL)
    database_path: Path = Path(os.getenv("DATABASE_PATH", str(BACKEND_DIR / "scanner.db"))).resolve()
    browser_profile_path: Path = Path(os.getenv("BROWSER_PROFILE_PATH", "./.browser-profile")).resolve()
    browser_channel: str = os.getenv("BROWSER_CHANNEL", "chrome")
    browser_cdp_url: str = os.getenv("BROWSER_CDP_URL", "http://127.0.0.1:9222" if sys.platform == "darwin" else "")
    browser_auto_start: bool = _boolean("BROWSER_AUTO_START", True)
    chrome_profile_path: Path = Path(os.getenv("CHROME_PROFILE_PATH", str(BACKEND_DIR / ".scanner-chrome-profile"))).resolve()
    frontend_path: Path = Path(os.getenv("FRONTEND_PATH", str(BACKEND_DIR.parent / "frontend" / "dist"))).resolve()
    browser_headless: bool = os.getenv("BROWSER_HEADLESS", "false").lower() == "true"
    discovery_interval: float = _number("DISCOVERY_INTERVAL_SECONDS", 5)
    thresholds: tuple = (
        _number("ONE_MIN_VOLUME_THRESHOLD", 5000),
        _number("FIVE_MIN_VOLUME_THRESHOLD", 10000),
        _number("ONE_HOUR_VOLUME_THRESHOLD", 100000),
    )
    candidate_intervals: tuple = (
        _number("ONE_MIN_POLL_SECONDS", 3),
        _number("FIVE_MIN_POLL_SECONDS", 5),
        _number("ONE_HOUR_POLL_SECONDS", 15),
    )
    qualified_refresh: float = _number("QUALIFIED_REFRESH_SECONDS", DEFAULT_QUALIFIED_REFRESH_SECONDS)
    candidate_market_refresh: float = _number("CANDIDATE_MARKET_REFRESH_SECONDS", 60)
    chart_rate: float = _number("CHART_REQUESTS_PER_SECOND", 3)
    chart_concurrency: int = int(_number("CHART_CONCURRENCY", 2))
    api_rate: float = _number("API_REQUESTS_PER_SECOND", 5)
    streaming_enabled: bool = _boolean("STREAMING_ENABLED")
    helius_api_key: str = os.getenv("HELIUS_API_KEY", "")
    helius_requests_per_second: float = _number("HELIUS_REQUESTS_PER_SECOND", 8)
    audit_withdrawable_thresholds: tuple = _audit_thresholds('AUDIT_WITHDRAWABLE_THRESHOLDS', '10,50')
    audit_creator_thresholds: tuple = _audit_thresholds('AUDIT_CREATOR_THRESHOLDS', '5,20')
    audit_largest_owner_thresholds: tuple = _audit_thresholds('AUDIT_LARGEST_OWNER_THRESHOLDS', '10,30')
    audit_unlock_hours: tuple = _audit_thresholds('AUDIT_UNLOCK_HOURS', '24,168')
    streaming_commitment: str = os.getenv("STREAMING_COMMITMENT", "confirmed")
    streaming_broadcast_interval_ms: int = int(_number("STREAMING_BROADCAST_INTERVAL_MS", 100))
    streaming_comparison_interval: float = _number("STREAMING_COMPARISON_INTERVAL_SECONDS", 10)
    streaming_comparison_log: Path = Path(
        os.getenv("STREAMING_COMPARISON_LOG", "./streaming_comparison.jsonl")
    ).resolve()
    streaming_sol_usd_price: float = _number("STREAMING_SOL_USD_PRICE", 0)

    def __post_init__(self):
        for cutoffs in (self.audit_withdrawable_thresholds, self.audit_creator_thresholds,
                        self.audit_largest_owner_thresholds):
            if len(cutoffs) != 2 or not 0 <= cutoffs[0] < cutoffs[1] <= 100:
                raise ValueError('Audit percentage cutoffs must be increasing values from 0 to 100')
        hours = self.audit_unlock_hours
        if len(hours) != 2 or not 0 < hours[0] < hours[1] < float('inf'):
            raise ValueError('AUDIT_UNLOCK_HOURS must contain two increasing positive hour cutoffs')
        # Upgrade saved discovery URLs from before the liquidity floor existed.
        if 'minLiq' not in parse_qs(urlsplit(self.discovery_url).query, keep_blank_values=True):
            object.__setattr__(self, 'discovery_url', self.discovery_url + '&minLiq=5000')
        if self.scanner_source not in ("browser", "helius", "jupiter"):
            raise ValueError("SCANNER_SOURCE must be browser, helius or jupiter")
        if self.streaming_enabled:
            raise ValueError("Disable STREAMING_ENABLED: legacy comparison streaming bypasses the discovery budget")
        if self.scanner_source == 'jupiter':
            if self.chain != 'solana':
                raise ValueError('Jupiter discovery supports CHAIN=solana only')
            object.__setattr__(self, 'discovery_interval', max(20, self.discovery_interval))
        if self.scanner_source != 'helius':
            self.validate_discovery_url('combined', self.discovery_url)
            for view, url in self.discovery_views.items():
                self.validate_discovery_url(view, url)
        if not 2 <= self.gecko_requests_per_minute <= 24:
            raise ValueError("GECKO_REQUESTS_PER_MINUTE must be between 2 and 24 for the public API")
        if self.candle_provider not in ('geckoterminal', 'coingecko'):
            raise ValueError('CANDLE_PROVIDER must be geckoterminal or coingecko')
        if self.candle_provider == 'coingecko' and not self.coingecko_api_key:
            raise ValueError('COINGECKO_API_KEY is required for the paid candle provider')
        if not 2 <= self.coingecko_requests_per_minute <= 1000:
            raise ValueError('COINGECKO_REQUESTS_PER_MINUTE must be between 2 and 1000; match your plan')
        if not 1 <= self.coingecko_demo_monthly_requests <= 10_000:
            raise ValueError('COINGECKO_DEMO_MONTHLY_REQUESTS must be between 1 and 10000')
        if min(self.candle_daily_requests, self.candle_monthly_requests, self.max_screening_candidates) < 1:
            raise ValueError('Candle budgets and screening capacity must be positive')
        if not 0 < self.admission_volume_fraction <= 1 or self.admission_min_liquidity < 0 or self.admission_min_transactions < 0:
            raise ValueError('Invalid admission criteria')
        if min(self.helius_daily_credits, self.helius_monthly_credits) <= self.helius_credit_reserve or self.helius_credit_reserve < 10:
            raise ValueError("Helius budgets must exceed a reserve of at least 10 credits")
        if min(self.max_candidates, self.candle_queue_capacity) < 1 or self.candidate_max_age_hours <= 1:
            raise ValueError("Candidate capacity must be positive and retention must exceed one hour")
        if self.scanner_source == 'helius' and self.chain != 'solana':
            raise ValueError('Helius discovery supports CHAIN=solana only')
        if any(value <= 0 for value in (*self.thresholds, *self.candidate_intervals,
                                       self.discovery_interval,
                                       self.qualified_refresh, self.candidate_market_refresh, self.chart_rate, self.api_rate,
                                       self.chart_concurrency)):
            raise ValueError("Scanner rates, thresholds, intervals and concurrency must be positive")

    @property
    def discovery_views(self) -> dict[str, str]:
        parsed = urlsplit(self.discovery_url)
        query = parse_qsl(parsed.query)
        volume_keys = {field for field, _, _ in DISCOVERY_FILTERS.values()}
        return {
            view: parsed._replace(query=urlencode([
                (key, age if key == 'maxAge' else value) for key, value in query
                if key not in volume_keys or key == volume
            ], safe=',')).geturl()
            for view, (volume, age, _) in DISCOVERY_FILTERS.items()
        }

    def discovery_url_for(self, chains, view='combined'):
        chains = sorted(set(chains))
        if not chains:
            return None
        if any(not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', chain) for chain in chains):
            raise ValueError('Invalid discovery chain identifier')
        parsed = urlsplit(self.discovery_url if view == 'combined' else self.discovery_views[view])
        query = [(key, value) for key, value in parse_qsl(parsed.query) if key != 'chainIds']
        query.append(('chainIds', ','.join(chains)))
        return parsed._replace(query=urlencode(query, safe=',')).geturl()

    @property
    def legacy_discovery_urls(self) -> tuple[str, ...]:
        return tuple(os.getenv(name, 'https://dexscreener.com/solana?rankBy=pairAge&order=asc&maxAge=1.5&' + volume + '&minLiq=30000')
                     for name, volume in (('DEXSCREENER_5M_URL', 'min5MVol=5000'), ('DEXSCREENER_1H_URL', 'min1HVol=80000')))

    @staticmethod
    def validate_discovery_url(view: str, url: str) -> dict:
        parsed = urlsplit(url)
        values = parse_qs(parsed.query, keep_blank_values=True)
        windows = DISCOVERY_FILTERS if view == 'combined' else {view: DISCOVERY_FILTERS[view]}
        allowed = {'rankBy', 'order', 'maxAge', 'profile', 'minLiq'} | {field for field, _, _ in windows.values()}
        chains = values.get('chainIds', [None])[0]
        if (parsed.scheme != 'https' or parsed.netloc != 'dexscreener.com'
                or parsed.path.rstrip('/') != '' or parsed.fragment
                or set(values) - {'chainIds'} != allowed or any(len(v) != 1 for v in values.values())
                or (chains is not None and any(not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', chain) for chain in chains.split(',')))
                or values.get('rankBy') != ['trendingScoreH6'] or values.get('order') != ['desc']
                or values.get('minLiq') != ['5000'] or values.get('profile') != ['0']):
            raise ValueError('Invalid discovery URL: use the trending page with optional chainIds, maxAge, both volume minima, minLiq=5000 and profile=0')
        try:
            age = float(values['maxAge'][0])
            volumes = {label: float(values[key][0]) for label, (key, _, _) in windows.items()}
        except (ValueError, KeyError):
            raise ValueError(f'Invalid {view} discovery filters') from None
        if not 0 < age <= 24 or any(not 0 < volume < float('inf') for volume in volumes.values()):
            raise ValueError(f'Invalid {view} discovery filters')
        age_ms = round(age * 3_600_000)
        if view != 'combined' and age_ms != DISCOVERY_FILTERS[view][2]:
            raise ValueError(f'Invalid {view} discovery age')
        return {'max_age_ms': age_ms, 'minimum_volumes': volumes,
                'minimum_liquidity': MIN_LIQUIDITY_USD, 'chains': chains.split(',') if chains is not None else None}

    @property
    def active_candidate_limit(self) -> int:
        return min(self.max_candidates, self.candle_queue_capacity)

    @property
    def helius_http_url(self) -> str:
        return f"https://mainnet.helius-rpc.com/?api-key={self.helius_api_key}"

    @property
    def helius_ws_url(self) -> str:
        return f"wss://mainnet.helius-rpc.com/?api-key={self.helius_api_key}"


settings = Settings()
