"""Telegram Mini App chapter reader served by the bot process."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Awaitable, Callable

from aiohttp import web

_SESSIONS: dict[str, dict[str, Any]] = {}
_SERVER_RUNNER: web.AppRunner | None = None
_SESSION_TTL = 2 * 60 * 60
_IMAGE_LOADER: Callable[[str, dict], Awaitable[list[str]]] | None = None
_BOT_TOKEN = ""


def create_read_session(user_id: int, source: str, chapters: list[dict], title: str) -> str:
    now = time.time()
    for key, value in list(_SESSIONS.items()):
        if value.get("expires", 0) <= now:
            _SESSIONS.pop(key, None)
    token = secrets.token_urlsafe(32)
    _SESSIONS[token] = {
        "user_id": int(user_id),
        "source": str(source),
        "chapters": [dict(ch) for ch in chapters],
        "title": str(title or "Manga")[:160],
        "created": now,
        "expires": now + _SESSION_TTL,
        "images": {},
        "locks": {},
    }
    return token


def _telegram_user_id(init_data: str) -> int | None:
    if not _BOT_TOKEN or not init_data or len(init_data) > 8192:
        return None
    from urllib.parse import parse_qsl
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        received_hash = values.pop("hash", "")
        if not received_hash:
            return None
        data_check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
        secret_key = hmac.new(b"WebAppData", _BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received_hash):
            return None
        auth_date = int(values.get("auth_date", "0"))
        if auth_date <= 0 or abs(time.time() - auth_date) > 24 * 60 * 60:
            return None
        user = json.loads(values.get("user", "{}"))
        return int(user["id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def _authorized(request: web.Request, token: str) -> dict | None:
    session = _SESSIONS.get(token)
    if not session or session["expires"] <= time.time():
        _SESSIONS.pop(token, None)
        return None
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    uid = _telegram_user_id(init_data)
    if uid is None or uid != session["user_id"]:
        return None
    return session


_READER_HTML = r"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#101114"><title>قارئ المانجا</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101114;color:#f4f4f5;font-family:system-ui,-apple-system,sans-serif}
header{position:sticky;top:0;z-index:5;background:#17181d;padding:10px 14px;display:flex;align-items:center;gap:10px;border-bottom:1px solid #292a30}
#title{font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1}#counter{font-size:12px;color:#aaa}
#chapters{display:flex;gap:6px;overflow:auto;padding:8px;background:#17181d}
button{border:0;border-radius:9px;padding:8px 12px;background:#30323a;color:white;white-space:nowrap}
button.active{background:#6753d8}main{max-width:900px;margin:auto}img{display:block;width:100%;height:auto;min-height:120px;object-fit:contain;background:#191a1f}
.status{text-align:center;color:#aaa;padding:24px;font-size:14px}.error{color:#ff8585}
</style></head>
<body>
<header><div id="title">قارئ المانجا</div><div id="counter"></div></header>
<nav id="chapters"></nav><main id="pages"><div class="status">جارٍ تجهيز الفصل...</div></main>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script>
(() => {
 const tg=window.Telegram&&Telegram.WebApp; if(tg){tg.ready();tg.expand();if(tg.setHeaderColor)tg.setHeaderColor('#17181d');}
 const token=location.pathname.split('/').filter(Boolean).pop();
 const initData=tg?tg.initData:'';
 const headers={'X-Telegram-Init-Data':initData};
 const title=document.getElementById('title'),nav=document.getElementById('chapters'),pages=document.getElementById('pages'),counter=document.getElementById('counter');
 let chapters=[],current=0;
 function status(text,error=false){pages.innerHTML='';const d=document.createElement('div');d.className='status'+(error?' error':'');d.textContent=text;pages.appendChild(d);}
 async function openChapter(index){
  current=index;nav.querySelectorAll('button').forEach((b,i)=>b.classList.toggle('active',i===index));
  pages.innerHTML='';counter.textContent='الفصل '+(index+1)+' / '+chapters.length;
  status('جارٍ استخراج صور الفصل...');
  try{
   const res=await fetch('/api/reader/'+encodeURIComponent(token)+'/chapter/'+index,{headers});
   const data=await res.json();if(!res.ok)throw new Error(data.error||'تعذر تحميل الفصل');
   pages.innerHTML='';
   if(!data.images||!data.images.length)throw new Error('لا توجد صور لهذا الفصل');
   data.images.forEach((url,i)=>{const img=document.createElement('img');img.loading=i<2?'eager':'lazy';img.alt='صفحة '+(i+1);img.src=url;pages.appendChild(img);});
   counter.textContent='الفصل '+(index+1)+' / '+chapters.length+' · '+data.images.length+' صفحة';
   window.scrollTo(0,0);
  }catch(e){status(e.message||'حدث خطأ',true);}
 }
 async function init(){
  try{
   if(!initData)throw new Error('افتح القارئ من داخل تيليجرام');
   const res=await fetch('/api/reader/'+encodeURIComponent(token),{headers});
   const data=await res.json();if(!res.ok)throw new Error(data.error||'جلسة القراءة غير صالحة');
   title.textContent=data.title||'قارئ المانجا';chapters=data.chapters||[];
   nav.innerHTML='';
   chapters.forEach((ch,i)=>{const b=document.createElement('button');b.textContent=ch.title||('فصل '+(i+1));b.addEventListener('click',()=>openChapter(i));nav.appendChild(b);});
   if(chapters.length)openChapter(0);else status('لا توجد فصول');
  }catch(e){status(e.message||'تعذر فتح القارئ',true);}
 }
 init();
})();
</script></body></html>"""


