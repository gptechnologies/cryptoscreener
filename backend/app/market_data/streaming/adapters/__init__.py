from .meteora import MeteoraAdapter
from .pumpswap import PumpSwapAdapter


ADAPTERS = {"meteora": MeteoraAdapter(), "pumpswap": PumpSwapAdapter()}

__all__ = ["ADAPTERS"]
