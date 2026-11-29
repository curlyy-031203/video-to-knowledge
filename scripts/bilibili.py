"""Public Bilibili adapter, adapted in part from bili-note (MIT).

Upstream: Rimagination/bili-note at 08fe81297ef876a668a7e187409fa2c3366b9faa.
See references/bili-note-LICENSE.txt.
"""

import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://api.bilibili.com"
VIDEO_ID = r"(?:BV[A-Za-z0-9]{10}|av[0-9]+)"
VIDEO_HOSTS = {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
CDN_HOSTS = ("bilivideo.com", "bilivideo.cn", "hdslb.com", "bilibili.com", "biliapi.net")
USER_AGENT = "Mozilla/5.0"
NETWORK_ERRORS = (HTTPError, URLError, TimeoutError, OSError, ValueError)


def checked_url(url, hosts):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https" or parsed.username is not None or parsed.password is not None
        or parsed.port not in (None, 443) or not parsed.hostname
        or not any(parsed.hostname == host or parsed.hostname.endswith("." + host) for host in hosts)
    ):
        raise ValueError("媒体或重定向链接不在支持的 B 站 HTTPS 域名内。")
    return url


class CheckedRedirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_public(url, hosts, referer="https://www.bilibili.com/"):
    request = Request(checked_url(url, hosts), headers={
        "User-Agent": USER_AGENT, "Referer": referer, "Accept": "*/*",
    })
    return build_opener(CheckedRedirect(hosts)).open(request, timeout=25)


def request_json(url, hosts, referer):
    with open_public(url, hosts, referer) as response:
        data = response.read(24_000_001)
    if len(data) > 24_000_000:
        raise ValueError("B 站 JSON 响应超出大小上限。")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("B 站返回的 JSON 格式无效。")
    return result


def api(path, params, referer="https://www.bilibili.com/"):
    result = request_json(f"{BASE}{path}?{urlencode(params)}", ("api.bilibili.com",), referer)
    if result.get("code") != 0 or not isinstance(result.get("data"), dict):
        raise ValueError(f"B 站接口 {path} 返回代码 {result.get('code')}。")
    return result["data"]


def video_url(bvid, part=None):
    return f"https://www.bilibili.com/video/{bvid}/" + (f"?p={part}" if part else "")


def parse_source(source, *, resolve_short=True):
    source = source.strip()
    if re.fullmatch(VIDEO_ID, source):
        return source, None
    if source.startswith(("www.bilibili.com/", "m.bilibili.com/", "bilibili.com/", "b23.tv/")):
        source = "https://" + source
    if source.startswith("http://"):
        source = "https://" + source[7:]
    parsed = urlsplit(source)
    if parsed.hostname == "b23.tv" and re.fullmatch(r"/[A-Za-z0-9_-]+/?", parsed.path):
        if not resolve_short:
            raise ValueError("离线命令请使用 prepare 返回的标准 BV 链接。")
        checked_url(source, ("b23.tv",))
        return short_redirect("https://" + parsed.netloc + parsed.path)
    match = re.fullmatch(rf"/video/({VIDEO_ID})/?", parsed.path)
    if parsed.hostname not in VIDEO_HOSTS or not match:
        raise ValueError("请输入 B 站普通投稿的 BV/av 号、视频链接或 b23.tv 短链。")
    checked_url(source, VIDEO_HOSTS)
    part = parse_qs(parsed.query, keep_blank_values=True).get("p")
    if part and (len(part) != 1 or not re.fullmatch(r"[1-9][0-9]{0,5}", part[0])):
        raise ValueError("链接中的 p 必须是正整数。")
    return match[1], int(part[0]) if part else None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def short_redirect(url):
    try:
        with build_opener(NoRedirect()).open(
            Request(url, headers={"User-Agent": USER_AGENT}), timeout=15
        ):
            pass
    except HTTPError as error:
        location = error.headers.get("Location")
        if 300 <= error.code < 400 and location:
            target = urljoin(url, location)
            if urlsplit(target).hostname in VIDEO_HOSTS:
                return parse_source(target)
        raise ValueError(f"b23.tv 短链解析失败（HTTP {error.code}），请使用完整视频链接。") from None
    raise ValueError("b23.tv 没有提供视频跳转，请使用完整视频链接。")


def metadata(video_id):
    params = {"bvid": video_id} if video_id.startswith("BV") else {"aid": video_id[2:]}
    view = api("/x/web-interface/view", params)
    bvid = view["bvid"]
    if not re.fullmatch(r"BV[A-Za-z0-9]{10}", bvid):
        raise ValueError("B 站没有返回有效 BV 号。")
    pages = [
        {"part": int(page["page"]), "title": page.get("part") or view["title"],
         "duration": int(page["duration"]), "cid": int(page["cid"]),
         "url": video_url(bvid, int(page["page"]))}
        for page in view.get("pages", [])
    ]
    if not pages:
        raise ValueError("B 站没有返回可处理的分 P。")
    published = view.get("pubdate")
    return {
        "id": bvid, "title": view["title"], "author": (view.get("owner") or {}).get("name"),
        "published": datetime.fromtimestamp(
            published, timezone(timedelta(hours=8))
        ).isoformat(timespec="seconds") if published else None,
        "source": video_url(bvid), "pages": pages,
    }


def subtitle_tracks(bvid, page):
    data = api("/x/player/v2", {"bvid": bvid, "cid": page["cid"]}, page["url"])
    return (data.get("subtitle") or {}).get("subtitles") or [], data.get("need_login_subtitle")


def subtitle_payload(track, page):
    url = track["subtitle_url"]
    if url.startswith("//"):
        url = "https:" + url
    if url.startswith("http://"):
        url = "https://" + url[7:]
    return request_json(url, CDN_HOSTS, page["url"])


def download_dash(bvid, page, directory, kind):
    play = api("/x/player/playurl", {
        "bvid": bvid, "cid": page["cid"], "qn": 16, "fnval": 16, "fourk": 1,
    }, page["url"])
    dash = (play.get("dash") or {}).get(kind) or []
    if kind == "video":
        # Low resolution suffices for frame selection. Prefer AVC for compatibility.
        dash = sorted(dash, key=lambda item: (not item.get("codecs", "").startswith("avc"),
                                               item.get("height", 0)))
    else:
        dash = sorted(dash, key=lambda item: item.get("bandwidth", 0), reverse=True)
    if not dash:
        raise ValueError(f"公开播放接口没有可用的 {kind} 流。")
    track = dash[0]
    url = track.get("baseUrl") or track.get("base_url") or ""
    if url.startswith("//"):
        url = "https:" + url
    target = directory / ("public.m4a" if kind == "audio" else "public.mp4")
    with open_public(url, CDN_HOSTS, page["url"]) as response, target.open("wb") as output:
        if response.status != 200 or "text/" in response.headers.get("Content-Type", ""):
            raise ValueError(f"B 站媒体返回了意外响应（HTTP {response.status}）。")
        shutil.copyfileobj(response, output, length=1024 * 1024)
        length = response.headers.get("Content-Length")
    size = target.stat().st_size
    if not size or (length and size != int(length)):
        raise ValueError("B 站媒体下载不完整。")
    return target
