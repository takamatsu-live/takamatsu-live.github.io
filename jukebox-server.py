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
VERSION = "2026-12-31-9"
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
    "J-TAGIRI with 久留里 mountainboys": ["J-TAGIRI with くるり mountainboys"],
    "Peter,Paul And 絢子": ["Peter,Paul And じゅんこ"],
    "SHIBA&山北紀彦": ["SHIBA&やまきたのりひこ"],
    "あいざき進也": ["あいざきしんや"],
    "おいおい教バンド": ["おいおいきょうばんど"],
    "かもめ児童合唱団": ["かもめじどうがっしょうだん"],
    "しえろ文威": ["しえろぶんい"],
    "すぴか@弾き語り": ["すぴか@ひきかたり"],
    "なぎら健壱": ["なぎらけんいち"],
    "なぎら健壱 & オウンリスク": ["なぎらけんいち & おうんりすく"],
    "はたなか圭一": ["はたなかけいいち"],
    "ぶらりふたり放浪記": ["ぶらりふたりほうろうき"],
    "まほろば楽座": ["まほろばらくざ"],
    "アヤヲ&山田明義": ["あやを&やまだあきよし"],
    "イサジ式": ["いさじしき"],
    "ウルフルケイスケ With THE イナズマ戦隊": ["うるふるけいすけ With THE いなずませんたい"],
    "エキサイト中條": ["えきさいとちゅうじょう", "ちゅうじょう", "chujo"],
    "エバラ健太": ["えばらけんた"],
    "エバラ健太&たっぺえ": ["えばらけんた&たっぺえ"],
    "キャンドルズ (山森大輔+岩崎慧)": ["きゃんどるず (やまもりだいすけ+いわさきけい)"],
    "ギラ・ジルカ&竹中俊二": ["ぎら・じるか&たけなかしゅんじ"],
    "ケン田村": ["けんたむら"],
    "ゴーゴー木村": ["ごーごーきむら"],
    "ゴールデン野郎": ["ごーるでんやろう"],
    "シブがき隊": ["しぶがきたい"],
    "チャー絆": ["ちゃーきずな"],
    "デルタ兄弟": ["でるたきょうだい"],
    "ナタデココ(西慎嗣・岡本定義)": ["なたでここ(にししんじ・おかもとさだよし)"],
    "ヒメノアキラ、齊藤さっこ、KAB.": ["ひめのあきら、さいとうさっこ、KAB."],
    "ローレン・中野 & 和田弘とマヒナスターズ": ["ろーれん・なかの & わだひろしとまひなすたーず"],
    "上田正樹": ["うえだまさき"],
    "上田正樹 with Reggae Rhythm": ["うえだまさき with Reggae Rhythm"],
    "上田正樹とサウス・トゥ・サウス": ["うえだまさきとさうす・とぅ・さうす"],
    "下山亮平": ["しもやまりょうへい"],
    "中山加奈子": ["なかやまかなこ"],
    "中沢ノブヨシ": ["なかざわのぶよし"],
    "中野督夫": ["なかのとくお"],
    "九重佑三子": ["ここのえゆみこ"],
    "二村敦志": ["ふたむらあつし"],
    "五島良子": ["ごしまよしこ"],
    "井上ヤスオバーガー": ["いのうえやすおばーがー"],
    "井上堯之": ["いのうえたかゆき"],
    "井上美喜": ["いのうえみき"],
    "井上陽介": ["いのうえようすけ"],
    "井手麻理子": ["いでまりこ"],
    "伊東ゆかり": ["いとうゆかり"],
    "伊東ミキオ": ["いとうみきお"],
    "住出勝則": ["すみでかつのり"],
    "佐橋佳幸": ["さはしようしゆき"],
    "佐藤奈々子": ["さとうななこ"],
    "佐野健二": ["さのけんじ"],
    "優理": ["ゆうり"],
    "光風&GREEN MASSIVE": ["こうふう&GREEN MASSIVE"],
    "児島未散": ["こじまみちる"],
    "兼高宏行": ["かねたかひろゆき"],
    "前山佑樹": ["まえやまゆうき"],
    "前田和亮": ["まえだかずよし"],
    "加納秀人": ["かのうひでと"],
    "加藤ひばる": ["かとうひばる"],
    "効果音": ["こうかおん"],
    "勝詩": ["かつし"],
    "北 真紗子": ["きた まさこ"],
    "南佳孝 with Rio Novo": ["みなみよしたか with Rio Novo"],
    "原田徳子": ["はらだのりこ"],
    "吉田日出子": ["よしだひでこ"],
    "吾妻光良 & The Swinging Boppers": ["あづまみつよし & The Swinging Boppers"],
    "和-IZUMI-": ["わ-IZUMI-"],
    "和田康孝": ["わだやすたか"],
    "四弦戦隊ウクレレ仮面": ["しげんせんたいうくれれかめん"],
    "土屋公平": ["つちやこうへい"],
    "土岐英史とサンバ・フレンズ": ["ときえいしとさんば・ふれんず"],
    "城領明子": ["じょうりょうあきこ"],
    "城領明子トリオ": ["じょうりょうあきことりお"],
    "塚本晃": ["つかもとあきら"],
    "塩次伸二": ["しおじしんじ"],
    "多田誠司 the MOST": ["ただせいじ the MOST"],
    "大西ユカリと新世界": ["おおにしゆかりとしんせかい"],
    "大貫永晴": ["おおぬきながはる"],
    "太田家": ["おおたいえ"],
    "奇妙礼太郎トラベルスイング楽団": ["きみょうれいたろうとらべるすいんぐがくだん"],
    "奥村由希": ["おくむらゆき"],
    "子供ばんど": ["こどもばんど"],
    "宅嶋淳": ["たくしまあつし"],
    "安達久美 with 大久保初夏": ["あだちくみ with おおくぼはつか"],
    "安部たかのり": ["あべたかのり"],
    "小倉博和": ["おぐらひろかず"],
    "小坂忠": ["こさかただし"],
    "小山卓治": ["こやまたくじ"],
    "小曽根真": ["おぞねまこと"],
    "小竹 直": ["こたけ なお"],
    "尾藤イサオ": ["びとういさお"],
    "尾藤イサオ & ドーン": ["びとういさお & どーん"],
    "山下久美子": ["やましたくみこ"],
    "山下久美子 & 大澤誉志幸": ["やましたくみこ & おおさわよしゆき"],
    "山口こうじ": ["やまぐちこうじ"],
    "山口ちなみ": ["やまぐちちなみ"],
    "山口岩男": ["やまぐちいわお"],
    "山口洋": ["やまぐちひろし"],
    "山木康世": ["やまきやすよ"],
    "山田兎": ["やまだうさぎ"],
    "岡部雄馬": ["おかべゆうま"],
    "岩渕まこと": ["いわぶちまこと"],
    "岩瀬敬吾": ["いわせけいご"],
    "岸部真明": ["きしべまさあき"],
    "川村康一": ["かわむらこういち"],
    "左とん平": ["ひだりとんぺい"],
    "市川\"james\"洋二": ["いちかわ\"james\"ようじ"],
    "市川セカイ": ["いちかわせかい"],
    "市川セカイBAND": ["いちかわせかいBAND"],
    "憂歌団": ["ゆうかだん"],
    "我孫子神音會": ["あびこかみおとかい"],
    "日々かりめろ": ["ひびかりめろ"],
    "日倉士歳朗": ["ひくらしとしろう"],
    "春夏秋冬": ["しゅんかしゅうとう"],
    "春駒": ["はるこま"],
    "有吉須美人": ["ありよしすみにん"],
    "木下航志": ["きのしたこうし"],
    "木住野佳子": ["きしのよしこ"],
    "木暮\"shake\"武彦": ["こぐれ\"shake\"たけひこ"],
    "木村ハルヨ": ["きむらはるよ"],
    "木村ハルヨ & 足立知謙": ["きむらはるよ & あだちちけん"],
    "本夛マキ": ["ほんだまき"],
    "本田毅": ["ほんだつよし"],
    "杉田裕": ["すぎたひろし"],
    "東京ザヴィヌルバッハ": ["とうきょうざゔぃぬるばっは"],
    "東京ビートルズ": ["とうきょうびーとるず"],
    "松田優作": ["まつだゆうさく"],
    "染谷俊": ["そめやしゅん"],
    "柳沢二三男": ["やなぎさわふみお"],
    "柴田恭兵": ["しばたきょうへい"],
    "桑名晴子": ["くわなはるこ"],
    "桑名正博": ["くわなまさひろ"],
    "桑名正博＆FUNNY COMPANY": ["くわなまさひろ＆FUNNY COMPANY"],
    "森山達也": ["もりやまたつや"],
    "森広隆": ["もりひろたか"],
    "森純太": ["もりじゅんた"],
    "植松孝夫": ["うえまつたかお"],
    "歌声酒場": ["うたごえさかば"],
    "武田英祐一": ["たけだえいすけいち"],
    "永井真理子": ["ながいまりこ"],
    "永坂 壽": ["ながさか ひさし"],
    "永田ジョージ & 露木達也 featuring 山野ミナ": ["ながたじょーじ & つゆきたつや featuring やまのみな"],
    "永田ジョージ＆露木達也": ["ながたじょーじ＆つゆきたつや"],
    "沢田聖子": ["さわだせいこ"],
    "河村博司&磯部舞子": ["かわむらひろし&いそべまいこ"],
    "河野圭佑": ["かわのけいすけ"],
    "浪花クレオール": ["なにわくれおーる"],
    "海北大輔": ["かいきただいすけ"],
    "清水弘貴": ["しみずひろき"],
    "渡辺ファイアー,進藤陽悟": ["わたなべふぁいあー,しんどうようご"],
    "渡辺香津美": ["わたなべかづみ"],
    "濱田卓也": ["はまだたくや"],
    "狩野幸子": ["かのうさちこ"],
    "王様": ["おうさま"],
    "王若琳": ["おうじゃくりん"],
    "由美かおる": ["ゆみかおる"],
    "疋田ジョージ": ["ひきたじょーじ"],
    "登山正文": ["とやままさふみ"],
    "白木みのる": ["しらきみのる"],
    "皇甫純圭&大谷朝子": ["こうほじゅんけい&おおたにあさこ"],
    "矢舟テツロー": ["やぶねてつろう"],
    "矢野沙織": ["やのさおり"],
    "石井一孝": ["いしいかずたか"],
    "石井歓": ["いしいかん"],
    "石川セリ": ["いしかわせり"],
    "石田長生": ["いしだながお"],
    "神谷勝也 & ドン・神谷": ["かみやかつや & どん・かみや"],
    "福武三二": ["ふくたけさんじ"],
    "私の思い出": ["わたしのおもいで"],
    "秋田慎治": ["あきたしんじ"],
    "稲垣潤一": ["いながきじゅんいち"],
    "空気公団": ["くうきこうだん"],
    "立石歩": ["たていしあゆむ"],
    "竹中俊二": ["たけなかしゅんじ"],
    "竹内藍": ["たけうちあい"],
    "竹田元": ["たけだもと"],
    "細海魚": ["ほそみさかな"],
    "聞間拓": ["ききまたく"],
    "胡池マキコ": ["こいけまきこ"],
    "自然音": ["しぜんおと"],
    "臼井嗣人": ["うすいつぐひと"],
    "舘ひろし": ["たちひろし"],
    "草刈正雄": ["くさかりまさお"],
    "華たかだか": ["はなたかだか"],
    "萩原健一": ["はぎわらけんいち"],
    "藤村拓也": ["ふじむらたくや"],
    "藤田 真弥": ["ふじた しんや"],
    "藤田理恵": ["ふじたりえ"],
    "蜂鳥あみ太=4号+acc田村賢太郎": ["はちどりあみた=4ごう+accたむらけんたろう"],
    "蜂鳥あみ太=4号とショルヘーノ Amita Hachidori & Scholl": ["はちどりあみた=4ごうとしょるへーの Amita Hachidori & Scholl"],
    "蜂鳥あみ太=4号とショルヘーノ＋ウエダテツヤ": ["はちどりあみた=4ごうとしょるへーの＋うえだてつや"],
    "西寺実": ["にしでらみのる"],
    "西岡たかし": ["にしおかたかし"],
    "西岡恭蔵": ["にしおかきょうぞう"],
    "西慎嗣": ["にししんじ"],
    "角打ちシスターズ": ["かくうちしすたーず"],
    "詩野": ["しの"],
    "豊田勇造": ["とよだゆうぞう"],
    "踊ろうマチルダ": ["おどろうまちるだ"],
    "辺見マリ": ["へんみまり"],
    "近藤房之助": ["こんどうふさのすけ"],
    "近藤房之助 & THE PLACE": ["こんどうふさのすけ & THE PLACE"],
    "近藤智洋": ["こんどうともひろ"],
    "近野淳一": ["こんのじゅんいち"],
    "遠藤真理": ["えんどうまり"],
    "野狐禅": ["やこぜん"],
    "金原亭世之介": ["きんげんていよのすけ"],
    "金原亭杏寿": ["きんげんていきょうじゅ"],
    "金子マリ": ["かねこまり"],
    "鈴木トオル": ["すずきとおる"],
    "鈴木央紹": ["すずきおうしょう"],
    "鈴木直人・伊藤大輔・永田ジョージ": ["すずきなおと・いとうだいすけ・ながたじょーじ"],
    "長見順": ["ながみじゅん"],
    "間慎太郎": ["はざましんたろう"],
    "関 真哉": ["せき しんや"],
    "阿久のぶひろ": ["あくのぶひろ"],
    "阿川泰子": ["あがわやすこ"],
    "阿部浩二": ["あべこうじ"],
    "陳美齡": ["ちんめいれい"],
    "露崎春女": ["つゆざきはるみ"],
    "青春ひとりぼっち。": ["せいしゅんひとりぼっち。"],
    "青柳拓次": ["あおやぎたくじ"],
    "青江好祐と女たち": ["あおえこうすけとおんなたち"],
    "静沢真紀": ["しずさわまき"],
    "香川裕光": ["かがわひろみつ"],
    "高井麻奈由": ["たかいまなみ"],
    "高木誠司": ["たかぎせいじ"],
    "高満洋子カルテット": ["たかみつようこかるてっと"],
    "高須賀 満": ["たかすが みつる"],
    "鬼頭つぐる": ["きとうつぐる"],
    "鬼頭径五": ["きとうけいご"],
    "鶴早大貴": ["つるそうだいたかし"],
    "麻丘めぐみ": ["あさおかめぐみ"],
    "麻里圭子, ハニーナイツ, ムーンドロップス": ["あさりけいこ, はにーないつ, むーんどろっぷす"],
    "黑豹 (Black Panther)": ["くろひょう (Black Panther)"],
    "黒猫のミヤ": ["くろねこのみや"],
    "黒色すみれ": ["こくしょくすみれ"],
    "龍井一磨": ["たついかずま"],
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
        return [track_from_metadata(item) for item in rated[:limit]]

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
                limit = 62 if offset == 0 else 63
                tracks = search_tracks(query, offset=offset, limit=limit)
                kata = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ん" else c for c in query)
                if kata != query:
                    seen = {str(t["ratingKey"]) for t in tracks}
                    for t in search_tracks(kata, offset=offset, limit=limit):
                        if str(t["ratingKey"]) not in seen:
                            tracks.append(t)
                    tracks = tracks[:limit]
                self.send_json({"tracks": tracks, "offset": offset, "hasMore": len(tracks) >= limit})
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
