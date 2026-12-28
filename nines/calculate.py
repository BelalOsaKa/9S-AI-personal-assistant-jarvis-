"""A calculator for the AI: sums, dates and counting, worked out by code and not guessed.

The AI writes a few lines in the style of Python. They are never given to Python itself: this file walks through
them and only knows numbers, dates, lists and the functions below. There are no files, no internet and no programs in
here, and it stops by itself when something gets too long or too big.
"""

from __future__ import annotations

import ast
import calendar
import math
import operator
import re
import statistics
import time
from datetime import date, datetime, timedelta
from fractions import Fraction
from itertools import combinations, permutations, product

SECONDS = 3.0
STEPS = 3_000_000
ITEMS = 1_000_000  # in one list
BITS = 20_000  # of a whole number
LETTERS = 3000  # of the answer


class CalcError(Exception):
    pass


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Function:
    """A function that the AI wrote itself."""

    def __init__(self, names: list[str], body, scope: dict):
        self.names, self.body, self.scope = names, body, scope


class _Return(Exception):
    def __init__(self, value):
        self.value = value


_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.BitAnd: operator.and_, ast.BitOr: operator.or_,
           ast.BitXor: operator.xor}
_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
            ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
            ast.Is: operator.is_, ast.IsNot: operator.is_not}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_, ast.Invert: operator.invert}

_NUMBER = (int, float, Fraction, complex)
_PLAIN = (int, float, Fraction, complex, str, bool, type(None), date, datetime, timedelta)


def _small(n, most: int, what: str) -> int:
    if not isinstance(n, int) or abs(n) > most:
        raise CalcError(f"{what} only works up to {most}")
    return n


def _factorial(n):
    return math.factorial(_small(n, 1500, "factorial"))


def _comb(n, k):
    return math.comb(_small(n, 5000, "comb"), _small(k, 5000, "comb"))


def _perm(n, k=None):
    return math.perm(_small(n, 1500, "perm"), None if k is None else _small(k, 1500, "perm"))


def _is_prime(n) -> bool:
    _small(n, 10**12, "is_prime")
    return n > 1 and all(n % i for i in range(2, math.isqrt(n) + 1))


def _round(x, digits=None):
    return round(x) if digits is None else round(x, _small(digits, 100, "round"))


def _date_text(d, form: str) -> str:
    if not isinstance(form, str) or len(form) > 60 or re.search(r"%[^aAbBdmYyHIMSpjUwuVG%-]", form):
        raise CalcError("that date format isn't supported")
    return d.strftime(form.replace("%-", "%"))


_MATH = {n: getattr(math, n) for n in (
    "sqrt", "isqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh", "log", "log2", "log10", "exp",
    "floor", "ceil", "trunc", "fabs", "hypot", "degrees", "radians", "gcd", "cbrt", "isclose", "pi", "e", "inf", "tau")} | {
    "factorial": _factorial, "comb": _comb, "perm": _perm, "pow": lambda a, b: _power(a, b)}
_MODULES = {
    "math": _MATH,
    "datetime": {"date": date, "datetime": datetime, "timedelta": timedelta},
    "statistics": {n: getattr(statistics, n) for n in ("mean", "median", "mode", "stdev", "pstdev", "variance", "pvariance")},
    "calendar": {"isleap": calendar.isleap, "monthrange": calendar.monthrange, "leapdays": calendar.leapdays},
    "itertools": {"combinations": combinations, "permutations": permutations, "product": product},
    "fractions": {"Fraction": Fraction},
}
# What takes a list. The list is measured before the function gets it.
_LISTS = {"sum": sum, "min": min, "max": max, "len": len, "sorted": sorted, "list": list, "set": set, "tuple": tuple, "any": any,
          "all": all, "enumerate": enumerate, "zip": zip, "reversed": lambda x: list(reversed(list(x))), "prod": math.prod,
          "lcm": math.lcm, "fsum": math.fsum, "combinations": combinations, "permutations": permutations, "product": product,
          "dict": dict, **_MODULES["statistics"]}
_SIMPLE = {**_MATH, "abs": abs, "round": _round, "int": int, "float": float, "bool": bool, "divmod": divmod, "pow": lambda *a: _power(*a),
           "is_prime": _is_prime, "date": date, "datetime": datetime, "timedelta": timedelta, "Fraction": Fraction, "str": str,
           "range": range, **_MODULES["calendar"]}
_ALLOWED = {id(f) for f in [*_LISTS.values(), *_SIMPLE.values(), *(v for m in _MODULES.values() for v in m.values())] if callable(f)}
_MEASURED = {id(f) for f in _LISTS.values()}

