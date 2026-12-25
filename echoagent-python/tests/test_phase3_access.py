"""A6 fixture boundaries. Run the website probe separately for end-to-end assertions."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def access(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import access_probe

    return access_probe


def test_only_generated_object_is_readable_and_replacement_changes_etag(access):
    obj = access.Fixture({}, b"red-blue", b"blue-red")
    with TestClient(access.object_app("fixture", "example", obj)) as client:
        path = "/fixture/synthetic.mp4"
        assert client.get(path).status_code == 403
        client.headers["Authorization"] = "Bearer login"
        assert client.head(path).status_code == 403
        client.headers["Authorization"] = "fixture Credential=example/"
        assert client.get("/fixture?location").status_code == 200
        assert client.get("/fixture").status_code == 404
        assert client.get("/fixture/other.mp4").status_code == 404
        assert client.put(path, content=b"other").status_code == 405
        old = client.head(path).raise_for_status()
        assert old.content == b"" and old.headers["content-length"] == "8"
        assert client.get(path).content == b"red-blue"
        obj.upload(reverse=True)
        replaced = client.get(path).raise_for_status()
        assert replaced.headers["content-length"] == old.headers["content-length"]
        assert replaced.headers["etag"] != old.headers["etag"] and replaced.content == b"blue-red"


@pytest.mark.parametrize(
    "flags",
    [
        ["--fixture-object-store"],
        ["--access-output", "run.json", "--ffmpeg", "ffmpeg"],
        ["--access-output", "run.json", "--fixture-object-store"],
        [
            "--access-output",
            "run.json",
            "--ffmpeg",
            "ffmpeg",
            "--fixture-object-store",
            "--minio-server",
            "m",
        ],
        [
            "--access-output",
            "run.json",
            "--ffmpeg",
            "ffmpeg",
            "--fixture-object-store",
            "--daily-output",
            "d",
        ],
        ["--access-output", "old.json", "--ffmpeg", "ffmpeg", "--fixture-object-store"],
    ],
)
def test_access_requires_explicit_fixture_and_new_output(access, tmp_path, flags, monkeypatch):
    from sessioncheck import check

    monkeypatch.chdir(tmp_path)
    Path("old.json").write_text("old")
    monkeypatch.setattr(sys, "argv", ["check", "--jdk-home", ".", "--mysql-home", ".", *flags])
    with pytest.raises(SystemExit) as end:
        check.main()
    assert end.value.code == 2 and Path("old.json").read_text() == "old"
