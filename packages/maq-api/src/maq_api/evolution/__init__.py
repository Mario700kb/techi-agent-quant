"""Strategy Factory 2.0 (SF2): local algorithmic research. Grammar-based generation, structural mutation and
crossover, batched screening on the 2024 search partition, multi-objective population selection, conservative trial
accounting and the bridge of at most ten frozen finalists into the existing formal evaluation. Disabled by default
(``LOCAL_EVOLUTION_RELEASED``); exploratory fitness is never qualification evidence."""

from typing import Final

#: OD-SF2-06: Strategy Factory 2.0 was disabled by default; lifting it is an operator decision (reviewed code change).
#: Released 2026-12-12 (operator authorization "Controlled Production Release and Local Pilot", after the v03.15.0-rc1
#: production acceptance and the bounded production benchmark). Local algorithmic research makes no AI call; hybrid
#: evolution still needs the paid-generation gates and remains unauthorized for production use.
LOCAL_EVOLUTION_RELEASED: Final = True
