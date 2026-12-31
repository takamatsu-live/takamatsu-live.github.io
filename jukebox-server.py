#!/usr/bin/env python3
"""RUFFHOUSE JUKEBOX local backend.

Runs only on the VAIO (127.0.0.1). The Plex token is stored in
~/.config/ruffhouse-jukebox/config.json with owner-only permissions and is
never sent to the browser.
"""
import json
import mimetypes
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765
BASE = Path(__file__).resolve().parent
VERSION = "2026-12-31-5"
CONFIG_DIR = Path.home() / ".config" / "ruffhouse-jukebox"
CONFIG_PATH = CONFIG_DIR / "config.json"
PRODUCT = "RUFFHOUSE JUKEBOX"

queue = []
now_playing = None
pending_pin = None


def load_config():
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"client_id": str(uuid.uuid4())}


def save_config(config):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(CONFIG_PATH, 0o600)


config = load_config()
if "client_id" not in config:
    config["client_id"] = str(uuid.uuid4())
    save_config(config)


def plex_headers(token=None):
    headers = {
        "Accept": "application/json",
        "X-Plex-Product": PRODUCT,
        "X-Plex-Version": "0.1",
        "X-Plex-Platform": "Linux",
        "X-Plex-Device": "VAIO Tap 20",
        "X-Plex-Device-Name": "RUFFHOUSE JUKEBOX",
        "X-Plex-Client-Identifier": config["client_id"],
    }
    if token:
        headers["X-Plex-Token"] = token
    return headers


def request_json(url, method="GET", token=None, data=None):
    body = None
    headers = plex_headers(token)
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read()
        return json.loads(raw.decode("utf-8")) if raw else {}


def server_request(path, params=None):
    if not config.get("server_url") or not config.get("token"):
        raise RuntimeError("Plex is not configured")
    url = config["server_url"].rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return request_json(url, token=config["token"])


def discover_server(account_token):
    resources = request_json(
        "https://plex.tv/api/v2/resources?includeHttps=1&includeRelay=1",
        token=account_token,
    )
    candidates = []
    for resource in resources:
        if "server" not in (resource.get("provides") or ""):
            continue
        if not resource.get("owned"):
            continue
        token = resource.get("accessToken") or account_token
        for connection in resource.get("connections") or []:
            uri = connection.get("uri")
            if not uri:
                continue
            score = 0
            if connection.get("local"):
                score += 100
            if not connection.get("relay"):
                score += 10
            if uri.startswith("http://"):
                score += 1
            candidates.append((score, resource.get("name") or "Plex", uri, token))
    if not candidates:
        raise RuntimeError("Owned Plex server was not found")
    candidates.sort(reverse=True)
    chosen = None
    attempts = []
    for score, name, uri, token in candidates:
        try:
            req = urllib.request.Request(uri.rstrip("/") + "/identity", headers=plex_headers(token))
            with urllib.request.urlopen(req, timeout=4) as response:
                attempts.append({"name": name, "uri": uri, "status": response.status})
                if response.status == 200:
                    chosen = (name, uri, token)
                    break
        except Exception as exc:
            attempts.append({"name": name, "uri": uri, "error": str(exc)})
            continue
    if not chosen:
        raise RuntimeError("Plex server connections were not reachable: " + json.dumps(attempts, ensure_ascii=False))
    name, uri, token = chosen
    config["server_name"] = name
    config["server_url"] = uri
    config["token"] = token
    save_config(config)


def track_from_metadata(item):
    duration_ms = int(item.get("duration") or 0)
    seconds = duration_ms // 1000
    return {
        "ratingKey": str(item.get("ratingKey")),
        "title": item.get("title") or "",
        "artist": item.get("grandparentTitle") or item.get("originalTitle") or "",
        "album": item.get("parentTitle") or "",
        "time": f"{seconds // 60}:{seconds % 60:02d}",
        "duration": seconds,
        "thumb": f"/api/thumb/{item.get('ratingKey')}" if item.get("thumb") else "",
    }


def music_section_key():
    sections = server_request("/library/sections")
    dirs = (sections.get("MediaContainer") or {}).get("Directory") or []
    music = next((d for d in dirs if d.get("type") == "artist"), None)
    return music["key"] if music else None


