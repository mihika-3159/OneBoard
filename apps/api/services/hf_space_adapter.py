"""Opt-in synthetic pilot transport. Never logs prompts or credentials."""
import json
import re
from urllib.parse import urlsplit
import httpx
from apps.api.services.inference_adapters import ProviderUnavailable, ProviderIdentityUnavailable

MODEL="hf:Qwen/Qwen2.5-1.5B-Instruct"
REVISION="775b11afaf83e0dc75bd5abaf90133e47b3ec082"
MAX_OUTPUT=768
MAX_BODY=262144

class HFGenerationRejected(ProviderUnavailable):
    """The accepted remote event failed; never replay it automatically."""


class HFSpaceAdapter:
    protocol="huggingface_zerogpu_pilot"
    def __init__(self,origin,token):
        u=urlsplit(origin)
        if (u.scheme!="https" or not u.hostname or not re.fullmatch(r"[a-z0-9-]+\.hf\.space",u.hostname)
                or u.netloc!=u.hostname or u.path not in ("","/") or u.query or u.fragment):
            raise ValueError("HF Space origin must be an exact HTTPS hf.space origin")
        if not isinstance(token,str) or not token.startswith("hf_") or any(ch.isspace() for ch in token):
            raise ValueError("HF Space requires an operator-configured read token")
        self.origin=origin.rstrip("/")
        self._token=token
        self.verified=False

    def _client(self):
        return httpx.AsyncClient(timeout=httpx.Timeout(40,connect=5),follow_redirects=False,trust_env=False,
                                headers={"Authorization":"Bearer "+self._token})

    async def health(self):
        # No GPU allocation or quota-consuming health checks.
        try:
            async with self._client() as client:
                res=await client.get(self.origin+"/config",timeout=3)
                res.raise_for_status()
                ok=isinstance(res.json(),dict)
        except (httpx.HTTPError,ValueError):
            ok=False
        return {"protocol":self.protocol,"status":"connected" if ok else "unavailable",
                "models":[MODEL] if ok and self.verified else [],"gpu_inference_verified":self.verified and ok}

    async def send(self,client,origin,path,payload,emit):
        if path!="/api/chat" or payload.get("model")!=MODEL:
            raise ProviderIdentityUnavailable("HF pilot model mismatch")
        if origin!=self.origin:raise ProviderUnavailable("Unexpected origin")
        options=payload.get("options",{})
        limit=options.get("num_predict",MAX_OUTPUT)
        if type(limit) is not int or not 1<=limit<=4096:raise ValueError("Invalid token limit")
        limit=min(limit,MAX_OUTPUT)
        data=json.dumps({"messages":payload["messages"],"max_new_tokens":limit,
                         "json_mode":payload.get("format")=="json"},ensure_ascii=False)
        if len(data.encode())>32768:raise ProviderUnavailable("Pilot context limit")
        # Never replay an accepted event after a timeout or quota failure.
        try:
            async with self._client() as remote:
                endpoint=origin+"/gradio_api/call/generate"
                res=await remote.post(endpoint,json={"data":[data]})
                if res.status_code!=200:return httpx.Response(res.status_code)
                event=res.json().get("event_id")
                if not isinstance(event,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",event):
                    raise ValueError("Invalid event identity")
                async with remote.stream("GET",endpoint+"/"+event) as stream:
                    if stream.status_code!=200:return httpx.Response(stream.status_code)
                    kind=None
                    async for line in stream.aiter_lines():
                        if len(line)>MAX_BODY:raise ValueError("Oversized response")
                        if line.startswith("event:"):kind=line[6:].strip()
                        elif line.startswith("data:") and kind=="error":
                            raise HFGenerationRejected("HF inference event rejected")
                        elif line.startswith("data:") and kind=="complete":
                            values=json.loads(line[5:].strip())
                            if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],dict):
                                raise ValueError("Invalid inference envelope")
                            out=values[0]
                            if out.get("model")!=MODEL or out.get("revision")!=REVISION or out.get("device")!="cuda":
                                raise ProviderIdentityUnavailable("Unverified model or GPU")
                            text=out.get("content")
                            inp,gen=out.get("input_tokens"),out.get("output_tokens")
                            finish=out.get("finish_reason")
                            if (not isinstance(text,str) or not text.strip() or len(text)>MAX_BODY
                                or type(inp) is not int or not 1<=inp<=4096
                                or type(gen) is not int or not 1<=gen<=limit or finish not in ("stop","length")):
                                raise ValueError("Invalid model response")
                            if payload.get("format")=="json" and not isinstance(json.loads(text),dict):
                                raise ValueError("Invalid structured response")
                            self.verified=True
                            if emit:await emit(text)
                            return httpx.Response(200,json={"model":MODEL,"message":{"content":text},"done":True,
                                "done_reason":finish,"prompt_eval_count":inp,"eval_count":gen})
        except (httpx.TransportError,ValueError,TypeError,AttributeError) as exc:
            raise ProviderUnavailable("HF pilot request failed") from exc
        raise ProviderUnavailable("HF event ended without a result")
