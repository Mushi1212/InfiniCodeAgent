# Demo Task: Extend Calculator Module

The repository `tests/demo_repo/` contains a small Python calculator module (`calculator.py`) with a `unittest` suite (`test_calculator.py`).

## Requirements

1. Add two new top-level functions with the signature `power(base, exponent)` and `sqrt(value)`:
   - `power` returns `base ** exponent`.
   - `sqrt` returns the square root of `value`; if `value < 0`, raise `ValueError`.
2. Extend `evaluate_expr` to support:
   - Parentheses: `( ... )`
   - The power operator `**` (right-associative, higher precedence than `*` and `/`)
   - Function calls `power(a, b)` and `sqrt(a)`
3. Error handling:
   - Division by zero must raise `ValueError` (already partially handled — keep it).
   - `sqrt` of a negative number inside `evaluate_expr` must raise `ValueError`.
   - Malformed expressions (unbalanced parentheses, unknown functions, trailing tokens, empty input) must raise `ValueError`.
4. Backward compatibility:
   - Keep existing `add`, `sub`, `mul`, `div`, and `evaluate_expr` signatures unchanged.
   - All existing tests in `test_calculator.py` must continue to pass.
5. Tests:
   - Add unit tests covering `power`, `sqrt`, parentheses, `**` precedence/associativity, function calls in expressions, and the error cases above.

## Done Criteria

- `python3 -m unittest discover -s tests/demo_repo` passes with all existing and new tests.
- Only files inside `tests/demo_repo/` are modified.
