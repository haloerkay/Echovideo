"""Checks on the isolated media fixture itself. No JDK, FFmpeg, database or user content required."""

import base64
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import media_probe

    return media_probe


def message(colour, *, size=(640, 360)):
    out = BytesIO()
    Image.new("RGB", size, colour).save(out, "JPEG")
    encoded = base64.b64encode(out.getvalue()).decode()
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}}


def payload(frame):
    data = [{"type": "text", "text": "转写资料："}, {"type": "text", "text": "atMs=234"}, frame]
    return {
        "model": "fixture-jpeg-colour",
        "messages": [{"role": "system"}, {"role": "user", "content": data}],
    }


def test_loopback_vision_reads_only_each_real_frame_and_its_timestamp(probe):
    seen = []
    with probe.serving(probe.vision("local", seen)) as address:
        assert address.startswith("http://127.0.0.1:")
        with httpx.Client(base_url=address, trust_env=False) as client:
            endpoint = "/v1/chat/completions"
            for headers in ({}, {"Authorization": "Bearer website"}, [("Authorization", "Bearer local")] * 2):
                assert client.post(endpoint, json=payload(message("red")), headers=headers).status_code == 401
            assert not seen
            client.headers["Authorization"] = "Bearer local"
            body = payload(message("blue"))
            body["messages"][1]["content"] += [{"type": "text", "text": "atMs=941"}, message("red")]
            response = client.post(endpoint, json=body).raise_for_status()
            answer = json.loads(response.json()["choices"][0]["message"]["content"])
            assert seen == [answer]
            assert answer["moments"] == [
                {"atMs": 234, "observation": "蓝色"},
                {"atMs": 941, "observation": "红色"},
            ]


@pytest.mark.parametrize(
    "frame",
    [
        message("green"),
        message("blue", size=(320, 180)),
        {"type": "image_url", "image_url": {"url": "https://example.invalid/not-a-frame"}},
    ],
)
def test_jpeg_probe_rejects_wrong_colour_size_and_non_inline_source(probe, frame):
    with pytest.raises(AssertionError):
        probe.observe(payload(frame))


def test_fixture_rejects_spurious_audio_transcript(probe):
    body = payload(message("red"))
    body["messages"][1]["content"][0]["text"] += "Unverified"
    with pytest.raises(AssertionError):
        probe.observe(body)


def test_no_writes_to_existing_minio_or_reused_port(probe, tmp_path):
    proc = SimpleNamespace(poll=lambda: 0)
    objects = probe.Objects(proc, None, {}, None, None)
    with pytest.raises(RuntimeError, match="no longer"):
        objects.upload()
    marker = tmp_path / ".minio.sys/format.json"
    marker.parent.mkdir()
    marker.touch()
    with pytest.raises(RuntimeError, match="initialize"):
        probe.wait_for_storage(proc, tmp_path, None)
    with pytest.raises(RuntimeError, match="empty"):
        probe.wait_for_storage(
            SimpleNamespace(poll=lambda: None), tmp_path, SimpleNamespace(list_buckets=lambda: ["old"])
        )


@pytest.mark.parametrize("optional", [["--ffmpeg", "ffmpeg"], ["--minio-server", "minio"]])
def test_incomplete_media_configuration_never_falls_back_to_mock_sessions(probe, monkeypatch, optional):
    from sessioncheck import check

    monkeypatch.setattr("sys.argv", ["check", "--jdk-home", "jdk", "--mysql-home", "mysql", *optional])
    with pytest.raises(SystemExit) as exc:
        check.main()
    assert exc.value.code == 2
