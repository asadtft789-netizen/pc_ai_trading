"""Configuration and settings loader for the self-evolving trader.

Loads environment variables from a .env file and provides typed, validated
configuration for the whole system. All values default to safe micro-capital
settings suitable for a ~$10 paper-trading account.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List

PAPER_ORIGIN = "https://paper-api.alpaca.markets"
PAPER_EQUITIES = frozenset(("AAPL", "MSFT", "NVDA", "TSLA"))


def require_research_environment():
    broker_credentials = (
        'ALPACA_API_KEY', 'ALPACA_API_SECRET', 'ALPACA_API_KEY_ID', 'ALPACA_SECRET_KEY',
        'APCA_API_KEY_ID', 'APCA_API_SECRET_KEY', 'APCA_API_OAUTH_TOKEN',
        'ALPACA_OAUTH_TOKEN', 'ALPACA_ACCESS_TOKEN',
    )
    if any(os.environ.get(name) for name in broker_credentials):
        raise ValueError('research requires a separate environment without broker credentials')


def _getenv(key: str, default: str) -> str:
    return os.environ.get(key, default)


def _getenv_float(key: str, default: float) -> float:
    import math
    v=float(_getenv(key,str(default)))
    if not math.isfinite(v) or v<0:raise ValueError(f'Invalid numeric setting: {key}')
    return v


def _getenv_int(key: str, default: int) -> int:
    try:
        return int(_getenv(key, str(default)))
    except ValueError:
        return default


def _getenv_list(key: str, default: List[str]) -> List[str]:
    raw = _getenv(key, ",".join(default))
    return [s.strip() for s in raw.split(",") if s.strip()]


@dataclass(frozen=True)
class AlpacaConfig:
    api_key: str
    api_secret: str
    base_url: str
    expected_account_id: str = ""
    expected_asset_ids: tuple[tuple[str, str], ...] = ()

    @property
    def is_paper(self) -> bool:
        return self.base_url in (PAPER_ORIGIN, PAPER_ORIGIN + "/")


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str
    api_key: str
    model: str
    fallback_provider: str = ""
    fallback_base_url: str = ""
    fallback_api_key: str = ""
    fallback_model: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.api_key) and self.api_key != "your_llm_api_key_here"


@dataclass(frozen=True)
class RiskConfig:
    max_capital_usd: float
    max_position_usd: float
    max_daily_loss_usd: float
    max_order_size_usd: float = 1.0
    min_order_size_usd: float = 1.0
    commission_per_order_usd: float = 0.0
    spread_bps: float = 5.0
    slippage_bps: float = 5.0


@dataclass(frozen=True)
class UniverseConfig:
    symbols: List[str]
    equities: List[str] = field(default_factory=list)
    cryptos: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        equities = [s for s in self.symbols if "/" not in s]
        cryptos = [s for s in self.symbols if "/" in s]
        object.__setattr__(self, "equities", equities)
        object.__setattr__(self, "cryptos", cryptos)


@dataclass(frozen=True)
class RuntimeConfig:
    data_dir: str
    db_path: str
    log_level: str


@dataclass(frozen=True)
class Settings:
    alpaca: AlpacaConfig
    llm: LLMConfig
    risk: RiskConfig
    universe: UniverseConfig
    runtime: RuntimeConfig

    @classmethod
    def load(cls, env_path: str | None = None) -> "Settings":
        if env_path:
            try:
                from dotenv import load_dotenv  # type: ignore

                load_dotenv(env_path)
            except ImportError:
                pass  # dotenv optional; rely on existing environment

        result = cls(
            alpaca=AlpacaConfig(
                api_key=_getenv("ALPACA_API_KEY", ""),
                api_secret=_getenv("ALPACA_API_SECRET", ""),
                base_url=_getenv("ALPACA_BASE_URL", PAPER_ORIGIN),
                expected_account_id=_getenv("PHOENIX_PAPER_ACCOUNT_ID", ""),
                expected_asset_ids=tuple(
                    (symbol, ident) for symbol in sorted(PAPER_EQUITIES)
                    if (ident := _getenv(f"PHOENIX_PAPER_ASSET_ID_{symbol}", ""))
                ),
            ),
            llm=LLMConfig(
                provider=_getenv("LLM_PROVIDER", "openai"),
                base_url=_getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
                api_key=_getenv("LLM_API_KEY", ""),
                model=_getenv("LLM_MODEL", "gpt-4o-mini"),
                fallback_provider=_getenv("LLM_FALLBACK_PROVIDER", ""),
                fallback_base_url=_getenv("LLM_FALLBACK_BASE_URL", ""),
                fallback_api_key=_getenv("LLM_FALLBACK_API_KEY", ""),
                fallback_model=_getenv("LLM_FALLBACK_MODEL", ""),
            ),
            risk=RiskConfig(
                max_capital_usd=_getenv_float("MAX_CAPITAL_USD", 10.0),
                max_position_usd=_getenv_float("MAX_POSITION_USD", 1.0),
                max_daily_loss_usd=_getenv_float("MAX_DAILY_LOSS_USD", 0.50),
                max_order_size_usd=_getenv_float("MAX_ORDER_SIZE_USD", 1.0),
                min_order_size_usd=_getenv_float("MIN_ORDER_SIZE_USD", 1.0),
                commission_per_order_usd=_getenv_float("COMMISSION_PER_ORDER_USD", 0.0),
                spread_bps=_getenv_float("SPREAD_BPS", 5.0),
                slippage_bps=_getenv_float("SLIPPAGE_BPS", 5.0),
            ),
            universe=UniverseConfig(
                symbols=_getenv_list(
                    "TRADE_UNIVERSE",
                    ["AAPL", "MSFT", "NVDA", "TSLA", "BTC/USD", "ETH/USD"],
                )
            ),
            runtime=RuntimeConfig(
                data_dir=_getenv("DATA_DIR", "data"),
                db_path=_getenv("DB_PATH", "data/memory.sqlite"),
                log_level=_getenv("LOG_LEVEL", "INFO"),
            ),
        )
        r = result.risk
        if not result.alpaca.is_paper:
            raise ValueError("paper broker origin required")
        if min(r.max_capital_usd, r.max_position_usd, r.max_order_size_usd, r.max_daily_loss_usd, r.min_order_size_usd) <= 0:
            raise ValueError('inconsistent risk limits')
        if (r.max_capital_usd > 10 or r.max_position_usd > 1
                or r.max_order_size_usd > 1 or r.max_daily_loss_usd > 0.50):
            raise ValueError("configured risk limits exceed the authorized paper allocation")
        if not result.universe.symbols or len(set(result.universe.symbols)) != len(result.universe.symbols):
            raise ValueError('invalid symbol universe')
        return result
