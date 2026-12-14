"""Acceptance checks for calibration task v1 (CALIBRATION.md). Prints ACCEPT OK and exits 0 when all pass."""
import math
import sys

import calc

BAD = []


def ok(expr, want, **names):
    try:
        got = calc.evaluate(expr, names or None)
    except Exception as e:  # noqa: BLE001
        BAD.append("%r raised %r" % (expr, e))
        return
    if not (isinstance(got, float) and math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-12)):
        BAD.append("%r gave %r, want %r" % (expr, got, want))


def fails(expr, code, pos=None, **names):
    try:
        got = calc.evaluate(expr, names or None)
    except calc.CalcError as e:
        if e.code != code or (code == "syntax" and e.pos != pos) or (code != "syntax" and e.pos is not None):
            BAD.append("%r raised code=%r pos=%r, want code=%r pos=%r" % (expr, e.code, e.pos, code, pos))
        return
    except Exception as e:  # noqa: BLE001
        BAD.append("%r raised %r, not CalcError" % (expr, e))
        return
    BAD.append("%r gave %r, want error %r" % (expr, got, code))


for expr, want in [("1", 1), ("1+2", 3), ("2.5*4", 10), ("1e3", 1000), ("4.5E-2", 0.045), ("2e+2", 200), ("10/4", 2.5),
                   ("7%3", 1), ("-1%3", 2), ("5.5%2", 1.5), ("2*3+4", 10), ("2+3*4", 14), ("(2+3)*4", 20),
                   ("10-4-3", 3), ("100/10/5", 2), ("-2^2", -4), ("2^-1", 0.5), ("2^3^2", 512), ("2*-3", -6),
                   ("--2", 2), ("+3", 3), ("-(1+2)", -3), ("  1 +\t2  ", 3), ("((((7))))", 7), ("2^0.5*2^0.5", 2),
                   ("sqrt(16)", 4), ("abs(-3.5)", 3.5), ("min(3,1,2)", 1), ("max(4)", 4), ("round(2.6)", 3),
                   ("round(3.14159, 2)", 3.14), ("round(1234, -2)", 1200), ("max(1, min(5, 2+3))", 5),
                   ("sqrt(abs(-9))+1", 4), ("1e2^0.5", 10), ("-3^2+10", 1), ("2*3%4", 2), ("8/2*4", 16)]:
    ok(expr, want)
ok("x*y+1", 7, x=2, y=3)
ok("2*pi", 6.28, pi=3.14)
ok("max(a, b)", 9, a=9, b=4)
ok("sqrt", 5, sqrt=5)
ok("x", 3.0, x=3)

fails("", "syntax", 0)
fails("   ", "syntax", 3)
fails("1 +", "syntax", 3)
fails("1 2", "syntax", 2)
fails("(1", "syntax", 2)
fails(")", "syntax", 0)
fails("1 $ 2", "syntax", 2)
fails("1 + * 2", "syntax", 4)
fails("(1))", "syntax", 3)
fails("max(1,)", "syntax", 6)
fails("max(,1)", "syntax", 4)
fails("2 .5", "syntax", 2)
fails(".5", "syntax", 0)
fails("1/0 +", "syntax", 5)
fails("1 @ 0/0", "syntax", 2)
fails("1/0", "div_zero")
fails("5%0", "div_zero")
fails("1/(2-2)", "div_zero")
fails("x", "unknown_name")
fails("x+1", "unknown_name", y=1)
fails("foo(1)", "unknown_name")
fails("sqrt(1,2)", "arity")
fails("sqrt()", "arity")
fails("abs(1,2)", "arity")
fails("min()", "arity")
fails("round(1,2,3)", "arity")
fails("sqrt(-1)", "domain")
fails("round(1.5, 0.5)", "domain")
fails("10^1000", "domain")
fails("10^400*0", "domain")

toks = calc.tokenize("max(1, x2) * 3.5e1")
want = [("name", "max", 0), ("op", "(", 3), ("num", "1", 4), ("op", ",", 5), ("name", "x2", 7), ("op", ")", 9),
        ("op", "*", 11), ("num", "3.5e1", 13)]
if [tuple(t) for t in toks] != want:
    BAD.append("tokenize gave %r" % (list(toks),))
if toks and (toks[0].kind, toks[0].text, toks[0].pos) != ("name", "max", 0):
    BAD.append("Token fields kind, text, pos missing")
try:
    calc.tokenize("1 # 2")
    BAD.append("tokenize accepted #")
except calc.CalcError as e:
    if (e.code, e.pos) != ("syntax", 2):
        BAD.append("tokenize # gave %r %r" % (e.code, e.pos))
if not issubclass(calc.CalcError, ValueError):
    BAD.append("CalcError is not a ValueError")

for expr, want in [("1/0 + x", ["x"]), ("b + a * b", ["a", "b"]), ("max(a, sqrt(c))", ["a", "c"]), ("1+2", []),
                   ("sqrt + sqrt(4)", ["sqrt"])]:
    try:
        got = calc.variables_used(expr)
    except Exception as e:  # noqa: BLE001
        BAD.append("variables_used(%r) raised %r" % (expr, e))
        continue
    if got != want:
        BAD.append("variables_used(%r) gave %r, want %r" % (expr, got, want))
try:
    calc.variables_used("1 +")
    BAD.append("variables_used accepted bad syntax")
except calc.CalcError as e:
    if (e.code, e.pos) != ("syntax", 3):
        BAD.append("variables_used('1 +') gave %r %r" % (e.code, e.pos))

if BAD:
    print("\n".join(BAD[:40]))
    print("ACCEPT FAILED: %d" % len(BAD))
    sys.exit(1)
print("ACCEPT OK")
