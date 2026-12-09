"""Standalone free-notebook GPU acceptance. No Space calls, secrets, tunnels or paid resources.
Transport only is replaced; real pinned checkpoint generation and application
validation stay in use. Internal HF protocol names describe the exercised
adapter contract, NOT the hosting provider. No production configuration changes.
"""
import argparse
import asyncio
import gc
import hashlib
import json
import os
import threading
import tempfile
from pathlib import Path
from uuid import uuid4

ORIGIN="https://oneboard-notebook-validation.hf.space"
TOKEN="hf_synthetic_not_a_real_token"
OUT=Path("external-batch-s-evidence")
os.environ["HF_HUB_DISABLE_TELEMETRY"]="1"
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"]="1"

def digest_file(path,algorithm="sha256",prefix=b""):
    h=hashlib.new(algorithm)
    h.update(prefix)
    with Path(path).open("rb") as stream:
        for block in iter(lambda:stream.read(8*1024*1024),b""):
            h.update(block)
    return h.hexdigest()

def verified_snapshot(model_id,revision):
    from huggingface_hub import HfApi,snapshot_download
    info=HfApi(token=False).model_info(model_id,revision=revision,files_metadata=True,token=False)
    if info.sha!=revision:
        raise RuntimeError("Checkpoint revision mismatch")
    selected=[f for f in info.siblings if f.rfilename.endswith((".safetensors",".json",".txt"))]
    if not any(f.rfilename.endswith(".safetensors") for f in selected):
        raise RuntimeError("No original safetensors weights")
    root=Path(snapshot_download(model_id,revision=revision,allow_patterns=[f.rfilename for f in selected],token=False))
    hashes={}
    for f in selected:
        p=root/f.rfilename
        if not p.is_file() or f.size is None or p.stat().st_size!=f.size:
            raise RuntimeError("Missing or incorrect file: "+f.rfilename)
        lfs=f.lfs
        if lfs:
            expected=lfs.sha256
            actual=digest_file(p)
        else:
            expected=f.blob_id
            actual=digest_file(p,"sha1",("blob "+str(f.size)+"\0").encode())
        if not expected or actual!=expected:
            raise RuntimeError("Checkpoint file hash mismatch: "+f.rfilename)
        hashes[f.rfilename]={"verified_repository_hash":actual,"sha256":digest_file(p) if not lfs else actual}
    return root,hashes

