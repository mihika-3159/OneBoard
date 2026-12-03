"""One synthetic diagnostic request; temporary private error visibility, guaranteed cleanup attempt."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

SPACE = "Mihika-Singh/oneboard-inference"
SOURCE = Path("deploy/hf-space/app.py")
REPORT = Path("hf-single-probe.json")
MODEL = "hf:Qwen/Qwen2.5-1.5B-Instruct"
REVISION = "775b11afaf83e0dc75bd5abaf90133e47b3ec082"

def classify(exc):
    # Never emit raw provider text, stack traces, credentials or request data.
    detail = str(exc).lower()
    patterns = (
        ("illegal_gpu_duration", r"illegal duration|duration.*exceed.*limit"),
        ("quota_exhausted", r"quota|gpu time|gpu.seconds.*(?:left|remain)|insufficient.*gpu"),
        ("rate_limit", r"rate.limit|too many requests"),
        ("gpu_out_of_memory", r"out of memory|outofmemory"),
        ("gpu_allocation", r"no gpu|gpu.*(?:allocat|unavailable|not available|busy)|queue.*(?:full|timeout)"),
        ("cuda_runtime", r"cuda error|cuda driver|cuda initialization|illegal memory"),
        ("invalid_json", r"json object|jsondecode|empty completion"),
        ("grammar_or_tokenizer", r"lmformatenforcer|prefix_allowed_tokens|tokenizer|jsonschema"),
        ("context_limit", r"context limit|context length"),
        ("authentication", r"unauthorized|forbidden|permission denied|invalid token"),
        ("provider_timeout", r"timeout|timed out"),
        ("worker_failure", r"worker.*(?:died|crash|fail)|broken pipe|process.*(?:killed|terminated)"),
    )
    reason = next((label for label, pattern in patterns if re.search(pattern, detail)), "unclassified")
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status in (401, 403):
        reason = "authentication_or_permission_denied"
    result = {"exception_type": type(exc).__name__, "category": reason,
              "http_status": status}
    if reason in ("quota_exhausted", "illegal_gpu_duration"):
        # Only extract explicit bounded GPU-second counts, not message text.
        for key, pattern in (("requested_seconds", r"([0-9]{1,6})\s*s(?:ec(?:onds?)?)?\s+requested"),
                             ("remaining_seconds", r"([0-9]{1,6})\s*s(?:ec(?:onds?)?)?\s+(?:left|remaining)")):
            m = re.search(pattern, detail)
            if m:
                result[key] = int(m.group(1))
    return result

def client_probe(origin):
    from gradio_client import Client
    from scripts.hf_quality_cases import CASES
    from apps.api.services.untrusted_content import DATA_BOUNDARY
    result = {"requests_submitted": 0}
    start = time.monotonic()
    try:
        client = Client(origin, hf_token=os.environ["HF_TOKEN"], verbose=False, download_files=False)
        # Exact failing synthetic case and original output budget.
        case, prompt, expected = CASES[0]
        raw = json.dumps({"messages": [
            {"role":"system","content": DATA_BOUNDARY+" Interpret the supplied deterministic tool results. Do not perform arithmetic. Return exactly one JSON object with the requested keys. Use only the supplied synthetic facts."},
            {"role":"user","content":prompt}], "max_new_tokens":128,"json_mode":True}, ensure_ascii=False)
        result["case"] = case
        result["requests_submitted"] = 1
        out = client.predict(raw, api_name="/generate")
        if isinstance(out, str):
            out = json.loads(out)
        if not isinstance(out, dict) or out.get("model") != MODEL or out.get("revision") != REVISION or out.get("device") != "cuda":
            raise ValueError("Unverified model or GPU response")
        content = json.loads(out["content"])
        result.update({"status":"completed" if out.get("finish_reason")=="stop" else "incomplete",
                       "gpu_seconds":out.get("gpu_generation_seconds"),
                       "correct": isinstance(content,dict) and content.get("disposition")==expected["disposition"]})
    except Exception as exc:
        result.update({"status":"rejected","error":classify(exc)})
    result["elapsed_seconds"] = round(time.monotonic()-start,3)
    print(json.dumps(result))

def source_pair():
    baseline = SOURCE.read_text()
    old = ".launch()"
    if baseline.count(old) != 1 or "def generate(raw):\n" not in baseline:
        raise ValueError("Unexpected baseline source layout")
    diagnostic = baseline.replace(old, ".launch(show_error=True)").replace(
        "def generate(raw):\n", 'def generate(raw):\n    print("ONEBOARD_PROBE_GPU_ENTERED", flush=True)\n', 1).replace(
        "    with torch.inference_mode():", '    print("ONEBOARD_PROBE_GENERATE_STARTED", flush=True)\n    with torch.inference_mode():', 1)
    compile(diagnostic, "diagnostic-space.py", "exec")
    return baseline, diagnostic

def controller(args):
    from huggingface_hub import HfApi, CommitOperationAdd, hf_hub_download
    import httpx
    token = os.environ["HF_TOKEN"]
    api = HfApi(token=token)
    baseline, diagnostic = source_pair()
    report = {"synthetic_only":True,"requested_gpu_seconds":16,"probe":None,
              "baseline_restored":False,"quota":None}
    def checked():
        info = api.space_info(SPACE)
        rt = api.get_space_runtime(SPACE)
        zero = lambda v: str(getattr(v,"value",v) or "").lower().startswith("zero")
        if not info.private or not zero(rt.hardware) or (rt.requested_hardware and not zero(rt.requested_hardware)):
            raise RuntimeError("Private ZeroGPU configuration not confirmed")
        if not isinstance(info.host,str) or not re.fullmatch(r"https://[a-z0-9-]+\.hf\.space",info.host):
            raise RuntimeError("Unexpected Space origin")
        return info, rt
    def read(info):
        return Path(hf_hub_download(SPACE, "app.py", repo_type="space", revision=info.sha, token=token)).read_text()
    def wait_ready(expected, show_error):
        time.sleep(15)
        for _ in range(100):
            info, rt = checked()
            stage = str(getattr(rt.stage,"value",rt.stage)).upper()
            if "ERROR" in stage:
                raise RuntimeError("Space build or runtime error")
            if stage == "RUNNING" and read(info) == expected:
                try:
                    with httpx.Client(timeout=5,follow_redirects=False,trust_env=False,headers={"Authorization":"Bearer "+token}) as client:
                        r = client.get(info.host+"/config")
                        if r.status_code == 200 and r.json().get("show_error") is show_error:
                            return info.host
                except (httpx.HTTPError, ValueError):
                    pass
            time.sleep(8)
        raise TimeoutError("Space readiness timeout")
    def upload(info, text):
        api.create_commit(repo_id=SPACE,repo_type="space",parent_commit=info.sha,
            operations=[CommitOperationAdd(path_in_repo="app.py",path_or_fileobj=text.encode())],
            commit_message="OneBoard temporary single synthetic inference diagnostic" if text==diagnostic else "Restore original OneBoard inference source")
    def restore():
        info, rt = checked()
        current = read(info)
        if current == diagnostic:
            upload(info,baseline)
            wait_ready(baseline, False)
        elif current != baseline:
            raise RuntimeError("Unexpected Space revision; refusing to overwrite")
        else:
            wait_ready(baseline, False)
        report["baseline_restored"] = True

    if args.restore:
        try:
            restore()
        except Exception as exc:
            report["restore_error"] = classify(exc)
        print(json.dumps({"independent_restore": report}))
        return 0 if report["baseline_restored"] else 1

    try:
        info, rt = checked()
        if read(info) != baseline:
            raise RuntimeError("Original baseline source not confirmed; no probe submitted")
        try:
            quota = api.get_zero_gpu_quota()
            report["quota"] = {"remaining_seconds":quota.remaining,"base_seconds":quota.base,
                               "overquota_used":quota.overquota_used}
        except Exception as exc:
            report["quota_error"] = classify(exc)
        if report["quota"] is not None and report["quota"]["remaining_seconds"] < 16:
            report["status"] = "skipped_insufficient_quota"
        elif os.environ.get("GITHUB_RUN_ATTEMPT","1") != "1":
            report["status"] = "skipped_automatic_replay"
        else:
            upload(info,diagnostic)
            origin = wait_ready(diagnostic, True)
            report["temporary_error_reporting_confirmed"] = True
            try:
                process = subprocess.run([args.client_python,"-m","scripts.hf_single_probe","--client-origin",origin],
                    capture_output=True,text=True,timeout=125,check=False)
                if process.returncode != 0:
                    report["probe"] = {"status":"client_process_failed","exit_code":process.returncode,
                                       "error":classify(RuntimeError(process.stderr))}
                else:
                    report["probe"] = json.loads(process.stdout.strip().splitlines()[-1])
            except subprocess.TimeoutExpired:
                report["probe"] = {"status":"client_timeout","requests_submitted":"at_most_one"}
            try:
                marks = {"gpu_entered":0,"generation_started":0}
                for i,line in enumerate(api.fetch_space_logs(SPACE,follow=False)):
                    marks["gpu_entered"] += int("ONEBOARD_PROBE_GPU_ENTERED" in line)
                    marks["generation_started"] += int("ONEBOARD_PROBE_GENERATE_STARTED" in line)
                    if i >= 9999:
                        break
                report["runtime_markers"] = marks
            except Exception as exc:
                report["runtime_log_error"] = classify(exc)
            report["status"] = "diagnostic_finished"
    except Exception as exc:
        report["status"] = "diagnostic_failed"
        report["error"] = classify(exc)
    finally:
        try:
            restore()
        except Exception as exc:
            report["restore_error"] = classify(exc)
        REPORT.write_text(json.dumps(report,indent=2))
        print(json.dumps(report,indent=2))
    return 0 if report["baseline_restored"] and report.get("status") in ("diagnostic_finished","skipped_insufficient_quota","skipped_automatic_replay") else 1

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--restore",action="store_true")
    p.add_argument("--client-python")
    p.add_argument("--client-origin")
    args = p.parse_args()
    if args.client_origin:
        if not re.fullmatch(r"https://[a-z0-9-]+\.hf\.space",args.client_origin):
            raise SystemExit("Invalid origin")
        client_probe(args.client_origin)
    else:
        raise SystemExit(controller(args))
