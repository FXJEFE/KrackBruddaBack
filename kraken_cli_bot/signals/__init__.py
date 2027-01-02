"""Social-sentiment and whale/big-money signals for the Kraken memecoin bot.

Collectors are optional. A collector runs only when its credentials or public
endpoint policy allow it. Missing data is reported as no signal, never as zero.
"""
from signals.engine import collect_symbol, scan_symbols
from signals.fusion import fuse
from signals.gate import live_decision, validation_report

__all__ = ["collect_symbol", "scan_symbols", "fuse", "live_decision", "validation_report"]