# --- Japanese reading search -------------------------------------------
# Display names stay as registered in Plex. For searching, each artist
# also gets reading aliases from Plex's sort title (often kana/romaji in
# iTunes data) converted to romaji, plus manual aliases below.
import time as _time

MANUAL_ALIASES = {
    "山下達郎": ["やましたたつろう", "yamashita tatsuro", "tatsuro yamashita"],
    "松任谷由実": ["まつとうやゆみ", "matsutoya yumi", "yumi matsutoya", "荒井由実", "arai yumi"],
    "竹内まりや": ["たけうちまりや", "takeuchi mariya", "mariya takeuchi"],
    "中島みゆき": ["なかじまみゆき", "nakajima miyuki", "miyuki nakajima"],
    "桑田佳祐": ["くわたけいすけ", "kuwata keisuke", "keisuke kuwata"],
    "井上陽水": ["いのうえようすい", "inoue yosui", "yosui inoue"],
    "小田和正": ["おだかずまさ", "oda kazumasa", "kazumasa oda"],
    "鈴木雅之": ["すずきまさゆき", "suzuki masayuki", "masayuki suzuki"],
    "佐野元春": ["さのもとはる", "sano motoharu", "motoharu sano"],
    "大瀧詠一": ["おおたきえいいち", "otaki eiichi", "eiichi otaki"],
    "細野晴臣": ["ほそのはるおみ", "hosono haruomi", "haruomi hosono"],
    "坂本龍一": ["さかもとりゅういち", "sakamoto ryuichi", "ryuichi sakamoto"],
    "高橋幸宏": ["たかはしゆきひろ", "takahashi yukihiro", "yukihiro takahashi"],
    "矢野顕子": ["やのあきこ", "yano akiko", "akiko yano"],
    "忌野清志郎": ["いまわのきよしろう", "imawano kiyoshiro", "kiyoshiro imawano"],
    "甲斐よしひろ": ["かいよしひろ", "kai yoshihiro"],
    "浜田省吾": ["はまだしょうご", "hamada shogo", "shogo hamada"],
    "長渕剛": ["ながぶちつよし", "nagabuchi tsuyoshi", "tsuyoshi nagabuchi"],
    "吉田拓郎": ["よしだたくろう", "yoshida takuro", "takuro yoshida"],
    "松山千春": ["まつやまちはる", "matsuyama chiharu", "chiharu matsuyama"],
    "さだまさし": ["sadamasashi", "masashi sada"],
    "谷村新司": ["たにむらしんじ", "tanimura shinji", "shinji tanimura"],
    "堀内孝雄": ["ほりうちたかお", "horiuchi takao"],
    "財津和夫": ["ざいつかずお", "zaitsu kazuo"],
    "原田真二": ["はらだしんじ", "harada shinji"],
    "世良公則": ["せらまさのり", "sera masanori"],
    "Char": ["ちゃー", "竹中尚人"],
    "高中正義": ["たかなかまさよし", "takanaka masayoshi", "masayoshi takanaka"],
    "渡辺貞夫": ["わたなべさだお", "watanabe sadao", "sadao watanabe"],
    "日野皓正": ["ひのてるまさ", "hino terumasa", "terumasa hino"],
    "美空ひばり": ["みそらひばり", "misora hibari", "hibari misora"],
    "石原裕次郎": ["いしはらゆうじろう", "ishihara yujiro"],
    "北島三郎": ["きたじまさぶろう", "kitajima saburo"],
    "五木ひろし": ["いつきひろし", "itsuki hiroshi"],
    "森進一": ["もりしんいち", "mori shinichi"],
    "八代亜紀": ["やしろあき", "yashiro aki"],
    "都はるみ": ["みやこはるみ", "miyako harumi"],
    "山口百恵": ["やまぐちももえ", "yamaguchi momoe", "momoe yamaguchi"],
    "松田聖子": ["まつだせいこ", "matsuda seiko", "seiko matsuda"],
    "中森明菜": ["なかもりあきな", "nakamori akina", "akina nakamori"],
    "小泉今日子": ["こいずみきょうこ", "koizumi kyoko", "kyoko koizumi"],
    "中山美穂": ["なかやまみほ", "nakayama miho", "miho nakayama"],
    "工藤静香": ["くどうしずか", "kudo shizuka"],
    "南野陽子": ["みなみのようこ", "minamino yoko"],
    "浅香唯": ["あさかゆい", "asaka yui"],
    "斉藤由貴": ["さいとうゆき", "saito yuki"],
    "渡辺美里": ["わたなべみさと", "watanabe misato", "misato watanabe"],
    "岡村孝子": ["おかむらたかこ", "okamura takako"],
    "森高千里": ["もりたかちさと", "moritaka chisato", "chisato moritaka"],
    "今井美樹": ["いまいみき", "imai miki", "miki imai"],
    "辛島美登里": ["からしまみどり", "karashima midori"],
    "広瀬香美": ["ひろせこうみ", "hirose kohmi"],
    "大黒摩季": ["おおぐろまき", "oguro maki", "maki oguro"],
    "宇多田ヒカル": ["うただひかる", "utada hikaru", "hikaru utada"],
    "椎名林檎": ["しいなりんご", "shiina ringo", "ringo shiina"],
    "浜崎あゆみ": ["はまさきあゆみ", "hamasaki ayumi", "ayumi hamasaki"],
    "安室奈美恵": ["あむろなみえ", "amuro namie", "namie amuro"],
    "倖田來未": ["こうだくみ", "koda kumi", "kumi koda"],
    "大塚愛": ["おおつかあい", "otsuka ai", "ai otsuka"],
    "絢香": ["あやか", "ayaka"],
    "平井堅": ["ひらいけん", "hirai ken", "ken hirai"],
    "福山雅治": ["ふくやままさはる", "fukuyama masaharu", "masaharu fukuyama"],
    "槇原敬之": ["まきはらのりゆき", "makihara noriyuki", "noriyuki makihara"],
    "徳永英明": ["とくながひであき", "tokunaga hideaki"],
    "玉置浩二": ["たまきこうじ", "tamaki koji", "koji tamaki"],
    "久保田利伸": ["くぼたとしのぶ", "kubota toshinobu", "toshinobu kubota"],
    "山崎まさよし": ["やまざきまさよし", "yamazaki masayoshi"],
    "斉藤和義": ["さいとうかずよし", "saito kazuyoshi"],
    "奥田民生": ["おくだたみお", "okuda tamio", "tamio okuda"],
    "吉井和哉": ["よしいかずや", "yoshii kazuya"],
    "草野マサムネ": ["くさのまさむね", "kusano masamune"],
    "藤井フミヤ": ["ふじいふみや", "fujii fumiya"],
    "鈴木雅之": ["すずきまさゆき", "suzuki masayuki"],
    "安全地帯": ["あんぜんちたい", "anzen chitai"],
    "中島美嘉": ["なかしまみか", "nakashima mika", "mika nakashima"],
    "一青窈": ["ひととよう", "hitoto yo", "yo hitoto"],
    "鬼束ちひろ": ["おにづかちひろ", "onitsuka chihiro"],
    "元ちとせ": ["はじめちとせ", "hajime chitose"],
    "夏川りみ": ["なつかわりみ", "natsukawa rimi"],
    "島谷ひとみ": ["しまたにひとみ", "shimatani hitomi"],
    "華原朋美": ["かはらともみ", "kahara tomomi"],
    "小柳ゆき": ["こやなぎゆき", "koyanagi yuki"],
    "MISIA": ["みーしゃ", "misha"],
    "石川さゆり": ["いしかわさゆり", "ishikawa sayuri"],
    "坂本冬美": ["さかもとふゆみ", "sakamoto fuyumi"],
    "天童よしみ": ["てんどうよしみ", "tendo yoshimi"],
    "川中美幸": ["かわなかみゆき", "kawanaka miyuki"],
    "細川たかし": ["ほそかわたかし", "hosokawa takashi"],
    "前川清": ["まえかわきよし", "maekawa kiyoshi"],
    "布施明": ["ふせあきら", "fuse akira"],
    "尾崎紀世彦": ["おざききよひこ", "ozaki kiyohiko"],
    "加山雄三": ["かやまゆうぞう", "kayama yuzo"],
    "舟木一夫": ["ふなきかずお", "funaki kazuo"],
    "西郷輝彦": ["さいごうてるひこ", "saigo teruhiko"],
    "橋幸夫": ["はしゆきお", "hashi yukio"],
    "吉永小百合": ["よしながさゆり", "yoshinaga sayuri"],
    "倍賞千恵子": ["ばいしょうちえこ", "baisho chieko"],
    "由紀さおり": ["ゆきさおり", "yuki saori"],
    "研ナオコ": ["けんなおこ", "ken naoko"],
    "和田アキ子": ["わだあきこ", "wada akiko"],
    "小林幸子": ["こばやしさちこ", "kobayashi sachiko"],
    "松原健之": ["まつばらたけし", "matsubara takeshi"],
    "氷川きよし": ["ひかわきよし", "hikawa kiyoshi"],
    "三山ひろし": ["みやまひろし", "miyama hiroshi"],
    "山内惠介": ["やまうちけいすけ", "yamauchi keisuke"],
    "純烈": ["じゅんれつ", "junretsu"],
}

