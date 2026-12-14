# Calibration task v1: calc

Fixed, self-contained, Python 3.10+ standard library only. It measures one builder agent's speed on finished, tested code.
Nothing here is about any project.

## The task given to a builder
Write `calc.py` and `test_calc.py` in an empty folder that holds only `accept_calc.py`.
Done means both pass: `py -3 accept_calc.py` prints `ACCEPT OK` and `py -3 test_calc.py` exits 0.
`test_calc.py` is yours: real unit tests of your own code, plain asserts or unittest, no placeholders.

## Spec of calc.py
`evaluate(text, variables=None) -> float` evaluates an arithmetic expression; the result is always a float.
`tokenize(text) -> list[Token]`, `Token` is a namedtuple `(kind, text, pos)`, kind is `num`, `name` or `op`.
`variables_used(text) -> list[str]` is the sorted unique names used as variables, never evaluating anything.
`CalcError(ValueError)` has `.code` and `.pos`; `.pos` is None unless the code is `syntax`.
Codes: `syntax`, `unknown_name`, `div_zero`, `arity`, `domain`.

Tokens: a number is digits, an optional `.digits`, an optional exponent `e` or `E`, optional sign, digits (`1`, `2.5`, `1e3`, `4.5E-2`).
A number never starts with `.`. A name is `[A-Za-z_][A-Za-z0-9_]*`. Operators are `+ - * / % ^ ( ) ,`.
Spaces and tabs are skipped. Any other character is a syntax error at its index.

Precedence, lowest first: `+ -` (left), `* / %` (left), prefix `-` and `+`, `^` (right).
So `-2^2` is -4, `2^-1` is 0.5 (the exponent may carry a prefix sign), `2^3^2` is 512, `2*-3` is -6, `--2` is 2.
`%` is Python's float modulo (`-1 % 3` is 2). `/` and `%` by zero are `div_zero`.

A name not followed by `(` is a variable looked up in `variables`; a missing one is `unknown_name`.
A name followed by `(` is a call of `sqrt`, `abs`, `min`, `max` or `round`; any other callee is `unknown_name`.
`sqrt` and `abs` take 1 argument, `min` and `max` take 1 or more, `round` takes 1 or 2 (`round(x, n)` needs integer n).
A wrong count is `arity`. `sqrt` of a negative, a non-integer `round` digits, and a result too large for a float are `domain`.
Calls nest, arguments are full expressions: `max(1, min(5, 2+3))`.
A call may have no arguments, `f()`; it parses, and its count of 0 is then `arity` (unknown callees stay `unknown_name`).

Syntax errors: empty or blank text, a missing operand, a trailing token, an unmatched parenthesis, an unexpected token.
`.pos` is the index where the offending token starts, or `len(text)` when the text ended too soon.
`1 +` is pos 3, `1 2` is pos 2, `(1` is pos 2, `)` is pos 0, `1 $ 2` is pos 2.
Checks run in this order: tokenizing (the first bad character), then parsing (the first bad token), then evaluation.
`variables_used("1/0 + x")` is `["x"]`. A parse error in it raises as for `evaluate`.

## Counting
Finished lines = non-blank, non-comment lines of `calc.py` and `test_calc.py` together.
Time = from the builder's start to the moment both commands pass (the agent's whole run).
Speed = finished lines / hours. Run it 3 times with fresh agents of the tier the fleet builds with; keep the median.
