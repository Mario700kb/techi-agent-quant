"""Per-engine configuration profiles (crypto plan phase 0, operator approved 2026-11-22).

The MT5 engine reads the shared ``fusion_config.yaml`` and ``risk_config.yaml`` exactly as
before. The Binance Spot engine reads the same files with the overrides of
``config/engines/binance_spot.yaml`` merged on top (``fusion``, ``risk`` and its own ``paper``
settings). The merged result is validated with the shared models, so the hard limits in code
(``maq_core.config.limits``) cap the crypto profile too: a profile can tighten, never loosen.

A missing profile file means "same as the shared files"; an invalid one raises
``ConfigError`` and the crypto analysis refuses to run rather than fall back silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, ValidationError

from maq_core.config import ConfigError
from maq_core.config.loader import ConfigIssue, deep_merge, read_yaml
from maq_core.config.models import FusionConfig, RiskConfig, StrictModel

MT5 = "mt5"
BINANCE_SPOT = "binance_spot"
PROFILE_DIR = "engines"
DEFAULT_TTL_MINUTES = 240


class PaperSettings(StrictModel):
    max_position_fraction: Annotated[float, Field(gt=0.0, le=1.0)] | None = None
    default_ttl_minutes: Annotated[int, Field(ge=1, le=1440)] = DEFAULT_TTL_MINUTES


class VetoSettings(StrictModel):
    enabled: bool = True
    agents: list[str] = Field(default_factory=lambda: ["gpt", "claude", "gemini", "deepseek"])
    block_at: Annotated[int, Field(ge=1, le=4)] = 3
    halve_at: Annotated[int, Field(ge=1, le=4)] = 2


class StrategySettings(StrictModel):
    """Crypto plan phase 2: the D1 trend ensemble and its two extra PAPER ledgers."""

    enabled: bool = False
    stop_atr: Annotated[float, Field(gt=0.5, le=6.0)] = 2.0
    atr_period: Annotated[int, Field(ge=5, le=100)] = 20
    slippage: Annotated[float, Field(ge=0.0, le=0.01)] = 0.0003
    veto: VetoSettings = Field(default_factory=VetoSettings)


class ProfileFile(StrictModel):
    fusion: dict[str, Any] = Field(default_factory=dict)
    risk: dict[str, Any] = Field(default_factory=dict)
    paper: PaperSettings = Field(default_factory=PaperSettings)
    strategy: StrategySettings = Field(default_factory=StrategySettings)


@dataclass(frozen=True)
class EngineProfile:
    engine: str
    fusion: dict[str, Any]  # raw merged dict (the legacy fusion engine reads raw YAML)
    risk: dict[str, Any]  # raw merged dict (the legacy risk guards read raw YAML)
    risk_model: RiskConfig  # the validated merged risk config
    paper: PaperSettings
    source: str  # which files made it
    strategy: StrategySettings = field(default_factory=StrategySettings)
    overrides: dict[str, Any] = field(default_factory=dict)


_CACHE: dict[tuple[str, str], tuple[tuple[float, ...], EngineProfile]] = {}


def _mtime(path: Path) -> float:
    return path.stat().st_mtime if path.exists() else -1.0


def profile_path(config_dir: Path, engine: str) -> Path:
    return config_dir / PROFILE_DIR / f"{engine}.yaml"


def load_profile(config_dir: Path | str, engine: str) -> EngineProfile:
    """The engine's fusion and risk configuration (cached until a file changes)."""
    config_dir = Path(config_dir)
    fusion_path, risk_path = config_dir / "fusion_config.yaml", config_dir / "risk_config.yaml"
    extra = profile_path(config_dir, engine) if engine != MT5 else None
    stamp = (_mtime(fusion_path), _mtime(risk_path), _mtime(extra) if extra else -2.0)
    cached = _CACHE.get((str(config_dir), engine))
    if cached is not None and cached[0] == stamp:
        return cached[1]
    base_fusion, base_risk = read_yaml(fusion_path), read_yaml(risk_path)
    raw: dict[str, Any] = read_yaml(extra) if extra is not None and extra.exists() else {}
    try:
        overrides = ProfileFile.model_validate(raw)
    except ValidationError as error:
        raise ConfigError([ConfigIssue(f"{PROFILE_DIR}/{engine}.yaml",
                                       ".".join(str(p) for p in item["loc"]), item["msg"])
                           for item in error.errors()]) from None  # fmt: skip
    fusion = deep_merge(base_fusion, overrides.fusion)
    risk = deep_merge(base_risk, overrides.risk)
    try:
        FusionConfig.model_validate(fusion)
        risk_model = RiskConfig.model_validate(risk)
    except ValidationError as error:
        raise ConfigError([ConfigIssue(f"{PROFILE_DIR}/{engine}.yaml (merged)",
                                       ".".join(str(p) for p in item["loc"]), item["msg"])
                           for item in error.errors()]) from None  # fmt: skip
    profile = EngineProfile(
        engine=engine, fusion=fusion, risk=risk, risk_model=risk_model, paper=overrides.paper,
        strategy=overrides.strategy,
        source="shared" if extra is None or not extra.exists() else f"shared + {PROFILE_DIR}/{engine}.yaml",
        overrides={"fusion": overrides.fusion, "risk": overrides.risk},
    )  # fmt: skip
    _CACHE[(str(config_dir), engine)] = (stamp, profile)
    return profile