_KANA_ROMAJI = {
    "あ":"a","い":"i","う":"u","え":"e","お":"o",
    "か":"ka","き":"ki","く":"ku","け":"ke","こ":"ko",
    "さ":"sa","し":"shi","す":"su","せ":"se","そ":"so",
    "た":"ta","ち":"chi","つ":"tsu","て":"te","と":"to",
    "な":"na","に":"ni","ぬ":"nu","ね":"ne","の":"no",
    "は":"ha","ひ":"hi","ふ":"fu","へ":"he","ほ":"ho",
    "ま":"ma","み":"mi","む":"mu","め":"me","も":"mo",
    "や":"ya","ゆ":"yu","よ":"yo",
    "ら":"ra","り":"ri","る":"ru","れ":"re","ろ":"ro",
    "わ":"wa","を":"wo","ん":"n",
    "が":"ga","ぎ":"gi","ぐ":"gu","げ":"ge","ご":"go",
    "ざ":"za","じ":"ji","ず":"zu","ぜ":"ze","ぞ":"zo",
    "だ":"da","ぢ":"ji","づ":"zu","で":"de","ど":"do",
    "ば":"ba","び":"bi","ぶ":"bu","べ":"be","ぼ":"bo",
    "ぱ":"pa","ぴ":"pi","ぷ":"pu","ぺ":"pe","ぽ":"po",
    "きゃ":"kya","きゅ":"kyu","きょ":"kyo",
    "しゃ":"sha","しゅ":"shu","しょ":"sho",
    "ちゃ":"cha","ちゅ":"chu","ちょ":"cho",
    "にゃ":"nya","にゅ":"nyu","にょ":"nyo",
    "ひゃ":"hya","ひゅ":"hyu","ひょ":"hyo",
    "みゃ":"mya","みゅ":"myu","みょ":"myo",
    "りゃ":"rya","りゅ":"ryu","りょ":"ryo",
    "ぎゃ":"gya","ぎゅ":"gyu","ぎょ":"gyo",
    "じゃ":"ja","じゅ":"ju","じょ":"jo",
    "びゃ":"bya","びゅ":"byu","びょ":"byo",
    "ぴゃ":"pya","ぴゅ":"pyu","ぴょ":"pyo",
    "ふぁ":"fa","ふぃ":"fi","ふぇ":"fe","ふぉ":"fo",
    "うぃ":"wi","うぇ":"we","うぉ":"wo",
    "てぃ":"ti","でぃ":"di","とぅ":"tu","どぅ":"du",
    "しぇ":"she","ちぇ":"che","じぇ":"je",
}

