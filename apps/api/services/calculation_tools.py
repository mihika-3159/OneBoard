"""Bounded, read-only computation for model-selected arithmetic.

The model chooses an expression using supplied named operands. Only this
module evaluates it. Never execute Python code or model-supplied constants.
"""
import ast
import re
from decimal import Decimal, DecimalException, localcontext

LIMIT = Decimal("1e24")
MAX_OPERANDS = 40
CONSTANTS = {"zero": Decimal(0), "one": Decimal(1), "hundred": Decimal(100)}
NUMBER = re.compile(r"(?<![\w.])[-+]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?(?![\w.])")


def bounded(value):
    value = Decimal(str(value))
    if not value.is_finite() or abs(value) > LIMIT or (value and value.adjusted() < -100):
        raise ValueError("Nonfinite or excessive arithmetic value")
    return value


def operands_for(command, facts):
    """Explicit request literals plus server-derived, nonmissing facts."""
    result = dict(CONSTANTS)
    for key, value in facts.items():
        if value is not None:
            result[key] = bounded(value)
    for i, match in enumerate(NUMBER.finditer(command), 1):
        if len(result) >= MAX_OPERANDS:
            break
        if len(match.group()) > 32:
            continue
        try:
            result[f"input_{i}"] = bounded(match.group().replace(",", ""))
        except (ValueError, DecimalException):
            continue
    return result


def evaluate(expression, operands):
    if not isinstance(expression, str) or not 1 <= len(expression) <= 240:
        raise ValueError("Invalid calculation expression")
    try:
        tree = ast.parse(expression, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 48:
            raise ValueError("Calculation too complex")

        def visit(node):
            if isinstance(node, ast.Name) and node.id in operands:
                return bounded(operands[node.id])
            if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
                value = visit(node.operand)
                return value if isinstance(node.op, ast.UAdd) else -value
            if isinstance(node, ast.BinOp):
                a, b = visit(node.left), visit(node.right)
                if isinstance(node.op, ast.Add):
                    return bounded(a + b)
                if isinstance(node.op, ast.Sub):
                    return bounded(a - b)
                if isinstance(node.op, ast.Mult):
                    return bounded(a * b)
                if isinstance(node.op, ast.Div):
                    return bounded(a / b)
                if isinstance(node.op, ast.Pow) and b == b.to_integral_value() and abs(b) <= 12:
                    return bounded(a ** int(b))
            raise ValueError("Only named operands and bounded arithmetic are allowed")

        with localcontext() as ctx:
            ctx.prec = 34
            value = visit(tree.body)
            # Render decimal arithmetic without exponential notation.
            return format(value.normalize(), "f") if value else "0"
    except (SyntaxError, DecimalException, OverflowError, RecursionError) as exc:
        raise ValueError("Calculation unavailable") from exc


def render_model_result(raw, operands, fact_labels):
    """Never accept a calculated result from the model itself.

    Free text is an unverified qualitative interpretation. Numeric results
    appear only in server-generated fields, with their exact operand mapping.
    """
    import json
    try:
        obj = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid model response") from exc
    if not isinstance(obj, dict) or set(obj) != {"analysis", "facts", "calculations"}:
        raise ValueError("Invalid inference result schema")
    analysis = obj["analysis"]
    if not isinstance(analysis, str) or not analysis.strip() or len(analysis) > 4000:
        raise ValueError("Missing qualitative model interpretation")
    # Numbers belong in the tool output, not the model-authored prose.
    if any(ch.isnumeric() for ch in analysis):
        raise ValueError("Numerical prose must use calculated facts instead")
    selected = obj["facts"]
    plans = obj["calculations"]
    if (not isinstance(selected, list) or len(selected) > 12
            or any(not isinstance(key, str) or key not in fact_labels or key not in operands for key in selected)
            or len(set(selected)) != len(selected)
            or not isinstance(plans, list) or len(plans) > 5):
        raise ValueError("Invalid numerical tool request")
    facts = [{"key": key, "label": fact_labels[key], "value": str(operands[key])} for key in selected]
    results = []
    for plan in plans:
        if not isinstance(plan, dict) or set(plan) != {"expression"}:
            raise ValueError("Model may propose an expression, never a result")
        expr = plan["expression"]
        value = evaluate(expr, operands)
        used = sorted({n.id for n in ast.walk(ast.parse(expr, mode="eval")) if isinstance(n, ast.Name)})
        results.append({"expression": expr, "operands": {k: str(operands[k]) for k in used}, "value": value})
    return {"analysis": analysis.strip(), "facts": facts, "calculations": results,
            "calculation_source": "deterministic_decimal", "interpretation_verified": False}
