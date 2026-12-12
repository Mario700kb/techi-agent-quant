"""Strategy Factory 2.0 (SF2): local algorithmic research. Grammar-based generation, structural mutation and
crossover, batched screening on the 2024 search partition, multi-objective population selection, conservative trial
accounting and the bridge of at most ten frozen finalists into the existing formal evaluation. Disabled by default
(``LOCAL_EVOLUTION_RELEASED``); exploratory fitness is never qualification evidence."""

from typing import Final

#: OD-SF2-06: Strategy Factory 2.0 is disabled by default; lifting it is an operator decision (reviewed code change)
LOCAL_EVOLUTION_RELEASED: Final = False
