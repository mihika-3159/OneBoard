import json
import httpx
import pytest
from apps.api.services.hf_space_adapter import HFSpaceAdapter,MODEL,REVISION
from apps.api.services.inference_adapters import ProviderUnavailable,ProviderIdentityUnavailable

@pytest.mark.parametrize("origin",["http://example.hf.space","https://example.hf.space.evil.test","https://user@example.hf.space","https://example.hf.space/path"])
def test_reject_other_destinations(origin):
    with pytest.raises(ValueError):HFSpaceAdapter(origin,"hf_fixture")

@pytest.mark.asyncio
@pytest.mark.parametrize("device",["cuda","cpu"])
async def test_real_completion_envelope_and_no_replay(monkeypatch,device):
    adapter=HFSpaceAdapter("https://fixture.hf.space","hf_fixture")
    seen=[]
    def handler(req):
        seen.append((req.method,req.url.path))
        assert req.headers["Authorization"]=="Bearer hf_fixture"
        if req.method=="POST":return httpx.Response(200,json={"event_id":"fixture-event"})
        result={"model":MODEL,"revision":REVISION,"device":device,"content":"Synthetic result","input_tokens":15,"output_tokens":3,"finish_reason":"stop"}
        return httpx.Response(200,text="event: complete\ndata: "+json.dumps([result])+"\n\n")
    monkeypatch.setattr(adapter,"_client",lambda:httpx.AsyncClient(transport=httpx.MockTransport(handler),headers={"Authorization":"Bearer hf_fixture"}))
    payload={"model":MODEL,"messages":[{"role":"user","content":"Synthetic prompt"}],"options":{"num_predict":64}}
    if device=="cuda":
        res=await adapter.send(None,adapter.origin,"/api/chat",payload,None)
        assert res.json()["message"]["content"]=="Synthetic result" and adapter.verified
    else:
        with pytest.raises(ProviderIdentityUnavailable):await adapter.send(None,adapter.origin,"/api/chat",payload,None)
        assert not adapter.verified
    assert len(seen)==2

@pytest.mark.asyncio
async def test_quota_failure_is_not_inference(monkeypatch):
    adapter=HFSpaceAdapter("https://fixture.hf.space","hf_fixture")
    monkeypatch.setattr(adapter,"_client",lambda:httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(429))))
    res=await adapter.send(None,adapter.origin,"/api/chat",{"model":MODEL,"messages":[],"options":{"num_predict":64}},None)
    assert res.status_code==429 and not adapter.verified

