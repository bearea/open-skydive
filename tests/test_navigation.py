import asyncio
import json
import sqlite3

import pytest

from openskydive.server import navigation


def test_local_sources_and_no_replayed_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(navigation, "_PROFILE", tmp_path)
    root = {"children": [{"type": "url", "name": "交付平台", "url": "http://alpha.internal/#/projects"}]}
    (tmp_path / "Bookmarks").write_text(json.dumps({"roots": {"bar": root}}))
    db = sqlite3.connect(tmp_path / "History")
    db.execute("create table urls(title, url, hidden, last_visit_time)")
    db.execute("insert into urls values ('星空', 'https://sky.example/?secret=1',0,1)")
    db.commit()
    db.close()
    assert navigation.candidates("浏览器打开alpha管理后台") == [("交付平台", "http://alpha.internal/#/projects")]
    assert navigation.candidates("打开星空")[0][1] == "https://sky.example/"
    assert navigation.candidates("请访问docs.example.org") == [("用户提供", "https://docs.example.org")]
    assert not navigation.candidates("浏览器打开未知后台")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "https://user@site.test", "https://a.test/#token", "https://x/?key=1"])
def test_reject_unsafe_targets(url):
    assert not navigation.safe(url)


@pytest.mark.parametrize("answer", ["2", "0", "https://made-up.example", '1\nopen "Terminal"'])
def test_model_cannot_invent_a_destination(answer):
    class Provider:
        async def stream(self, messages, **kwargs):
            yield answer

    assert asyncio.run(navigation.select(Provider(), "打开平台", [("平台", "https://example.org/")])) == ""
