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
                stages = []
                async with asyncio.timeout(5):
                    while True:
                        event = json.loads(await ws.recv())
                        data = event["data"]
                        if data.get("progress"):
                            stages.append(data["progress"])
                        if event["type"] == "computer.commands":
                            for cmd in data["cmds"]:
                                assert cmd.get("navigate") and cmd["mode"] == mode
                                lines.append(cmd["line"])
                                await ack(ws, cmd)
                        if event["type"] == "task.updated" and data["title"] == text and data["state"] in ("done", "stopped"):
                            break
                assert stages[0] == "Brain · 正在解析指令"
                assert "Brain · 查询浏览器索引" in stages
                if "未知" in text:
                    assert not lines and data["state"] == "stopped"
                else:
                    assert stages[-1].endswith("1/1 · 打开网页")
                    assert lines == ['open "https://www.example.org/"']

    asyncio.run(run())


def test_refresh_deep_links_and_removal(tmp_path):
    from openskydive.server.site_index import Index, page_for

    idx = Index(tmp_path)
    with sqlite3.connect(tmp_path / "History") as db:
        db.execute("create table urls(title, url, hidden, last_visit_time, visit_count)")
        db.execute("insert into urls values ('项目概览','https://work.example/a/overview?token=a',0,3,5)")
        db.commit()
        assert idx.refresh()
        assert page_for("项目概览", idx.read()).url == "https://work.example/a/overview"
        assert not idx.refresh()
        db.execute("delete from urls")
        db.commit()
        entry = {"type": "url", "name": "内部报表", "url": "http://work.example/#/reports/week"}
        (tmp_path / "Bookmarks").write_text(json.dumps({"roots": {"bar": entry}}))
        assert idx.refresh()
        assert page_for("项目概览", idx.read()) is None
        assert page_for("内部报表", idx.read()).url == entry["url"]


def test_close_named_tab_instead_of_browser(monkeypatch):
    from openskydive.server import local_planner
    from test_instant import client, send, until, ack

    monkeypatch.setattr(local_planner, "expand_site_name", lambda _: "哔哩哔哩")

    async def run():
        async with client("background", app_names={"浏览器": "Google Chrome"}, provider="local-commands:qwen3-0.6b",
                          decider="local") as (ws, session):
            session.capabilities.update({"app.control", "commands.only"})
            for text in ("关闭浏览器的哔哩哔哩。", "关闭到浏览器里面的B站。", "关闭 B 站的页面。", "把刚刚哔哩哔哩的页面关闭"):
                await send(ws, "input.text.append", text=text)
                cmd = (await asyncio.wait_for(until(ws, "computer.commands"), 3))["cmds"][0]
                assert cmd["line"] == 'app "close_tab 哔哩哔哩"'
                await ack(ws, cmd)
                await until(ws, "task.updated", state="done", title=text)

    asyncio.run(run())


def test_shared_browser_target(tmp_path, monkeypatch):
    from openskydive.server.local_planner import resolve

    monkeypatch.setattr(navigation, "_PROFILE", tmp_path)
    entry = {"type": "url", "name": "交付平台", "url": "https://alpha.example/#/projects"}
    (tmp_path / "Bookmarks").write_text(json.dumps({"roots": {"bar": entry}}))
    names = {"浏览器": "Google Chrome"}
    for text in ["用浏览器看一下alpha管理后台", "浏览器打开alpha管理后台", "看浏览器里的交付平台", "看看交付平台的网页"]:
        assert resolve(text, names)[1][0].text == entry["url"]
    for text in ["关闭浏览器的alpha管理后台", "浏览器关闭alpha管理后台", "把交付平台的页面关闭"]:
        assert resolve(text, names)[1][0].text == "close_tab 交付平台"


def test_short_and_full_name_in_one_spoken_request(monkeypatch):
    from openskydive.server import local_planner, intent_router

    monkeypatch.setattr(navigation, "sites", lambda _: [
        ("星空视频 - 首页", "https://www.example.org/", False)])
    monkeypatch.setattr(local_planner, "expand_site_name", lambda short: "星空视频")
    for phrase in ["打开X站，星空视频。", "打开X站星空视频", "浏览器打开 x 站。星空视频"]:
        _, steps = local_planner.resolve(phrase, {"浏览器": "Google Chrome"})
        assert [(s.kind, s.text) for s in steps] == [("website", "https://www.example.org/")]
    assert not intent_router.repeated_site("打开X站，打开微信")
