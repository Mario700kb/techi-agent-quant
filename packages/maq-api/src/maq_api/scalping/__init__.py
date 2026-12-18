"""Scalping Experimental PAPER (v03.26.0, AQ #31): a local, deterministic XAUUSD engine on its own virtual account.

Separate from the Intraday PAPER ledger (``signal_paper_trades``) and from the shadow experiments: this package writes the
``scalp_*`` tables only. It holds no broker, no gateway client and no AI provider. OFF unless the server ceiling
``MAQ_API_SCALPING_PAPER=1`` is set AND the operator activated the exact frozen protocol and configuration.
"""