def _to_hiragana(text):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)

def _kana_to_romaji(text):
    text = _to_hiragana(text)
    out, i = [], 0
    while i < len(text):
        if text[i] == "っ" and i + 1 < len(text):
            nxt = _KANA_ROMAJI.get(text[i+1:i+3]) or _KANA_ROMAJI.get(text[i+1])
            if nxt:
                out.append(nxt[0])
            i += 1
            continue
        if text[i] == "ー":
            if out and out[-1][-1] in "aiueo":
                out.append(out[-1][-1])
            i += 1
            continue
        two = _KANA_ROMAJI.get(text[i:i+2])
        if two:
            out.append(two); i += 2; continue
        one = _KANA_ROMAJI.get(text[i])
        out.append(one if one else text[i]); i += 1
    return "".join(out)

def _norm(text):
    text = _to_hiragana((text or "").lower())
    romaji = _kana_to_romaji(text)
    romaji = "".join(c for c in romaji if c.isalnum())
    # Long-vowel spelling variants: matsutouya/matsutoya, tatsurou/tatsuro.
    romaji = romaji.replace("ou", "o").replace("uu", "u").replace("oo", "o")
    return romaji

_artist_cache = {"at": 0, "items": []}

def _all_artists(section):
    now = _time.time()
    if _artist_cache["items"] and now - _artist_cache["at"] < 3600:
        return _artist_cache["items"]
    items, start = [], 0
    while True:
        data = server_request(
            f"/library/sections/{section}/all",
            {"type": 8, "X-Plex-Container-Start": start, "X-Plex-Container-Size": 1000},
        )
        batch = (data.get("MediaContainer") or {}).get("Metadata") or []
        items.extend(batch)
        if len(batch) < 1000:
            break
        start += len(batch)
    _artist_cache.update(at=now, items=items)
    return items

