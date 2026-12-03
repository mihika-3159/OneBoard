import json
import pytest
from apps.api.services.calculation_tools import evaluate, operands_for, render_model_result

def test_exact_decimal_arithmetic_and_request_operands():
    operands = operands_for("Calculate using 0.1 and 0.2", {"revenue":"2400.00","expenses":"900.00"})
    assert evaluate("input_1 + input_2", operands) == "0.3"
    assert evaluate("revenue - expenses", operands) == "1500"
    assert evaluate("(revenue - expenses) / revenue * hundred", operands) == "62.5"

@pytest.mark.parametrize("expression", ["revenue / zero","revenue + missing","revenue + 99","abs(revenue)","revenue.__class__","[revenue]","revenue ** hundred"])
def test_reject_unavailable_unbounded_or_nonarithmetic_expressions(expression):
    with pytest.raises(ValueError):
        evaluate(expression, operands_for("", {"revenue":2400}))

def test_render_computed_value_not_model_value():
    result = render_model_result(json.dumps({"analysis":"Review recorded operating costs.","facts":["revenue"],"calculations":[{"expression":"revenue - expenses"}]}),
                                 operands_for("", {"revenue":2400,"expenses":900}), {"revenue":"Revenue"})
    assert result["facts"] == [{"key":"revenue","label":"Revenue","value":"2400"}]
    assert result["calculations"][0]["value"] == "1500"
    assert result["calculation_source"] == "deterministic_decimal"

@pytest.mark.parametrize("response", [
    {"analysis":"Profit is 9999.","facts":[],"calculations":[]},
    {"analysis":"Review costs.","facts":["missing"],"calculations":[]},
    {"analysis":"Review costs.","facts":[],"calculations":[{"expression":"revenue","value":9999}]},
    {"analysis":"Review costs.","facts":[],"calculations":[{"expression":"missing"}]},
])
def test_reject_untrusted_numeric_results(response):
    with pytest.raises(ValueError):
        render_model_result(json.dumps(response), operands_for("", {"revenue":2400,"missing":None}), {"revenue":"Revenue","missing":"Unavailable"})