# What may follow a dot, for each kind of value.
_ATTRIBUTES = {
    date: {"year", "month", "day", "weekday", "isoweekday", "isocalendar", "isoformat", "strftime", "replace", "toordinal"},
    datetime: {"year", "month", "day", "hour", "minute", "second", "weekday", "isoweekday", "isocalendar", "isoformat", "strftime",
               "replace", "date", "toordinal"},
    timedelta: {"days", "seconds", "total_seconds"},
    list: {"append", "count", "index", "sort", "pop"}, tuple: {"count", "index"}, set: {"add"},
    dict: {"items", "keys", "values", "get"},
    str: {"count", "upper", "lower", "split", "strip", "startswith", "endswith", "isdigit"},
    Fraction: {"numerator", "denominator"}, complex: {"real", "imag"}, float: {"is_integer"},
}
_STATIC = {date: {"fromisoformat", "today", "fromordinal"}, datetime: {"fromisoformat", "strptime", "now", "today"}}


def _power(a, b, m=None):
    if m is not None:
        return pow(a, b, m)
    if isinstance(a, int) and isinstance(b, int) and b > 0 and a.bit_length() * b > BITS:
        raise CalcError("that number is too big")
    return a ** b


class _Walker:
    def __init__(self, today: datetime):
        self.today, self.steps, self.end = today, 0, time.monotonic() + SECONDS
        self.printed: list[str] = []
        self.depth = 0

    def tick(self, n: int = 1, look: bool = False) -> None:
        self.steps += n
        if self.steps > STEPS or ((look or self.steps & 255 < n) and time.monotonic() > self.end):
            raise CalcError("that takes too long: find a shorter way")

    def check(self, value):
        if isinstance(value, int) and value.bit_length() > BITS:
            raise CalcError("that number is too big")
        if isinstance(value, (str, list, tuple, set, dict)) and len(value) > ITEMS:
            raise CalcError("that list is too long")
        return value

    def weigh(self, value) -> None:
        """Lists in lists can be small in memory and endless to compare, so everything in them is counted first."""
        if isinstance(value, (list, tuple, set, dict)):
            self.tick(len(value) // 8 + 1)
            for item in value.values() if isinstance(value, dict) else value:
                if isinstance(item, (list, tuple, set, dict)):
                    self.weigh(item)

    def listed(self, value) -> list:
        """Everything in it, counted on the way, so nothing endless gets through."""
        if isinstance(value, (str, list, tuple, set, dict, range)):
            if len(value) > ITEMS:
                raise CalcError("that list is too long")
            self.tick(len(value) // 8 + 1)
            return value
        if not hasattr(value, "__next__") and not type(value).__name__.startswith("dict_"):
            raise CalcError("that isn't a list")
        out = []
        for item in value:
            self.tick()
            out.append(item)
            if len(out) > ITEMS:
                raise CalcError("that list is too long")
        return out

    # ---- values ----
    def value(self, node, scope: dict):
        self.tick()
        kind = type(node).__name__
        method = getattr(self, "on_" + kind, None)
        if method is None:
            raise CalcError(f"“{kind}” isn't supported here: use numbers, dates, lists and simple loops")
        return method(node, scope)

    def on_Constant(self, node, scope):
        if not isinstance(node.value, _PLAIN):
            raise CalcError("only numbers and text")
        return self.check(node.value)

    def on_Name(self, node, scope):
        if node.id in scope:
            return scope[node.id]
        for known in (_LISTS, _SIMPLE, _MODULES):
            if node.id in known:
                return known[node.id]
        raise CalcError(f"there is no “{node.id}” here")

    def on_BinOp(self, node, scope):
        a, b = self.value(node.left, scope), self.value(node.right, scope)
        if isinstance(node.op, ast.Pow):
            return self.check(_power(a, b))
        if type(node.op) not in _BINARY:
            raise CalcError("that sign isn't supported")
        if isinstance(node.op, ast.Mult):
            for many, times in ((a, b), (b, a)):
                if isinstance(many, (str, list, tuple)) and isinstance(times, int) and len(many) * times > 100_000:
                    raise CalcError("that list is too long")
        if isinstance(node.op, ast.Mod) and isinstance(a, str):
            raise CalcError("% only works with numbers")
        return self.check(_BINARY[type(node.op)](a, b))

    def on_UnaryOp(self, node, scope):
        return _UNARY[type(node.op)](self.value(node.operand, scope))

    def on_BoolOp(self, node, scope):
        wants = isinstance(node.op, ast.Or)
        for part in node.values:
            value = self.value(part, scope)
            if bool(value) == wants:
                return value
        return value

    def on_Compare(self, node, scope):
        left = self.value(node.left, scope)
        for op, right in zip(node.ops, node.comparators):
            right = self.value(right, scope)
            if isinstance(op, (ast.In, ast.NotIn)):
                right = self.listed(right)
            self.weigh(left)
            self.weigh(right)
            if not _COMPARE[type(op)](left, right):
                return False
            left = right
        return True

    def on_IfExp(self, node, scope):
        return self.value(node.body if self.value(node.test, scope) else node.orelse, scope)

    def _items(self, nodes, scope) -> list:
        out = []
        for n in nodes:
            out += self.listed(self.value(n.value, scope)) if isinstance(n, ast.Starred) else [self.value(n, scope)]
        return out

    def on_List(self, node, scope):
        return self._items(node.elts, scope)

    def on_Tuple(self, node, scope):
        return tuple(self._items(node.elts, scope))

    def on_Set(self, node, scope):
        return self._set(self._items(node.elts, scope))

    def _set(self, items: list) -> set:
        self.weigh(items)
        return set(items)

    def on_Dict(self, node, scope):
        if None in node.keys:
            raise CalcError("“**” isn't supported here")
        return self._dict([(self.value(k, scope), self.value(v, scope)) for k, v in zip(node.keys, node.values)])

    def _dict(self, pairs: list) -> dict:
        self.weigh(pairs)
        return dict(pairs)

    def on_Subscript(self, node, scope):
        if isinstance(node.slice, ast.Slice):
            at = slice(*(None if p is None else self.value(p, scope) for p in (node.slice.lower, node.slice.upper, node.slice.step)))
        else:
            at = self.value(node.slice, scope)
        held = self.value(node.value, scope)
        if not isinstance(held, (list, tuple, dict, str, range)):
            raise CalcError("that isn't a list")
        return held[at]

    def on_JoinedStr(self, node, scope):
        return "".join(self.value(p, scope) if isinstance(p, ast.FormattedValue) else str(p.value) for p in node.values)

    def on_FormattedValue(self, node, scope):
        value, form = self.value(node.value, scope), self.value(node.format_spec, scope) if node.format_spec else ""
        if isinstance(value, (date, datetime)) and form:
            return _date_text(value, form)
        if not re.fullmatch(r",?(?:\.\d{1,2})?[fdg%]?", form):
            raise CalcError("that number format isn't supported")
        return format(value, form) if form else self._text(value)

    def _loop(self, generators, scope, make):
        if not generators:
            yield make(scope)
            return
        first, rest = generators[0], generators[1:]
        for item in self._each(self.value(first.iter, scope)):
            inner = dict(scope)
            self._give(first.target, item, inner)
            if all(self.value(test, inner) for test in first.ifs):
                yield from self._loop(rest, inner, make)

    def _each(self, value):
        """One after the other, so a long range can stop early."""
        if isinstance(value, range) or hasattr(value, "__next__"):
            for item in value:
                self.tick()
                yield item
        else:
            yield from list(self.listed(value))

    def on_ListComp(self, node, scope):
        return self.listed(self._loop(node.generators, scope, lambda s: self.value(node.elt, s)))

    def on_GeneratorExp(self, node, scope):
        return self._loop(node.generators, scope, lambda s: self.value(node.elt, s))

    def on_SetComp(self, node, scope):
        return self._set(self.on_ListComp(node, scope))

    def on_DictComp(self, node, scope):
        return self._dict(self.listed(self._loop(node.generators, scope, lambda s: (self.value(node.key, s), self.value(node.value, s)))))

    def on_Lambda(self, node, scope):
        return self._function(node.args, node.body, scope)

    def on_Attribute(self, node, scope):
        held, name = self.value(node.value, scope), node.attr
        if isinstance(held, dict) and any(held is m for m in _MODULES.values()):
            if name in held:
                return held[name]
        elif isinstance(held, type):
            if held is datetime and name in _MODULES["datetime"]:  # datetime.date(...) without the import
                return _MODULES["datetime"][name]
            if held in (date, datetime) and name in _STATIC[held]:
                return ("static", held, name)
        elif name in _ATTRIBUTES.get(type(held), ()):
            found = getattr(held, name)
            return ("method", held, name) if callable(found) else found
        raise CalcError(f"“.{name}” isn't supported here")

    # ---- calls ----
    def on_Call(self, node, scope):
        if isinstance(node.func, ast.Name) and node.func.id == "print" and "print" not in scope:
            self.printed.append(" ".join(self._text(self.value(a, scope)) for a in node.args))
            if sum(map(len, self.printed)) > LETTERS:
                raise CalcError("that prints too much")
            return None
        args = self._items(node.args, scope)
        if isinstance(node.func, ast.Name) and node.func.id == "next" and "next" not in scope and args and hasattr(args[0], "__next__"):
            return next(args[0], *args[1:2])
        fn = self.value(node.func, scope)
        named = {}
        for k in node.keywords:
            if k.arg is None:
                raise CalcError("“**” isn't supported here")
            named[k.arg] = self.value(k.value, scope)
        return self.check(self.call(fn, args, named))

    def call(self, fn, args: list, named: dict):
        self.tick(look=True)
        for value in (*args, *named.values()):
            self.weigh(value)
        if isinstance(fn, _Function):
            return self._run_function(fn, args, named)
        if isinstance(named.get("key"), _Function):
            key = named["key"]
            named = {**named, "key": lambda x: self._run_function(key, [x], {})}
        if isinstance(fn, tuple) and len(fn) == 3 and fn[0] in ("method", "static"):
            return self._method(fn[1], fn[2], args, named)
        if not callable(fn) or id(fn) not in _ALLOWED:
            raise CalcError("that can't be called here")
        if id(fn) in _MEASURED:
            if fn in (combinations, permutations, product):  # they can be endless, so they are counted while they run
                return iter(fn(*[self.listed(a) if not isinstance(a, int) else a for a in args], **named))
            args = [self.listed(a) if not isinstance(a, _PLAIN) else a for a in args]
            if fn is sum and len(args) > 1 and isinstance(args[1], (list, tuple)):
                raise CalcError("sum only works with numbers")
            return fn(*args, **named)
        if fn in (int, float, Fraction) and args and isinstance(args[0], str) and len(args[0]) > 1000:
            raise CalcError("that number is too long")
        if fn is str:
            return self._text(args[0]) if args else ""
        return fn(*args, **named)

    def _method(self, held, name: str, args: list, named: dict):
        if name in ("today", "now"):
            return self.today.date() if held is date else self.today
        if name == "strftime":
            return _date_text(held, *args)
        if name in ("sort", "index", "count", "split"):
            self.tick(len(held) // 8 + 1)
        return getattr(held, name)(*args, **named)

    def _function(self, args, body, scope) -> _Function:
        if args.vararg or args.kwarg or args.kwonlyargs or args.defaults:
            raise CalcError("only functions with simple arguments")
        return _Function([a.arg for a in args.args], body, scope)

    def _run_function(self, fn: _Function, args: list, named: dict):
        if len(args) + len(named) != len(fn.names):
            raise CalcError("wrong number of arguments")
        self.depth += 1
        if self.depth > 60:
            raise CalcError("that goes too deep: use a loop")
        scope = {**fn.scope, **dict(zip(fn.names, args)), **named}
        try:
            if not isinstance(fn.body, list):
                return self.value(fn.body, scope)
            try:
                self.run(fn.body, scope)
            except _Return as back:
                return back.value
            return None
        finally:
            self.depth -= 1

    # ---- lines ----
    def _give(self, target, value, scope: dict) -> None:
        if isinstance(target, ast.Name):
            scope[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            values = list(self.listed(value))
            if len(values) != len(target.elts):
                raise CalcError("that doesn't fit")
            for t, v in zip(target.elts, values):
                self._give(t, v, scope)
        elif isinstance(target, ast.Subscript) and not isinstance(target.slice, ast.Slice):
            held = self.value(target.value, scope)
            if not isinstance(held, (list, dict)) or any(held is m for m in _MODULES.values()):
                raise CalcError("that can't be changed")
            key = self.value(target.slice, scope)
            self.weigh(key)
            held[key] = value
        else:
            raise CalcError("that can't be changed")

    def run(self, lines: list, scope: dict):
        """Returns the value of the last line, if it has one."""
        last = None
        for line in lines:
            self.tick()
            last = None
            if isinstance(line, ast.Expr):
                last = self.value(line.value, scope)
            elif isinstance(line, ast.Assign):
                last = self.value(line.value, scope)
                for target in line.targets:
                    self._give(target, last, scope)
            elif isinstance(line, ast.AnnAssign) and line.value:
                last = self.value(line.value, scope)
                self._give(line.target, last, scope)
            elif isinstance(line, ast.AugAssign):
                last = self.on_BinOp(ast.BinOp(line.target, line.op, line.value), scope)
                self._give(line.target, last, scope)
            elif isinstance(line, ast.If):
                last = self.run(line.body if self.value(line.test, scope) else line.orelse, scope)
            elif isinstance(line, (ast.For, ast.While)):
                self._repeat(line, scope)
            elif isinstance(line, ast.FunctionDef) and not line.decorator_list:
                scope[line.name] = self._function(line.args, line.body, scope)
            elif isinstance(line, ast.Return):
                raise _Return(self.value(line.value, scope) if line.value else None)
            elif isinstance(line, ast.Break):
                raise _Break
            elif isinstance(line, ast.Continue):
                raise _Continue
            elif isinstance(line, (ast.Import, ast.ImportFrom)):
                self._import(line, scope)
            elif not isinstance(line, ast.Pass):
                raise CalcError(f"“{type(line).__name__}” isn't supported here: use numbers, dates, lists and simple loops")
        return last

    def _repeat(self, line, scope: dict) -> None:
        def items():
            if isinstance(line, ast.For):
                for item in self._each(self.value(line.iter, scope)):
                    self._give(line.target, item, scope)
                    yield
            else:
                while self.value(line.test, scope):
                    yield
        for _ in items():
            try:
                self.run(line.body, scope)
            except _Continue:
                continue
            except _Break:
                return
        self.run(line.orelse, scope)

    @staticmethod
    def _import(line, scope: dict) -> None:
        """Nothing is loaded: these names are known already."""
        if isinstance(line, ast.Import):
            for a in line.names:
                if a.name not in _MODULES:
                    raise CalcError(f"“{a.name}” isn't available: only {', '.join(_MODULES)}")
                scope[a.asname or a.name] = _MODULES[a.name]
            return
        for a in line.names:
            inside = _MODULES.get(line.module or "", {})
            if a.name == "*":
                scope.update(inside)
            elif a.name not in inside:
                raise CalcError(f"“{a.name}” from “{line.module}” isn't available")
            else:
                scope[a.asname or a.name] = inside[a.name]

    # ---- the answer ----
    def _text(self, value) -> str:
        if isinstance(value, bool) or value is None or isinstance(value, str):
            return str(value)
        if isinstance(value, float):
            return str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.12g}"
        if isinstance(value, datetime):
            return value.strftime("%A %Y-%m-%d %H:%M")
        if isinstance(value, date):
            return value.strftime("%A %Y-%m-%d")
        if isinstance(value, dict):
            return ", ".join(f"{self._text(k)}: {self._text(v)}" for k, v in list(value.items())[:200])
        if isinstance(value, (list, tuple, set, range)) or hasattr(value, "__next__") or type(value).__name__.startswith("dict_"):
            items = list(self.listed(value))
            return "[" + ", ".join(self._text(v) for v in items[:200]) + (f", ... {len(items)} in all" if len(items) > 200 else "") + "]"
        if isinstance(value, (*_NUMBER, timedelta)):
            return str(value)
        raise CalcError("the last line has to be the result")


def calculate(code: str, now: datetime | None = None) -> str:
    """The result in words. |now| is the owner's local time, for today()."""
    code = str(code or "").strip().strip("`").removeprefix("python").strip()
    if not code:
        raise CalcError("write what to work out")
    if len(code) > 4000:
        raise CalcError("that is too long")
    code = code.replace("×", "*").replace("÷", "/").replace("−", "-")
    code = re.sub(r"(\d)\s*%\s*of\s+(?=[\d(])", r"\1/100*", code)
    if "\n" not in code and "**" not in code and "=" not in code:
        code = code.replace("^", "**")  # people mean "to the power of"
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, MemoryError, RecursionError) as exc:
        raise CalcError(f"this can't be read: {getattr(exc, 'msg', exc)}") from exc
    walker = _Walker((now or datetime.now()).replace(tzinfo=None))
    try:
        result = walker.run(tree.body, {})
        lines = walker.printed + ([walker._text(result)] if result is not None or not walker.printed else [])
    except CalcError:
        raise
    except (_Break, _Continue, _Return) as exc:
        raise CalcError("break, continue and return only work inside a loop or a function") from exc
    except RecursionError as exc:
        raise CalcError("that goes too deep") from exc
    except Exception as exc:  # a mistake in the sum, such as dividing by zero
        raise CalcError(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
    text = "\n".join(lines)
    return text if len(text) <= LETTERS else text[:LETTERS] + " ..."