def _alias_artists(section, query):
    q = _norm(query)
    if len(q) < 2:
        return []
    hits = []
    for artist in _all_artists(section):
        names = [artist.get("title") or "", artist.get("titleSort") or ""]
        names += MANUAL_ALIASES.get(artist.get("title") or "", [])
        norms = [_norm(n) for n in names if n]
        # Also allow family/given order swap for manual romaji aliases.
        if any(q in n for n in norms):
            hits.append(artist)
    return hits[:3]


def search_tracks(query, offset=0, limit=60):
    section = music_section_key()
    if not section:
        return []
    if not query:
        # Recommendations: highest user-rated tracks first.
        data = server_request(
            f"/library/sections/{section}/all",
            {"type": 10, "sort": "userRating:desc", "X-Plex-Container-Start": offset, "X-Plex-Container-Size": 120},
        )
        items = (data.get("MediaContainer") or {}).get("Metadata") or []
        rated = [item for item in items if item.get("type") == "track" and float(item.get("userRating") or 0) > 0]
        if len(rated) < 60 and offset == 0:
            data = server_request(
                f"/library/sections/{section}/all",
                {"type": 10, "sort": "rating:desc", "X-Plex-Container-Start": 0, "X-Plex-Container-Size": 120},
            )
            items = (data.get("MediaContainer") or {}).get("Metadata") or []
            seen = {str(item.get("ratingKey")) for item in rated}
            for item in items:
                if item.get("type") == "track" and str(item.get("ratingKey")) not in seen:
                    rated.append(item)
        return [track_from_metadata(item) for item in rated[:60]]

    if len(query) < 2:
        return []
    found = []
    seen = set()
    alias_names = set()

    def add(items):
        for item in items or []:
            if item.get("type") != "track":
                continue
            key = str(item.get("ratingKey"))
            if key in seen:
                continue
            seen.add(key)
            found.append(track_from_metadata(item))

    # Artist match first: customers usually type an artist name.
    try:
        data = server_request(
            f"/library/sections/{section}/search",
            {"type": 8, "query": query, "X-Plex-Container-Start": 0, "X-Plex-Container-Size": 5},
        )
        artists = (data.get("MediaContainer") or {}).get("Metadata") or []
        qnorm = "".join(ch for ch in query.lower() if ch.isalnum())
        def artist_match(artist):
            name = "".join(ch for ch in (artist.get("title") or "").lower() if ch.isalnum())
            return qnorm in name or name in qnorm
        artists = [a for a in artists if artist_match(a)]
        seen_keys = {str(a.get("ratingKey")) for a in artists}
        for a in _alias_artists(section, query):
            alias_names.add((a.get("title") or "").lower())
            if str(a.get("ratingKey")) not in seen_keys:
                artists.append(a)
                seen_keys.add(str(a.get("ratingKey")))
        for artist in artists[:3]:
            leaves = server_request(
                f"/library/metadata/{artist['ratingKey']}/allLeaves",
                {"type": 10, "X-Plex-Container-Start": offset, "X-Plex-Container-Size": limit},
            )
            add((leaves.get("MediaContainer") or {}).get("Metadata") or [])
    except Exception:
        pass

    if offset:
        return found[:limit]
    # Track-title match.
    try:
        data = server_request(
            f"/library/sections/{section}/search",
            {"type": 10, "query": query, "X-Plex-Container-Start": 0, "X-Plex-Container-Size": 60},
        )
        add((data.get("MediaContainer") or {}).get("Metadata") or [])
    except Exception:
        pass

    # Plex hub search as a fallback for album and fuzzy matches.
    try:
        data = server_request("/hubs/search", {"query": query, "limit": 60})
        for hub in (data.get("MediaContainer") or {}).get("Hub") or []:
            add(hub.get("Metadata") or [])
    except Exception:
        pass

    q = query.lower()
    found.sort(key=lambda t: (
        0 if t["artist"].lower() in alias_names else 1 if q in t["artist"].lower() else 2 if q in t["title"].lower() else 3,
        t["artist"].lower(),
        t["album"].lower(),
        t["title"].lower(),
    ))
    return found[:limit]


