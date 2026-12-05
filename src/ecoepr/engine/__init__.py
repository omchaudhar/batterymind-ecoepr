"""The reconciliation engine.

Every rule in this package is a pure function of the shape

    rule(frame: pandas.DataFrame, ctx: RuleContext) -> RuleOutput

It reads nothing, writes nothing, and opens nothing. Loading lives in
`ecoepr.ingest`, persistence in `engine.persist`. That separation is what lets
the whole engine be tested headless against a synthetic quarter whose answer is
known in advance, which is the only way the figure it produces can be called
defensible.
"""

from .context import ReconciliationConfig, RuleContext
from .result import RuleOutput
from .registry import RULES, RuleSpec

__all__ = ["ReconciliationConfig", "RuleContext", "RuleOutput", "RULES", "RuleSpec"]
