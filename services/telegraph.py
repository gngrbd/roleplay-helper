import html
import json
import os
import re
from html.parser import HTMLParser

import aiohttp

from core.utils import EMO_MARK, bot, kv_get, kv_set

TELEGRAPH = "https://api.telegra.ph"

_TGPH = {
    "b": "strong", "strong": "strong",
    "i": "em", "em": "em",
    "u": "u", "ins": "u",
    "s": "s", "strike": "s", "del": "s",
    "code": "code", "pre": "pre",
    "a": "a", "blockquote": "blockquote",
}


def strip_emo(t: str) -> str:
    return EMO_MARK.sub(lambda mm: mm.group(2), t or "")


def strip_html(h: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", h or ""))


def html_to_nick(h: str) -> str:
    """HTML ответа (с премиум-эмодзи) -> ник с метками ⟦id|эмодзи⟧ без тегов."""
    h = re.sub(
        r'<tg-emoji emoji-id="(\d+)">(.*?)</tg-emoji>',
        lambda mm: f"⟦{mm.group(1)}|{html.unescape(mm.group(2))}⟧",
        h or "",
    )
    return strip_html(h)


class _H2N(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = {"children": []}
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.stack[-1]["children"].append({"tag": "br"})
            return
        node = {"tag": _TGPH.get(tag, "_skip"), "children": []}
        if tag == "a" and dict(attrs).get("href"):
            node["attrs"] = {"href": dict(attrs)["href"]}
        self.stack[-1]["children"].append(node)
        self.stack.append(node)

    def handle_endtag(self, tag):
        if tag != "br" and len(self.stack) > 1:
            self.stack.pop()

    def handle_data(self, d):
        for i, part in enumerate(d.split("\n")):
            if i:
                self.stack[-1]["children"].append({"tag": "br"})
            if part:
                self.stack[-1]["children"].append(part)


def html_to_nodes(h: str) -> list[dict]:
    ps = _H2N()
    ps.feed(h or "")
    ps.close()

    def clean(ch):
        out = []
        for c in ch:
            if isinstance(c, str):
                out.append(c)
            elif c["tag"] == "_skip":
                out += clean(c["children"])
            elif "children" not in c:
                out.append(c)
            else:
                out.append({**c, "children": clean(c["children"])})
        return out

    blocks, run = [], []
    for k in clean(ps.root["children"]):
        if isinstance(k, dict) and k["tag"] in ("blockquote", "pre"):
            if run:
                blocks.append({"tag": "p", "children": run})
                run = []
            blocks.append(k)
        else:
            run.append(k)
    if run:
        blocks.append({"tag": "p", "children": run})
    return blocks or [{"tag": "p", "children": ["—"]}]


def anketa_nodes(a: dict, photo_urls: list[str]) -> list[dict]:
    nodes = [{"tag": "figure", "children": [{"tag": "img", "attrs": {"src": u}}]} for u in photo_urls]
    nodes.append({"tag": "p", "children": [{"tag": "strong", "children": [strip_html(a["fio"]) or "—"]}]})
    for key in ("age", "charac", "role", "bio", "head"):
        nodes += html_to_nodes(a[key])
    nodes.append({"tag": "p", "children": ["#" + a["hashtag"]]})
    nodes.append({"tag": "p", "children": [a["username"]]})
    return nodes


async def telegraph_token() -> str:
    tok = os.environ.get("TELEGRAPH_TOKEN") or kv_get("telegraph_token")
    if tok:
        return tok
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
        async with s.post(
            f"{TELEGRAPH}/createAccount",
            data={"short_name": "LogosBot", "author_name": "Логос"},
        ) as r:
            j = await r.json(content_type=None)
    if not j.get("ok"):
        raise RuntimeError(f"createAccount: {j}")
    kv_set("telegraph_token", j["result"]["access_token"])
    return j["result"]["access_token"]


async def telegraph_upload(file_id: str) -> str:
    buf = await bot.download(file_id)
    fd = aiohttp.FormData()
    fd.add_field("file", buf.read(), filename="photo.jpg", content_type="image/jpeg")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
        async with s.post("https://telegra.ph/upload", data=fd) as r:
            j = await r.json(content_type=None)
    if isinstance(j, list) and j and j[0].get("src"):
        return "https://telegra.ph" + j[0]["src"]
    raise RuntimeError(f"upload: {j}")


async def telegraph_publish(a: dict, photos: list[str]) -> tuple[str, int]:
    """Публикует статью в Telegraph. Возвращает (url, сколько фото не загрузилось)."""
    urls, failed = [], 0
    for f in photos:
        try:
            urls.append(await telegraph_upload(f))
        except Exception as e:
            failed += 1
            print(f"telegraph upload: {e}")
    tok = await telegraph_token()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
        async with s.post(
            f"{TELEGRAPH}/createPage",
            data={
                "access_token": tok,
                "title": (strip_html(a["fio"]) or "Анкета")[:256],
                "author_name": (a["username"] or "")[:128],
                "content": json.dumps(anketa_nodes(a, urls), ensure_ascii=False),
            },
        ) as r:
            j = await r.json(content_type=None)
    if not j.get("ok"):
        raise RuntimeError(f"createPage: {j.get('error') or j}")
    return j["result"]["url"], failed