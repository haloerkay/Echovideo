"""Atomic model selection. Only public revision identifiers enter SQL."""

import hashlib
import json
import os
import re
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from .contracts import AgentError
from .discovery import Discovery
from .model import Model


def unique_fields(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError
    return dict(pairs)


class Registry:
    def __init__(self, client, settings):
        self.client = client
        self.discovery = Discovery()
        self.settings = settings
        self.path = Path(settings.model_catalog) if settings.model_catalog else None
        self.pinned = ContextVar("pin", default=None)
        self.current = {}
        self.old = OrderedDict()
        self.revision = None
        self.default = None
        if self.path:
            self.reload()
        elif settings.model_name:
            model = Model(client, settings)
            self.default = "default"
            rev = hashlib.sha256(
                json.dumps([model.name, model.url, settings.model_stream]).encode()
            ).hexdigest()
            self.current = {
                "default": (dict(id="default", label=model.name, model=model.name, revision=rev), model)
            }

    def reload(self):
        if not self.path:
            return
        try:
            with self.path.open("rb") as fp:
                data = fp.read(65537)
            if len(data) > 65536:
                raise ValueError
            rev = hashlib.sha256(b"native-v2/" + str(self.settings.model_stream).encode() + data).hexdigest()
            if self.revision == rev:
                return
            doc = json.loads(data, object_pairs_hook=unique_fields)
            entries = doc["models"]
            if not isinstance(entries, list) or not 1 <= len(entries) <= 32:
                raise ValueError
            proposed = {}
            seen = set()
            for entry in entries:
                key, label = entry["id"], entry["label"]
                if (
                    not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key)
                    or key in seen
                    or not isinstance(label, str)
                    or not label.strip()
                    or len(label) > 80
                    or not isinstance(entry.get("enabled"), bool)
                ):
                    raise ValueError
                seen.add(key)
                if not entry["enabled"]:
                    continue
                name, env, url, limit = (
                    entry["model"],
                    entry["keyEnv"],
                    entry["baseUrl"].rstrip("/"),
                    entry["maxTokens"],
                )
                parsed = urlsplit(url)
                if (
                    not isinstance(name, str)
                    or not name.strip()
                    or len(name) > 256
                    or not re.fullmatch("[A-Z][A-Z0-9_]{0,100}", env)
                    or not os.getenv(env, "").strip()
                    or type(limit) is not int
                    or not 1 <= limit <= 64000
                    or parsed.scheme != "https"
                    and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                ):
                    raise ValueError
                conf = replace(
                    self.settings,
                    model_name=name,
                    model_token=os.environ[env],
                    model_url=url,
                    model_catalog=None,
                )
                proposed[key] = (
                    dict(id=key, label=label, model=name, revision=rev),
                    Model(self.client, conf, limit),
                )
            if doc["defaultModel"] not in proposed:
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError, RecursionError, AttributeError):
            raise AgentError("MODEL_CATALOG_INVALID", 503) from None
        for i, (choice, model) in self.current.items():
            self.old[(i, choice["revision"])] = (choice, model)
        while len(self.old) > 128:
            self.old.popitem(last=False)
        self.current, self.default, self.revision = proposed, doc["defaultModel"], rev

    def choices(self):
        self.reload()
        return [choice.copy() for choice, _ in self.current.values()]

    def select(self, key):
        self.reload()
        if not self.path and key == self.settings.model_name:
            key = None
        key = key if key and key.strip() else self.default
        if key is None:
            return None
        if key not in self.current:
            raise AgentError("MODEL_NOT_AVAILABLE")
        return self.current[key][0].copy()

    def restore(self, row):
        choice = row.get("choice")
        if choice is None:
            if row.get("model") != self.settings.model_name or self.path:
                raise AgentError("MODEL_REVISION_UNAVAILABLE", 409)
            return self.model
        key = choice["id"]
        match = self.current.get(key)
        if not match or match[0] != choice:
            match = self.old.get((key, choice["revision"]))
        if not match or match[0] != choice:
            raise AgentError("MODEL_REVISION_UNAVAILABLE", 409)
        return match[1]

    @property
    def model(self):
        return self.pinned.get() or (self.current[self.default][1] if self.default else None)
