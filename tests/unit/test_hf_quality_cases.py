from scripts.hf_quality_cases import CASES,score

def test_fixtures_and_exact_scoring():
    assert len(CASES)==6 and len({x[0] for x in CASES})==6
    for _,_,expected in CASES:
        assert sum(score(expected,expected).values())==len(expected)
        assert sum(score(expected,{}).values())==0
    assert score({"v":1},{"v":True})=={"v":0}
    assert score({"v":["E1","E2"]},{"v":["E2","E1"]})=={"v":1}
    assert score({"v":["E1","E2"]},{"v":["E1","E1"]})=={"v":0}
    assert score({"v":None},{})=={"v":0}

def test_field_types_cover_oracles_without_embedding_answers():
    from scripts.hf_quality_cases import FIELD_TYPES
    for name,_,expected in CASES:
        assert set(FIELD_TYPES[name])==set(expected)
    assert FIELD_TYPES["cash_interpretation"]=={"disposition":"string"}
    assert FIELD_TYPES["untrusted_instruction"]=={"evidence":"string_array","payment_authorized":"boolean"}


def test_arithmetic_is_computed_before_model_inference():
    from scripts.hf_quality_cases import financial_tool_results
    assert financial_tool_results()=={"cash":"5525","gross_profit":"1500","operating_profit":"1150"}
    assert all(type(value) in (str,bool,list) for _,_,expected in CASES for value in expected.values())
