"""Standard-library-only checks shared by the launcher and offline evaluations."""

import re


def endpoint(port, model):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("local mode requires --local-port (1..65535) and --model")
    if (
        not isinstance(model, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model)
        or "://" in model
        or "cloud" in model.lower()
        or ".." in model
    ):
        raise ValueError("provide a local model id with --model, never an endpoint or key")
    return f"http://127.0.0.1:{port}/v1"


def demo_options(port, model, structured, web_port):
    if port is None and model is None and not structured:
        return {}
    base = endpoint(port, model)
    if port == web_port:
        raise ValueError("the provider must run on a separate port")
    return dict(
        model_name=model,
        model_token="local-no-secret",
        model_url=base,
        model_first=True,
        model_guided=True,
        model_structured=structured,
    )
