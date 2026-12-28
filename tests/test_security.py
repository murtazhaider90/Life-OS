import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.documents import MAX_UNZIPPED, extract


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize("headers,code", [
    ({"Host": "evil.example"}, 421), ({"Origin": "https://evil.example"}, 403), ({"Origin": "null"}, 403), ({"Sec-Fetch-Site": "cross-site"}, 403),
    ({"Origin": "http://testserver:9999"}, 403), ({"Origin": "chrome-extension://abc"}, 403), ({"Origin": "http://testserver"}, 200), ({}, 200)])
def test_other_sites_cannot_reach_the_api(client, headers, code):
    assert client.post("/api/activity/retention/prune", headers=headers).status_code == code


def test_extension_may_only_post_activity(client):
    r = client.post("/api/activity/events/bulk", headers={"Origin": "chrome-extension://abc"}, json={"events": []})
    assert r.status_code == 422  # reached validation, so it was let through


def test_remote_callers_need_the_token(monkeypatch):
    from app.config import get_settings
    with TestClient(app, client=("192.168.1.9", 5000)) as c:
        assert c.get("/api/tasks").status_code == 401
        monkeypatch.setattr(get_settings(), "api_token", "long-token")
        assert c.get("/api/tasks").status_code == 401
        assert c.get("/api/tasks", headers={"Authorization": "Bearer é".encode()}).status_code == 401
        assert c.get("/api/tasks", headers={"Authorization": "Bearer long-token"}).status_code == 200


def test_page_forbids_inline_script(client):
    r = client.get("/")
    assert "script-src 'self'" in r.headers["content-security-policy"] and "<script>" not in r.text


@pytest.mark.parametrize("path", ["../../etc", "relative/folder", "/", "/definitely/not/here"])
def test_folder_import_refuses_unsafe_paths(client, path):
    assert client.post("/api/library/folders", json={"path": path}).status_code == 422


def test_backup_restore_refuses_traversal(client):
    assert client.post("/api/backups/..%2F..%2Fetc%2Fpasswd/restore").status_code in {404, 422}


def test_zip_bomb_is_refused(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"0" * 2_000_000)
    monkeypatch.setattr("app.services.documents.MAX_UNZIPPED", 1_000_000)
    with pytest.raises(ValueError, match="unsafe size"):
        extract("x.docx", buf.getvalue())
    assert MAX_UNZIPPED > 1_000_000


@pytest.mark.parametrize("name", ["a.pdf", "a.docx", "a.pptx", "a.xlsx", "a.png"])
def test_garbage_files_fail_cleanly(client, name):
    r = client.post("/api/course/documents", files={"file": (name, b"\x00\x01garbage" * 50)})
    assert r.status_code == 415 and "Traceback" not in r.text
