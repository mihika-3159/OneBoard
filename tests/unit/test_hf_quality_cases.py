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
