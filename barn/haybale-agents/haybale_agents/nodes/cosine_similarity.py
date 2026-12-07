"""Cosine Similarity — how alike two vectors point, from -1 to 1: for comparing embeddings."""

from __future__ import annotations

import math
from typing import Any

from haybale_core.types import ARRAY
from haywire.api import FLOAT, BaseNode, ExecutionContext, NodeType, node


@node(
    label="Cosine Similarity",
    description="Gives how alike two vectors point, from -1 to 1, such as two texts' embeddings",
    menu="agents",
    search_tags=[
        "cosine",
        "similarity",
        "vector",
        "embedding",
        "embeddings",
        "compare",
        "distance",
        "semantic",
    ],
    node_type=NodeType.DATA,
)
class CosineSimilarityNode(BaseNode):
    """Gives how alike vectors `A` and `B` point: 1 the same direction, 0 unrelated, -1 opposite.

    For two embeddings from *Embed Text*, it is how close the two texts are in meaning:
    related texts score high, unrelated ones near 0. What counts as *close* depends on the
    model, so compare scores of one model with each other rather than with a fixed number.
    Embeddings of different models do not compare.

    Either vector empty (an empty text, or nothing embedded yet) gives 0. Vectors of
    different lengths, or a vector of zeros, which points nowhere, are errors on the node.
    """

    def init(self) -> None:
        self.add(ARRAY[FLOAT].as_inlet("a", label="A", description="The first vector"))
        self.add(ARRAY[FLOAT].as_inlet("b", label="B", description="The second vector"))
        self.add(
            FLOAT.as_outlet("similarity", label="Similarity", description="From -1 (opposite) to 1 (alike)")
        )

    def worker(self, context: ExecutionContext, a: Any = None, b: Any = None) -> None:
        self.out("similarity", cosine_similarity(list(a or []), list(b or [])))
        return None


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Return the cosine of the angle between ``a`` and ``b``; 0 when either is empty.

    Raises:
        ValueError: The lengths differ, or a vector is all zeros.
    """
    if not a or not b:
        return 0.0
    if len(a) != len(b):
        raise ValueError(
            f"A has {len(a)} numbers and B {len(b)}: vectors of different lengths do not compare "
            "(embeddings of different models?)"
        )
    norm_a = math.sqrt(math.fsum(x * x for x in a))
    norm_b = math.sqrt(math.fsum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        raise ValueError("a vector of zeros points nowhere: it has no similarity")
    value = math.fsum(x * y for x, y in zip(a, b, strict=True)) / (norm_a * norm_b)
    return max(-1.0, min(1.0, value))
