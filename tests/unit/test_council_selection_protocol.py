import json
from apps.api.services.council_evidence import selected_citations,adviser_record,synthesis_record

INV={"evidence:real-id":{"text":"Recorded onboarding took fourteen days.","source":"tenant_evidence"},
     "evidence:other-id":{"text":"A different record about pricing.","source":"tenant_evidence"}}

def output(value):
    return {"simulated":False,"content":json.dumps(value)}

def test_selected_citations_resolve_to_exact_tenant_records():
    ref=selected_citations(["E1"],INV)[0]
    assert ref["id"]=="evidence:real-id"
    assert ref["quote"]==INV[ref["id"]]["text"]
    assert selected_citations(["E3"],INV) is None
    assert selected_citations(["E1","E1"],INV) is None
    assert selected_citations([1],INV) is None

def test_selection_synthesis_requires_links_to_validated_adviser():
    adviser=adviser_record(output({"position":"Investigate the recorded onboarding delay.","evidence":["E1"],"forecast":None}),INV)
    transcript=[{"argument_id":"argument-1","stage":"independent_analysis","adviser":"Strategy Adviser",
                 "content":adviser["position"],**adviser}]
    valid=synthesis_record(output({"argument_ids":["argument-1"],"evidence":["E1"]}),transcript,INV)
    assert valid["status"]=="linked_review"
    assert valid["citations"][0]["id"]=="evidence:real-id"
    assert valid["arguments"][0]["quote"]==adviser["position"]
    assert valid["claim_verification"] is False
    for bad in ({"argument_ids":["argument-1"],"evidence":["E2"]},
                {"argument_ids":["argument-2"],"evidence":["E1"]},
                {"argument_ids":["argument-1"],"evidence":[]}):
        assert synthesis_record(output(bad),transcript,INV)["status"]=="review_required"
    assert adviser_record(output({"position":"Invented link","evidence":["E9"]}),INV) is None
