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