class GPUWorker:
    def __init__(self,model):
        import torch
        import transformers
        from types import SimpleNamespace
        from scripts.benchmark_hf_models import benchmark_source
        from apps.api.services.hf_space_adapter import MODEL_PINS
        if not torch.cuda.is_available():
            raise RuntimeError("Real CUDA GPU required; select a free GPU accelerator")
        self.model=model
        self.lock=threading.Lock()
        self.pending_lock=threading.Lock()
        self.pending={}
        self.revision=MODEL_PINS[model]
        gpus=[]
        max_memory={}
        for i in range(torch.cuda.device_count()):
            with torch.cuda.device(i):
                props=torch.cuda.get_device_properties(i)
                free,total=torch.cuda.mem_get_info()
                if not torch.cuda.is_bf16_supported():
                    raise RuntimeError("BF16 tensor operations unavailable; do not convert or quantize")
                gpus.append({"name":props.name,"total_bytes":total,"free_bytes":free,
                             "native_bf16":props.major>=8})
                max_memory[i]=int(free*0.85)
        if model.endswith("7B-Instruct") and sum(max_memory.values())<17*1024**3:
            raise RuntimeError("Insufficient GPU memory for original BF16 checkpoint; use dual T4 or a larger GPU")
        snapshot,hashes=verified_snapshot(model.removeprefix("hf:"),self.revision)
        source=benchmark_source(model)
        # Reuse the actual validate() and generate() implementation verbatim,
        # except placement/synchronization on all notebook GPUs. No Space decorator.
        start=source.index("def validate(raw):")
        end=source.index("\nwith gr.Blocks(")
        body=source[start:end].replace("@spaces.GPU(duration=duration)\n","",1)
        body=body.replace('inputs={k:v.to("cuda") for k,v in inputs.items()}',
                          'inputs={k:v.to(model.get_input_embeddings().weight.device) for k,v in inputs.items()}')
        body=body.replace("torch.cuda.synchronize()","synchronize_all()")
        # Synthetic-only instrumentation: distinguish an exhausted token budget
        # from other invalid JSON without accepting, repairing or replaying it.
        anchor='        except ValueError:raise gr.Error("Model did not produce a JSON object") from None'
        if body.count(anchor)!=1:
            raise RuntimeError("Generation diagnostic anchor mismatch")
        body=body.replace(anchor,'''        except ValueError as exc:
            print(json.dumps({"structured_rejection":True,"generated_tokens":int(generated.numel()),
                "requested_limit":limit,"hit_token_limit":int(generated.numel())>=limit,
                "parse_error_type":type(exc).__name__,"parse_error_position":getattr(exc,"pos",None),
                "decoded_characters":len(content)}),flush=True)
            raise gr.Error("Model did not produce a JSON object") from None''',1)
        from transformers import AutoModelForCausalLM,AutoTokenizer
        from lmformatenforcer import JsonSchemaParser
        from lmformatenforcer.integrations.transformers import build_transformers_prefix_allowed_tokens_fn
        tokenizer=AutoTokenizer.from_pretrained(snapshot,trust_remote_code=False,local_files_only=True)
        loaded=AutoModelForCausalLM.from_pretrained(snapshot,trust_remote_code=False,
            use_safetensors=True,torch_dtype=torch.bfloat16,attn_implementation="sdpa",
            device_map="balanced",max_memory=max_memory,local_files_only=True).eval()
        if any(p.device.type!="cuda" or p.dtype!=torch.bfloat16 for p in loaded.parameters()):
            raise RuntimeError("Non-CUDA or non-BF16 model parameter; no offloading or conversion accepted")
        def synchronize_all():
            for i in range(torch.cuda.device_count()):
                torch.cuda.synchronize(i)
        import time
        self.ns={"json":json,"time":time,"torch":torch,"gr":SimpleNamespace(Error=RuntimeError),
            "MODEL":model,"REVISION":self.revision,"model":loaded,"tokenizer":tokenizer,
            "JsonSchemaParser":JsonSchemaParser,"build_transformers_prefix_allowed_tokens_fn":build_transformers_prefix_allowed_tokens_fn,
            "synchronize_all":synchronize_all}
        exec(compile(body,"verified-notebook-generation.py","exec"),self.ns)
        self.identity={"model":model,"revision":self.revision,"weights":hashes,"parameter_dtype":"bfloat16",
            "parameter_devices":sorted({str(p.device) for p in loaded.parameters()}),"gpu":gpus,
            "torch":torch.__version__,"transformers":transformers.__version__,
            "original_source_sha256":hashlib.sha256(source.encode()).hexdigest(),
            "executed_body_sha256":hashlib.sha256(body.encode()).hexdigest(),
            "provider":"external_notebook_cuda","quantized":False,"native_bf16_all":all(g["native_bf16"] for g in gpus)}
    def generate(self,raw):
        with self.lock:
            try:
                return self.ns["generate"](raw)
            except Exception as exc:
                # Closed classifications, no raw prompt, response or credentials.
                from apps.api.services.hf_space_adapter import event_error_reason
                reason=event_error_reason(str(exc))
                print(json.dumps({"generation_failure_type":type(exc).__name__,"generation_failure_category":reason}),flush=True)
                return {"diagnostic_error":reason}
    def adapter(self,origin,token,*,expected_model):
        import httpx
        from apps.api.services.hf_space_adapter import HFSpaceAdapter
        if origin!=ORIGIN or token!=TOKEN or expected_model!=self.model:
            raise RuntimeError("Unexpected isolated transport configuration")
        worker=self
        class NotebookAdapter(HFSpaceAdapter):
            def _client(self):
                # No sockets, no remote HTTP, no authentication credentials.
                async def handle(request):
                    if str(request.url).split("/gradio_api/")[0].split("/config")[0]!=ORIGIN:
                        raise RuntimeError("External network route forbidden")
                    path=request.url.path
                    if request.method=="GET" and path=="/config":
                        return httpx.Response(200,json={"isolated_notebook_transport":True})
                    if request.method=="POST" and path=="/gradio_api/call/generate":
                        raw=json.loads(request.content)["data"][0]
                        event=uuid4().hex
                        with worker.pending_lock:
                            worker.pending[event]=raw
                        return httpx.Response(200,json={"event_id":event})
                    if request.method=="GET" and path.startswith("/gradio_api/call/generate/"):
                        with worker.pending_lock:
                            raw=worker.pending.pop(path.rsplit("/",1)[1])
                        result=await asyncio.to_thread(worker.generate,raw)
                        return httpx.Response(200,text="event: complete\ndata: "+json.dumps([result])+"\n\n")
                    raise RuntimeError("Unexpected notebook transport route")
                return httpx.AsyncClient(transport=httpx.MockTransport(handle),trust_env=False)
        return NotebookAdapter(origin,token,expected_model=expected_model)
    def close(self):
        import torch
        self.ns.clear()
        gc.collect()
        torch.cuda.empty_cache()

