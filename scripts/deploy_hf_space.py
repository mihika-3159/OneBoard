"""Deploy only the dedicated pilot files to the operator-owned private Space."""
import asyncio
import json
import os
import re
import time
from pathlib import Path
from huggingface_hub import HfApi,CommitOperationAdd

SPACE="Mihika-Singh/oneboard-inference"

def main():
    token=os.environ.get("HF_SPACE_DEPLOY_TOKEN")
    if not token:
        raise SystemExit("Missing authorized HF_SPACE_DEPLOY_TOKEN repository secret")
    api=HfApi(token=token)
    info=api.space_info(SPACE)
    if not info.private:raise SystemExit("Refusing deployment to a non-private Space")
    runtime=api.get_space_runtime(SPACE)
    def zero(value):
        return str(getattr(value,"value",value) or "").lower().startswith("zero")
    if not zero(runtime.hardware) and not zero(runtime.requested_hardware):
        raise SystemExit("Refusing deployment: ZeroGPU hardware not confirmed")
    if runtime.requested_hardware and not zero(runtime.requested_hardware):
        raise SystemExit("Refusing deployment: pending hardware change")
    root=Path("deploy/hf-space")
    api.create_commit(repo_id=SPACE,repo_type="space",operations=[
        CommitOperationAdd(path_in_repo=name,path_or_fileobj=str(root/name))
        for name in ("README.md","app.py","requirements.txt")
    ],commit_message="Deploy bounded OneBoard synthetic inference pilot")
    # Wait for a fresh build and actual endpoint readiness, without changing hardware.
    time.sleep(15)
    for _ in range(90):
        runtime=api.get_space_runtime(SPACE)
        stage=str(getattr(runtime.stage,"value",runtime.stage)).upper()
        if stage=="RUNNING":break
        if "ERROR" in stage:raise SystemExit("Space runtime reported a build error")
        time.sleep(10)
    else:raise SystemExit("Space did not become ready")
    origin=api.space_info(SPACE).host
    if not isinstance(origin,str) or not re.fullmatch(r"https://[a-z0-9-]+\.hf\.space",origin):
        raise SystemExit("Space origin missing or invalid")
    from apps.api.services.hf_space_adapter import HFSpaceAdapter,MODEL,REVISION
    async def smoke():
        adapter=HFSpaceAdapter(origin,token)
        reply=await adapter.send(None,origin,"/api/chat",{"model":MODEL,
            "messages":[{"role":"user","content":"Reply with one short sentence about a synthetic business."}],
            "options":{"num_predict":32}},None)
        if reply.status_code!=200 or not adapter.verified:raise SystemExit("GPU smoke test failed")
        return {"status":"gpu_smoke_passed","origin":origin,"model":MODEL,"revision":REVISION,
            "output_tokens":reply.json()["eval_count"]}
    Path("hf-space-result.json").write_text(json.dumps(asyncio.run(smoke()),indent=2))
if __name__=="__main__":main()
