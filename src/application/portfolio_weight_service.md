# Portfolio Weight Service (`src/application/portfolio_weight_service.py`)

`get_weight_diffs()` computes group-aware target weight differences, USD values,
and estimated share-count deltas using dependencies grouped in
`WeightDiffDependencies`.

It merges configured core/satellite groups, treats the `Bonds` group as cash,
uses an injected price fallback and fallback exchange rate, and returns sorted
differences, total USD value, and current/target cash weights.