@pytest.mark.asyncio
async def test_rate_limit_cooldown_blocks_replay_and_recovers(monkeypatch):
    from apps.api.services.hf_space_adapter import HFQuotaUnavailable
    import apps.api.services.hf_space_adapter as module
    now=[100.0]
    monkeypatch.setattr(module.time,"monotonic",lambda:now[0])
    adapter=HFSpaceAdapter("https://fixture.hf.space","hf_fixture")
    calls=[]
    def handle(req):
        calls.append(req.method)
        if len(calls)==1:return httpx.Response(429,headers={"Retry-After":"30"})
        if req.method=="POST":return httpx.Response(200,json={"event_id":"test-event"})
        result={"model":MODEL,"revision":REVISION,"device":"cuda","content":"Result",
                "input_tokens":12,"output_tokens":2,"finish_reason":"stop","gpu_generation_seconds":1.25}
        return httpx.Response(200,text="event: complete\ndata: "+json.dumps([result])+"\n\n")
    monkeypatch.setattr(adapter,"_client",lambda:httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    payload={"model":MODEL,"messages":[{"role":"user","content":"Synthetic"}],"options":{"num_predict":64}}
    assert (await adapter.send(None,adapter.origin,"/api/chat",payload,None)).status_code==429
    with pytest.raises(HFQuotaUnavailable):
        await adapter.send(None,adapter.origin,"/api/chat",payload,None)
    assert calls==["POST"]
    now[0]+=31
    assert (await adapter.send(None,adapter.origin,"/api/chat",payload,None)).status_code==200
    usage=adapter.usage()
    assert usage["attempts"]==2 and usage["completed"]==1
    assert usage["gpu_generation_seconds"]==1.25 and usage["measured_calls"]==1

def test_only_pinned_model_can_be_selected():
    from apps.api.services.hf_space_adapter import BENCHMARK_MODEL,BENCHMARK_REVISION
    with pytest.raises(ValueError):
        HFSpaceAdapter("https://fixture.hf.space","hf_fixture",expected_model="hf:unapproved")
    adapter=HFSpaceAdapter("https://fixture.hf.space","hf_fixture",expected_model=BENCHMARK_MODEL)
    assert adapter.expected_revision==BENCHMARK_REVISION
    assert HFSpaceAdapter("https://fixture.hf.space","hf_fixture").expected_model==MODEL

@pytest.mark.asyncio
async def test_candidate_cannot_claim_baseline_identity(monkeypatch):
    from apps.api.services.hf_space_adapter import BENCHMARK_MODEL
    adapter=HFSpaceAdapter("https://fixture.hf.space","hf_fixture",expected_model=BENCHMARK_MODEL)
    def handler(req):
        if req.method=="POST":return httpx.Response(200,json={"event_id":"fixture-event"})
        result={"model":MODEL,"revision":REVISION,"device":"cuda","content":"Result","input_tokens":10,"output_tokens":2,"finish_reason":"stop"}
        return httpx.Response(200,text="event: complete\ndata: "+json.dumps([result])+"\n\n")
    monkeypatch.setattr(adapter,"_client",lambda:httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(ProviderIdentityUnavailable):
        await adapter.send(None,adapter.origin,"/api/chat",{"model":BENCHMARK_MODEL,"messages":[],"options":{"num_predict":64}},None)
    assert not adapter.verified

@pytest.mark.asyncio
async def test_benchmark_field_grammar_is_opt_in():
    adapter=HFSpaceAdapter("https://fixture.hf.space","hf_fixture")
    with pytest.raises(ValueError,match="Unapproved benchmark"):
        await adapter.send(None,adapter.origin,"/api/chat",{"model":MODEL,"messages":[],
            "format":"json","benchmark_fields":{"cash":"integer"},"options":{"num_predict":64}},None)
    allowed=HFSpaceAdapter("https://fixture.hf.space","hf_fixture",benchmark_schema_enabled=True)
    with pytest.raises(ValueError,match="Unapproved benchmark"):
        await allowed.send(None,allowed.origin,"/api/chat",{"model":MODEL,"messages":[],
            "format":"json","benchmark_fields":{"cash":"unsupported"},"options":{"num_predict":64}},None)

def test_event_error_classification_does_not_disclose_remote_text():
    from apps.api.services.hf_space_adapter import event_error_reason,HFGenerationRejected
    assert event_error_reason("GPU time quota exceeded: secret payload")=="quota_or_rate_limit"
    assert event_error_reason("CUDA out of memory: private details")=="gpu_out_of_memory"
    assert event_error_reason("Model did not produce a JSON object")=="invalid_structured_output"
    assert event_error_reason("null")=="opaque_event_error"
    assert event_error_reason("secret payload")=="opaque_event_error"
    assert "secret payload" not in str(HFGenerationRejected(event_error_reason("secret payload")))

@pytest.mark.asyncio
@pytest.mark.parametrize("reason,expected",[("gpu_duration_limit","gpu_duration_limit"),
    ("cuda_runtime","cuda_runtime"),("context_limit","context_limit"),("secret arbitrary detail","opaque_event_error")])
async def test_diagnostic_failure_envelope_never_counts_as_generation(monkeypatch,reason,expected):
    from apps.api.services.hf_space_adapter import HFGenerationRejected
    adapter=HFSpaceAdapter("https://fixture.hf.space","hf_fixture")
    seen=[]
    def handler(req):
        seen.append(req.method)
        if req.method=="POST":return httpx.Response(200,json={"event_id":"fixture-event"})
        return httpx.Response(200,text="event: complete\ndata: "+json.dumps([{"diagnostic_error":reason}])+"\n\n")
    monkeypatch.setattr(adapter,"_client",lambda:httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(HFGenerationRejected) as exc:
        await adapter.send(None,adapter.origin,"/api/chat",{"model":MODEL,"messages":[],"options":{"num_predict":64}},None)
    assert exc.value.reason==expected and not adapter.verified and adapter.usage()["completed"]==0
    assert seen==["POST","GET"]

def test_diagnostic_classification_is_allowlisted():
    from apps.api.services.hf_space_adapter import event_error_reason
    assert event_error_reason("GPU allocation failed")=="gpu_allocation"
    assert event_error_reason("Pilot context limit exceeded")=="context_limit"
    assert event_error_reason("Illegal duration requested")=="gpu_duration_limit"
    assert event_error_reason("oneboard_diagnostic:cuda_runtime")=="cuda_runtime"
    assert event_error_reason("oneboard_diagnostic:private_data")=="opaque_event_error"


def test_quota_exception_has_stable_nonsecret_category():
    from apps.api.services.hf_space_adapter import HFQuotaUnavailable
    assert HFQuotaUnavailable("HF quota unavailable").reason == "quota_or_rate_limit"