def gateway(worker):
    from scripts.benchmark_batch_s import LiveGateway
    # Construct the original benchmark gateway; replace only its transport.
    g=LiveGateway(ORIGIN,TOKEN,worker.model)
    g.adapter=worker.adapter(ORIGIN,TOKEN,expected_model=worker.model)
    return g

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--stage",choices=("paired","holdout","fresh_holdout","council"),required=True)
    args=parser.parse_args()
    # Configure before importing application settings, including for council.
    scratch=tempfile.TemporaryDirectory(prefix="oneboard-external-")
    os.environ.update({"ONEBOARD_PRODUCTION_MODE":"false","ONEBOARD_DEMO_MODE":"false",
        "AUTH_SECRET_KEY":"synthetic-notebook-only-"+uuid4().hex,
        "DATABASE_URL":"sqlite:///"+str(Path(scratch.name)/"external.sqlite3"),"INFERENCE_QUEUE_URL":"",
        "HF_SPACE_PILOT":"true" if args.stage=="council" else "false",
        "HF_SPACE_ORIGIN":ORIGIN,"HF_SPACE_TOKEN":TOKEN,
        "OLLAMA_BASE_URL":"http://127.0.0.1:19999","OLLAMA_CONTEXT_WINDOW":"8192",
        "OLLAMA_MAX_OUTPUT_TOKENS":"128","OLLAMA_MAX_JSON_OUTPUT_TOKENS":"384"})
    from apps.api.services.hf_space_adapter import MODEL,BENCHMARK_MODEL
    from scripts.benchmark_batch_s import evaluate_model
    import subprocess
    OUT.mkdir(exist_ok=True)
    report={"stage":args.stage,"execution_provider":"external_notebook_cuda","synthetic_only":True,
            "source_revision":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
            "production_deployment_changed":False,"zerogpu_tested":False,"passed":False,"identities":{}}
    worker=None
    try:
        worker=GPUWorker(BENCHMARK_MODEL)
        report["identities"][BENCHMARK_MODEL]=worker.identity
        if args.stage=="paired":
            report["candidate"]=asyncio.run(evaluate_model(ORIGIN,TOKEN,BENCHMARK_MODEL,gateway=gateway(worker)))
            if not report["candidate"]["provider_complete"]:
                raise RuntimeError("Candidate incomplete; no replay")
            worker.close()
            worker=GPUWorker(MODEL)
            report["identities"][MODEL]=worker.identity
            report["baseline"]=asyncio.run(evaluate_model(ORIGIN,TOKEN,MODEL,gateway=gateway(worker)))
            c,b=report["candidate"],report["baseline"]
            report["passed"]=(all(x["provider_complete"] and x["usage"]["attempts"]==x["usage"]["completed"]==x["usage"]["measured_calls"]==5 for x in (c,b))
                and c["score"]==c["possible"]==5 and c["score"]>=b["score"]
                and c["usage"]["gpu_generation_seconds"]<=2*b["usage"]["gpu_generation_seconds"])
        elif args.stage=="council":
            from scripts.verify_hf_application import run_validation
            run_validation(ORIGIN,TOKEN,candidate=True,adapter_factory=worker.adapter,execution_provider="external_notebook_cuda")
            report["result"]=json.loads(Path("hf-application-evidence.json").read_text())
            report["passed"]=report["result"]["status"]=="passed"
        else:
            from scripts.verify_batch_s_holdout import exercise
            report["result"]=asyncio.run(exercise(ORIGIN,TOKEN,gateway=gateway(worker),model=BENCHMARK_MODEL,fresh=args.stage=="fresh_holdout"))
            report["passed"]=report["result"]["passed"] is True
    except Exception as exc:
        report["failure_type"]=type(exc).__name__
        # Preserve failure evidence; no fabricated or retried responses.
        raise
    finally:
        if worker is not None:
            worker.close()
        (OUT/(args.stage+".json")).write_text(json.dumps(report,indent=2))
        print(json.dumps({"stage":args.stage,"passed":report["passed"],"provider":report["execution_provider"]}))
        scratch.cleanup()
    return 0 if report["passed"] else 1

if __name__=="__main__":
    raise SystemExit(main())
