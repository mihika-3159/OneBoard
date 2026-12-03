"""Opt-in synthetic pilot transport. Never logs prompts or credentials."""
import json
import re
import time
from math import isfinite
from urllib.parse import urlsplit
import httpx
from apps.api.services.inference_adapters import ProviderUnavailable, ProviderIdentityUnavailable

MODEL="hf:Qwen/Qwen2.5-1.5B-Instruct"
REVISION="775b11afaf83e0dc75bd5abaf90133e47b3ec082"
BENCHMARK_MODEL="hf:Qwen/Qwen2.5-7B-Instruct"
BENCHMARK_REVISION="a09a35458c702b33eeacc393d103063234e8bc28"
MODEL_PINS={MODEL:REVISION,BENCHMARK_MODEL:BENCHMARK_REVISION}
MAX_OUTPUT=768
MAX_BODY=262144

class HFQuotaUnavailable(ProviderUnavailable):
    # A stable category for evidence reports; do not infer actual balance.
    reason = "quota_or_rate_limit"


class HFGenerationRejected(ProviderUnavailable):
    """The accepted remote event failed; never replay it automatically."""
    def __init__(self,reason="opaque_event_error"):
        self.reason=reason
        super().__init__("HF inference event rejected: "+reason)


DIAGNOSTIC_REASONS = frozenset({"quota_or_rate_limit","gpu_out_of_memory","invalid_structured_output",
    "provider_timeout","gpu_allocation","gpu_duration_limit","cuda_runtime","context_limit",
    "grammar_or_tokenizer","worker_failure","invalid_request","opaque_event_error"})

def event_error_reason(detail):
    """Only allowlisted classifications, never raw remote messages."""
    detail=detail.lower()
    marked=re.search(r"oneboard_diagnostic:([a-z_]+)",detail)
    if marked and marked.group(1) in DIAGNOSTIC_REASONS:
        return marked.group(1)
    if "illegal duration" in detail or ("duration" in detail and "exceed" in detail and "limit" in detail):
        return "gpu_duration_limit"
    if "quota" in detail or "rate limit" in detail or "gpu time" in detail or "too many requests" in detail:
        return "quota_or_rate_limit"
    if "out of memory" in detail:
        return "gpu_out_of_memory"
    if "json object" in detail or "structured" in detail or "empty completion" in detail:
        return "invalid_structured_output"
    if "context limit" in detail or "context length" in detail:
        return "context_limit"
    if "no real gpu" in detail or re.search(r"gpu.*(?:allocat|unavailable|not available|busy)",detail):
        return "gpu_allocation"
    if "cuda error" in detail or "cuda driver" in detail or "cuda initialization" in detail or "illegal memory" in detail:
        return "cuda_runtime"
    if "lmformatenforcer" in detail or "prefix_allowed_tokens" in detail or "tokenizer" in detail:
        return "grammar_or_tokenizer"
    if "broken pipe" in detail or re.search(r"worker.*(?:died|crash|fail)|process.*(?:killed|terminated)",detail):
        return "worker_failure"
    if "invalid or oversized generation request" in detail:
        return "invalid_request"
    if "timeout" in detail or "timed out" in detail:
        return "provider_timeout"
    return "opaque_event_error"


