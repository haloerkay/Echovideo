"""Isolated loopback evaluation adapter. Requires separately installed torch and transformers."""

import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import monotonic


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate field")
    return obj


def invalid_constant(value):
    raise ValueError("Not a JSON number")


def message(text):
    # Only native, well-formed tool calls count. Never infer a tool from prose.
    calls = re.findall(r"<tool_call>(.*?)</tool_call>", text, re.S)
    if not calls or re.sub(r"<tool_call>.*?</tool_call>", "", text, flags=re.S).strip():
        return {"role": "assistant", "content": text}
    tools = []
    for index, raw in enumerate(calls):
        try:
            obj = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant)
        except ValueError:
            return {"role": "assistant", "content": text}
        if (
            not isinstance(obj, dict)
            or set(obj) != {"name", "arguments"}
            or not isinstance(obj.get("name"), str)
            or not isinstance(obj.get("arguments"), dict)
        ):
            return {"role": "assistant", "content": text}
        fn = dict(name=obj["name"], arguments=json.dumps(obj["arguments"], ensure_ascii=False))
        tools.append(dict(id=f"call_{index}", type="function", function=fn))
    return {"role": "assistant", "tool_calls": tools, "content": None}


def prefill(body, enabled):
    """A format hint for local templates without tool_choice. Never supply any field value."""
    if enabled and body.get("tool_choice") == "required" and body.get("tools"):
        return '<tool_call>\n{"name": "'
    return ""


def envelopes(body):
    """Translate only the caller's declared schemas, including the option to clarify."""
    if body.get("tool_choice") != "required":
        return []
    return [
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": [fn["name"]]},
                "arguments": fn["parameters"],
            },
            "additionalProperties": False,
            "required": ["name", "arguments"],
        }
        for tool in body.get("tools", [])
        if tool.get("type") == "function"
        for fn in [tool["function"]]
    ]


def constraint(tokenizer_data, schemas):
    """Constrain generated tokens to one declared tool envelope, not a specific tool."""
    from lmformatenforcer import (
        CharacterLevelParserConfig,
        JsonSchemaParser,
        SequenceParser,
        StringParser,
        UnionParser,
    )
    from lmformatenforcer.integrations.transformers import build_transformers_prefix_allowed_tokens_fn

    config = CharacterLevelParserConfig(force_json_field_order=True, max_consecutive_whitespaces=1)
    branches = UnionParser([JsonSchemaParser(schema, config=config) for schema in schemas])
    parser = SequenceParser([StringParser("<tool_call>\n"), branches, StringParser("\n</tool_call>")])
    parser.config = config
    return build_transformers_prefix_allowed_tokens_fn(tokenizer_data, parser)


def main(
    directory,
    port,
    *,
    cpu_int8=False,
    threads=None,
    max_new_tokens=192,
    prefill_required=False,
    grammar_required=False,
):
    os.environ["HF_HUB_OFFLINE"] = "1"
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if not directory.is_dir():
        raise ValueError("A local model directory is required")
    if threads:
        torch.set_num_threads(threads)
    tokenizer = AutoTokenizer.from_pretrained(directory, local_files_only=True, trust_remote_code=False)
    tokenizer_data = None
    if grammar_required:
        from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data

        tokenizer_data = build_token_enforcer_tokenizer_data(tokenizer)
    device = "cuda" if torch.cuda.is_available() and not cpu_int8 else "cpu"
    # transformers 4 accepts torch_dtype, recent releases use dtype.
    import transformers

    label = "torch_dtype" if int(transformers.__version__.split(".")[0]) < 5 else "dtype"
    model = (
        AutoModelForCausalLM.from_pretrained(
            directory,
            local_files_only=True,
            trust_remote_code=False,
            use_safetensors=True,
            **{label: torch.float32 if device == "cpu" else "auto"},
        )
        .eval()
        .to(device)
    )
    if cpu_int8:
        model = torch.ao.quantization.quantize_dynamic(model, {torch.nn.Linear}, dtype=torch.qint8)
    print(
        "Backend",
        torch.__version__,
        transformers.__version__,
        device,
        "int8" if cpu_int8 else "native",
        flush=True,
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
        prefix = prefill(body, prefill_required)
        inputs = tokenizer(prompt + prefix, return_tensors="pt", add_special_tokens=False).to(model.device)
        length = inputs.input_ids.shape[1]
        if length > 8192:
            raise ValueError("Context too large")
        limit = min(max_new_tokens, body.get("max_tokens", max_new_tokens))
        started = monotonic()
        options = {}
        if tokenizer_data is not None and (schemas := envelopes(body)):
            options["prefix_allowed_tokens_fn"] = constraint(tokenizer_data, schemas)
        generated = model.generate(**inputs, do_sample=False, max_new_tokens=limit, **options)
        tokens = generated[0, length:]
        text = (prefix + tokenizer.decode(tokens, skip_special_tokens=True)).strip()
        print(
            "tokens",
            length,
            len(tokens),
            "seconds",
            round(monotonic() - started, 2),
            "prefill",
            bool(prefix),
            "grammar",
            bool(options),
            flush=True,
        )
        # Do not repair, close tags, or infer tool names or arguments from prose.
        reason = (
            "length" if len(tokens) >= limit and int(tokens[-1]) not in tokenizer.all_special_ids else "stop"
        )
        return dict(
            choices=[dict(message=message(text), finish_reason=reason)],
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
    cli.add_argument("--cpu-int8", action="store_true", help="Dynamic quantization of CPU linear layers")
    cli.add_argument("--threads", type=int, choices=range(1, 33))
    cli.add_argument("--max-new-tokens", type=int, choices=range(1, 193), metavar="1..192", default=192)
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument(
        "--grammar-required",
        action="store_true",
        help="Apply lm-format-enforcer to all declared tools when a tool is required",
    )
    modes.add_argument(
        "--prefill-required",
        action="store_true",
        help="Prefill opening tag and JSON syntax only when tool_choice is required",
    )
    args = cli.parse_args()
    main(
        args.model_dir,
        args.port,
        cpu_int8=args.cpu_int8,
        threads=args.threads,
        max_new_tokens=args.max_new_tokens,
        prefill_required=args.prefill_required,
        grammar_required=args.grammar_required,
    )
