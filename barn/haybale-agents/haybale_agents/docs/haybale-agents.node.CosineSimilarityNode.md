# Cosine Similarity

Gives how alike two vectors point, from -1 to 1, such as two texts' embeddings

Gives how alike vectors `A` and `B` point: 1 the same direction, 0 unrelated, -1 opposite.

For two embeddings from *Embed Text*, it is how close the two texts are in meaning:
related texts score high, unrelated ones near 0. What counts as *close* depends on the
model, so compare scores of one model with each other rather than with a fixed number.
Embeddings of different models do not compare.

Either vector empty (an empty text, or nothing embedded yet) gives 0. Vectors of
different lengths, or a vector of zeros, which points nowhere, are errors on the node.

## Inlets

- **A** · `ARRAY` — The first vector
- **B** · `ARRAY` — The second vector

## Outlets

- **Similarity** · `FLOAT` — From -1 (opposite) to 1 (alike)

## Reference

- Ports: `a` (`haybale-core:type:ARRAY`), `b` (`haybale-core:type:ARRAY`), `similarity` (`haywire-core:type:FLOAT`)