class HFSpaceAdapter:
    protocol="huggingface_zerogpu_pilot"
    def __init__(self,origin,token,*,expected_model=MODEL,benchmark_schema_enabled=False):
        if expected_model not in MODEL_PINS:
            raise ValueError("Unapproved HF model")
        self.benchmark_schema_enabled=benchmark_schema_enabled
        self.expected_model=expected_model
        self.expected_revision=MODEL_PINS[expected_model]
        u=urlsplit(origin)
        if (u.scheme!="https" or not u.hostname or not re.fullmatch(r"[a-z0-9-]+\.hf\.space",u.hostname)
                or u.netloc!=u.hostname or u.path not in ("","/") or u.query or u.fragment):
            raise ValueError("HF Space origin must be an exact HTTPS hf.space origin")
        if not isinstance(token,str) or not token.startswith("hf_") or any(ch.isspace() for ch in token):
            raise ValueError("HF Space requires an operator-configured read token")
        self.origin=origin.rstrip("/")
        self._token=token
        self.verified=False
        self._cooldown_until=0.0
        self._attempts=0
        self._completed=0
        self._input_tokens=0
        self._output_tokens=0
        self._gpu_seconds=0.0
        self._measured_calls=0

    def usage(self):
        return {"attempts":self._attempts,"completed":self._completed,"input_tokens":self._input_tokens,
                "output_tokens":self._output_tokens,"gpu_generation_seconds":round(self._gpu_seconds,3),
                "measured_calls":self._measured_calls,"cooldown_seconds":max(0,round(self._cooldown_until-time.monotonic()))}

    def _cooldown(self,retry_after=None):
        try: seconds=int(retry_after or 60)
        except (ValueError,TypeError): seconds=60
        self._cooldown_until=max(self._cooldown_until,time.monotonic()+max(15,min(seconds,86400)))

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
                "models":[self.expected_model] if ok and self.verified and time.monotonic()>=self._cooldown_until else [],
                "gpu_inference_verified":self.verified and ok,"usage_scope":"this_process_only","usage":self.usage()}

    async def send(self,client,origin,path,payload,emit):
        if path!="/api/chat" or payload.get("model")!=self.expected_model:
            raise ProviderIdentityUnavailable("HF pilot model mismatch")
        if origin!=self.origin:raise ProviderUnavailable("Unexpected origin")
        options=payload.get("options",{})
        limit=options.get("num_predict",MAX_OUTPUT)
        if type(limit) is not int or not 1<=limit<=4096:raise ValueError("Invalid token limit")
        limit=min(limit,MAX_OUTPUT)
        request={"messages":payload["messages"],"max_new_tokens":limit,
                 "json_mode":payload.get("format")=="json"}
        if "benchmark_fields" in payload:
            fields=payload["benchmark_fields"]
            if (not self.benchmark_schema_enabled or not request["json_mode"]
                    or not isinstance(fields,dict) or not 1<=len(fields)<=8
                    or any(not isinstance(key,str) or not re.fullmatch(r"[a-z_]{1,40}",key)
                           or kind not in ("integer","boolean","number_or_null","string","string_array")
                           for key,kind in fields.items())):
                raise ValueError("Unapproved benchmark output fields")
            request["benchmark_fields"]=fields
        data=json.dumps(request,ensure_ascii=False)
        if len(data.encode())>32768:raise ProviderUnavailable("Pilot context limit")
        if time.monotonic()<self._cooldown_until:
            raise HFQuotaUnavailable("HF provider cooling down")
        self._attempts+=1
        # Never replay an accepted event after a timeout or quota failure.
        try:
            async with self._client() as remote:
                endpoint=origin+"/gradio_api/call/generate"
                res=await remote.post(endpoint,json={"data":[data]})
                if res.status_code==429:self._cooldown(res.headers.get('Retry-After'))
                if res.status_code!=200:return httpx.Response(res.status_code)
                event=res.json().get("event_id")
                if not isinstance(event,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",event):
                    raise ValueError("Invalid event identity")
                async with remote.stream("GET",endpoint+"/"+event) as stream:
                    if stream.status_code==429:self._cooldown(stream.headers.get('Retry-After'))
                    if stream.status_code!=200:return httpx.Response(stream.status_code)
                    kind=None
                    async for line in stream.aiter_lines():
                        if len(line)>MAX_BODY:raise ValueError("Oversized response")
                        if line.startswith("event:"):kind=line[6:].strip()
                        elif line.startswith("data:") and kind=="error":
                            # Gradio may report quota errors inside SSE rather than
                            # HTTP 429. Inspect only for classification; never log it.
                            reason=event_error_reason(line[5:])
                            if reason=="quota_or_rate_limit":
                                self._cooldown()
                                raise HFQuotaUnavailable("HF quota unavailable")
                            raise HFGenerationRejected(reason)
                        elif line.startswith("data:") and kind=="complete":
                            values=json.loads(line[5:].strip())
                            if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],dict):
                                raise ValueError("Invalid inference envelope")
                            out=values[0]
                            # Temporary private diagnostic deployments can return
                            # a typed failure instead of an opaque Gradio event.
                            # Never count the envelope as generation or replay it.
                            if set(out)=={"diagnostic_error"}:
                                reason=out["diagnostic_error"]
                                if not isinstance(reason,str) or reason not in DIAGNOSTIC_REASONS:
                                    reason="opaque_event_error"
                                if reason=="quota_or_rate_limit":
                                    self._cooldown()
                                    raise HFQuotaUnavailable("HF quota unavailable")
                                raise HFGenerationRejected(reason)
                            if out.get("model")!=self.expected_model or out.get("revision")!=self.expected_revision or out.get("device")!="cuda":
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
                            self._completed+=1
                            self._input_tokens+=inp
                            self._output_tokens+=gen
                            gpu=out.get('gpu_generation_seconds')
                            if type(gpu) in (int,float) and isfinite(gpu) and 0<gpu<=120:
                                self._gpu_seconds+=gpu
                                self._measured_calls+=1
                            else:gpu=None
                            if emit:await emit(text)
                            return httpx.Response(200,json={"model":self.expected_model,"message":{"content":text},"done":True,
                                "done_reason":finish,"prompt_eval_count":inp,"eval_count":gen,"gpu_generation_seconds":gpu})
        except (httpx.TransportError,ValueError,TypeError,AttributeError) as exc:
            raise ProviderUnavailable("HF pilot request failed") from exc
        raise ProviderUnavailable("HF event ended without a result")
