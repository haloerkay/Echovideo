"""Isolated loopback evaluation adapter. Requires separately installed torch and transformers."""

import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def message(text):
    # Only native, well-formed tool calls count. Never infer a tool from prose.
    calls = re.findall(r"<tool_call>(.*?)</tool_call>", text, re.S)
    if not calls or re.sub(r"<tool_call>.*?</tool_call>", "", text, flags=re.S).strip():
        return {"role": "assistant", "content": text}
    tools = []
    for index, raw in enumerate(calls):
        try:
            obj = json.loads(raw)
        except ValueError:
            return {"role": "assistant", "content": text}
        if (
            not isinstance(obj, dict)
            or not isinstance(obj.get("name"), str)
            or not isinstance(obj.get("arguments"), dict)
        ):
            return {"role": "assistant", "content": text}
        fn = dict(name=obj["name"], arguments=json.dumps(obj["arguments"], ensure_ascii=False))
        tools.append(dict(id=f"call_{index}", type="function", function=fn))
    return {"role": "assistant", "tool_calls": tools, "content": None}


def main(directory, port):
    os.environ["HF_HUB_OFFLINE"] = "1"
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if not directory.is_dir():
        raise ValueError("A local model directory is required")
    tokenizer = AutoTokenizer.from_pretrained(directory, local_files_only=True, trust_remote_code=False)
    model = (
        AutoModelForCausalLM.from_pretrained(
            directory, local_files_only=True, trust_remote_code=False, use_safetensors=True, dtype="auto"
        )
        .eval()
        .to("cuda" if torch.cuda.is_available() else "cpu")
    )

    @torch.inference_mode()
    def invoke(body):
        history = body["messages"]
        for row in history:
            for call in row.get("tool_calls") or []:
                fn = call["function"]
                if isinstance(fn["arguments"], str):
                    fn["arguments"] = json.loads(fn["arguments"])
        prompt = tokenizer.apply_chat_template(
            history, tools=body.get("tools"), tokenize=False, add_generation_prompt=True
        )
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
        length = inputs.input_ids.shape[1]
        if length > 8192:
            raise ValueError("Context too large")
        generated = model.generate(
            **inputs, do_sample=False, max_new_tokens=min(192, body.get("max_tokens", 192))
        )
        tokens = generated[0, length:]
        text = tokenizer.decode(tokens, skip_special_tokens=True).strip()
        return dict(
            choices=[dict(message=message(text))],
            usage=dict(
                prompt_tokens=length, completion_tokens=len(tokens), total_tokens=length + len(tokens)
            ),
        )

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            if self.path != "/v1/chat/completions" or not 0 < size <= 262144:
                return self.send_error(400)
            try:
                raw = json.dumps(invoke(json.loads(self.rfile.read(size))), ensure_ascii=False).encode()
            except Exception as exc:
                print(type(exc).__name__, flush=True)
                return self.send_error(500)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        print("Ready", port, model.device, flush=True)
        server.serve_forever()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--model-dir", type=Path, required=True)
    cli.add_argument("--port", type=int, required=True)
    args = cli.parse_args()
    main(args.model_dir, args.port)
