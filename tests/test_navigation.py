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


@pytest.mark.parametrize("mode", ["background", "dry-run"])
def test_spoken_homepage_never_falls_back_to_app_only(monkeypatch, mode):
    from openskydive.server import local_planner
    from test_instant import ack, client, send

    monkeypatch.setattr(navigation, "sites", lambda _: [
        ("消息中心 - 星空视频", "https://message.example.org/", False),
        ("星空视频 - 首页", "https://www.example.org/", False),
    ])
    monkeypatch.setattr(local_planner, "expand_site_name", lambda short: "星空视频")

    async def run():
        async with client(mode, app_names={"浏览器": "Google Chrome"}, provider="local-commands:qwen3-0.6b",
                          decider="local") as (ws, session):
            session.capabilities.update({"app.control", "commands.only"})
            for text in ("浏览器打开星空视频。", "浏览器打开X站。", "打开浏览器，打开星空视频", "浏览器打开未知站点"):
                await send(ws, "input.text.append", text=text)
                lines = []
                async with asyncio.timeout(5):
                    while True:
                        event = json.loads(await ws.recv())
                        data = event["data"]
                        if event["type"] == "computer.commands":
                            for cmd in data["cmds"]:
                                assert cmd.get("navigate") and cmd["mode"] == mode
                                lines.append(cmd["line"])
                                await ack(ws, cmd)
                        if event["type"] == "task.updated" and data["title"] == text and data["state"] in ("done", "stopped"):
                            break
                if "未知" in text:
                    assert not lines and data["state"] == "stopped"
                else:
                    assert lines == ['open "https://www.example.org/"']

    asyncio.run(run())
