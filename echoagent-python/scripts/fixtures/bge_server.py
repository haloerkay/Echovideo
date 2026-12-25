"""Local-only evaluation fixture for the pinned Chinese BGE weights, no cloud fallback."""

import argparse
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MODEL = "BAAI/bge-small-zh-v1.5"
SHA256 = "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"


def encoder(directory):
    os.environ["HF_HUB_OFFLINE"] = "1"
    import torch
    from transformers import AutoModel, AutoTokenizer

    with (directory / "model.safetensors").open("rb") as fp:
        if hashlib.file_digest(fp, "sha256").hexdigest() != SHA256:
            raise ValueError("Unknown BGE weights")
    torch.set_num_threads(2)
    opts = dict(local_files_only=True, trust_remote_code=False)
    tok = AutoTokenizer.from_pretrained(directory, **opts)
    model = AutoModel.from_pretrained(directory, use_safetensors=True, **opts).cpu().eval()

    @torch.inference_mode()
    def encode(texts):
        batch = tok(texts, padding=True, truncation=True, max_length=512, return_tensors="pt")
        cls = model(**batch).last_hidden_state[:, 0]
        return torch.nn.functional.normalize(cls, dim=1).tolist()

    return encode


def serve(directory, port):
    encode = encoder(directory)
    encode(["初始化"])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", 0))
                if (
                    self.path != "/v1/embeddings"
                    or not 0 < size <= 8192
                    or self.headers.get_content_type() != "application/json"
                ):
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
                texts = payload["input"]
                if (
                    payload["model"] != MODEL
                    or payload["encoding_format"] != "float"
                    or not isinstance(texts, list)
                    or not 1 <= len(texts) <= 14
                    or not all(isinstance(t, str) and t for t in texts)
                ):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                self.send_error(400)
                return
            rows = [dict(index=i, embedding=v) for i, v in enumerate(encode(texts))]
            data = json.dumps({"model": MODEL, "data": rows}, separators=(",", ":")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Ready on 127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    serve(args.model_dir, args.port)
