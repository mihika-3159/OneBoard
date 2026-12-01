import spaces
import json
import time
import gradio as gr
import torch
from lmformatenforcer import JsonSchemaParser
from lmformatenforcer.integrations.transformers import build_transformers_prefix_allowed_tokens_fn
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_ID="Qwen/Qwen2.5-1.5B-Instruct"
MODEL="hf:"+MODEL_ID
REVISION="775b11afaf83e0dc75bd5abaf90133e47b3ec082"
tokenizer=AutoTokenizer.from_pretrained(MODEL_ID,revision=REVISION,trust_remote_code=False)
model=AutoModelForCausalLM.from_pretrained(MODEL_ID,revision=REVISION,trust_remote_code=False,
    use_safetensors=True,torch_dtype=torch.bfloat16,attn_implementation="sdpa").eval().to("cuda")

def validate(raw):
    try:
        if not isinstance(raw,str) or len(raw.encode())>32768:raise ValueError()
        req=json.loads(raw)
        messages=req["messages"]
        limit=req["max_new_tokens"]
        structured=req.get("json_mode",False)
        if not isinstance(messages,list) or not 1<=len(messages)<=64 or type(limit) is not int or not 1<=limit<=768 or type(structured) is not bool:raise ValueError()
        if any(not isinstance(m,dict) or m.get("role") not in ("system","user","assistant") or not isinstance(m.get("content"),str) for m in messages):raise ValueError()
        return messages,limit,structured
    except (ValueError,KeyError,TypeError):
        raise gr.Error("Invalid or oversized generation request") from None

def duration(raw):
    _,limit,_=validate(raw)
    return min(60,max(15,8+limit//16))

@spaces.GPU(duration=duration)
def generate(raw):
    messages,limit,structured=validate(raw)
    if structured:
        if messages[0]["role"]=="system":
            messages=[{**messages[0],"content":messages[0]["content"]+"\nReturn exactly one valid JSON object, without Markdown."}]+messages[1:]
        else:
            messages=[{"role":"system","content":"Return exactly one valid JSON object, without Markdown."}]+messages
    inputs=tokenizer.apply_chat_template(messages,add_generation_prompt=True,tokenize=True,return_dict=True,return_tensors="pt")
    length=inputs["input_ids"].shape[-1]
    if length+limit>4096:raise gr.Error("Pilot context limit exceeded")
    if not torch.cuda.is_available():raise gr.Error("No real GPU available")
    inputs={k:v.to("cuda") for k,v in inputs.items()}
    # Constrain token generation itself, not a post-hoc replacement of output.
    # The server still rejects incomplete or invalid JSON.
    generation={}
    if structured:
        generation["prefix_allowed_tokens_fn"]=build_transformers_prefix_allowed_tokens_fn(
            tokenizer,JsonSchemaParser({"type":"object"}))
    torch.cuda.synchronize()
    started=time.monotonic()
    with torch.inference_mode():
        result=model.generate(**inputs,max_new_tokens=limit,do_sample=False,pad_token_id=tokenizer.eos_token_id,**generation)
    torch.cuda.synchronize()
    elapsed=time.monotonic()-started
    generated=result[0,length:]
    content=tokenizer.decode(generated,skip_special_tokens=True).strip()
    if not content:raise gr.Error("Empty completion")
    if structured:
        try:
            if not isinstance(json.loads(content),dict):raise ValueError()
        except ValueError:raise gr.Error("Model did not produce a JSON object") from None
    return {"model":MODEL,"revision":REVISION,"device":str(generated.device.type),"content":content,
        "input_tokens":int(length),"output_tokens":int(generated.numel()),"gpu_generation_seconds":round(elapsed,4),
        "finish_reason":"length" if generated.numel()>=limit else "stop"}

with gr.Blocks(title="OneBoard private inference pilot") as demo:
    gr.Markdown("Private synthetic-data inference pilot.")
    raw=gr.Textbox(label="Synthetic request JSON",lines=5)
    result=gr.JSON(label="Model response")
    gr.Button("Generate").click(generate,inputs=raw,outputs=result,api_name="generate",concurrency_limit=1)
demo.queue(max_size=4,default_concurrency_limit=1).launch()
