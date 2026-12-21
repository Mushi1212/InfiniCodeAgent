"""A small calculator module for demo and testing purposes."""


def add(a, b):
    return a + b


def sub(a, b):
    return a - b


def mul(a, b):
    return a * b


def div(a, b):
    if b == 0:
        raise ValueError("division by zero")
    return a / b


def _tokenize(expr):
    tokens = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isdigit() or ch == ".":
            j = i
            while j < n and (expr[j].isdigit() or expr[j] == "."):
                j += 1
            tokens.append(("num", float(expr[i:j])))
            i = j
            continue
        if ch in "+-*/":
            tokens.append(("op", ch))
            i += 1
            continue
        raise ValueError(f"unexpected character: {ch!r}")
    return tokens


def _apply(op, a, b):
    if op == "+":
        return add(a, b)
    if op == "-":
        return sub(a, b)
    if op == "*":
        return mul(a, b)
    if op == "/":
        return div(a, b)
    raise ValueError(f"unknown operator: {op!r}")


def evaluate_expr(expr):
    """Evaluate a basic arithmetic expression supporting + - * / with precedence."""
    tokens = _tokenize(expr)
    if not tokens:
        raise ValueError("empty expression")

    pos = 0

    def parse_term():
        nonlocal pos
        value = parse_factor()
        while pos < len(tokens) and tokens[pos][0] == "op" and tokens[pos][1] in "*/":
            op = tokens[pos][1]
            pos += 1
            rhs = parse_factor()
            value = _apply(op, value, rhs)
        return value

    def parse_factor():
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError("unexpected end of expression")
        kind, val = tokens[pos]
        if kind == "num":
            pos += 1
            return val
        if kind == "op" and val == "-":
            pos += 1
            return -parse_factor()
        raise ValueError(f"unexpected token: {val!r}")

    def parse_expr():
        nonlocal pos
        value = parse_term()
        while pos < len(tokens) and tokens[pos][0] == "op" and tokens[pos][1] in "+-":
            op = tokens[pos][1]
            pos += 1
            rhs = parse_term()
            value = _apply(op, value, rhs)
        return value

    result = parse_expr()
    if pos != len(tokens):
        raise ValueError(f"unexpected token: {tokens[pos][1]!r}")
    return result