def japanese_artists_page():
    section = music_section_key()
    rows = []
    for artist in _all_artists(section):
        title = artist.get("title") or ""
        if not any("\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff" for c in title):
            continue
        sort_title = artist.get("titleSort") or ""
        aliases = MANUAL_ALIASES.get(title, [])
        # Reading is usable when sort title differs and contains kana/romaji,
        # or a manual alias exists.
        usable = bool(aliases) or bool(sort_title and sort_title != title)
        rows.append((title, sort_title, " / ".join(aliases), usable))
    rows.sort(key=lambda r: (r[3], r[0]))
    missing = sum(1 for r in rows if not r[3])
    body = [f"<h1>邦楽アーティスト一覧（{len(rows)}組）</h1>",
            f"<p>読み検索が効かない可能性のある組: {missing}組（先頭に表示）</p>",
            "<table border=1 cellspacing=0 cellpadding=4>",
            "<tr><th>名前</th><th>Plex並び替え名</th><th>読み別名</th><th>読み検索</th></tr>"]
    for title, sort_title, aliases, usable in rows:
        mark = "○" if usable else "×"
        body.append(f"<tr><td>{title}</td><td>{sort_title}</td><td>{aliases}</td><td>{mark}</td></tr>")
    body.append("</table>")
    return "<html><head><meta charset=utf-8><title>邦楽アーティスト一覧</title></head><body>" + "".join(body) + "</body></html>"


def metadata(rating_key):
    data = server_request(f"/library/metadata/{urllib.parse.quote(str(rating_key))}")
    items = (data.get("MediaContainer") or {}).get("Metadata") or []
    if not items:
        raise RuntimeError("Track was not found")
    return items[0]


