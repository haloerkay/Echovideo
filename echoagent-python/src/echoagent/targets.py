"""Resolve only user-specified identifiers, never choose between ambiguous videos."""

import re
from dataclasses import dataclass

from .business import valid_id
from .contracts import AgentError

_VIDEO_NUMBER = (
    r"([0-9]+)(?![0-9.\-/年月]|\s*(?:秒|s\b|分(?!析|别)|[:：]\d"
    r"|[到至~～—–-]\s*第?\d+(?:\.\d+)?\s*(?:秒|s\b)))"
)
_ID_LABEL = r"(?:/video/|(?:视频|直播间)\s*(?:ID|编号|序号|#)|编号为|(?<![a-z0-9_])video_?id)"
_LABELLED_TARGET = re.compile(_ID_LABEL + r"\s*(?=[:：=#为0-9a-z_+\-])", re.IGNORECASE)
_VIDEO = re.compile(
    rf"(?:{_ID_LABEL}|(?:视频|直播间)(?:\s*号)?)\s*[:：=#为]?\s*" + _VIDEO_NUMBER,
    re.IGNORECASE,
)
_ALSO_VIDEO = re.compile(
    r"\s*(?:和|与|及|以及|还有|、|，|,|&)\s*#?" + _VIDEO_NUMBER + r"(?!\s*[日号条个句])",
    re.IGNORECASE,
)


def explicit_ids(message: str) -> set[str]:
    """A list like 视频1001和1002 names both targets even if only one is labelled."""
    ids = set()
    for match in _VIDEO.finditer(message):
        ids.add(match[1])
        while extra := _ALSO_VIDEO.match(message, match.end()):
            ids.add(extra[1])
            match = extra
    return ids


def unresolved_id(message: str) -> bool:
    """An explicit but unusable identifier must not fall back to page or history."""
    for label in _LABELLED_TARGET.finditer(message):
        value = _VIDEO.match(message, label.start())
        if not value or not valid_id(value[1]) or re.match(r"[a-zA-Z_]", message[value.end() :]):
            return True
    return False


@dataclass(frozen=True, slots=True)
class VideoTarget:
    explicit: frozenset[str]
    video_id: str | None
    conflict: bool


def resolve(
    message: str,
    page: str | None = None,
    *,
    fallback: str | None = None,
    supplied: frozenset[str] = frozenset(),
) -> VideoTarget:
    """Explicit IDs must agree with the page. Only the caller may opt into history."""
    ids = frozenset(explicit_ids(message)) | supplied
    candidate = next(iter(ids), page if page is not None else fallback)
    conflict = (
        len(ids) > 1
        or (page is not None and page != candidate)
        or (candidate is not None and not valid_id(candidate))
        or unresolved_id(message)
    )
    return VideoTarget(ids, None if conflict else candidate, conflict)


@dataclass(frozen=True, slots=True)
class VideoAccess:
    """A required permission, never a cached authorization decision."""

    video_id: str
    readable: bool = False

    def __post_init__(self):
        if not valid_id(self.video_id) or type(self.readable) is not bool:
            raise AgentError("INVALID_EVIDENCE")

    @classmethod
    def for_kind(cls, video_id: str, kind: str):
        # Drafts and audience data still require ownership, even when a
        # readable video is one of the inputs.
        return cls(video_id, kind in {"video", "transcript"})

    def metadata(self, version=None):
        grant = {"videoId": self.video_id, "readable": self.readable}
        if version:
            grant["videoEvidence"] = {"videoId": self.video_id, "sourceVersion": version}
        return grant

    async def require(self, bridge, principal):
        await bridge.require(principal, self.video_id, readable=self.readable)

    @classmethod
    def from_metadata(cls, meta):
        vid = meta.get("videoId")
        evidence = meta.get("videoEvidence")
        if vid is None and evidence is None:
            return None
        # Older website records may use a JSON integer for the primary ID.
        if type(vid) is int:
            vid = str(vid)
        if evidence is not None and (not isinstance(evidence, dict) or evidence.get("videoId") != vid):
            raise AgentError("INVALID_EVIDENCE")
        return cls(vid, meta.get("readable", False))
