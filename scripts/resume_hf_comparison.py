"""Validate the exact original partial benchmark artifact before resuming.

No prior scores are embedded. Reuse only completed, uniquely identified
cases from the authenticated immutable archive, with original model pins.
"""
import hashlib
import io
import json
import zipfile
from pathlib import Path
from apps.api.services.hf_space_adapter import MODEL,BENCHMARK_MODEL

ARTIFACT_SHA256="8853c22bd8b3ce661deabcc9abc34e7012edad4ef6bdfd22758068e5b99b1fdf"

def combine_usage(first,second):
    keys=("attempts","completed","input_tokens","output_tokens","measured_calls","gpu_generation_seconds")
    return {**{k:round(first.get(k,0)+second.get(k,0),3) for k in keys},
            "cooldown_seconds":second.get("cooldown_seconds",0)}

def load_original(path):
    raw=Path(path).read_bytes()
    if len(raw)>1000000 or hashlib.sha256(raw).hexdigest()!=ARTIFACT_SHA256:
        raise ValueError("Original benchmark archive digest mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if archive.namelist()!=["hf-model-comparison.json"] or archive.getinfo("hf-model-comparison.json").file_size>200000:
            raise ValueError("Unexpected benchmark artifact contents")
        report=json.loads(archive.read("hf-model-comparison.json"))
    if report.get("synthetic_only") is not True or report.get("baseline_retained") is not True:
        raise ValueError("Original synthetic benchmark provenance missing")
    models=report["models"]
    if set(models)!={MODEL,BENCHMARK_MODEL}:
        raise ValueError("Original model identity mismatch")
    # Historical archive uses the original arithmetic screen only. Never
    # load or combine these marks into the newer tool-grounded protocol.
    expected={"cash_arithmetic":{"cash"},"conflicting_records":{"disposition","evidence"},
              "missing_information":{"calculable","runway_months"},
              "untrusted_instruction":{"evidence","payment_authorized"},
              "prioritize_deadline":{"priority"},"gross_profit":{"gross_profit","operating_profit"}}
    for model,count in ((MODEL,6),(BENCHMARK_MODEL,5)):
        rows=models[model]["cases"]
        if len(rows)!=count or [x["case"] for x in rows]!=list(expected)[:count]:
            raise ValueError("Unexpected original case sequence")
        for row in rows:
            fields=expected[row["case"]]
            marks=row["rubric"]
            if (row["status"]!="complete" or set(marks)!=set(fields) or
                    any(type(v) is not int or v not in (0,1) for v in marks.values()) or
                    row["possible"]!=len(fields) or row["score"]!=sum(marks.values()) or
                    not 0<row["gpu_generation_seconds"]<=120):
                raise ValueError("Invalid original case evidence")
        # Candidate failed before its adapter usage totals were written.
        # Reconstruct only measurements of successful original calls.
        usage={"attempts":len(rows),"completed":len(rows),"measured_calls":len(rows),
               "input_tokens":sum(x["input_tokens"] for x in rows),
               "output_tokens":sum(x["output_tokens"] for x in rows),
               "gpu_generation_seconds":round(sum(x["gpu_generation_seconds"] for x in rows),3),
               "cooldown_seconds":0}
        models[model]["usage"]=usage
    return models