class Handler(BaseHTTPRequestHandler):
    server_version = "RuffhouseJukebox/0.1"

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args))

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def proxy(self, plex_path):
        url = config["server_url"].rstrip("/") + plex_path
        headers = plex_headers(config["token"])
        if self.headers.get("Range"):
            headers["Range"] = self.headers["Range"]
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                self.send_response(response.status)
                for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    value = response.headers.get(name)
                    if value:
                        self.send_header(name, value)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while True:
                    chunk = response.read(1024 * 128)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except urllib.error.HTTPError as exc:
            self.send_json({"error": f"Plex returned {exc.code}"}, exc.code)

    def do_GET(self):
        global now_playing, pending_pin
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                body = (BASE / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/status":
                self.send_json({
                    "configured": bool(config.get("server_url") and config.get("token")), "version": VERSION,
                    "serverName": config.get("server_name", ""),
                    "queue": queue,
                    "nowPlaying": now_playing,
                })
                return
            if path == "/api/setup/check":
                if not pending_pin:
                    self.send_json({"configured": bool(config.get("token")), "waiting": False})
                    return
                data = request_json(f"https://plex.tv/api/v2/pins/{pending_pin['id']}")
                token = data.get("authToken")
                if not token:
                    self.send_json({"configured": False, "waiting": True})
                    return
                discover_server(token)
                pending_pin = None
                self.send_json({"configured": True, "waiting": False, "serverName": config.get("server_name", "")})
                return
            if path == "/api/rediscover":
                discover_server(config.get("token") or "")
                self.send_json({"configured": True, "serverName": config.get("server_name", ""), "serverUrl": config.get("server_url", "")})
                return
            if path == "/artists":
                page = japanese_artists_page().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                return
            if path == "/api/search":
                query = (params.get("q") or [""])[0].strip()
                try:
                    offset = max(0, int((params.get("offset") or ["0"])[0]))
                except ValueError:
                    offset = 0
                tracks = search_tracks(query, offset=offset, limit=60)
                self.send_json({"tracks": tracks, "offset": offset, "hasMore": len(tracks) >= 60})
                return
            if path == "/api/queue":
                self.send_json({"queue": queue, "nowPlaying": now_playing})
                return
            if path.startswith("/api/thumb/"):
                item = metadata(path.rsplit("/", 1)[-1])
                thumb = item.get("thumb")
                if not thumb:
                    self.send_json({"error": "No artwork"}, 404)
                    return
                self.proxy(thumb)
                return
            if path.startswith("/api/stream/"):
                item = metadata(path.rsplit("/", 1)[-1])
                media = (item.get("Media") or [{}])[0]
                part = (media.get("Part") or [{}])[0]
                key = part.get("key")
                if not key:
                    self.send_json({"error": "No audio file"}, 404)
                    return
                self.proxy(key)
                return
            self.send_json({"error": "Not found"}, 404)
        except Exception as exc:
            self.send_json({"error": str(exc)}, 500)

    def do_POST(self):
        global now_playing, pending_pin
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/setup/start":
                data = request_json(
                    "https://plex.tv/api/v2/pins",
                    method="POST",
                    data={
                        "X-Plex-Product": PRODUCT,
                        "X-Plex-Client-Identifier": config["client_id"],
                    },
                )
                pending_pin = {"id": data["id"], "code": data["code"]}
                self.send_json({"code": data["code"], "link": "https://plex.tv/link"})
                return
            if path == "/api/queue":
                payload = self.read_json()
                item = metadata(payload["ratingKey"])
                track = track_from_metadata(item)
                if track["duration"] > 15 * 60:
                    self.send_json({"error": "15分を超える曲はスタッフへ相談してください"}, 400)
                    return
                if any(t["ratingKey"] == track["ratingKey"] for t in queue) or (
                    now_playing and now_playing["ratingKey"] == track["ratingKey"]
                ):
                    self.send_json({"error": "この曲はすでに受け付けています"}, 409)
                    return
                if len(queue) >= 20:
                    self.send_json({"error": "リクエストが混み合っています"}, 409)
                    return
                queue.append(track)
                self.send_json({"queue": queue, "position": len(queue), "nowPlaying": now_playing})
                return
            if path == "/api/queue/remove":
                payload = self.read_json()
                rating_key = str(payload.get("ratingKey") or "")
                before = len(queue)
                queue[:] = [t for t in queue if str(t.get("ratingKey")) != rating_key]
                self.send_json({"queue": queue, "nowPlaying": now_playing, "removed": len(queue) != before})
                return
            if path == "/api/next":
                now_playing = queue.pop(0) if queue else None
                self.send_json({"queue": queue, "nowPlaying": now_playing})
                return
            if path == "/api/stop":
                now_playing = None
                self.send_json({"queue": queue, "nowPlaying": None})
                return
            self.send_json({"error": "Not found"}, 404)
        except Exception as exc:
            self.send_json({"error": str(exc)}, 500)


if __name__ == "__main__":
    print(f"RUFFHOUSE JUKEBOX: http://{HOST}:{PORT}/")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