async def _reader_page(request: web.Request) -> web.Response:
    token = request.match_info["token"]
    if token not in _SESSIONS or _SESSIONS[token]["expires"] <= time.time():
        return web.Response(text="انتهت صلاحية جلسة القراءة.", status=404, content_type="text/plain")
    return web.Response(text=_READER_HTML, content_type="text/html", headers={"Cache-Control": "no-store"})


async def _session_info(request: web.Request) -> web.Response:
    token = request.match_info["token"]
    session = _authorized(request, token)
    if not session:
        return web.json_response({"error": "جلسة القراءة غير صالحة أو انتهت."}, status=403)
    return web.json_response({
        "title": session["title"],
        "chapters": [
            {"title": str(ch.get("display_text") or ch.get("number") or ch.get("title") or f"Chapter {i+1}")[:80]}
            for i, ch in enumerate(session["chapters"])
        ],
    }, headers={"Cache-Control": "no-store"})


async def _chapter_images(request: web.Request) -> web.Response:
    token = request.match_info["token"]
    session = _authorized(request, token)
    if not session:
        return web.json_response({"error": "جلسة القراءة غير صالحة أو انتهت."}, status=403)
    try:
        index = int(request.match_info["index"])
    except ValueError:
        return web.json_response({"error": "رقم الفصل غير صحيح."}, status=400)
    chapters = session["chapters"]
    if index < 0 or index >= len(chapters):
        return web.json_response({"error": "الفصل غير موجود."}, status=404)
    if index not in session["images"]:
        lock = session["locks"].setdefault(index, asyncio.Lock())
        async with lock:
            if index not in session["images"]:
                if _IMAGE_LOADER is None:
                    return web.json_response({"error": "خدمة القراءة غير جاهزة."}, status=503)
                try:
                    urls = await _IMAGE_LOADER(session["source"], chapters[index])
                    if not urls:
                        raise RuntimeError("لا توجد صور للفصل")
                    session["images"][index] = list(urls)
                except Exception:
                    return web.json_response({"error": "تعذر استخراج صور الفصل حالياً. حاول مجدداً."}, status=502)
    return web.json_response({"images": session["images"][index]}, headers={"Cache-Control": "no-store"})


async def start_reader_server(bot_token: str, image_loader: Callable[[str, dict], Awaitable[list[str]]]) -> None:
    global _SERVER_RUNNER, _IMAGE_LOADER, _BOT_TOKEN
    if _SERVER_RUNNER is not None:
        return
    _BOT_TOKEN = str(bot_token or "")
    _IMAGE_LOADER = image_loader
    app = web.Application(client_max_size=16 * 1024)
    app.router.add_get("/reader/{token}", _reader_page)
    app.router.add_get("/api/reader/{token}", _session_info)
    app.router.add_get("/api/reader/{token}/chapter/{index}", _chapter_images)
    _SERVER_RUNNER = web.AppRunner(app, access_log=None)
    await _SERVER_RUNNER.setup()
    site = web.TCPSite(
        _SERVER_RUNNER,
        os.getenv("WEB_APP_HOST", "127.0.0.1"),
        int(os.getenv("WEB_APP_PORT", "8080")),
    )
    await site.start()


async def stop_reader_server() -> None:
    global _SERVER_RUNNER
    runner = _SERVER_RUNNER
    _SERVER_RUNNER = None
    if runner is not None:
        await runner.cleanup()
