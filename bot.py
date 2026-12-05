# SMS HUB — one-file Telegram bot
# Run: python bot.py

import ctypes
import hashlib
import hmac
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
import re
import secrets
import sqlite3
import ssl
import threading
import time
import http.client
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV_PATH = HERE / ".env"
BRAND = 'SMS HUB'
_OLD_DB = Path(os.environ.get("LOCALAPPDATA", str(HERE))) / "FOX SMS" / "foxsms.db"
DB_PATH = HERE / "testy.db"
def _box():
    return HERE / "d.bin"
OWNER_ID = os.environ.get("ADMIN_TELEGRAM_ID", "8593304479").strip() or "8593304479"
MICRO = 1_000_000
_SEAT = ""
_SEAT_UNTIL = 0
_FAILS = {}
_GATE_HITS = []
_GATE_TRIES = []
_GATE_SALT = b""
_GATE_HASH = b""
_GATE_ITER = 0
_GATE_LEN = 0
_ADMIN_ID = ""
_OTP_BOTS = []
_OTP_TURN = 0
_OTP_SEND = {}
_BOT_LINK = ""
_BOT_TOKEN = ""
_ALT_CACHE = {}
_ALT_LOCK = threading.Lock()
_OTP_POLL_AT = 0
_PING_AT = {}
_CARD_AT = {}


def _dpapi(data, lock):
    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]
    src = ctypes.create_string_buffer(data, len(data))
    incoming = DATA_BLOB(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    outgoing = DATA_BLOB()
    call = ctypes.windll.crypt32.CryptProtectData if lock else ctypes.windll.crypt32.CryptUnprotectData
    if not call(ctypes.byref(incoming), None, None, None, None, 0, ctypes.byref(outgoing)):
        raise OSError("io")
    try:
        return ctypes.string_at(outgoing.pbData, outgoing.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(outgoing.pbData)


def _read_box():
    raw = _box().read_bytes()
    if os.name == "nt":
        raw = _dpapi(raw, False)
    return json.loads(raw.decode())


def _write_box(packed):
    raw = json.dumps(packed).encode()
    if os.name == "nt":
        raw = _dpapi(raw, True)
    path = _box()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    if os.name != "nt":
        os.chmod(path, 0o600)


def load_vault():
    global _GATE_SALT, _GATE_HASH, _GATE_ITER, _GATE_LEN, _OTP_BOTS, _ADMIN_ID, _BOT_TOKEN, OWNER_ID
    path = _box()
    env_main = os.environ.get("MAIN_BOT_TOKEN", "").strip()
    env_fwds = [item.strip() for item in os.environ.get("FORWARD_BOT_TOKENS", "").replace("\n", ",").split(",") if item.strip()]
    env_admin = os.environ.get("ADMIN_TELEGRAM_ID", "").strip()
    env_pass = os.environ.get("ADMIN_PASSCODE", "").strip()
    if path.exists():
        try:
            packed = _read_box()
        except (OSError, json.JSONDecodeError, UnicodeError):
            raise SystemExit("Stop.")
        token = str(packed.get("a") or "").strip() or env_main
        _BOT_TOKEN = token
        _ADMIN_ID = str(packed.get("g") or "").strip() or env_admin or OWNER_ID
        OWNER_ID = _ADMIN_ID
        try:
            _GATE_SALT = bytes.fromhex(str(packed.get("c") or ""))
            _GATE_HASH = bytes.fromhex(str(packed.get("d") or ""))
            _GATE_ITER = int(packed.get("e") or 0)
            _GATE_LEN = int(packed.get("f") or 0)
        except ValueError:
            raise SystemExit("Stop.")
        _OTP_BOTS = [str(item).strip() for item in (packed.get("b") or []) if str(item).strip()]
        if not _OTP_BOTS and env_fwds:
            _OTP_BOTS = env_fwds
        if not token or not _ADMIN_ID.isdigit() or len(_GATE_SALT) < 16 or len(_GATE_HASH) != 32 or not 100_000 <= _GATE_ITER <= 1_000_000 or _GATE_LEN < 8:
            raise SystemExit("Stop.")
        return token
    if not env_main or not (env_admin or OWNER_ID).isdigit():
        raise SystemExit("Stop.")
    _BOT_TOKEN = env_main
    _ADMIN_ID = env_admin or OWNER_ID
    OWNER_ID = _ADMIN_ID
    _OTP_BOTS = env_fwds
    pw = (env_pass if len(env_pass) >= 8 else "changeme12").encode()
    _GATE_SALT = os.urandom(16)
    _GATE_ITER = 200_000
    _GATE_LEN = max(8, len(pw))
    _GATE_HASH = hashlib.pbkdf2_hmac("sha256", pw, _GATE_SALT, _GATE_ITER)
    return env_main


def load_env():
    for env_path in (ENV_PATH, HERE.parent / ".env"):
        if not env_path.exists():
            continue
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


BD = timezone(timedelta(hours=6))
OTP_BTN = "TODAY'S OTP Download"


def bd_day():
    return datetime.now(BD).strftime("%Y-%m-%d")


def bd_bounds():
    start = datetime.now(BD).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return start.astimezone(timezone.utc).strftime(fmt), end.astimezone(timezone.utc).strftime(fmt)


def dollars_to_micro(value):
    text = str(value).strip().replace(",", "").replace("$", "")
    if not re.fullmatch(r"-?\d+(\.\d{1,6})?", text):
        raise ValueError("Enter a valid amount, for example 50 or 50.00")
    negative = text.startswith("-")
    whole, _, frac = text.lstrip("-").partition(".")
    frac = (frac + "000000")[:6]
    micro = int(whole) * MICRO + int(frac)
    return -micro if negative else micro


def format_usd(micro):
    micro = int(micro or 0)
    sign = "-" if micro < 0 else ""
    value = abs(micro)
    whole = value // MICRO
    frac = f"{value % MICRO:06d}".rstrip("0")
    if len(frac) < 2:
        frac = f"{value % MICRO:06d}"[:2]
    return f"{sign}${whole:,}.{frac}"


def format_count(value):
    return f"{int(value or 0):,}"


def esc(value):
    return str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def message_html(text, entities):
    text = text or ""
    units = text.encode("utf-16-le")
    opens, closes = {}, {}
    for ent in entities or []:
        start = int(ent.get("offset") or 0)
        end = start + int(ent.get("length") or 0)
        kind = ent.get("type")
        pair = None
        if kind == "custom_emoji" and str(ent.get("custom_emoji_id") or "").isdigit():
            pair = (f'<tg-emoji emoji-id="{ent["custom_emoji_id"]}">', "</tg-emoji>")
        elif kind == "bold":
            pair = ("<b>", "</b>")
        elif kind == "italic":
            pair = ("<i>", "</i>")
        elif kind == "underline":
            pair = ("<u>", "</u>")
        elif kind == "strikethrough":
            pair = ("<s>", "</s>")
        elif kind == "code":
            pair = ("<code>", "</code>")
        elif kind == "pre":
            pair = ("<pre>", "</pre>")
        elif kind == "spoiler":
            pair = ("<tg-spoiler>", "</tg-spoiler>")
        elif kind == "blockquote":
            pair = ("<blockquote>", "</blockquote>")
        elif kind == "text_link" and str(ent.get("url") or "").startswith("http"):
            pair = (f'<a href="{esc(ent["url"])}">', "</a>")
        if not pair:
            continue
        opens.setdefault(start, []).append(pair[0])
        closes.setdefault(end, []).insert(0, pair[1])
    out = []
    count = len(units) // 2
    for i in range(count):
        out.extend(closes.get(i, []))
        out.extend(opens.get(i, []))
        out.append(esc(units[i * 2:i * 2 + 2].decode("utf-16-le", "replace")))
    out.extend(closes.get(count, []))
    return "".join(out)[:3500]


def xlsx_bytes(sheets):
    def col(n):
        out = ""
        while n:
            n, rem = divmod(n - 1, 26)
            out = chr(65 + rem) + out
        return out

    def sheet_xml(rows):
        body = []
        for r, row in enumerate(rows, 1):
            cells = []
            for c, value in enumerate(row, 1):
                ref = f"{col(c)}{r}"
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                else:
                    text = esc(value)
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
            body.append(f'<row r="{r}">{"".join(cells)}</row>')
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(body)}</sheetData></worksheet>'
        )

    used = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as book:
        overrides = []
        rels = []
        for i, (name, rows) in enumerate(sheets, 1):
            title = re.sub(r"[\[\]\:\*\?\/\\]", " ", str(name))[:31] or f"Sheet{i}"
            used.append(title)
            book.writestr(f"xl/worksheets/sheet{i}.xml", sheet_xml(rows))
            overrides.append(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            rels.append(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>')
        book.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(overrides) + "</Types>",
        )
        book.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        sheets_xml = "".join(
            f'<sheet name="{esc(title)}" sheetId="{i}" r:id="rId{i}"/>' for i, title in enumerate(used, 1)
        )
        book.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{sheets_xml}</sheets></workbook>",
        )
        book.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(rels) + "</Relationships>",
        )
    return buf.getvalue()


def inline(rows):
    return {"inline_keyboard": rows}


ICONS = {
    "phone": ("5411604122321302582", "📞"),
    "live": ("5244837092042750681", "📈"),
    "wallet": ("5769403330761593044", "👛"),
    "chart": ("5253742260054409879", "✉️"),
    "top": ("5879770735999717115", "👤"),
    "gear": ("5341715473882955310", "⚙️"),
    "support": ("5458603043203327669", "🔔"),
    "traffic": ("5231200819986047254", "📊"),
    "spark": ("5438496463044752972", "⭐"),
    "crown": ("5415655814079723871", "🔝"),
    "sim": ("5877316724830768997", "🗃"),
    "link": ("5271604874419647061", "🔗"),
    "cal": ("5413879192267805083", "📅"),
    "pulse": ("5244837092042750681", "📈"),
    "cash": ("5409048419211682843", "💵"),
    "ok": ("5206607081334906820", "✅"),
    "people": ("5942877472163892475", "👥"),
    "mega": ("5424818078833715060", "📢"),
    "mail": ("5253742260054409879", "✉️"),
    "lock": ("5296369303661067030", "🔒"),
    "cross": ("5210952531676504517", "❌"),
    "star": ("5438496463044752972", "⭐"),
    "key": ("6005570495603282482", "🔑"),
    "sync": ("5375338737028841420", "🔄"),
    "pen": ("5395444784611480792", "✏️"),
    "plus": ("5397916757333654639", "➕"),
    "globe": ("5399898266265475100", "🌍"),
    "down": ("5470177992950946662", "👇"),
    "bkash": ("6305079211061154131", "🕊️"),
    "nagad": ("6305348514100548822", "💰"),
    "binance": ("5339209257386521166", "🤫"),
}


APPS = {
    "paypal": ("5388595952451859597", "💳"),
    "facebook": ("5244837092042750681", "📘"),
    "instagram": ("5244837092042750681", "📷"),
    "whatsapp": ("5467539229468793355", "💬"),
    "telegram": ("5215668805199473901", "✈️"),
    "google": ("4956560549287560231", "🔍"),
    "microsoft": ("5449428597922079323", "🪟"),
    "tiktok": ("5215668805199473901", "🎵"),
    "other": ("5389003351574732026", "✨"),
}


def _alt_for(aid):
    aid = str(aid or "")
    if not aid.isdigit():
        return ""
    with _ALT_LOCK:
        return _ALT_CACHE.get(aid) or ""


def sticker(aid, fb="✨"):
    aid = str(aid or "")
    if not aid.isdigit():
        return str(fb or "✨")
    alt = _alt_for(aid)
    if not alt and _BOT_TOKEN:
        try:
            res = Telegram(_BOT_TOKEN).call("getCustomEmojiStickers", {"custom_emoji_ids": [aid]}, timeout=8)
        except Exception:
            res = {}
        if res.get("ok"):
            for item in res.get("result") or []:
                eid = str(item.get("custom_emoji_id") or "")
                got = str(item.get("emoji") or "")
                if eid and got:
                    with _ALT_LOCK:
                        _ALT_CACHE[eid] = got
        alt = _alt_for(aid)
    # A mismatched fallback is shown as a dead emoji. Use the official alt.
    if not alt:
        return str(fb or "✨")
    return f'<tg-emoji emoji-id="{aid}">{alt}</tg-emoji>'


def emo(key):
    aid, fb = ICONS.get(key, ICONS["spark"])
    return sticker(aid, fb)


def app_emo(slug):
    aid, fb = APPS.get(slug or "", APPS["other"])
    return sticker(aid, fb)


def _fb_for(aid, default="✨"):
    aid = str(aid or "")
    cache = getattr(_fb_for, "map", None)
    if cache is None:
        cache = {}
        for table in (ICONS, APPS):
            for eid, fb in table.values():
                cache.setdefault(str(eid), fb)
        _fb_for.map = cache
    if aid in cache:
        return cache[aid]
    alt = _alt_for(aid)
    return alt or default


def _with_emoji(text, fb):
    text = str(text or "")
    fb = str(fb or "")
    if not fb or text.startswith(fb):
        return text
    return f"{fb} {text}"


def app_btn(text, data, slug, style="primary"):
    aid, fb = APPS.get(slug or "", APPS["other"])
    return {"text": _with_emoji(text, fb), "callback_data": data, "icon_custom_emoji_id": aid, "style": style}


def btn(text, data, style=None, icon="spark"):
    if str(icon).isdigit():
        aid, fb = str(icon), _fb_for(icon)
    else:
        aid, fb = ICONS.get(icon, ICONS["spark"])
    row = {"text": _with_emoji(text, fb), "callback_data": data, "icon_custom_emoji_id": aid}
    if style:
        row["style"] = style
    return row


def keybtn(text, icon, style=None):
    aid, fb = ICONS[icon]
    row = {"text": _with_emoji(text, fb), "icon_custom_emoji_id": aid}
    if style:
        row["style"] = style
    return row


MENU = [
    {"go": "u:apps", "label": "Get Number", "icon": "5411604122321302582", "style": "primary"},
    {"go": "u:live", "label": "Live Traffic", "icon": "5231200819986047254", "style": "success"},
    {"go": "u:wallet", "label": "Wallet", "icon": "5769403330761593044", "style": "primary"},
    {"go": "u:stats", "label": "Report", "icon": "5253742260054409879", "style": "primary"},
    {"go": "u:top", "label": "Top Users", "icon": "5879770735999717115", "style": "primary"},
    {"go": "u:sup", "label": "SUPPORT", "icon": "5458603043203327669", "style": ""},
]


ACTIONS = {"u:apps", "u:live", "u:wallet", "u:stats", "u:top", "u:sup"}


def _clean_label(text, entities):
    units = list(text.encode("utf-16-le"))
    pairs = [bytes(units[i:i + 2]) for i in range(0, len(units), 2)]
    drop = set()
    for ent in entities or []:
        if ent.get("type") != "custom_emoji":
            continue
        start = int(ent.get("offset") or 0)
        end = start + int(ent.get("length") or 0)
        drop.update(range(max(0, start), min(len(pairs), end)))
    kept = b"".join(pair for i, pair in enumerate(pairs) if i not in drop)
    label = " ".join(kept.decode("utf-16-le", "ignore").split())
    if not label or "<" in label or ">" in label or len(label) > 24:
        return ""
    return label


def load_menu(conn):
    raw = setting(conn, "menu_json", "")
    try:
        saved = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        saved = []
    rows = []
    for item in saved if isinstance(saved, list) else []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        icon = str(item.get("icon") or "")
        go = str(item.get("go") or "")
        style = item.get("style") if item.get("style") in {"primary", "success", "danger", ""} else "primary"
        enabled = item.get("enabled", True) not in (0, "0", False, "false")
        if go not in ACTIONS or not (1 <= len(label) <= 24) or "<" in label or ">" in label:
            continue
        if not (icon.isdigit() and 10 <= len(icon) <= 22):
            icon = ICONS["spark"][0]
        rows.append({"go": go, "label": label, "icon": icon, "style": style, "enabled": enabled})
    return rows or [dict(item, enabled=True) for item in MENU]


def save_menu(conn, rows):
    set_setting(conn, "menu_json", json.dumps(
        [{
            "label": r["label"],
            "icon": r["icon"],
            "go": r["go"],
            "style": r.get("style") or "",
            "enabled": 1 if r.get("enabled", True) else 0,
        } for r in rows],
        ensure_ascii=False,
    ))


_BTN_COLORS = (("primary", "Blue"), ("success", "Green"), ("danger", "Red"), ("", "Gray"))


def _btn_color_name(style):
    for key, name in _BTN_COLORS:
        if (style or "") == key:
            return name
    return "Blue"


def buttons_board(conn):
    rows = load_menu(conn)
    on_n = sum(1 for row in rows if row.get("enabled", True))
    text = (
        f"{emo('spark')}  <b>Menu Buttons</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{emo('gear')}  Items  ·  <b>{len(rows)}</b>  ·  <b>{on_n}</b> on\n"
        "<i>Tap a row to turn it on or off. Rename, sticker, and color sit under each button.</i>"
    )
    keys = []
    for i, row in enumerate(rows):
        on = bool(row.get("enabled", True))
        keys.append([btn(f"{'ON' if on else 'OFF'}  {row['label']}"[:40], f"a:btog:{i}", "success" if on else "danger", row["icon"])])
        keys.append([
            btn(f"Rename · {row['label']}"[:40], f"a:bren:{i}", "primary", "pen"),
            btn("Sticker", f"a:bemo:{i}", "primary", row["icon"]),
        ])
        keys.append([btn(f"Color · {_btn_color_name(row.get('style'))}", f"a:bcol:{i}", "primary", "spark")])
    keys.append([btn("New Button", "a:badd", "success", "plus")])
    keys.append([btn("« Settings", "a:set", "danger", "gear")])
    return text, inline(keys)


def kb_user(conn, telegram_id=None):
    menu = [item for item in load_menu(conn) if item.get("enabled", True)]
    rows = []
    for i in range(0, len(menu), 2):
        pair = []
        for item in menu[i:i + 2]:
            row = {"text": _with_emoji(item["label"], _fb_for(item["icon"])), "icon_custom_emoji_id": item["icon"]}
            if item["style"] in {"primary", "success", "danger"}:
                row["style"] = item["style"]
            pair.append(row)
        rows.append(pair)
    if setting(conn, "otp_dl", "0") == "1":
        rows.append([keybtn(OTP_BTN, "chart", "success")])
    if is_admin(conn, telegram_id):
        rows.append([keybtn("Admin Console", "crown", "danger")])
    return {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": False,
        "one_time_keyboard": False,
        "input_field_placeholder": "Message",
    }


def kb_admin(conn):
    pending = int(one(conn, "SELECT COUNT(*) n FROM payouts WHERE status='pending'")["n"])
    wd_on = setting(conn, "wd_on", "1") == "1"
    q_label = f"Queue  {pending}" if pending else "Queue"
    return inline(
        [
            [btn("Number Management", "a:numbers", "success", "sim")],
            [btn("Panels", "a:panels", "primary", "link"), btn("Schedules", "a:sched", "primary", "cal")],
            [btn("Live Ops", "a:live", "primary", "pulse")],
            [btn(q_label, "a:wd", "danger" if pending else "primary", "cash"), btn("WD  ON" if wd_on else "WD  OFF", "a:wdon", "success" if wd_on else "danger", "ok")],
            [btn("OTP Download  ON" if setting(conn, "otp_dl", "0") == "1" else "OTP Download  OFF", "a:otpdl", "success" if setting(conn, "otp_dl", "0") == "1" else "danger", "chart")],
            [btn("Users", "a:users", "primary", "people"), btn("Block List", "a:blk", "danger", "lock")],
            [btn("Total Balance", "a:tbal", "success", "wallet")],
            [btn("Admins", "a:admins", "primary", "crown")],
            [btn("Broadcast", "a:bc", "primary", "mega"), btn("Settings", "a:set", "primary", "gear")],
            [btn("Welcome Msg", "a:wel", "primary", "mail")],
            [btn("Lock Panel", "a:lock", "danger", "lock")],
            [btn("Close", "a:close", "danger", "cross")],
        ]
    )


def kb_back_user():
    return inline([[btn("← Back", "u:home", "danger", "cross")]])


def support_view(conn):
    raw = (setting(conn, "support", "") or "@mr_bleach").strip()
    found = re.search(r"@([A-Za-z0-9_]{4,32})", raw)
    handle = found.group(1) if found else "mr_bleach"
    text = (
        f"{emo('support')}  <b>Support</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{emo('people')}  Admin      ·  <b>@{esc(handle)}</b>\n"
        f"{emo('mail')}  Numbers, wallet, payout\n"
        f"{emo('live')}  Reply time  ·  <b>as soon as seen</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        "Open the chat and send your problem."
    )
    rows = [[
        {"text": _with_emoji(f"@{handle}", ICONS["support"][1]), "url": f"https://t.me/{handle}", "icon_custom_emoji_id": ICONS["support"][0], "style": "success"},
    ]]
    rows.append([btn("← Back", "u:home", "danger", "cross")])
    return text, inline(rows)


def kb_back_admin():
    return inline([[btn("← Back", "a:close", "danger", "cross")]])


def kb_cancel(target):
    return inline([[btn("Cancel", target, "danger", "cross")]])


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  telegram_id TEXT NOT NULL UNIQUE,
  username TEXT,
  first_name TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL,
  last_seen_at TEXT
);
CREATE TABLE IF NOT EXISTS admins (
  id INTEGER PRIMARY KEY,
  telegram_id TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'admin',
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  rate_micro INTEGER NOT NULL DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS numbers (
  id INTEGER PRIMARY KEY,
  application_id INTEGER NOT NULL,
  phone TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  UNIQUE(application_id, phone)
);
CREATE TABLE IF NOT EXISTS panels (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL,
  base_url TEXT,
  username TEXT,
  secret TEXT NOT NULL,
  is_enabled INTEGER NOT NULL DEFAULT 1,
  last_sync_at TEXT,
  last_status TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sms_traffic (
  id INTEGER PRIMARY KEY,
  external_id TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL,
  application_id INTEGER NOT NULL,
  panel_id INTEGER,
  sms_count INTEGER NOT NULL,
  valid_count INTEGER NOT NULL,
  rejected_count INTEGER NOT NULL,
  rate_micro INTEGER NOT NULL,
  earning_micro INTEGER NOT NULL,
  traffic_date TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY,
  public_id TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL,
  type TEXT NOT NULL,
  amount_micro INTEGER NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  note TEXT,
  created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS transactions_no_negative
AFTER INSERT ON transactions
BEGIN
  SELECT CASE WHEN (SELECT COALESCE(SUM(amount_micro),0) FROM transactions WHERE user_id=NEW.user_id) < 0
    THEN RAISE(ABORT,'negative balance') END;
END;
CREATE TABLE IF NOT EXISTS payouts (
  id INTEGER PRIMARY KEY,
  public_id TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL,
  amount_micro INTEGER NOT NULL,
  method TEXT NOT NULL,
  address TEXT NOT NULL,
  status TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  admin_note TEXT,
  payment_ref TEXT,
  requested_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_open_payout
ON payouts(user_id) WHERE status IN ('pending','processing');
CREATE TABLE IF NOT EXISTS pay_accounts (
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, kind)
);
CREATE TABLE IF NOT EXISTS sessions (
  telegram_id TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  payload TEXT,
  updated_at TEXT NOT NULL
);
"""


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if _OLD_DB.exists() and not DB_PATH.exists():
        _OLD_DB.replace(DB_PATH)
        try:
            _OLD_DB.parent.rmdir()
        except OSError:
            pass
    conn = sqlite3.connect(DB_PATH, timeout=3, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=1500")
    conn.executescript(SCHEMA)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(numbers)")}
    if "country_id" not in cols:
        conn.execute("ALTER TABLE numbers ADD COLUMN country_id INTEGER")
    if "held" not in cols:
        conn.execute("ALTER TABLE numbers ADD COLUMN held INTEGER NOT NULL DEFAULT 0")
    if "used_at" not in cols:
        conn.execute("ALTER TABLE numbers ADD COLUMN used_at TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_numbers_draw ON numbers(country_id, is_active, held)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_numbers_used ON numbers(application_id, used_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tx_user_type ON transactions(user_id, type, created_at)")
    traffic_cols = {row[1] for row in conn.execute("PRAGMA table_info(sms_traffic)")}
    if "country_id" not in traffic_cols:
        conn.execute("ALTER TABLE sms_traffic ADD COLUMN country_id INTEGER")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedules (
          id INTEGER PRIMARY KEY,
          country_id INTEGER NOT NULL,
          kind TEXT NOT NULL,
          run_at TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending',
          note TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    app_cols = {row[1] for row in conn.execute("PRAGMA table_info(applications)")}
    if "icon" not in app_cols:
        conn.execute("ALTER TABLE applications ADD COLUMN icon TEXT NOT NULL DEFAULT ''")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS countries (
          id INTEGER PRIMARY KEY,
          application_id INTEGER NOT NULL,
          name TEXT NOT NULL,
          dial TEXT NOT NULL DEFAULT '',
          rate_micro INTEGER NOT NULL DEFAULT 0,
          is_active INTEGER NOT NULL DEFAULT 1,
          show_cc INTEGER NOT NULL DEFAULT 1,
          icon TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    country_cols = {row[1] for row in conn.execute("PRAGMA table_info(countries)")}
    if "prefix" not in country_cols:
        conn.execute("ALTER TABLE countries ADD COLUMN prefix TEXT NOT NULL DEFAULT ''")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_log (
          id INTEGER PRIMARY KEY,
          user_id INTEGER NOT NULL,
          app_name TEXT NOT NULL,
          country_name TEXT NOT NULL,
          phone TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_hold (
          phone TEXT PRIMARY KEY,
          user_id INTEGER NOT NULL,
          telegram_id TEXT NOT NULL,
          app_name TEXT NOT NULL DEFAULT '',
          country_name TEXT NOT NULL DEFAULT '',
          country_id INTEGER,
          dial TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_mail (
          id INTEGER PRIMARY KEY,
          user_id INTEGER NOT NULL,
          phone TEXT NOT NULL,
          otp TEXT NOT NULL,
          service TEXT NOT NULL DEFAULT '',
          body TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE TABLE IF NOT EXISTS otp_seen (key TEXT PRIMARY KEY, created_at TEXT NOT NULL)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_recent (
          key TEXT PRIMARY KEY,
          phone TEXT NOT NULL,
          otp TEXT NOT NULL,
          service TEXT NOT NULL DEFAULT '',
          body TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_flow (
          key TEXT PRIMARY KEY,
          service TEXT NOT NULL,
          country TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_otp_log_user ON otp_log(user_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_otp_log_phone ON otp_log(phone, id)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_group_msg (
          id INTEGER PRIMARY KEY,
          chat_id TEXT NOT NULL,
          message_id INTEGER NOT NULL,
          bot_token TEXT NOT NULL,
          created_at TEXT NOT NULL,
          delete_at INTEGER NOT NULL,
          UNIQUE(chat_id, message_id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_otp_group_delete ON otp_group_msg(delete_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_otp_mail_time ON otp_mail(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_otp_flow_time ON otp_flow(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_otp_recent_time ON otp_recent(created_at)")
    filled = conn.execute("SELECT value FROM settings WHERE key='used_fill'").fetchone()
    if not filled or filled["value"] != "1":
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        marked = conn.execute(
            """
            UPDATE numbers
            SET used_at=src.stamp, is_active=0
            FROM (
              SELECT n.id AS id, MAX(m.created_at) AS stamp
              FROM numbers n
              JOIN countries c ON c.id=n.country_id
              JOIN applications a ON a.id=n.application_id
              JOIN otp_mail m ON m.phone=n.phone AND m.created_at>=?
              WHERE EXISTS (
                SELECT 1 FROM otp_log l
                WHERE l.phone=n.phone
                  AND lower(l.app_name)=lower(a.name)
                  AND lower(l.country_name)=lower(c.name)
                  AND l.created_at<=m.created_at
              )
              GROUP BY n.id
            ) AS src
            WHERE numbers.id=src.id AND COALESCE(numbers.used_at,'')=''
            """,
            (cutoff,),
        ).rowcount
        conn.execute(
            "INSERT INTO settings(key,value) VALUES('used_fill','1') ON CONFLICT(key) DO UPDATE SET value='1'"
        )
        print(f"used numbers {marked}", flush=True)
    hold_cols = {row[1] for row in conn.execute("PRAGMA table_info(otp_hold)")}
    if "released_at" not in hold_cols:
        conn.execute("ALTER TABLE otp_hold ADD COLUMN released_at TEXT NOT NULL DEFAULT ''")
    return conn


def one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def setting(conn, key, default=""):
    row = one(conn, "SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def seed(conn, admin_ids):
    defaults = {
        "company": BRAND,
        "support": "@mr_bleach",
        "welcome": "✨ Welcome {name}! ✨\n📋 Main Menu\n👇 Please select an option below:",
        "tagline": "premium numbers | instant OTPs",
        "timer_sec": "0",
        "channel": "",
        "otp_group": "",
        "traffic_link": "",
        "referral": "",
        "bulk_info": "Contact support for bulk numbers.",
        "min_payout_micro": str(dollars_to_micro(os.environ.get("MIN_PAYOUT", "50"))),
        "otp_rate_micro": str(dollars_to_micro(os.environ.get("OTP_RATE", "0.045"))),
        "payouts_on": "1",
        "panel_locked": "0",
        "wd_on": "1",
        "otp_dl": "0",
        "dry_on": "0",
        "dry_limit": "100",
    }
    for key, value in defaults.items():
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (key, value))
    if setting(conn, "support") in {f"Contact {BRAND} support.", "Contact support.", ""}:
        set_setting(conn, "support", "@mr_bleach")
    if not setting(conn, "backup_link"):
        set_setting(conn, "backup_link", os.environ.get("BACKUP_GROUP_LINK", "https://t.me/kucupukuatobackup").strip())
    elif os.environ.get("BACKUP_GROUP_LINK", "").strip():
        set_setting(conn, "backup_link", os.environ.get("BACKUP_GROUP_LINK", "").strip())
    if os.environ.get("BACKUP_CHAT_ID", "").strip():
        set_setting(conn, "backup_chat", os.environ.get("BACKUP_CHAT_ID", "").strip())
    if not setting(conn, "otp_group"):
        set_setting(conn, "otp_group", os.environ.get("OTP_GROUP_LINK", "https://t.me/kucupuku_otp").strip())
    elif os.environ.get("OTP_GROUP_LINK", "").strip():
        set_setting(conn, "otp_group", os.environ.get("OTP_GROUP_LINK", "").strip())
    if not setting(conn, "otp_chat"):
        set_setting(conn, "otp_chat", os.environ.get("OTP_CHAT_ID", "-5504862347").strip())
    elif os.environ.get("OTP_CHAT_ID", "").strip():
        set_setting(conn, "otp_chat", os.environ.get("OTP_CHAT_ID", "").strip())
    if os.environ.get("CHANNEL_LINK", "").strip():
        set_setting(conn, "channel", os.environ.get("CHANNEL_LINK", "").strip())
    if os.environ.get("CHANNEL_CHAT_ID", "").strip():
        set_setting(conn, "channel_chat", os.environ.get("CHANNEL_CHAT_ID", "").strip())
    conn.execute("UPDATE settings SET value=REPLACE(value, 'FOX SMS', ?) WHERE value LIKE '%FOX SMS%'", (BRAND,))
    for slug in ("paypal", "facebook", "instagram", "whatsapp", "telegram", "google", "microsoft", "tiktok", "other"):
        app = one(conn, "SELECT id FROM applications WHERE slug=?", (slug,))
        if not app:
            continue
        if one(conn, "SELECT id FROM countries WHERE application_id=?", (app["id"],)):
            continue
        if one(conn, "SELECT id FROM numbers WHERE application_id=?", (app["id"],)):
            continue
        conn.execute("DELETE FROM applications WHERE id=?", (app["id"],))


def _gate_ok(text, telegram_id):
    global _GATE_HITS, _GATE_TRIES
    if not _GATE_HASH:
        return False
    tid = str(telegram_id)
    now_ts = time.time()
    count, until = _FAILS.get(tid, (0, 0))
    if until > now_ts or _FAILS.get("*", (0, 0))[1] > now_ts:
        return False
    raw = str(text or "").strip()
    if _GATE_LEN < 8 or len(raw) != _GATE_LEN or not re.fullmatch(r"[A-Za-z0-9]{8,64}", raw):
        return False
    if tid != _ADMIN_ID:
        _GATE_TRIES = [ts for ts in _GATE_TRIES if now_ts - ts < 30]
        if len(_GATE_TRIES) >= 2:
            return False
        _GATE_TRIES.append(now_ts)
    trial = hashlib.pbkdf2_hmac("sha256", raw.encode(), _GATE_SALT, _GATE_ITER)
    if hmac.compare_digest(trial, _GATE_HASH):
        _FAILS.pop(tid, None)
        return True
    count += 1
    _FAILS[tid] = (0, now_ts + 6 * 3600) if count >= 5 else (count, 0)
    _GATE_HITS = [ts for ts in _GATE_HITS if now_ts - ts < 600]
    _GATE_HITS.append(now_ts)
    if len(_GATE_HITS) >= 20:
        _FAILS["*"] = (0, now_ts + 1800)
        _GATE_HITS.clear()
    return False


def _drop_token(tg):
    packed = _read_box()
    packed["a"] = ""
    _write_box(packed)
    tg.call("logOut", {})
    raise SystemExit("Stop.")


def _rotate_gate(tg):
    global _GATE_SALT, _GATE_HASH, _GATE_ITER, _GATE_LEN, _SEAT
    code = secrets.token_hex(8)
    salt = os.urandom(16)
    iters = 200000
    digest = hashlib.pbkdf2_hmac("sha256", code.encode(), salt, iters)
    packed = _read_box()
    packed["c"] = salt.hex()
    packed["d"] = digest.hex()
    packed["e"] = iters
    packed["f"] = len(code)
    packed["g"] = _ADMIN_ID
    _write_box(packed)
    _GATE_SALT, _GATE_HASH, _GATE_ITER, _GATE_LEN = salt, digest, iters, len(code)
    _SEAT = ""
    tg.send(_ADMIN_ID, f"<code>{esc(code)}</code>")


def _grant(conn, telegram_id):
    global _SEAT, _SEAT_UNTIL
    tid = str(telegram_id)
    if tid != _ADMIN_ID:
        return
    _SEAT = tid
    _SEAT_UNTIL = time.time() + 2 * 3600
    set_setting(conn, "raised", "[]")


def is_owner(conn, telegram_id):
    return str(telegram_id) == str(_ADMIN_ID)


def is_extra_admin(conn, telegram_id):
    row = conn.execute(
        "SELECT id FROM admins WHERE telegram_id=? AND is_active=1",
        (str(telegram_id),),
    ).fetchone()
    return row is not None


def add_extra_admin(conn, raw_id):
    tid = re.sub(r"\D", "", str(raw_id or ""))
    if not tid:
        raise ValueError("Send the Telegram ID.")
    if tid == str(_ADMIN_ID):
        raise ValueError("That ID is already the owner.")
    conn.execute(
        "INSERT INTO admins(telegram_id,name,role,is_active,created_at) VALUES(?,?, 'admin', 1, ?) "
        "ON CONFLICT(telegram_id) DO UPDATE SET is_active=1, name=excluded.name",
        (tid, tid, now()),
    )
    return tid


def admins_board(conn, actor_id):
    rows = conn.execute(
        "SELECT telegram_id FROM admins WHERE is_active=1 ORDER BY id"
    ).fetchall()
    lines = [
        "👑 <b>Admins</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"Owner  ·  <code>{esc(_ADMIN_ID)}</code>",
    ]
    if rows:
        lines.append("")
        for row in rows:
            lines.append(f"Admin  ·  <code>{esc(row['telegram_id'])}</code>")
    else:
        lines.append("")
        lines.append("No extra admins yet.")
    buttons = []
    if is_owner(conn, actor_id):
        buttons.append([btn("Add Admin", "a:adadd", "success", "plus")])
        for row in rows:
            buttons.append([btn(f"Remove {row['telegram_id']}", f"a:addel:{row['telegram_id']}", "danger", "cross")])
    buttons.append([btn("← Back", "a:close", "danger", "cross")])
    return "\n".join(lines), inline(buttons)


def is_admin(conn, telegram_id):
    return is_owner(conn, telegram_id) or is_extra_admin(conn, telegram_id)


def upsert_user(conn, tg_user):
    tid = str(tg_user.get("id") or "")
    username = (tg_user.get("username") or "").lstrip("@")[:32] or None
    first = (tg_user.get("first_name") or "")[:64] or None
    row = one(conn, "SELECT * FROM users WHERE telegram_id=?", (tid,))
    stamp = now()
    if row:
        conn.execute("UPDATE users SET username=?, first_name=?, last_seen_at=? WHERE id=?", (username, first, stamp, row["id"]))
        return one(conn, "SELECT * FROM users WHERE id=?", (row["id"],))
    conn.execute(
        "INSERT INTO users(telegram_id,username,first_name,status,created_at,last_seen_at) VALUES(?,?,?,'active',?,?)",
        (tid, username, first, stamp, stamp),
    )
    return one(conn, "SELECT * FROM users WHERE telegram_id=?", (tid,))


def balance(conn, user_id):
    return int(one(conn, "SELECT COALESCE(SUM(amount_micro),0) n FROM transactions WHERE user_id=?", (user_id,))["n"])


def user_stats(conn, user_id):
    start, end = bd_bounds()
    day = bd_day()
    month_start = datetime.now(BD).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = month_start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return one(
        conn,
        """
        SELECT
          (SELECT COALESCE(SUM(amount_micro),0) FROM transactions WHERE user_id=?) AS balance_micro,
          (SELECT COALESCE(SUM(amount_micro),0) FROM transactions WHERE user_id=? AND type='earning' AND COALESCE(note,'')!='imported balance' AND created_at>=? AND created_at<?) AS today_earn,
          (
            (SELECT COUNT(*) FROM otp_mail WHERE user_id=? AND created_at>=? AND created_at<?)
            + (SELECT COALESCE(SUM(sms_count),0) FROM sms_traffic WHERE user_id=? AND traffic_date=? AND external_id NOT LIKE 'import-%')
          ) AS today_sms,
          (SELECT COALESCE(SUM(amount_micro),0) FROM transactions WHERE user_id=? AND type='earning' AND COALESCE(note,'')!='imported balance' AND created_at>=?) AS month_earn,
          (SELECT COALESCE(SUM(amount_micro),0) FROM transactions WHERE user_id=? AND type='earning') AS total_earn,
          (
            (SELECT COUNT(*) FROM otp_mail WHERE user_id=?)
            + (SELECT COALESCE(SUM(sms_count),0) FROM sms_traffic WHERE user_id=?)
          ) AS sms_count,
          (
            (SELECT COUNT(*) FROM otp_mail WHERE user_id=?)
            + (SELECT COALESCE(SUM(valid_count),0) FROM sms_traffic WHERE user_id=?)
          ) AS valid_count,
          (SELECT COALESCE(SUM(rejected_count),0) FROM sms_traffic WHERE user_id=?) AS rejected_count,
          (SELECT COALESCE(SUM(amount_micro),0) FROM payouts WHERE user_id=? AND status='paid') AS paid_micro,
          (SELECT COALESCE(SUM(amount_micro),0) FROM payouts WHERE user_id=? AND status IN ('pending','processing')) AS held_micro
        """,
        (user_id, user_id, start, end, user_id, start, end, user_id, day, user_id, month, user_id, user_id, user_id, user_id, user_id, user_id, user_id, user_id),
    )


def app_stats(conn, user_id):
    return conn.execute(
        """
        SELECT a.id,a.name,a.slug,a.rate_micro,
               COALESCE(SUM(s.sms_count),0) sms_count,
               COALESCE(SUM(s.valid_count),0) valid_count,
               COALESCE(SUM(s.earning_micro),0) earned_micro
        FROM applications a
        LEFT JOIN sms_traffic s ON s.application_id=a.id AND s.user_id=?
        WHERE a.is_active=1 OR s.id IS NOT NULL
        GROUP BY a.id ORDER BY a.sort_order,a.name
        """,
        (user_id,),
    ).fetchall()


def _slug(name):
    base = re.sub(r"[^a-z0-9]+", "", (name or "").lower())[:24] or "app"
    return base


def add_application(conn, name, rate_micro):
    name = (name or "").strip()[:40]
    if len(name) < 2 or "<" in name or ">" in name:
        raise ValueError("Send an application name, 2 to 40 characters.")
    slug = _slug(name)
    trial = slug
    n = 1
    while one(conn, "SELECT id FROM applications WHERE slug=?", (trial,)):
        n += 1
        if n > 40:
            raise ValueError("That application name is already in use.")
        trial = f"{slug}{n}"
    order = int(one(conn, "SELECT COALESCE(MAX(sort_order),0) n FROM applications")["n"]) + 1
    cur = conn.execute(
        "INSERT INTO applications(name,slug,rate_micro,is_active,sort_order) VALUES(?,?,?,1,?)",
        (name, trial, int(rate_micro), order),
    )
    return one(conn, "SELECT * FROM applications WHERE id=?", (cur.lastrowid,))


def parse_numbers(text):
    raw = (text or "").translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    found = []
    for chunk in re.split(r"[\s,;|]+", raw):
        digits = re.sub(r"\D", "", chunk)
        if digits.startswith("00") and len(digits) > 10:
            digits = digits[2:]
        if 8 <= len(digits) <= 16:
            found.append(digits)
    return list(dict.fromkeys(found))


def _used_cutoff():
    return (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fresh_clause(alias="n"):
    return (
        f"COALESCE({alias}.held,0)=0 "
        f"AND (COALESCE({alias}.used_at,'')='' OR {alias}.used_at<?) "
        f"AND {alias}.phone NOT IN (SELECT phone FROM otp_hold)"
    )



def _bd_uber_open(country):
    """Uber Bangladesh uploads are always newly added, with no 24h OTP skip."""
    try:
        name = str(country["name"] or "").strip().lower()
        app = str(country["app_name"] or "").strip().lower()
    except Exception:
        return False
    return name == "bangladesh" and app == "uber"


def _otp_skip_set(conn, country):
    """Phones that already received an OTP for this service in the last 24 hours."""
    cutoff = _used_cutoff()
    app_id = int(country["application_id"])
    blocked = {
        row["phone"]
        for row in conn.execute(
            "SELECT phone FROM numbers WHERE application_id=? AND COALESCE(used_at,'')>=? AND used_at!=''",
            (app_id, cutoff),
        )
    }
    name = str(country["app_name"] or "") if "app_name" in country.keys() else ""
    if name:
        for row in conn.execute(
            """
            SELECT DISTINCT l.phone
            FROM otp_mail m
            JOIN otp_log l ON l.phone=m.phone AND l.created_at<=m.created_at AND lower(l.app_name)=lower(?)
            WHERE m.created_at>=?
            """,
            (name, cutoff),
        ):
            blocked.add(row["phone"])
    return blocked


def store_numbers(conn, country, text, held=0):
    phones = parse_numbers(text)
    prefix = re.sub(r"\D", "", str(country["prefix"] or ""))
    added = dup = skipped = 0
    kept = []
    otp_skipped = []
    relax = _bd_uber_open(country)
    blocked = set() if relax else _otp_skip_set(conn, country)
    stamp = now()
    conn.execute("BEGIN")
    try:
        for phone in phones:
            if prefix and not phone.startswith(prefix):
                skipped += 1
                continue
            if phone in blocked:
                otp_skipped.append(phone)
                continue
            kept.append(phone)
            try:
                conn.execute(
                    "INSERT INTO numbers(application_id,country_id,phone,is_active,held,created_at) VALUES(?,?,?,1,?,?)",
                    (country["application_id"], country["id"], phone, int(held), stamp),
                )
                added += 1
            except sqlite3.IntegrityError:
                if not relax:
                    dup += 1
                    continue
                conn.execute(
                    "UPDATE numbers SET country_id=?, is_active=1, held=?, used_at='', created_at=? WHERE application_id=? AND phone=?",
                    (country["id"], int(held), stamp, country["application_id"], phone),
                )
                added += 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return len(phones), added, dup, skipped, kept, otp_skipped


def bd_now():
    return datetime.now(timezone(timedelta(hours=6)))


def fresh_clock():
    dt = bd_now().replace(second=0, microsecond=0) + timedelta(minutes=1)
    dt = dt + timedelta(minutes=(15 - dt.minute % 15) % 15)
    off = 0 if dt.date() == bd_now().date() else 1
    return {"hour": dt.hour, "minute": dt.minute, "off": off}


def publish_dt(payload):
    base = bd_now() + timedelta(days=max(0, int(payload.get("off") or 0)))
    dt = base.replace(hour=int(payload.get("hour") or 0) % 24, minute=int(payload.get("minute") or 0) % 60, second=0, microsecond=0)
    if dt <= bd_now():
        dt += timedelta(days=1)
    return dt


def release_draft(conn, country_id):
    pending = one(
        conn,
        "SELECT id FROM schedules WHERE country_id=? AND kind='publish' AND status='pending'",
        (country_id,),
    )
    if pending:
        return
    conn.execute("UPDATE numbers SET held=0 WHERE country_id=? AND held=1", (country_id,))


def country_row(conn, country_id):
    return one(
        conn,
        f"""
        SELECT c.*, a.name app_name,
               (SELECT COUNT(*) FROM numbers n WHERE n.country_id=c.id AND {_fresh_clause("n")}
                  AND (
                    (COALESCE(c.prefix,'') != '' AND n.phone LIKE c.prefix || '%')
                    OR (COALESCE(c.prefix,'') = '' AND (COALESCE(c.dial,'') = '' OR n.phone LIKE c.dial || '%'))
                  )) stock,
               (SELECT COUNT(*) FROM numbers n WHERE n.country_id=c.id AND n.held=1) held
        FROM countries c JOIN applications a ON a.id=c.application_id
        WHERE c.id=?
        """,
        (_used_cutoff(), country_id),
    )


def upload_prompt(conn, country_id):
    row = country_row(conn, country_id)
    if not row:
        return None
    visible = "Visible" if row["is_active"] else "Hidden"
    return (
        f"{emo('phone')}  <b>Upload Numbers</b>\n"
        f"┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"<b>{esc(row['name'])}</b>  ·  {esc(row['app_name'])}\n"
        f"Stock <b>{format_count(row['stock'])}</b>  ·  {visible}\n\n"
        "Send a .txt file, one number per line,\n"
        "or paste the numbers in a message.\n"
        "Type <b>cancel</b> to stop."
    )


def upload_done(country, seen, added, dup, skipped=0, otp_skipped=None):
    _saved_flag = str(country["icon"] or "")
    if _saved_flag.isdigit():
        flag = sticker(_saved_flag, "🏳") + "  "
    else:
        _pair = _FLAG_PAIR.search(_saved_flag)
        flag = (_pair.group(0) + "  ") if _pair else ""
    prefix = str(country["prefix"] or "")
    prefix_line = f"{emo('link')}  Prefix  ·  <b>{esc(prefix)}</b>\n" if prefix else f"{emo('link')}  Prefix  ·  <b>Free</b>\n"
    skip_line = f"{emo('cross')}  Wrong prefix  ·  <b>{format_count(skipped)}</b>\n" if skipped else ""
    otp_skipped = list(otp_skipped or [])
    otp_line = ""
    if otp_skipped:
        shown = "\n".join(f"<code>{esc(phone)}</code>" for phone in otp_skipped[:20])
        more = f"\n… {format_count(len(otp_skipped) - 20)} more" if len(otp_skipped) > 20 else ""
        otp_line = (
            f"{emo('cross')}  Already OTP  ·  <b>{format_count(len(otp_skipped))}</b>\n"
            f"{shown}{more}\n"
        )
    tail = "These numbers are live on Get Number." if added else "No new numbers went live."
    text = (
        f"{emo('ok')}  <b>File uploaded successfully</b>\n"
        f"┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{emo('phone')}  Service  ·  <b>{esc(country['app_name'])}</b>\n"
        f"{flag}Country  ·  <b>{esc(country['name'])}</b>\n"
        f"{prefix_line}"
        f"{emo('sim')}  Numbers in file  ·  <b>{format_count(seen)}</b>\n"
        f"{emo('ok')}  Newly added  ·  <b>{format_count(added)}</b>\n"
        f"{emo('cross')}  Duplicates skipped  ·  <b>{format_count(dup)}</b>\n"
        f"{skip_line}"
        f"{otp_line}\n"
        f"{tail}"
    )
    cid = country["id"]
    markup = inline([
        [btn("Schedule this stock", f"a:pub:{cid}", "success", "cal")],
        [btn("← Country", f"a:c:{cid}", "danger", "cross")],
    ])
    return text, markup


def post_upload_card(conn, tg, text):
    chat = setting(conn, "channel_chat", "").strip()
    if not re.fullmatch(r"-?\d{6,20}|@[A-Za-z0-9_]{4,32}", chat):
        return False
    sent = tg.send(chat, text)
    if not sent.get("ok"):
        print("channel upload failed", flush=True)
        return False
    return True


def show_country(conn, country_id):
    conn.execute("UPDATE countries SET is_active=1 WHERE id=?", (country_id,))
    conn.execute(
        "UPDATE schedules SET status='cancelled' WHERE country_id=? AND kind='hide' AND status='pending'",
        (country_id,),
    )
    for key in list(_BOARD_CACHE):
        if str(key).startswith("stock:"):
            _BOARD_CACHE.pop(key, None)


def _mask_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 8:
        return digits
    return digits[:4] + "····" + digits[-3:]


def extract_otp(body):
    text = str(body or "")
    dashed = re.search(r"\b(\d{3})[- ](\d{3})\b", text)
    if dashed:
        return dashed.group(1) + dashed.group(2)
    found = re.findall(r"\b(\d{4,8})\b", text)
    found = [item for item in found if item not in {"2024", "2025", "2026", "2027", "2028", "2029", "2030"}]
    if not found:
        return ""
    six = [item for item in found if len(item) == 6]
    pool = six or found
    keyword = re.search(r"(?:code|otp|pin|verification|passcode|mã|xác minh|xac minh|bảo mật|bao mat)", text, re.I)
    if keyword:
        after = text[keyword.end():]
        for item in pool:
            if item in after:
                return item
    return pool[-1]


def hold_numbers(conn, user, country, phones):
    stamp = now()
    fresh = []
    for phone in phones:
        digits = re.sub(r"\D", "", phone)
        if not digits:
            continue
        fresh.append(digits)
        conn.execute(
            """
            INSERT INTO otp_hold(phone,user_id,telegram_id,app_name,country_name,country_id,dial,created_at,released_at)
            VALUES(?,?,?,?,?,?,?,?,'')
            ON CONFLICT(phone) DO UPDATE SET
              user_id=excluded.user_id, telegram_id=excluded.telegram_id, app_name=excluded.app_name,
              country_name=excluded.country_name, country_id=excluded.country_id, dial=excluded.dial,
              created_at=excluded.created_at, released_at=''
            """,
            (
                digits,
                user["id"],
                str(user["telegram_id"]),
                (country["app_name"] if country else ""),
                (country["name"] if country else ""),
                country["id"] if country and "id" in country.keys() else None,
                (country["dial"] if country and "dial" in country.keys() else ""),
                stamp,
            ),
        )
    if fresh:
        marks = ",".join("?" for _ in fresh)
        conn.execute(
            f"UPDATE otp_hold SET released_at=? WHERE user_id=? AND released_at='' AND phone NOT IN ({marks})",
            (stamp, user["id"], *fresh),
        )
    else:
        conn.execute(
            "UPDATE otp_hold SET released_at=? WHERE user_id=? AND released_at=''",
            (stamp, user["id"]),
        )
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        "DELETE FROM otp_hold WHERE user_id=? AND released_at!='' AND released_at<?",
        (user["id"], cutoff),
    )


def take_upload(conn, tg, chat_id, tid, text, state, payload):
    cid = int(payload.get("id") or 0)
    if (text or "").strip().lower() == "cancel":
        clear_state(conn, tid)
        board = country_board(conn, cid)
        text_out, markup = board if board else numbers_board(conn)
        return tg.send(chat_id, text_out, markup)
    country = country_row(conn, cid)
    if not country:
        raise ValueError("Country not found.")
    seen, added, dup, skipped, kept, otp_skipped = store_numbers(conn, country, text)
    if not seen:
        raise ValueError("No numbers found. One number per line, or send a .txt file.")
    show_country(conn, country["id"])
    set_state(conn, tid, state, payload)
    done = upload_done(country, seen, added, dup, skipped, otp_skipped)
    note = "" if post_upload_card(conn, tg, done[0]) else "\n\nCould not post this card to the main channel. Make the bot an admin there."
    return tg.send(chat_id, done[0] + note, done[1])


def numbers_board(conn):
    rows = conn.execute(
        f"""
        SELECT a.id, a.name, a.icon,
               (SELECT COUNT(*) FROM countries c WHERE c.application_id=a.id) total,
               (SELECT COUNT(*) FROM countries c WHERE c.application_id=a.id AND c.is_active=1) live,
               (SELECT COUNT(*) FROM numbers n JOIN countries c ON c.id=n.country_id
                 WHERE c.application_id=a.id AND {_fresh_clause("n")}
                   AND (
                     (COALESCE(c.prefix,'') != '' AND n.phone LIKE c.prefix || '%')
                     OR (COALESCE(c.prefix,'') = '' AND (COALESCE(c.dial,'') = '' OR n.phone LIKE c.dial || '%'))
                   )) stock
        FROM applications a ORDER BY a.sort_order, a.id
        """,
        (_used_cutoff(),),
    ).fetchall()
    live = sum(r["live"] for r in rows)
    hidden = sum(r["total"] - r["live"] for r in rows)
    stock = sum(r["stock"] for r in rows)
    lines = [
        f"{emo('sim')}  <b>Number Management</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"{emo('phone')}  Apps     ·  <b>{format_count(len(rows))}</b>",
        f"{emo('ok')}  Live     ·  <b>{format_count(live)}</b>  ·  hidden  <b>{format_count(hidden)}</b>",
        f"{emo('sim')}  Stock    ·  <b>{format_count(stock)}</b>",
        "",
        "Choose an app." if rows else "Add a country to get started.",
    ]
    buttons = []
    for row in rows:
        label = f"{row['name']}  ·  {row['live']}/{row['total']}  ·  {row['stock']}"
        icon = row["icon"] if str(row["icon"]).isdigit() else "phone"
        buttons.append([
            btn(label[:32], f"a:n:{row['id']}", "success" if row["live"] else "primary", icon),
            btn("✕", f"a:ax:{row['id']}", "danger", "cross"),
        ])
    buttons.append([btn("Add Country", "a:cadd", "success", "plus")])
    buttons.append([btn("Schedules", "a:jobs", "primary", "cal"), btn("Logos", "a:logos", "primary", "spark")])
    buttons.append([btn("Excel", "a:xnum", "primary", "chart")])
    if stock:
        buttons.append([btn("Delete all numbers", "a:wall", "danger", "cross")])
    buttons.append([btn("← Back", "a:close", "danger", "cross")])
    return "\n".join(lines), inline(buttons)


def app_board(conn, app_id):
    app = one(conn, "SELECT * FROM applications WHERE id=?", (app_id,))
    if not app:
        return None
    rows = conn.execute(
        f"""
        SELECT c.*,
               (SELECT COUNT(*) FROM numbers n WHERE n.country_id=c.id AND {_fresh_clause("n")}
                  AND (
                    (COALESCE(c.prefix,'') != '' AND n.phone LIKE c.prefix || '%')
                    OR (COALESCE(c.prefix,'') = '' AND (COALESCE(c.dial,'') = '' OR n.phone LIKE c.dial || '%'))
                  )) stock
        FROM countries c WHERE c.application_id=? ORDER BY c.id DESC
        """,
        (_used_cutoff(), app_id),
    ).fetchall()
    live = sum(1 for r in rows if r["is_active"])
    stock = sum(r["stock"] for r in rows)
    lines = [
        f"{emo('phone')}  <b>{esc(app['name'])}</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"{emo('ok')}  <b>{format_count(live)}</b> live  ·  {emo('lock')}  <b>{format_count(len(rows) - live)}</b> hidden  ·  {emo('sim')}  <b>{format_count(stock)}</b>",
        "" if rows else "No countries under this app.",
    ]
    buttons = []
    for row in rows:
        mark = "ON" if row["is_active"] else "OFF"
        label = f"{mark}  {row['name']}  ·  {row['stock']}  ·  {format_usd(row['rate_micro'])}"
        icon = row["icon"] if str(row["icon"]).isdigit() else "phone"
        buttons.append([btn(label[:40], f"a:c:{row['id']}", "success" if row["is_active"] else "danger", icon)])
    buttons.append([btn("Add Country", f"a:cadd:{app_id}", "success", "plus")])
    buttons.append([btn("← Numbers", "a:numbers", "primary", "sim")])
    return "\n".join(lines), inline(buttons)


def country_board(conn, country_id):
    row = country_row(conn, country_id)
    if not row:
        return None
    flag = sticker(row["icon"], "🏳") + "  " if str(row["icon"]).isdigit() else f"{emo('phone')}  "
    dial = f"+{esc(row['dial'])}" if row["dial"] else "—"
    stock_s = format_count(row["stock"])
    if row["held"]:
        stock_s += f"  +{format_count(row['held'])} held"
    lines = [
        f"{flag}<b>{esc(row['name'])}</b>",
        f"{esc(row['app_name'])}  ·  {dial}",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"{emo('ok' if row['is_active'] else 'lock')}  <b>{'Visible' if row['is_active'] else 'Hidden'}</b>  ·  {emo('phone')}  <b>{stock_s}</b>",
        f"{emo('cash')}  <b>{format_usd(row['rate_micro'])}</b> / OTP  ·  {emo('link')}  <b>{dial}</b>",
        f"{emo('lock')}  {'CC on' if row['show_cc'] else 'CC off'}  ·  {emo('link')}  Prefix  <b>{esc(row['prefix']) if row['prefix'] else 'Free'}</b>",
    ]
    buttons = [
        [btn("Upload Numbers", f"a:cup:{row['id']}", "success", "plus")],
        [
            btn("Hide" if row["is_active"] else "Show", f"a:ct:{row['id']}", "danger" if row["is_active"] else "success", "lock"),
            btn("Hide CC" if row["show_cc"] else "Show CC", f"a:cc:{row['id']}", "danger" if row["show_cc"] else "success", "key"),
        ],
        [btn("Schedule", f"a:pub:{row['id']}", "primary", "cal")],
        [
            btn("Payout", f"a:cp:{row['id']}", "primary", "cash"),
            btn("Dial Code", f"a:ck:{row['id']}", "primary", "link"),
        ],
        [btn("Prefix  Free" if not row["prefix"] else f"Prefix  {row['prefix']}", f"a:pfx:{row['id']}", "primary", "key")],
        [
            btn("Flag", f"a:fg:{row['id']}", "primary", "spark"),
            btn("Name", f"a:cm:{row['id']}", "primary", "pen"),
        ],
        [btn("Numbers", f"a:cl:{row['id']}", "primary", "phone")],
        [btn("Delete", f"a:cx:{row['id']}", "danger", "cross")],
        [btn("← Back", f"a:n:{row['application_id']}", "danger", "cross")],
    ]
    return "\n".join(lines), inline(buttons)


def drop_app(conn, app_id):
    app_id = int(app_id or 0)
    if not app_id or not one(conn, "SELECT id FROM applications WHERE id=?", (app_id,)):
        return False
    cids = [r["id"] for r in conn.execute("SELECT id FROM countries WHERE application_id=?", (app_id,))]
    conn.execute("BEGIN IMMEDIATE")
    try:
        if cids:
            marks = ",".join("?" * len(cids))
            conn.execute(f"DELETE FROM numbers WHERE country_id IN ({marks})", cids)
            conn.execute(f"DELETE FROM schedules WHERE country_id IN ({marks})", cids)
        conn.execute("DELETE FROM numbers WHERE application_id=?", (app_id,))
        conn.execute("DELETE FROM countries WHERE application_id=?", (app_id,))
        conn.execute("DELETE FROM applications WHERE id=?", (app_id,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    for key in list(_BOARD_CACHE):
        if str(key).startswith("stock:"):
            _BOARD_CACHE.pop(key, None)
    return True


def country_numbers(conn, country_id):
    row = one(conn, "SELECT id, name FROM countries WHERE id=?", (country_id,))
    if not row:
        return None
    total = int(one(conn, "SELECT COUNT(*) n FROM numbers WHERE country_id=?", (country_id,))["n"])
    nums = conn.execute(
        "SELECT id, phone FROM numbers WHERE country_id=? ORDER BY id DESC LIMIT 15",
        (country_id,),
    ).fetchall()
    lines = [
        f"{emo('phone')}  <b>{esc(row['name'])}</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"Numbers  ·  <b>{format_count(total)}</b>",
        "Tap a number to delete it." if nums else "No numbers in this country.",
    ]
    buttons = [[btn(n["phone"], f"a:cph:{n['id']}", "danger", "cross")] for n in nums]
    if total:
        buttons.append([btn("Delete all numbers", f"a:cwa:{country_id}", "danger", "cross")])
    buttons.append([btn("← Country", f"a:c:{country_id}", "primary", "phone")])
    return "\n".join(lines), inline(buttons)


def time_view(payload):
    dt = publish_dt(payload)
    label = dt.strftime("%I:%M %p").lstrip("0")
    day = "today" if dt.date() == bd_now().date() else "tomorrow"
    cid = payload.get("id")
    text = (
        f"{emo('cal')}  <b>Pick publish time</b>\n"
        f"┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"Bangladesh  ·  <b>{label}</b>  ·  {day}  {dt.strftime('%d %b')}\n\n"
        "Pick a time. This stock stays off Get Number until then."
    )
    markup = inline([
        [btn("Now", "a:tnow", "success", "ok"), btn("+15m", "a:tm:15", "primary", "cal"), btn("+30m", "a:tm:30", "primary", "cal")],
        [btn("+1h", "a:tm:60", "primary", "cal"), btn("Tonight 8 PM", "a:tpm", "primary", "lock")],
        [btn("Confirm", "a:tgo", "success", "ok")],
        [btn("← Country", f"a:c:{cid}", "danger", "cross")],
    ])
    return text, markup


def jobs_board(conn):
    rows = conn.execute(
        "SELECT * FROM schedules WHERE status='pending' ORDER BY run_at LIMIT 20"
    ).fetchall()
    pub = sum(1 for r in rows if r["kind"] == "publish")
    hide = sum(1 for r in rows if r["kind"] == "hide")
    lines = [
        f"{emo('cal')}  <b>Schedules</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"Publish  ·  <b>{pub}</b>  ·  Auto hide  ·  <b>{hide}</b>",
        "" if rows else "No pending schedules.",
    ]
    buttons = []
    for job in rows:
        country = one(conn, "SELECT name FROM countries WHERE id=?", (job["country_id"],))
        name = (country["name"] if country else "Country")[:16]
        when = job["run_at"]
        try:
            dt = datetime.strptime(job["run_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            when = dt.astimezone(timezone(timedelta(hours=6))).strftime("%d %b, %I:%M %p").lstrip("0")
        except ValueError:
            when = job["run_at"][11:16] if len(job["run_at"]) >= 16 else job["run_at"]
        kind = "Live" if job["kind"] == "publish" else "Hide"
        buttons.append([
            btn(f"{kind}  {name}  ·  {when}"[:40], f"a:jnow:{job['id']}", "success" if job["kind"] == "publish" else "danger", "cal"),
            btn("Cancel", f"a:jcx:{job['id']}", "danger", "cross"),
        ])
    buttons.append([btn("← Numbers", "a:numbers", "primary", "sim")])
    return "\n".join(lines), inline(buttons)


def logos_board(conn):
    rows = conn.execute("SELECT id, name, icon FROM applications ORDER BY sort_order, id").fetchall()
    lines = [
        f"{emo('spark')}  <b>Service Logos</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"Services  ·  <b>{len(rows)}</b>",
        "Tap a service to set its sticker.",
    ]
    buttons = []
    for row in rows:
        icon = row["icon"] if str(row["icon"]).isdigit() else "spark"
        buttons.append([
            btn(f"{row['name']}"[:32], f"a:lg:{row['id']}", "primary", icon),
            btn("✕", f"a:lx:{row['id']}", "danger", "cross"),
        ])
    buttons.append([btn("Add service", "a:lgn", "success", "plus")])
    buttons.append([btn("← Numbers", "a:numbers", "primary", "sim")])
    return "\n".join(lines), inline(buttons)


HIDE_WINDOWS = (
    ("Today  6:00 – 7:00 AM", 6, 7),
    ("Today  7:00 – 8:00 AM", 7, 8),
    ("Today  8:00 – 9:00 AM", 8, 9),
    ("Today  9:00 – 10:00 AM", 9, 10),
    ("Tonight  8:00 – 9:00 PM", 20, 21),
    ("Tonight  9:00 – 10:00 PM", 21, 22),
)


def hide_board(conn, country_id):
    row = country_row(conn, country_id)
    if not row:
        return None
    visible = "Visible" if row["is_active"] else "Hidden"
    text = (
        f"{emo('lock')}  <b>Auto Hide</b>\n"
        f"┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"<b>{esc(row['name'])}</b>  ·  {visible}\n\n"
        "Pick a window in Bangladesh time.\n"
        "A random minute inside it hides the country."
    )
    buttons = [[btn(label, f"a:aw:{country_id}:{start}:{end}", "primary", "cal")] for label, start, end in HIDE_WINDOWS]
    buttons.append([btn("Custom window", f"a:ahc:{country_id}", "primary", "pen")])
    buttons.append([btn("← Country", f"a:c:{country_id}", "danger", "cross")])
    return text, inline(buttons)


def queue_hide(conn, country_id, start_h, end_h):
    now_bd = bd_now()
    start = now_bd.replace(hour=start_h % 24, minute=0, second=0, microsecond=0)
    end = now_bd.replace(hour=end_h % 24, minute=0, second=0, microsecond=0)
    if end <= start:
        end += timedelta(days=1)
    if end <= now_bd:
        start += timedelta(days=1)
        end += timedelta(days=1)
    span = max(60, int((end - start).total_seconds()))
    hide_at = start + timedelta(seconds=secrets.randbelow(span))
    run_at = hide_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        "INSERT INTO schedules(country_id,kind,run_at,status,note,created_at) VALUES(?,?,?,'pending',?,?)",
        (country_id, "hide", run_at, hide_at.strftime("%H:%M"), now()),
    )
    return hide_at


def run_due(conn, tg):
    rows = conn.execute("SELECT * FROM schedules WHERE status='pending' AND run_at<=?", (now(),)).fetchall()
    for job in rows:
        if job["kind"] == "hide":
            conn.execute("UPDATE schedules SET status='cancelled' WHERE id=?", (job["id"],))
            continue
        if job["kind"] == "publish":
            conn.execute("UPDATE numbers SET held=0 WHERE country_id=? AND held=1", (job["country_id"],))
            conn.execute("UPDATE countries SET is_active=1 WHERE id=?", (job["country_id"],))
        conn.execute("UPDATE schedules SET status='done' WHERE id=?", (job["id"],))


def add_tx(conn, user_id, tx_type, amount, key, note=""):
    old = one(conn, "SELECT * FROM transactions WHERE idempotency_key=?", (key,))
    if old:
        return old
    cur = conn.execute(
        "INSERT INTO transactions(public_id,user_id,type,amount_micro,idempotency_key,note,created_at) VALUES('pending',?,?,?,?,?,?)",
        (user_id, tx_type, int(amount), key, note, now()),
    )
    pid = f"TX{cur.lastrowid:08d}"
    conn.execute("UPDATE transactions SET public_id=? WHERE id=?", (pid, cur.lastrowid))
    return one(conn, "SELECT * FROM transactions WHERE id=?", (cur.lastrowid,))


PAYS = (
    ("bkash", "bKash", "bkash"),
    ("nagad", "Nagad", "nagad"),
    ("binance", "Binance", "binance"),
)
PAY_BY = {kind: {"title": title, "icon": icon} for kind, title, icon in PAYS}


def pay_map(conn, user_id):
    rows = conn.execute("SELECT kind, value FROM pay_accounts WHERE user_id=?", (user_id,)).fetchall()
    return {r["kind"]: r["value"] for r in rows if r["kind"] in PAY_BY}


def save_pay(conn, user_id, kind, value):
    conn.execute(
        "INSERT INTO pay_accounts(user_id,kind,value,updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id,kind) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (user_id, kind, value, now()),
    )


def parse_pay(kind, text):
    raw = (text or "").strip()
    if kind in {"bkash", "nagad"}:
        digits = re.sub(r"\D", "", raw)
        if digits.startswith("880") and len(digits) == 13:
            digits = "0" + digits[3:]
        if not re.fullmatch(r"01[3-9]\d{8}", digits):
            raise ValueError(f"Send a valid {PAY_BY[kind]['title']} number. 11 digits, example 01712345678.")
        return digits
    if kind == "binance":
        if not re.fullmatch(r"\d{6,12}", raw):
            raise ValueError("Send a Binance user ID. Digits only, 6 to 12.")
        return raw
    raise ValueError("Unknown payment window.")


def _pay_line(kind, title, icon, value):
    if value:
        tail = f"<code>{esc(value)}</code>"
    elif kind == "binance":
        tail = "Add user ID"
    else:
        tail = "Add number"
    return f"{emo(icon)}  <b>{title}</b>   ·   {tail}"



def total_users_balance(conn):
    """Read-only sum of every user wallet from transactions."""
    row = one(
        conn,
        """
        SELECT
          COALESCE(SUM(amount_micro),0) AS total_micro,
          COUNT(DISTINCT user_id) AS with_tx
        FROM transactions
        """,
    )
    users = int(one(conn, "SELECT COUNT(*) n FROM users")["n"])
    positive = int(one(
        conn,
        """
        SELECT COUNT(*) n FROM (
          SELECT user_id
          FROM transactions
          GROUP BY user_id
          HAVING COALESCE(SUM(amount_micro),0) > 0
        )
        """,
    )["n"])
    return {
        "total_micro": int(row["total_micro"] or 0),
        "users": users,
        "with_tx": int(row["with_tx"] or 0),
        "positive": positive,
    }


def total_balance_view(conn):
    info = total_users_balance(conn)
    text = (
        f"{emo('wallet')}  <b>Total Balance</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{emo('cash')}  All users  ·  <b>{format_usd(info['total_micro'])}</b>\n"
        f"{emo('people')}  Accounts  ·  <b>{format_count(info['users'])}</b>\n"
        f"{emo('ok')}  With balance  ·  <b>{format_count(info['positive'])}</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        "Read only. No balances were changed."
    )
    return text, inline([[btn("Refresh", "a:tbal", "primary", "sync")], [btn("← Admin", "a:home", "danger", "cross")]])


def wallet_view(conn, user):
    s = user_stats(conn, user["id"])
    saved = pay_map(conn, user["id"])
    minimum = format_usd(int(setting(conn, "min_payout_micro", "50000000")))
    accounts = "\n".join(_pay_line(kind, title, icon, saved.get(kind)) for kind, title, icon in PAYS)
    text = (
        f"{emo('wallet')}  <b>Wallet</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{emo('cash')}  Balance    ·  <b>{format_usd(s['balance_micro'])}</b>\n"
        f"{emo('lock')}  Hold       ·  <b>{format_usd(s['held_micro'])}</b>\n"
        f"{emo('ok')}  Paid       ·  <b>{format_usd(s['paid_micro'])}</b>\n"
        f"{emo('live')}  Earned     ·  <b>{format_usd(s['total_earn'])}</b>\n"
        f"{emo('cal')}  Minimum    ·  <b>{minimum}</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{accounts}"
    )
    bk, ng, bn = PAYS
    action = [btn("History", "u:hist", "primary", "chart")]
    if setting(conn, "wd_on", "1") == "1":
        action.insert(0, btn("Withdraw", "u:wd", "success", "cash"))
    rows = [
        [
            btn(bk[1], f"u:pay:{bk[0]}", "success" if saved.get(bk[0]) else "primary", bk[2]),
            btn(ng[1], f"u:pay:{ng[0]}", "success" if saved.get(ng[0]) else "primary", ng[2]),
        ],
        [btn(bn[1], f"u:pay:{bn[0]}", "success" if saved.get(bn[0]) else "primary", bn[2])],
        action,
        [btn("← Back", "u:home", "danger", "cross")],
    ]
    return text, inline(rows)


_BOARD_CACHE = {}


def _cached(key, ttl, build):
    hit = _BOARD_CACHE.get(key)
    now_ts = time.time()
    if hit and now_ts - hit[0] < ttl:
        return hit[1]
    value = build()
    _BOARD_CACHE[key] = (now_ts, value)
    return value


def top_view(conn, scope):
    scope = scope if scope in {"day", "week", "all"} else "all"
    return _cached(f"top:{scope}:{bd_day()}", 15, lambda: _top_board(conn, scope))


def _bd_window(days):
    end = datetime.now(BD).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    start = end - timedelta(days=days)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return start.astimezone(timezone.utc).strftime(fmt), end.astimezone(timezone.utc).strftime(fmt), start.strftime("%Y-%m-%d")


def _top_rows(conn, scope):
    if scope in {"day", "week"}:
        start, end, _day = _bd_window(1 if scope == "day" else 7)
        earned = "COALESCE((SELECT SUM(amount_micro) FROM transactions t WHERE t.user_id=u.id AND t.type='earning' AND COALESCE(t.note,'')!='imported balance' AND t.created_at>=? AND t.created_at<?),0)"
        otps = "COALESCE((SELECT COUNT(*) FROM otp_mail m WHERE m.user_id=u.id AND m.created_at>=? AND m.created_at<?),0)"
        params = (start, end, start, end)
    else:
        earned = "COALESCE((SELECT SUM(amount_micro) FROM transactions t WHERE t.user_id=u.id AND t.type='earning'),0)"
        otps = (
            "COALESCE((SELECT SUM(valid_count) FROM sms_traffic s WHERE s.user_id=u.id),0)"
            " + COALESCE((SELECT COUNT(*) FROM otp_mail m WHERE m.user_id=u.id),0)"
        )
        params = ()
    return conn.execute(
        f"""
        SELECT username, first_name, earned, otps FROM (
            SELECT u.username, u.first_name, {earned} earned, {otps} otps
            FROM users u
        ) WHERE otps > 0 ORDER BY otps DESC LIMIT 10
        """,
        params,
    ).fetchall()


def _top_board(conn, scope):
    titles = {"day": "TODAY", "week": "LAST 7 DAYS", "all": "ALL-TIME"}
    rows = _top_rows(conn, scope)
    lines = [
        f"{emo('crown')} <b>PREMIUM LEADERBOARD</b> {emo('crown')}",
        "_________________________",
        "",
        f"{emo('live')} <i>Top 10 most active users who received the most OTPs! Keep pushing to reach the top!</i>",
        "",
    ]
    if not rows:
        lines.append("<i>No active user data for this period yet.</i>")
        lines.append("")
    for i, row in enumerate(rows, 1):
        raw_name = _top_name(row)
        mark = ("crown", "ok", "top")[i - 1] if i <= 3 else "people"
        lines.append(f"{emo(mark)} <b>Rank {i}: {esc(raw_name)}</b>")
        lines.append(f"└── {emo('key')} <b>{format_count(row['otps'])} OTPs</b> | {emo('cash')} <b>{format_usd(row['earned'])}</b>")
        lines.append("")
    lines.append("_________________________")
    lines.append(f"{emo('cal')} <b>Period: {titles.get(scope, 'ALL-TIME')}</b>")
    lines.append(f"{emo('sync')} <i>Updated Just Now</i>")
    buttons = [
        [
            btn("Today", "u:top:day", "success" if scope == "day" else "primary", "cal"),
            btn("All-Time", "u:top:all", "success" if scope == "all" else "primary", "crown"),
        ],
        [btn("Last 7 Days", "u:top:week", "success" if scope == "week" else "primary", "cal")],
        [btn("Back", "u:home", "danger", "cross")],
    ]
    return "\n".join(lines), inline(buttons)


def _top_name(row):
    first = " ".join(str(row["first_name"] or "").split())
    user = str(row["username"] or "").strip().lstrip("@")
    digits = re.sub(r"\D", "", first)
    phone_like = bool(first) and len(digits) >= 8 and len(digits) >= len(first) - 3
    if first and not phone_like:
        name = first
    elif user:
        name = "@" + user
    else:
        name = first or "Member"
    if len(name) > 28:
        name = name[:27] + "…"
    return name


def live_cut():
    return (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")


def stock_apps(conn):
    def build():
        return conn.execute(
        f"""
        SELECT a.id, a.name, a.slug, a.icon, COUNT(n.id) stock
        FROM applications a
        JOIN countries c ON c.application_id=a.id AND c.is_active=1
        JOIN numbers n ON n.country_id=c.id AND {_fresh_clause("n")}
          AND (
            (COALESCE(c.prefix,'') != '' AND n.phone LIKE c.prefix || '%')
            OR (COALESCE(c.prefix,'') = '' AND (COALESCE(c.dial,'') = '' OR n.phone LIKE c.dial || '%'))
          )
        WHERE a.is_active=1
        GROUP BY a.id
        HAVING stock>0
        ORDER BY stock DESC, a.name
        """,
            (_used_cutoff(),),
        ).fetchall()
    return _cached("stock:apps", 8, build)


def stock_countries(conn, app_id):
    def build():
        return conn.execute(
        f"""
        SELECT c.*, COUNT(n.id) stock
        FROM countries c
        JOIN numbers n ON n.country_id=c.id AND {_fresh_clause("n")}
          AND (
            (COALESCE(c.prefix,'') != '' AND n.phone LIKE c.prefix || '%')
            OR (COALESCE(c.prefix,'') = '' AND (COALESCE(c.dial,'') = '' OR n.phone LIKE c.dial || '%'))
          )
        WHERE c.application_id=? AND c.is_active=1
        GROUP BY c.id
        HAVING stock>0
        ORDER BY c.name
        """,
            (_used_cutoff(), app_id),
        ).fetchall()
    return _cached(f"stock:c:{int(app_id)}", 8, build)


def _heat_style(count, peers):
    if not peers:
        return "primary"
    top, low = max(peers), min(peers)
    if top <= 0:
        return "primary"
    if top == low:
        return "success"
    if count > 0 and count >= (top + low) / 2:
        return "success"
    return "primary"


def _recent_heat(conn):
    by_svc, by_ctry = {}, {}
    for row in conn.execute(
        "SELECT service, country, COUNT(*) n FROM otp_flow WHERE created_at>=? GROUP BY service, country",
        (live_cut(),),
    ):
        count = int(row["n"] or 0)
        service = _canon_service(row["service"]).casefold()
        country = str(row["country"] or "").strip().casefold()
        by_svc[service] = by_svc.get(service, 0) + count
        if country and country != "unknown":
            by_ctry[country] = by_ctry.get(country, 0) + count
    return by_svc, by_ctry


def service_board(conn):
    rows = stock_apps(conn)
    if not rows:
        return "Nothing in stock right now.\n\nCheck back in a minute.", inline([[btn("Cancel", "u:home", "danger", "cross")]])
    by_svc, _by_ctry = _recent_heat(conn)
    rows = sorted(rows, key=lambda row: (-by_svc.get(str(row["name"]).casefold(), 0), str(row["name"]).lower()))
    heats = [by_svc.get(str(row["name"]).casefold(), 0) for row in rows]
    buttons = []
    for row in rows:
        heat = by_svc.get(str(row["name"]).casefold(), 0)
        button = app_btn(row["name"], f"u:svc:{row['id']}", row["slug"], _heat_style(heat, heats))
        if str(row["icon"]).isdigit():
            button["icon_custom_emoji_id"] = str(row["icon"])
        buttons.append([button])
    buttons.append([btn("Cancel", "u:home", "danger", "cross")])
    return f"{emo('globe')} Select a service: {emo('down')}", inline(buttons)


def country_pick(conn, app_id):
    app = one(conn, "SELECT id FROM applications WHERE id=? AND is_active=1", (app_id,))
    rows = stock_countries(conn, app_id) if app else []
    if not rows:
        return "No countries under this service anymore.", inline([[btn("← Back", "u:apps", "danger", "cross")]])
    _by_svc, by_ctry = _recent_heat(conn)
    rows = sorted(rows, key=lambda row: (-by_ctry.get(str(row["name"]).casefold(), 0), str(row["name"]).lower()))
    heats = [by_ctry.get(str(row["name"]).casefold(), 0) for row in rows]
    buttons = []
    for row in rows:
        rate = f"${int(row['rate_micro']) / MICRO:.4f}"
        series = f"{row['prefix']}  " if row["prefix"] else ""
        label = f"{series}{str(row['name']).upper()}   │   {rate}"
        icon = row["icon"] if str(row["icon"]).isdigit() else "phone"
        heat = by_ctry.get(str(row["name"]).casefold(), 0)
        buttons.append([btn(label[:40], f"u:cty:{row['id']}", _heat_style(heat, heats), icon)])
    buttons.append([btn("← Back", "u:apps", "danger", "cross")])
    return f"{emo('globe')} Select country: {emo('down')}", inline(buttons)


_CALLING_CODES = tuple(sorted({
    "1", "7", "20", "27", "30", "31", "32", "33", "34", "36", "39", "40", "41", "43", "44", "45", "46", "47", "48", "49",
    "51", "52", "53", "54", "55", "56", "57", "58", "60", "61", "62", "63", "64", "65", "66", "81", "82", "84", "86",
    "90", "91", "92", "93", "94", "95", "98", "211", "212", "213", "216", "218", "220", "221", "222", "223", "224",
    "225", "226", "227", "228", "229", "230", "231", "232", "233", "234", "235", "236", "237", "238", "239", "240",
    "241", "242", "243", "244", "245", "246", "248", "249", "250", "251", "252", "253", "254", "255", "256", "257",
    "258", "260", "261", "262", "263", "264", "265", "266", "267", "268", "269", "290", "291", "297", "298", "299",
    "350", "351", "352", "353", "354", "355", "356", "357", "358", "359", "370", "371", "372", "373", "374", "375",
    "376", "377", "378", "380", "381", "382", "385", "386", "387", "389", "420", "421", "423", "500", "501", "502",
    "503", "504", "505", "506", "507", "508", "509", "590", "591", "592", "593", "594", "595", "596", "597", "598",
    "599", "670", "672", "673", "674", "675", "676", "677", "678", "679", "680", "681", "682", "683", "685", "686",
    "687", "688", "689", "690", "691", "692", "850", "852", "853", "855", "856", "880", "886", "960", "961", "962",
    "963", "964", "965", "966", "967", "968", "970", "971", "972", "973", "974", "975", "976", "977", "992", "993",
    "994", "995", "996", "998",
}, key=len, reverse=True))


def _shown_phone(phone, dial, hide):
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return phone or ""
    if not hide:
        return "+" + digits
    code = re.sub(r"\D", "", str(dial or ""))
    if code and digits.startswith(code) and len(digits) - len(code) >= 6:
        return digits[len(code):]
    for prefix in _CALLING_CODES:
        if digits.startswith(prefix) and len(digits) - len(prefix) >= 6:
            return digits[len(prefix):]
    return digits


def _drop_stock_cache():
    for key in list(_BOARD_CACHE):
        if str(key).startswith("stock:"):
            _BOARD_CACHE.pop(key, None)


def _mark_number_used(conn, phone, country_id=None, app_name=""):
    phone = re.sub(r"\D", "", phone or "")
    if not phone:
        return
    app_id = 0
    if country_id:
        country = one(conn, "SELECT application_id FROM countries WHERE id=?", (country_id,))
        app_id = int(country["application_id"]) if country else 0
    if not app_id and app_name:
        row = one(conn, "SELECT id FROM applications WHERE lower(name)=lower(?)", (app_name,))
        app_id = int(row["id"]) if row else 0
    if not app_id:
        return
    conn.execute(
        "UPDATE numbers SET is_active=0, used_at=? WHERE application_id=? AND phone=?",
        (now(), app_id, phone),
    )
    _drop_stock_cache()


def _renew_fresh(conn, country_id, prefix, need):
    """When live numbers run out, put fresh ones back. OTP numbers stay out for 24 hours."""
    cutoff = _used_cutoff()
    fresh = _fresh_clause("numbers")
    if prefix:
        have = int(one(
            conn,
            f"SELECT COUNT(*) n FROM numbers WHERE country_id=? AND is_active=1 AND {fresh} AND phone LIKE ?",
            (country_id, cutoff, prefix + "%"),
        )["n"])
    else:
        have = int(one(
            conn,
            f"SELECT COUNT(*) n FROM numbers WHERE country_id=? AND is_active=1 AND {fresh}",
            (country_id, cutoff),
        )["n"])
    gap = int(need) - have
    if gap <= 0:
        return
    if prefix:
        rows = conn.execute(
            f"""
            SELECT id FROM numbers
            WHERE country_id=? AND is_active=0 AND {fresh} AND phone LIKE ?
            ORDER BY CASE WHEN COALESCE(used_at,'')='' THEN 0 ELSE 1 END, id
            LIMIT ?
            """,
            (country_id, cutoff, prefix + "%", gap),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""
            SELECT id FROM numbers
            WHERE country_id=? AND is_active=0 AND {fresh}
            ORDER BY CASE WHEN COALESCE(used_at,'')='' THEN 0 ELSE 1 END, id
            LIMIT ?
            """,
            (country_id, cutoff, gap),
        ).fetchall()
    if not rows:
        return
    marks = ",".join("?" for _ in rows)
    conn.execute(f"UPDATE numbers SET is_active=1 WHERE id IN ({marks})", [row["id"] for row in rows])


def draw_numbers(conn, country_id, take=4):
    conn.execute("BEGIN IMMEDIATE")
    try:
        country = one(conn, "SELECT prefix, dial FROM countries WHERE id=?", (country_id,))
        prefix = re.sub(r"\D", "", str((country["prefix"] if country else "") or ""))
        dial = re.sub(r"\D", "", str((country["dial"] if country else "") or ""))
        prefix = prefix or dial
        _renew_fresh(conn, country_id, prefix, take)
        cutoff = _used_cutoff()
        fresh = _fresh_clause("numbers")
        if prefix:
            rows = conn.execute(
                f"""
                SELECT id, phone FROM numbers
                WHERE country_id=? AND is_active=1 AND {fresh} AND phone LIKE ?
                ORDER BY id LIMIT ?
                """,
                (country_id, cutoff, prefix + "%", take),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""
                SELECT id, phone FROM numbers
                WHERE country_id=? AND is_active=1 AND {fresh}
                ORDER BY id LIMIT ?
                """,
                (country_id, cutoff, take),
            ).fetchall()
        phones = []
        if rows:
            marks = ",".join("?" for _ in rows)
            conn.execute(f"UPDATE numbers SET is_active=0 WHERE id IN ({marks})", [row["id"] for row in rows])
            phones = [row["phone"] for row in rows]
        conn.execute("COMMIT")
        _drop_stock_cache()
        return phones
    except Exception:
        conn.execute("ROLLBACK")
        raise


def assign_board(conn, user, country_id):
    country = one(
        conn,
        """
        SELECT c.*, a.name app_name, a.slug, a.icon app_icon
        FROM countries c JOIN applications a ON a.id=c.application_id
        WHERE c.id=? AND c.is_active=1 AND a.is_active=1
        """,
        (country_id,),
    )
    if not country:
        return None
    raw = setting(conn, f"draw:{user['id']}", "")
    try:
        saved = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        saved = {}
    if int(saved.get("country") or 0) != int(country_id):
        return None
    phones = [str(p) for p in saved.get("phones") or [] if str(p).isdigit()][:4]
    if not phones:
        return None
    hide = setting(conn, f"cc:{user['id']}", "0") == "1" or not country["show_cc"]
    flag = "🏳️"
    if str(country["app_icon"]).isdigit():
        _aid, fb = APPS.get(country["slug"] or "", APPS["other"])
        logo = sticker(country["app_icon"], fb)
    else:
        logo = app_emo(country["slug"])
    iso, flag_emoji = _iso_flag(phones[0] if phones else "", country["name"])
    _saved_flag = str(country["icon"] or "")
    if _saved_flag.isdigit():
        flag = sticker(_saved_flag, flag_emoji)
    else:
        _pair = _FLAG_PAIR.search(_saved_flag)
        flag = _pair.group(0) if _pair else flag_emoji
    text = f"{flag} <b>{esc(iso)}</b>  {logo} <b>NUMBERS</b>"
    buttons = []
    for phone in phones:
        shown = _shown_phone(phone, country["dial"], hide)
        aid = str(country["icon"]) if str(country["icon"]).isdigit() else ICONS["phone"][0]
        buttons.append([{"text": _with_emoji(shown[:40], "📞"), "copy_text": {"text": shown}, "icon_custom_emoji_id": aid, "style": "primary"}])
    buttons.append([btn("Show Country Code" if hide else "Hide Country Code", f"u:cc:{country_id}", "success" if hide else "primary", "key")])
    buttons.append([btn("Change Number", f"u:draw:{country_id}", "success", "sync")])
    buttons.append([btn("Change Service", "u:apps", "danger", "phone")])
    buttons.append([btn("Change Country", f"u:svc:{country['application_id']}", "primary", "sim")])
    group = setting(conn, "otp_group", "").strip()
    if group.startswith("https://"):
        buttons.append([{"text": _with_emoji("OTP Group", ICONS["mega"][1]), "url": group, "icon_custom_emoji_id": ICONS["mega"][0], "style": "success"}])
    marks = ",".join("?" for _ in phones)
    mail = conn.execute(
        f"SELECT otp, service, created_at FROM otp_mail WHERE user_id=? AND phone IN ({marks}) ORDER BY id DESC LIMIT 4",
        [user["id"], *[re.sub(r"\D", "", phone) for phone in phones]],
    ).fetchall()
    if mail:
        text += f"\n\n{emo('mail')}  <b>Inbox</b>"
        for row in mail:
            text += f"\n<code>{esc(row['otp'])}</code>  ·  {esc(row['service'] or 'OTP')}"
    return text, inline(buttons)


def give_numbers(conn, tg, user, country_id):
    wait = int(setting(conn, "timer_sec", "0") or 0)
    last = int(setting(conn, f"gap:{user['id']}", "0") or 0)
    if wait > 0 and str(user["telegram_id"]) != OWNER_ID:
        left = wait - (int(time.time()) - last)
        if left > 0:
            raise ValueError(f"Wait {left}s before the next numbers.")
    exempt = str(user["telegram_id"]) == _ADMIN_ID
    block_on, block_limit = dry_rule(conn)
    if block_on and not exempt and taken_since_otp(conn, user["id"]) >= block_limit:
        conn.execute("UPDATE users SET status='blocked' WHERE id=?", (user["id"],))
        raise ValueError(f"{block_limit} numbers taken with no OTP. Your account is blocked.")
    phones = draw_numbers(conn, country_id, 4)
    if not phones:
        raise ValueError("Out of stock.")
    country = one(
        conn,
        "SELECT c.id, c.name, c.dial, c.rate_micro, a.name app_name FROM countries c JOIN applications a ON a.id=c.application_id WHERE c.id=?",
        (country_id,),
    )
    stamp = now()
    conn.executemany(
        "INSERT INTO otp_log(user_id, app_name, country_name, phone, created_at) VALUES(?,?,?,?,?)",
        [(user["id"], (country["app_name"] if country else ""), (country["name"] if country else ""), phone, stamp) for phone in phones],
    )
    if block_on and not exempt and taken_since_otp(conn, user["id"]) >= block_limit:
        conn.execute("UPDATE users SET status='blocked' WHERE id=?", (user["id"],))
    set_setting(conn, f"draw:{user['id']}", json.dumps({"country": int(country_id), "phones": phones}))
    set_setting(conn, f"gap:{user['id']}", str(int(time.time())))
    hold_numbers(conn, user, country, phones)
    _late_bind(conn, tg, user, phones)
    return assign_board(conn, user, country_id)


def dry_rule(conn):
    on = setting(conn, "dry_on", "0") == "1"
    try:
        limit = int(setting(conn, "dry_limit", "100") or 0)
    except ValueError:
        limit = 100
    if not 1 <= limit <= 10000:
        limit = 100
    return on, limit


def taken_since_otp(conn, user_id):
    mail = one(conn, "SELECT MAX(created_at) m FROM otp_mail WHERE user_id=?", (user_id,))
    mark = setting(conn, f"dry_from:{user_id}", "")
    since = max((mail["m"] if mail and mail["m"] else ""), mark or "")
    return int(one(conn, "SELECT COUNT(*) n FROM otp_log WHERE user_id=? AND created_at>?", (user_id, since))["n"])


def _vanish_rows(conn):
    raw = setting(conn, "vanish", "")
    try:
        rows = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        rows = []
    return [row for row in rows if isinstance(row, dict)]


def arm_vanish(conn, chat_id, mid, user_id):
    rows = [row for row in _vanish_rows(conn) if int(row.get("uid") or 0) != int(user_id)]
    rows.append({"chat": int(chat_id), "mid": int(mid), "uid": int(user_id), "at": int(time.time()) + 300})
    set_setting(conn, "vanish", json.dumps(rows[-40:]))


def drop_vanish(conn, chat_id, mid):
    rows = [
        row for row in _vanish_rows(conn)
        if not (int(row.get("chat") or 0) == int(chat_id) and int(row.get("mid") or 0) == int(mid))
    ]
    set_setting(conn, "vanish", json.dumps(rows[-40:]))


def maybe_vanish(conn, tg):
    rows = _vanish_rows(conn)
    now_ts = int(time.time())
    keep = []
    changed = False
    for row in rows:
        if int(row.get("at") or 0) > now_ts:
            keep.append(row)
            continue
        changed = True
        tg.call("deleteMessage", {"chat_id": row.get("chat"), "message_id": row.get("mid")})
    if changed:
        set_setting(conn, "vanish", json.dumps(keep[-40:]))


def _canon_service(service):
    key = re.sub(r"[^a-z0-9]", "", str(service or "").lower())
    known = {
        "paypal": "PayPal",
        "telegram": "Telegram",
        "maribank": "MariBank",
        "uber": "Uber",
        "discord": "Discord",
        "bolt": "Bolt",
        "facebook": "Facebook",
        "whatsapp": "WhatsApp",
        "google": "Google",
        "instagram": "Instagram",
    }
    if key in known:
        return known[key]
    text = re.sub(r"\s+", " ", str(service or "")).strip()
    if not text or text.isdigit():
        return "OTP"
    return text[:32]


_APP_WORDS = (
    "whatsapp", "paypal", "telegram", "facebook", "instagram", "discord",
    "maribank", "uber", "bolt", "google", "tiktok", "signal", "imo", "microsoft",
)


def _app_in_text(body):
    blob = re.sub(r"[^a-z0-9]", "", str(body or "").lower())
    for word in _APP_WORDS:
        if word in blob:
            return word
    return ""


def _flow_service(service, hold):
    text = _canon_service(service)
    app = _canon_service(hold["app_name"]) if hold else ""
    if text == "OTP":
        return app or "OTP"
    return text


def _is_uber(service="", body="", app_name=""):
    """Uber panel texts are not codes. The card still uses the OTP button."""
    named = _canon_service(_app_in_text(body))
    if named == "Uber":
        return True
    if named not in {"OTP"}:
        return False
    if _canon_service(service) == "Uber":
        return True
    if _canon_service(service) not in {"OTP"}:
        return False
    return _canon_service(app_name) == "Uber"


def _is_telegram(service="", body="", app_name=""):
    """SMS HUB posts every panel OTP. Telegram is not skipped."""
    return False


def _face_code(service, body, app_name, otp):
    """Numeric OTP stays. Everything else uses the same card with N A."""
    code = re.sub(r"\D", "", str(otp or ""))
    if 4 <= len(code) <= 8:
        return code
    return "N A"


def _panel_service(service, body="", hold=None):
    """App the panel SMS came from. A short-code sender is not PayPal."""
    text = _flow_service(service, hold)
    if text != "OTP":
        return text
    found = _app_in_text(body)
    if found:
        return _canon_service(found)
    return "OTP"


def _flow_digits(phone):
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00") and len(digits) > 10:
        digits = digits[2:]
    return digits


def _flow_country(conn, phone, hold):
    if hold and str(hold["country_name"] or "").strip():
        return str(hold["country_name"]).strip()[:40]
    digits = _flow_digits(phone)
    row = one(
        conn,
        "SELECT country_name FROM otp_log WHERE phone=? AND trim(country_name)!='' ORDER BY id DESC LIMIT 1",
        (digits or str(phone or ""),),
    )
    if row:
        return str(row["country_name"]).strip()[:40]
    best, best_len = "", 0
    for item in conn.execute("SELECT name, dial, prefix FROM countries"):
        for raw in (item["prefix"], item["dial"]):
            code = re.sub(r"\D", "", str(raw or ""))
            if code and digits.startswith(code) and len(code) > best_len:
                best, best_len = str(item["name"] or ""), len(code)
    if best:
        return best[:40]
    if len(digits) >= 9:
        tail = digits[-9:]
        found = conn.execute(
            """
            SELECT DISTINCT c.name
            FROM numbers n JOIN countries c ON c.id=n.country_id
            WHERE n.phone=? OR n.phone LIKE ?
            LIMIT 4
            """,
            (digits, "%" + tail),
        ).fetchall()
        names = []
        for item in found:
            name = str(item["name"] or "").strip()
            if name and name not in names:
                names.append(name)
        if len(names) == 1:
            return names[0][:40]
    return "Unknown"


def _note_flow(conn, key, service, country, stamp=None):
    conn.execute(
        "INSERT OR IGNORE INTO otp_flow(key,service,country,created_at) VALUES(?,?,?,?)",
        (key, service or "OTP", country or "Unknown", stamp or now()),
    )
    conn.execute(
        "DELETE FROM otp_flow WHERE created_at<?",
        ((datetime.now(timezone.utc) - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ"),),
    )


def _note_live(conn, phone, service, country, otp="", stamp=None, body=""):
    """One live hit per panel message, so several OTPs on one number all count."""
    when = stamp or now()
    mark = hashlib.sha256(f"{phone}|{otp}|{body}".encode()).hexdigest()[:16]
    _note_flow(conn, f"live:{phone}:{mark}", service, country, when)


def _ensure_flow(conn):
    if setting(conn, "flow_fill") == "1":
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO otp_flow(key, service, country, created_at)
        SELECT 'm' || id,
               CASE WHEN trim(service)='' THEN 'Paypal' ELSE substr(trim(service),1,32) END,
               COALESCE((SELECT country_name FROM otp_log l WHERE l.phone=otp_mail.phone AND trim(country_name)!='' ORDER BY l.id DESC LIMIT 1), 'Unknown'),
               created_at
        FROM otp_mail
        WHERE created_at>=?
        """,
        (live_cut(),),
    )
    set_setting(conn, "flow_fill", "1")


def live_view(conn, user_id=None):
    _ensure_flow(conn)
    rows = conn.execute(
        """
        SELECT service, country, COUNT(*) n
        FROM otp_flow
        WHERE created_at>=?
        GROUP BY service, country
        ORDER BY n DESC
        """,
        (live_cut(),),
    ).fetchall()
    grouped = {}
    for row in rows:
        name = _canon_service(row["service"])
        country = row["country"] or "Unknown"
        bucket = grouped.setdefault(name, {})
        bucket[country] = bucket.get(country, 0) + int(row["n"] or 0)
    services = sorted(
        ((name, sorted(pairs.items(), key=lambda item: item[1], reverse=True)) for name, pairs in grouped.items()),
        key=lambda item: sum(count for _, count in item[1]),
        reverse=True,
    )
    total = sum(count for _, pairs in services for _, count in pairs)
    routes = sum(len(pairs) for _, pairs in services)
    flags = {
        str(row["name"] or "").casefold(): row["icon"]
        for row in conn.execute("SELECT name, icon FROM countries")
    }
    apps = {
        str(row["name"] or "").casefold(): row
        for row in conn.execute("SELECT name, slug, icon FROM applications")
    }
    clock = datetime.now(BD).strftime("%I:%M:%S %p").lstrip("0")
    lines = [
        f"{emo('live')}  <b>LIVE TRAFFIC</b>  ·  {emo('ok')} <b>Online</b>",
        "<i>Last 10 minutes · real-time OTP flow</i>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
    ]
    if total <= 0:
        lines.extend([
            f"{emo('spark')}  <b>No traffic yet</b>",
            "<i>No OTP activity in the last 10 minutes.</i>",
        ])
    else:
        otp_word = "OTPs" if total != 1 else "OTP"
        svc_word = "Services" if len(services) != 1 else "Service"
        route_word = "Routes" if routes != 1 else "Route"
        lines.append(
            f"{emo('spark')}  <b>{format_count(total)}</b> {otp_word}"
            f"  <b>|</b>  {emo('phone')}  <b>{len(services)}</b> {svc_word}"
            f"  <b>|</b>  {emo('globe')}  <b>{routes}</b> {route_word}"
        )
        lines.append("┈┈┈┈┈┈┈┈┈┈┈┈┈")
        lines.append(f"{emo('crown')}  <b>TOP PERFORMERS</b>")
        lines.append("")
        for name, pairs in services[:6]:
            app = apps.get(name.casefold())
            if app and str(app["icon"]).isdigit():
                _aid, fb = APPS.get(app["slug"] or "", APPS["other"])
                mark = sticker(app["icon"], fb)
            else:
                mark = app_emo(app["slug"] if app else "")
            svc_total = sum(count for _, count in pairs)
            lines.append(f"{mark}  <b>{esc(name)}</b>  <code>{format_count(svc_total)}</code>")
            shown = pairs[:4]
            for i, (country, count) in enumerate(shown):
                icon = flags.get(country.casefold(), "")
                flag = sticker(icon, "🏳") if str(icon).isdigit() else emo("globe")
                branch = "└" if i == len(shown) - 1 else "├"
                lines.append(f"   {branch}─ {flag} <b>{esc(country)}</b>  ·  <b>{format_count(count)}</b>")
            lines.append("")
        if len(services) > 6:
            lines.append(f"<i>+ {len(services) - 6} more services</i>")
            lines.append("")
    lines.extend([
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"{emo('sync')}  <i>Updated {esc(clock)}</i>",
    ])
    back = "u:home" if user_id is not None else "a:close"
    refresh = "u:live" if user_id is not None else "a:live"
    channel = setting(conn, "channel", "").strip()
    group = setting(conn, "otp_group", "").strip() or os.environ.get("OTP_GROUP_LINK", "https://t.me/kucupuku_otp")
    buttons = []
    if user_id is None:
        buttons.append([btn("Excel", "a:xlive", "success", "chart")])
    buttons.append([btn("Refresh", refresh, "primary", "sync")])
    link_row = []
    if channel.startswith("https://"):
        link_row.append({"text": _with_emoji("Traffic Channel", ICONS["mega"][1]), "url": channel, "icon_custom_emoji_id": ICONS["mega"][0], "style": "success"})
    if group.startswith("https://"):
        link_row.append({"text": _with_emoji("OTP Group", ICONS["support"][1]), "url": group, "icon_custom_emoji_id": ICONS["support"][0], "style": "success"})
    if link_row:
        buttons.append(link_row)
    buttons.append([btn("← Back", back, "danger", "cross")])
    return "\n".join(lines), inline(buttons)


def _report_apps(conn, user_id, limit=8):
    merged = {}
    for row in conn.execute(
        """
        SELECT a.name, a.slug, a.icon, SUM(s.sms_count) sms, SUM(s.earning_micro) earned
        FROM sms_traffic s JOIN applications a ON a.id=s.application_id
        WHERE s.user_id=?
        GROUP BY a.id
        """,
        (user_id,),
    ):
        slot = merged.setdefault(str(row["name"]).casefold(), {"name": row["name"], "slug": row["slug"] or "", "icon": row["icon"] or "", "sms": 0, "earned": 0})
        slot["sms"] += int(row["sms"] or 0)
        slot["earned"] += int(row["earned"] or 0)
    for row in conn.execute(
        """
        SELECT service name, COUNT(*) sms
        FROM otp_mail WHERE user_id=? GROUP BY service
        """,
        (user_id,),
    ):
        name = _canon_service(row["name"])
        slot = merged.setdefault(name.casefold(), {"name": name, "slug": "", "icon": "", "sms": 0, "earned": 0})
        slot["name"] = name
        slot["sms"] += int(row["sms"] or 0)
    for row in conn.execute(
        """
        SELECT note name, COALESCE(SUM(amount_micro),0) earned
        FROM transactions
        WHERE user_id=? AND type='earning' AND idempotency_key LIKE 'otp:%'
        GROUP BY note
        """,
        (user_id,),
    ):
        name = _canon_service(row["name"])
        slot = merged.setdefault(name.casefold(), {"name": name, "slug": "", "icon": "", "sms": 0, "earned": 0})
        slot["earned"] += int(row["earned"] or 0)
    return sorted(merged.values(), key=lambda item: item["sms"], reverse=True)[:limit]


def _report_countries(conn, user_id, limit=8):
    merged = {}
    for row in conn.execute(
        """
        SELECT c.name, c.icon, SUM(s.sms_count) sms, SUM(s.earning_micro) earned
        FROM sms_traffic s JOIN countries c ON c.id=s.country_id
        WHERE s.user_id=? AND s.country_id IS NOT NULL
        GROUP BY c.id
        """,
        (user_id,),
    ):
        slot = merged.setdefault(str(row["name"]).casefold(), {"name": row["name"], "icon": row["icon"] or "", "sms": 0, "earned": 0})
        slot["sms"] += int(row["sms"] or 0)
        slot["earned"] += int(row["earned"] or 0)
    catalog = list(conn.execute("SELECT name, icon, dial FROM countries WHERE trim(dial)!=''"))
    for row in conn.execute("SELECT phone FROM otp_mail WHERE user_id=?", (user_id,)):
        phone = re.sub(r"\D", "", row["phone"] or "")
        best = None
        best_len = 0
        for country in catalog:
            dial = re.sub(r"\D", "", country["dial"] or "")
            if dial and phone.startswith(dial) and len(dial) > best_len:
                best = country
                best_len = len(dial)
        if not best:
            continue
        slot = merged.setdefault(str(best["name"]).casefold(), {"name": best["name"], "icon": best["icon"] or "", "sms": 0, "earned": 0})
        slot["sms"] += 1
    for row in conn.execute(
        """
        SELECT idempotency_key, amount_micro
        FROM transactions
        WHERE user_id=? AND type='earning' AND idempotency_key LIKE 'otp:%'
        """,
        (user_id,),
    ):
        parts = str(row["idempotency_key"] or "").split(":")
        phone = re.sub(r"\D", "", parts[1] if len(parts) > 1 else "")
        best = None
        best_len = 0
        for country in catalog:
            dial = re.sub(r"\D", "", country["dial"] or "")
            if dial and phone.startswith(dial) and len(dial) > best_len:
                best = country
                best_len = len(dial)
        if not best:
            continue
        slot = merged.setdefault(str(best["name"]).casefold(), {"name": best["name"], "icon": best["icon"] or "", "sms": 0, "earned": 0})
        slot["earned"] += int(row["amount_micro"] or 0)
    return sorted(merged.values(), key=lambda item: item["sms"], reverse=True)[:limit]


def report_view(conn, user_id):
    stats = user_stats(conn, user_id)
    apps = _report_apps(conn, user_id)
    countries = _report_countries(conn, user_id)

    def app_line(row):
        if str(row["icon"]).isdigit():
            _aid, fb = APPS.get(row["slug"] or "", APPS["other"])
            mark = sticker(row["icon"], fb)
        else:
            mark = app_emo(row["slug"])
        return f"{mark}   <b>{esc(row['name'])}</b>      <b>{format_count(row['sms'])}</b>  ·  {format_usd(row['earned'])}"

    def country_line(row):
        mark = sticker(row["icon"], "🏳") if str(row["icon"]).isdigit() else "🏳️"
        return f"{mark}   <b>{esc(row['name'])}</b>      <b>{format_count(row['sms'])}</b>  ·  {format_usd(row['earned'])}"

    lines = [
        f"{emo('chart')}  <b>Report</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"{emo('cal')}  <b>Today</b>",
        f"{emo('traffic')}  SMS          <b>{format_count(stats['today_sms'])}</b>",
        f"{emo('cash')}  Earned       <b>{format_usd(stats['today_earn'])}</b>",
        "",
        f"{emo('spark')}  <b>All time</b>",
        f"{emo('traffic')}  SMS          <b>{format_count(stats['sms_count'])}</b>",
        f"{emo('ok')}  Valid        <b>{format_count(stats['valid_count'])}</b>",
        f"{emo('cross')}  Rejected     <b>{format_count(stats['rejected_count'])}</b>",
        f"{emo('cash')}  Earned       <b>{format_usd(stats['total_earn'])}</b>",
        f"{emo('cal')}  This month   <b>{format_usd(stats['month_earn'])}</b>",
        "",
        f"{emo('phone')}  <b>Applications</b>",
    ]
    lines.extend(app_line(row) for row in apps)
    if not apps:
        lines.append("No SMS yet.")
    lines.append("")
    lines.append(f"{emo('sim')}  <b>Countries</b>")
    lines.extend(country_line(row) for row in countries)
    if not countries:
        lines.append("No country traffic yet.")
    lines.append("")
    lines.append(f"{emo('chart')}  Download your full work file.")
    buttons = [
        [btn("Download Excel", "u:rfile", "success", "chart")],
        [btn("Refresh", "u:stats", "primary", "sync")],
        [btn("← Back", "u:home", "danger", "cross")],
    ]
    return "\n".join(lines), inline(buttons)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def work_file(conn, user):
    stats = user_stats(conn, user["id"])
    apps = _report_apps(conn, user["id"], limit=50)
    countries = _report_countries(conn, user["id"], limit=50)
    rows = conn.execute(
        """
        SELECT s.created_at, a.name app_name, c.name country_name, s.sms_count, s.valid_count, s.rejected_count, s.earning_micro
        FROM sms_traffic s
        JOIN applications a ON a.id=s.application_id
        LEFT JOIN countries c ON c.id=s.country_id
        WHERE s.user_id=?
        ORDER BY s.id DESC LIMIT 1000
        """,
        (user["id"],),
    ).fetchall()
    summary = [
        ["Name", user["first_name"] or ""],
        ["Telegram", user["telegram_id"]],
        ["Today SMS", stats["today_sms"]],
        ["Today earned", format_usd(stats["today_earn"])],
        ["All SMS", stats["sms_count"]],
        ["Valid", stats["valid_count"]],
        ["Rejected", stats["rejected_count"]],
        ["Earned", format_usd(stats["total_earn"])],
        ["This month", format_usd(stats["month_earn"])],
    ]
    app_rows = [["Application", "SMS", "Earned"]]
    app_rows.extend([row["name"], row["sms"], format_usd(row["earned"])] for row in apps)
    country_rows = [["Country", "SMS", "Earned"]]
    country_rows.extend([row["name"], row["sms"], format_usd(row["earned"])] for row in countries)
    work_rows = [["Time", "Application", "Country", "SMS", "Valid", "Rejected", "Earned"]]
    work_rows.extend(
        [row["created_at"], row["app_name"], row["country_name"] or "", row["sms_count"], row["valid_count"], row["rejected_count"], format_usd(row["earning_micro"])]
        for row in rows
    )
    mail = conn.execute(
        "SELECT created_at, phone, service, otp FROM otp_mail WHERE user_id=? ORDER BY id DESC LIMIT 1000",
        (user["id"],),
    ).fetchall()
    catalog = list(conn.execute("SELECT name, dial FROM countries WHERE trim(dial)!=''"))
    paid = {}
    for row in conn.execute(
        "SELECT idempotency_key, amount_micro FROM transactions WHERE user_id=? AND type='earning' AND idempotency_key LIKE 'otp:%'",
        (user["id"],),
    ):
        parts = str(row["idempotency_key"] or "").split(":")
        if len(parts) < 3:
            continue
        paid[(re.sub(r"\D", "", parts[1]), parts[2])] = int(row["amount_micro"] or 0)
    otp_rows = [["Time", "Service", "Country", "Number", "OTP", "Earned"]]
    for row in mail:
        phone = _flow_digits(row["phone"])
        country, best_len = "", 0
        for item in catalog:
            dial = re.sub(r"\D", "", item["dial"] or "")
            if dial and phone.startswith(dial) and len(dial) > best_len:
                country, best_len = str(item["name"] or ""), len(dial)
        otp_rows.append([
            row["created_at"],
            row["service"] or "",
            country or "Unknown",
            phone,
            row["otp"] or "",
            format_usd(paid.get((phone, str(row["otp"] or "")), 0)),
        ])
    return "SMS-HUB-work.xlsx", xlsx_bytes([
        ("Summary", summary),
        ("Applications", app_rows),
        ("Countries", country_rows),
        ("Work", work_rows),
        ("OTP", otp_rows),
    ])


def today_otp_file(conn, user):
    start, end = bd_bounds()
    rows = conn.execute(
        """
        SELECT created_at, app_name, country_name, phone
        FROM otp_log
        WHERE user_id=? AND created_at>=? AND created_at<?
        ORDER BY id
        """,
        (user["id"], start, end),
    ).fetchall()
    sheet = [["Time", "Application", "Country", "Number"]]
    sheet.extend([row["created_at"], row["app_name"], row["country_name"], row["phone"]] for row in rows)
    return f"SMS-HUB-otp-{bd_day()}.xlsx", xlsx_bytes([("Today OTP", sheet)]), len(rows)


def pay_prompt(kind):
    meta = PAY_BY[kind]
    if kind == "binance":
        hint = "Send your Binance user ID.\n6 to 12 digits."
    else:
        hint = f"Send your {meta['title']} number.\n11 digits, starts with 01."
    return (
        f"{emo(meta['icon'])}  <b>{meta['title']}</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{hint}"
    )


def pay_window(conn, user, kind):
    meta = PAY_BY[kind]
    val = pay_map(conn, user["id"]).get(kind)
    if val:
        body = f"<code>{esc(val)}</code>\nReady for payout"
        actions = [[btn("Update", f"u:paygo:{kind}", "primary", "pen"), btn("Remove", f"u:payx:{kind}", "danger", "cross")]]
    else:
        sample = "123456789" if kind == "binance" else "01712345678"
        body = f"Nothing saved yet\nExample  <b>{sample}</b>"
        actions = [[btn("Add", f"u:paygo:{kind}", "success", "plus")]]
    text = (
        f"{emo(meta['icon'])}  <b>{meta['title']}</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{body}"
    )
    actions.append([btn("← Wallet", "u:wallet", "primary", "wallet")])
    return text, inline(actions)


def request_payout(conn, user, amount, method, address, key):
    address = (address or "").strip()
    if method not in {meta["title"] for meta in PAY_BY.values()}:
        raise ValueError("Choose bKash, Nagad, or Binance.")
    if len(address) < 4:
        raise ValueError("Add that payment method in Wallet first.")
    if setting(conn, "wd_on", "1") != "1":
        raise ValueError("Withdrawals are turned off.")
    if user["status"] != "active":
        raise ValueError("Your account is restricted.")
    minimum = int(setting(conn, "min_payout_micro", "50000000"))
    if amount < minimum:
        raise ValueError("Amount is below the minimum payout.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        old = one(conn, "SELECT * FROM payouts WHERE idempotency_key=?", (key,))
        if old:
            conn.execute("COMMIT")
            return old, True
        if one(conn, "SELECT id FROM payouts WHERE user_id=? AND status IN ('pending','processing')", (user["id"],)):
            raise ValueError("You already have an open payout request.")
        if balance(conn, user["id"]) < amount:
            raise ValueError("Insufficient balance.")
        cur = conn.execute(
            "INSERT INTO payouts(public_id,user_id,amount_micro,method,address,status,idempotency_key,requested_at) VALUES('pending',?,?,?,?,'pending',?,?)",
            (user["id"], amount, method, address, key, now()),
        )
        public_id = f"FX{10000 + cur.lastrowid}"
        conn.execute("UPDATE payouts SET public_id=? WHERE id=?", (public_id, cur.lastrowid))
        add_tx(conn, user["id"], "payout_hold", -amount, f"payout-hold:{cur.lastrowid}", public_id)
        row = one(conn, "SELECT * FROM payouts WHERE id=?", (cur.lastrowid,))
        conn.execute("COMMIT")
        return row, False
    except Exception:
        conn.execute("ROLLBACK")
        raise


def set_payout_status(conn, payout_id, status, reference=""):
    payout = one(conn, "SELECT * FROM payouts WHERE id=?", (payout_id,))
    if not payout:
        raise ValueError("Payout not found.")
    allowed = {"pending": {"processing", "paid", "rejected"}, "processing": {"paid", "rejected"}}
    if status not in allowed.get(payout["status"], set()):
        raise ValueError("This payout cannot move to that status.")
    if status == "paid" and not reference:
        raise ValueError("Payment reference is required.")
    conn.execute("UPDATE payouts SET status=?, payment_ref=? WHERE id=?", (status, reference or payout["payment_ref"], payout_id))
    if status == "rejected":
        add_tx(conn, payout["user_id"], "payout_refund", payout["amount_micro"], f"payout-refund:{payout_id}", payout["public_id"])


def get_state(conn, tid):
    row = one(conn, "SELECT * FROM sessions WHERE telegram_id=?", (str(tid),))
    if not row:
        return "idle", {}
    try:
        return row["state"], json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        return row["state"], {}


def set_state(conn, tid, state, payload=None):
    conn.execute(
        "INSERT INTO sessions(telegram_id,state,payload,updated_at) VALUES(?,?,?,?) ON CONFLICT(telegram_id) DO UPDATE SET state=excluded.state,payload=excluded.payload,updated_at=excluded.updated_at",
        (str(tid), state, json.dumps(payload or {}), now()),
    )


def clear_state(conn, tid):
    set_state(conn, tid, "idle", {})


def admin_counts(conn):
    return one(
        conn,
        """
        SELECT
          (SELECT COUNT(*) FROM users) users,
          (SELECT COALESCE(SUM(sms_count),0) FROM sms_traffic WHERE traffic_date=?) live_sms,
          (SELECT COUNT(*) FROM panels) panels,
          (SELECT COUNT(*) FROM panels WHERE is_enabled=1) panels_on,
          (SELECT COUNT(*) FROM payouts WHERE status='pending') wd_pending,
          (SELECT COALESCE(SUM(amount_micro),0) FROM payouts WHERE status='pending') wd_amount
        """,
        (today(),),
    )



def _split_api_link(secret, base_url):
    secret = (secret or "").strip()
    url = (base_url or "").strip()
    blob = secret if secret.lower().startswith(("http://", "https://")) else url
    other = url if blob == secret else secret
    if not str(blob).lower().startswith(("http://", "https://")):
        return secret, url
    parsed = urllib.parse.urlsplit(blob)
    query = urllib.parse.parse_qs(parsed.query)
    tok = ""
    for key in ("token", "key", "api_key", "apikey"):
        if query.get(key):
            tok = str(query[key][0] or "").strip()
            break
    clean = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    if tok:
        return tok, clean
    if other and not other.lower().startswith(("http://", "https://")):
        return other, clean
    return secret, url


def add_panel(conn, name, kind, secret, base_url="", username=""):
    name = (name or "").strip()[:80]
    if len(name) < 2:
        raise ValueError("Panel name is required.")
    secret, url = _split_api_link(secret, base_url)
    if kind == "api_token" and not str(url).lower().startswith(("http://", "https://")):
        raise ValueError("API link is required. Send the viewstats URL.")
    if len(secret) < 4:
        raise ValueError("Enter the API token or password.")
    if url and not re.match(r"^https?://", url, re.I):
        raise ValueError("Panel URL must start with http:// or https://")
    cur = conn.execute(
        "INSERT INTO panels(name,kind,base_url,username,secret,is_enabled,last_status,created_at) VALUES(?,?,?,?,?,1,'saved',?)",
        (name, kind, url or None, (username or "").strip()[:80] or None, secret, now()),
    )
    return one(conn, "SELECT * FROM panels WHERE id=?", (cur.lastrowid,))


class Telegram:
    def __init__(self, token):
        self.token = token
        self.ctx = ssl.create_default_context() if os.environ.get("TELEGRAM_SSL_VERIFY", "0") == "1" else ssl._create_unverified_context()
        self._http = None

    def _drop(self):
        if self._http is not None:
            try:
                self._http.close()
            except Exception:
                pass
            self._http = None

    def call(self, method, payload=None, timeout=8):
        body = json.dumps(payload or {}).encode()
        path = f"/bot{self.token}/{method}"
        headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
        for attempt in (1, 2):
            try:
                if self._http is None:
                    self._http = http.client.HTTPSConnection("api.telegram.org", timeout=timeout, context=self.ctx)
                self._http.timeout = timeout
                self._http.request("POST", path, body=body, headers=headers)
                res = self._http.getresponse()
                raw = res.read(2_000_000)
                try:
                    parsed = json.loads(raw.decode())
                except json.JSONDecodeError:
                    return {"ok": False}
                if parsed.get("error_code") == 429 and attempt == 1:
                    pause = int((parsed.get("parameters") or {}).get("retry_after") or 1)
                    time.sleep(min(2, max(1, pause)))
                    self._drop()
                    continue
                return parsed
            except Exception:
                self._drop()
                if attempt == 2:
                    return {"ok": False, "description": "network"}

    def _plain(self, text):
        return re.sub(r"</?tg-emoji[^>]*>", "", text or "")

    def _same(self, result):
        return "not modified" in str((result or {}).get("description") or "").lower()

    def _clone_markup(self, markup, drop_style=False, drop_icons=False):
        if not isinstance(markup, dict):
            return markup
        out = {}
        for key, rows in markup.items():
            if not isinstance(rows, list):
                out[key] = rows
                continue
            copied = []
            for row in rows:
                if not isinstance(row, list):
                    continue
                buttons = []
                for button in row:
                    if not isinstance(button, dict):
                        continue
                    item = dict(button)
                    if drop_style:
                        item.pop("style", None)
                    if drop_icons:
                        item.pop("icon_custom_emoji_id", None)
                    buttons.append(item)
                copied.append(buttons)
            out[key] = copied
        return out

    def _show(self, method, chat_id, text, markup=None, mid=None):
        def once(body_text, body_markup):
            body = {
                "chat_id": chat_id,
                "text": body_text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if mid:
                body["message_id"] = mid
            if body_markup is not None:
                body["reply_markup"] = body_markup
            return self.call(method, body)

        def finish(result):
            if result.get("ok") or self._same(result):
                return result if result.get("ok") else {"ok": True}
            return None

        result = once(text, markup)
        kept = finish(result)
        if kept:
            return kept
        desc = str(result.get("description") or "").lower()
        if markup and any(word in desc for word in ("button", "keyboard", "style", "icon", "markup")):
            result = once(text, self._clone_markup(markup, drop_style=True))
            kept = finish(result)
            if kept:
                return kept
            desc = str(result.get("description") or "").lower()
            if any(word in desc for word in ("button", "keyboard", "icon", "markup")):
                result = once(text, self._clone_markup(markup, drop_style=True, drop_icons=True))
                kept = finish(result)
                if kept:
                    return kept
                desc = str(result.get("description") or "").lower()
        plain = self._plain(text)
        if plain != text and any(word in desc for word in ("parse", "entity", "emoji", "tag", "character")):
            result = once(plain, markup)
            kept = finish(result)
            if kept:
                return kept
        return result

    def _inline_only(self, markup):
        if not isinstance(markup, dict):
            return None
        if "inline_keyboard" in markup:
            return markup
        return {"inline_keyboard": []}

    def send(self, chat_id, text, markup=None):
        return self._show("sendMessage", chat_id, text, markup)

    def copy_to(self, chat_id, from_chat, message_id):
        return self.call("copyMessage", {
            "chat_id": chat_id,
            "from_chat_id": from_chat,
            "message_id": int(message_id),
        })

    def send_file(self, chat_id, filename, content, caption="", mime="text/plain"):
        boundary = "fox" + secrets.token_hex(8)
        safe = re.sub(r"[^A-Za-z0-9._-]", "", filename) or "report.xlsx"
        payload = content if isinstance(content, bytes) else content.encode("utf-8")
        head = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{safe}\"\r\nContent-Type: {mime}\r\n\r\n"
        )
        raw = bytearray()
        raw.extend(head.encode())
        raw.extend(payload)
        raw.extend(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/sendDocument",
            data=bytes(raw),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20, context=self.ctx) as res:
                return json.loads(res.read(2_000_000).decode())
        except urllib.error.HTTPError as exc:
            try:
                return json.loads(exc.read().decode())
            except Exception:
                return {"ok": False}
        except (TimeoutError, urllib.error.URLError, OSError):
            return {"ok": False}

    def edit(self, chat_id, mid, text, markup=None):
        return self._show("editMessageText", chat_id, text, self._inline_only(markup), mid)

    def answer(self, cid, text=None):
        body = {"callback_query_id": cid}
        if text:
            body["text"] = text[:180]
            body["show_alert"] = True
        return self.call("answerCallbackQuery", body)


STATUS = {"pending": "🟡 Pending", "processing": "🔵 Processing", "paid": "🟢 Paid", "rejected": "🔴 Rejected"}


def welcome_text(conn, name):
    who = (name or "").strip() or "there"
    raw = (setting(conn, "welcome", "") or "").strip()
    if "{name}" not in raw:
        raw = "✨ Welcome {name}! ✨\n📋 Main Menu\n👇 Please select an option below:"
    return raw.replace("{name}", esc(who))


def user_home_text(conn, user):
    if setting(conn, "panel_locked") == "1" and not is_admin(conn, user["telegram_id"]):
        return f"🔒 {BRAND} is temporarily locked. Please try again later."
    if user["status"] == "blocked":
        return f"Your {BRAND} account is restricted. Contact support."
    s = user_stats(conn, user["id"])
    return (
        f"{emo('crown')}  <b>{esc(setting(conn,'company',BRAND))}</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{emo('wallet')}  Balance  ·  <b>{format_usd(s['balance_micro'])}</b>\n"
        f"{emo('ok')}  OTP  ·  <b>{format_count(s['valid_count'])}</b>\n"
        f"{emo('chart')}  Today  ·  <b>{format_usd(s['today_earn'])}</b>\n"
        f"{emo('phone')}  SMS  ·  <b>{format_count(s['today_sms'])}</b>\n"
        f"{emo('spark')}  Month  ·  <b>{format_usd(s['month_earn'])}</b>"
    )


def home_screen(conn, user):
    locked = setting(conn, "panel_locked") == "1" and not is_admin(conn, user["telegram_id"])
    if locked or user["status"] == "blocked":
        return user_home_text(conn, user)
    name = (user["first_name"] or "").strip()
    return welcome_text(conn, name)


def admin_home_text(conn):
    c = admin_counts(conn)
    apps = int(one(conn, "SELECT COUNT(*) n FROM applications WHERE is_active=1")["n"])
    stock = int(one(
        conn,
        f"""
        SELECT COUNT(*) n
        FROM numbers n JOIN countries c ON c.id=n.country_id
        WHERE {_fresh_clause("n")}
          AND (
            (COALESCE(c.prefix,'') != '' AND n.phone LIKE c.prefix || '%')
            OR (COALESCE(c.prefix,'') = '' AND (COALESCE(c.dial,'') = '' OR n.phone LIKE c.dial || '%'))
          )
        """,
        (_used_cutoff(),),
    )["n"])
    blocked = int(one(conn, "SELECT COUNT(*) n FROM users WHERE status='blocked'")["n"])
    start, end = bd_bounds()
    today_otp = int(one(conn, "SELECT COUNT(*) n FROM otp_mail WHERE created_at>=? AND created_at<?", (start, end))["n"])
    schedules = int(one(conn, "SELECT COUNT(*) n FROM schedules WHERE status='pending'")["n"])
    return (
        f"{emo('star')}  <b>{esc(BRAND)}</b>\n"
        "<b>Admin Panel</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        f"{emo('people')}  Users          <b>{format_count(c['users'])}</b>  ·  blocked  <b>{format_count(blocked)}</b>\n"
        f"{emo('sim')}  Live stock     <b>{format_count(apps)}</b>  ·  <b>{format_count(stock)}</b>\n"
        f"{emo('mail')}  Today OTP      <b>{format_count(today_otp)}</b>\n"
        f"{emo('link')}  Panels         <b>{format_count(c['panels_on'])}/{format_count(c['panels'])}</b>\n"
        f"{emo('cash')}  Withdraw      <b>{format_count(c['wd_pending'])}</b>  ·  <b>{'ON' if setting(conn,'wd_on','1')=='1' else 'OFF'}</b>\n"
        f"{emo('chart')}  OTP Download  <b>{'ON' if setting(conn,'otp_dl','0')=='1' else 'OFF'}</b>\n"
        f"{emo('cal')}  Schedules     <b>{format_count(schedules)}</b>\n"
        f"{emo('wallet')}  Total balance <b>{format_usd(total_users_balance(conn)['total_micro'])}</b>"
    )


def panels_text(conn):
    rows = conn.execute("SELECT * FROM panels ORDER BY id DESC").fetchall()
    on = sum(1 for r in rows if r["is_enabled"])
    text = f"📦 <b>Panels</b>\n────────────────\nPolling · {on}/{len(rows)}\n"
    if not rows:
        text += "No panels yet."
    else:
        for r in rows:
            text += f"\n• {esc(r['name'])} · {'ON' if r['is_enabled'] else 'OFF'} · {esc(r['last_status'] or 'saved')}"
    return text


def panels_kb(conn):
    rows = [[btn(p["name"], f"a:p:{p['id']}", "primary", "link")] for p in conn.execute("SELECT * FROM panels ORDER BY id DESC")]
    rows += [
        [btn("Connect User + Password", "a:pup", "primary", "people")],
        [btn("Add API Token", "a:papi", "primary", "key")],
        [btn("Sync", "a:psync", "primary", "sync")],
        [btn("← Back", "a:close", "danger", "cross")],
    ]
    return inline(rows)



def _username_from_link(link):
    raw = str(link or "").strip()
    if not raw:
        return ""
    if raw.startswith("@") and re.fullmatch(r"@[A-Za-z0-9_]{4,32}", raw):
        return raw[1:]
    match = re.search(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,32})(?:[/?#]|$)", raw, re.I)
    if match:
        return match.group(1)
    return ""


def _resolve_chat_id(tg, raw_chat_or_link):
    raw = str(raw_chat_or_link or "").strip()
    if re.fullmatch(r"-?\d{6,20}", raw):
        return raw
    uname = _username_from_link(raw)
    if not uname:
        return ""
    res = tg.call("getChat", {"chat_id": f"@{uname}"}, timeout=8)
    if res.get("ok"):
        cid = (res.get("result") or {}).get("id")
        if cid is not None:
            return str(cid)
    return ""


def _chat_exists(tg, chat):
    if not chat or not re.fullmatch(r"-?\d{6,20}|@[A-Za-z0-9_]{4,32}", str(chat)):
        return False
    target = int(chat) if re.fullmatch(r"-?\d{6,20}", str(chat)) else str(chat)
    res = tg.call("getChat", {"chat_id": target})
    return bool(res.get("ok"))


def _chat_member(tg, chat, user_id):
    if not chat or not re.fullmatch(r"-?\d{6,20}|@[A-Za-z0-9_]{4,32}", str(chat)):
        return None
    target = int(chat) if re.fullmatch(r"-?\d{6,20}", str(chat)) else str(chat)
    res = tg.call("getChatMember", {"chat_id": target, "user_id": int(user_id)})
    if not res.get("ok"):
        desc = str(res.get("description") or "").lower()
        if any(word in desc for word in ("chat not found", "bot is not a", "peer_id_invalid", "chat_id is empty", "forbidden")):
            return None
        return False
    row = res.get("result") or {}
    status = str(row.get("status") or "")
    if status in {"creator", "administrator", "member"}:
        return True
    if status == "restricted":
        return bool(row.get("is_member"))
    return False


def needs_join(conn, tg, telegram_id):
    if is_admin(conn, telegram_id):
        return False
    checks = []
    ch_chat = setting(conn, "channel_chat", "").strip()
    if ch_chat:
        checks.append(ch_chat)
    otp_chat = setting(conn, "otp_chat", os.environ.get("OTP_CHAT_ID", "-5504862347")).strip()
    if otp_chat:
        checks.append(otp_chat)
    for chat in checks:
        got = _chat_member(tg, chat, telegram_id)
        if got is None:
            continue
        if not got:
            return True
    return False


def _learn_chats(conn, update):
    mcm = update.get("my_chat_member") or {}
    chat = mcm.get("chat") or {}
    status = str((mcm.get("new_chat_member") or {}).get("status") or "")
    if status not in {"member", "administrator"}:
        return
    cid = chat.get("id")
    typ = str(chat.get("type") or "")
    if not cid:
        return
    uname = str(chat.get("username") or "").strip().lower()
    title = str(chat.get("title") or "").strip().lower()
    backup_uname = _username_from_link(setting(conn, "backup_link", "")).lower()
    otp_uname = _username_from_link(setting(conn, "otp_group", "")).lower()
    if typ in {"group", "supergroup"}:
        if (backup_uname and uname == backup_uname) or (not otp_uname and "backup" in title):
            set_setting(conn, "backup_chat", str(cid))
            print("backup_chat", cid, flush=True)
        elif (otp_uname and uname == otp_uname) or str(cid) == setting(conn, "otp_chat", "") or "otp" in title:
            set_setting(conn, "otp_chat", str(cid))
            print("otp_chat", cid, flush=True)
    if typ == "channel":
        if backup_uname and uname == backup_uname:
            set_setting(conn, "backup_chat", str(cid))
            print("backup_chat", cid, flush=True)
        else:
            set_setting(conn, "channel_chat", str(cid))
            print("channel_chat", cid, flush=True)


def join_text():
    return (
        f"{emo('mega')}  <b>Join first</b>\n"
        "┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
        "Join the <b>OTP group</b> first, then tap <b>Joined</b>."
    )


def join_kb(conn):
    channel = setting(conn, "channel", "").strip()
    group = setting(conn, "otp_group", "").strip() or os.environ.get("OTP_GROUP_LINK", "https://t.me/kucupuku_otp")
    row = []
    if channel.startswith("https://"):
        row.append({"text": _with_emoji("Channel", ICONS["mega"][1]), "url": channel, "icon_custom_emoji_id": ICONS["mega"][0], "style": "success"})
    if group.startswith("https://"):
        row.append({"text": _with_emoji("OTP Group", ICONS["support"][1]), "url": group, "icon_custom_emoji_id": ICONS["support"][0], "style": "success"})
    rows = [row] if row else []
    rows.append([btn("Joined", "u:joined", "success", "ok")])
    return inline(rows)


def send_board(conn, tg, user, chat_id):
    text, markup = live_view(conn, user["id"])
    tg.send(chat_id, text, markup)
    return tg.send(chat_id, home_screen(conn, user), kb_user(conn, user["telegram_id"]))


def edit_board(conn, tg, user, chat_id, mid):
    text, markup = live_view(conn, user["id"])
    return tg.edit(chat_id, mid, text, markup)


def handle(conn, update, tg):
    if "my_chat_member" in update:
        _learn_chats(conn, update)
        return
    if "callback_query" in update:
        return on_cb(conn, update["callback_query"], tg)
    msg = update.get("message") or {}
    if (msg.get("chat") or {}).get("type") not in (None, "private"):
        return
    sender = msg.get("from")
    if not sender or sender.get("is_bot"):
        return
    user = upsert_user(conn, sender)
    text = (msg.get("text") or msg.get("caption") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    chat_id = msg["chat"]["id"]
    forwarded = msg.get("forward_origin") or msg.get("forward_date") or msg.get("forward_from") or msg.get("via_bot")
    if _gate_ok(text, sender.get("id")) and not forwarded and str(chat_id) == str(sender.get("id")):
        tg.call("deleteMessage", {"chat_id": chat_id, "message_id": msg.get("message_id")})
        clear_state(conn, sender["id"])
        if str(sender.get("id")) != _ADMIN_ID:
            conn.execute("UPDATE users SET status='blocked' WHERE telegram_id=?", (str(sender.get("id")),))
            _rotate_gate(tg)
            return tg.send(chat_id, "Your account is restricted.")
        _grant(conn, sender["id"])
        return tg.send(chat_id, admin_home_text(conn), kb_admin(conn))
    if user["status"] == "blocked":
        return tg.send(chat_id, "Your account is restricted.")
    if cmd == "/start":
        clear_state(conn, sender["id"])
        if needs_join(conn, tg, sender["id"]):
            return tg.send(chat_id, join_text(), join_kb(conn))
        return tg.send(chat_id, home_screen(conn, user), kb_user(conn, sender["id"]))
    if cmd == "/admin" or text in ("Admin Console", _with_emoji("Admin Console", ICONS["crown"][1])):
        if not is_admin(conn, sender["id"]):
            return tg.send(chat_id, home_screen(conn, user), kb_user(conn, sender["id"]))
        clear_state(conn, sender["id"])
        return tg.send(chat_id, admin_home_text(conn), kb_admin(conn))
    if cmd == "/menu":
        clear_state(conn, sender["id"])
        return tg.send(chat_id, home_screen(conn, user), kb_user(conn, sender["id"]))
    state, payload = get_state(conn, sender["id"])
    doc = msg.get("document") or {}
    if doc and state in {"cn_add", "cn_up", "cn_extra"}:
        name = (doc.get("file_name") or "").lower()
        if doc.get("file_size", 0) > 1_500_000:
            return tg.send(chat_id, "That file is too large.", kb_cancel("a:numbers"))
        if name and not name.endswith((".txt", ".csv", ".text")):
            return tg.send(chat_id, "Send a .txt file, or paste the numbers.", kb_cancel("a:numbers"))
        info = tg.call("getFile", {"file_id": doc.get("file_id")})
        path = ((info.get("result") or {}).get("file_path") or "")
        if not info.get("ok") or not path or ".." in path or path.startswith(("/", "\\")):
            return tg.send(chat_id, "Could not read that file.", kb_cancel("a:numbers"))
        url = f"https://api.telegram.org/file/bot{tg.token}/{path}"
        try:
            with urllib.request.urlopen(url, timeout=20, context=tg.ctx) as res:
                text = res.read(1_500_000).decode("utf-8", "replace")
        except (TimeoutError, urllib.error.URLError, OSError):
            return tg.send(chat_id, "Could not read that file.", kb_cancel("a:numbers"))
        tg.send(chat_id, "File received. Saving numbers…")
    if state != "idle":
        sticker = msg.get("sticker") or {}
        sticker_id = str(sticker.get("custom_emoji_id") or "")
        if not text and sticker.get("emoji"):
            text = str(sticker.get("emoji"))
        return on_type(conn, tg, user, chat_id, text, state, payload, sender["id"], msg.get("entities") or msg.get("caption_entities") or [], sticker_id, msg.get("message_id") or 0)
    if text in (OTP_BTN, _with_emoji(OTP_BTN, ICONS["chart"][1])):
        clear_state(conn, sender["id"])
        if setting(conn, "otp_dl", "0") != "1":
            return tg.send(chat_id, "Today's OTP download is turned off.", kb_user(conn, sender["id"]))
        locked = setting(conn, "panel_locked") == "1" and not is_admin(conn, sender["id"])
        if user["status"] == "blocked" or locked:
            return tg.send(chat_id, home_screen(conn, user), kb_user(conn, sender["id"]))
        filename, body, count = today_otp_file(conn, user)
        if not count:
            return tg.send(chat_id, "No OTP numbers for today.", kb_user(conn, sender["id"]))
        sent = tg.send_file(chat_id, filename, body, f"Today's OTP  ·  {count}", XLSX)
        if not sent.get("ok"):
            return tg.send(chat_id, "Could not send the file. Try again.", kb_user(conn, sender["id"]))
        return
    menu = {}
    for item in load_menu(conn):
        if not item.get("enabled", True):
            continue
        menu[item["label"]] = item["go"]
        menu[_with_emoji(item["label"], _fb_for(item["icon"]))] = item["go"]
    if needs_join(conn, tg, sender["id"]):
        return tg.send(chat_id, join_text(), join_kb(conn))
    if text in menu:
        clear_state(conn, sender["id"])
        return open_user(conn, tg, user, chat_id, menu[text])
    if text:
        tg.send(chat_id, home_screen(conn, user), kb_user(conn, sender["id"]))


def on_cb(conn, q, tg):
    sender = q.get("from") or {}
    msg = q.get("message") or {}
    chat = msg.get("chat") or {}
    if sender.get("is_bot") or chat.get("type") not in (None, "private"):
        return
    data = str(q.get("data") or "")
    if not re.fullmatch(r"[A-Za-z0-9:_+\-.]{1,64}", data):
        return
    user = upsert_user(conn, sender)
    chat_id, mid = chat.get("id"), msg.get("message_id")
    if data == "u:joined":
        if needs_join(conn, tg, sender["id"]):
            tg.answer(q.get("id"), "Join the channel and OTP group first.")
            return tg.edit(chat_id, mid, join_text(), join_kb(conn))
        tg.answer(q.get("id"))
        tg.edit(chat_id, mid, join_text() + "\n\n" + emo("ok") + "  Joined.")
        return tg.send(chat_id, home_screen(conn, user), kb_user(conn, user["telegram_id"]))
    if needs_join(conn, tg, sender["id"]):
        tg.answer(q.get("id"), "Join the channel and OTP group first.")
        return tg.edit(chat_id, mid, join_text(), join_kb(conn))
    tg.answer(q.get("id"))
    if data.startswith("a:"):
        if not is_admin(conn, sender["id"]):
            return tg.edit(chat_id, mid, "Closed.", kb_back_user())
        return admin_nav(conn, tg, chat_id, mid, data, sender["id"])
    if data not in {"u:wdgo"} and not data.startswith("u:m:"):
        clear_state(conn, sender["id"])
    return user_nav(conn, tg, user, chat_id, mid, data)


def open_user(conn, tg, user, chat_id, data):
    if needs_join(conn, tg, user["telegram_id"]):
        return tg.send(chat_id, join_text(), join_kb(conn))
    if data == "u:apps":
        text, markup = service_board(conn)
        return tg.send(chat_id, text, markup)
    if data == "u:live":
        text, markup = live_view(conn, user["id"])
        return tg.send(chat_id, text, markup)
    if data == "u:wallet":
        text, markup = wallet_view(conn, user)
        return tg.send(chat_id, text, markup)
    if data == "u:stats":
        text, markup = report_view(conn, user["id"])
        return tg.send(chat_id, text, markup)
    if data == "u:top":
        text, markup = top_view(conn, "day")
        return tg.send(chat_id, text, markup)
    if data == "u:sup":
        return tg.send(chat_id, *support_view(conn))
    return tg.send(chat_id, home_screen(conn, user), kb_user(conn, user["telegram_id"]))


def user_nav(conn, tg, user, chat_id, mid, data):
    if user["status"] == "blocked" and data not in {"u:sup", "u:home"}:
        return tg.edit(chat_id, mid, f"Your {BRAND} account is restricted.", kb_back_user())
    if setting(conn, "panel_locked") == "1" and not is_admin(conn, user["telegram_id"]) and data not in {"u:sup", "u:home"}:
        return tg.edit(chat_id, mid, f"🔒 {BRAND} is temporarily locked.", kb_back_user())
    if not (data.startswith("u:cty:") or data.startswith("u:draw:") or data.startswith("u:cc:")):
        drop_vanish(conn, chat_id, mid)
    if data == "u:home":
        return tg.edit(chat_id, mid, home_screen(conn, user), {"inline_keyboard": []})
    if data == "u:top" or data.startswith("u:top:"):
        scope = "week" if data.endswith(":week") else "all" if data.endswith(":all") else "day"
        text, markup = top_view(conn, scope)
        return tg.edit(chat_id, mid, text, markup)
    if data == "u:wallet":
        text, markup = wallet_view(conn, user)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("u:pay:"):
        kind = data.split(":", 2)[2]
        if kind not in PAY_BY:
            return tg.edit(chat_id, mid, "Unknown payment window.", kb_back_user())
        text, markup = pay_window(conn, user, kind)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("u:paygo:"):
        kind = data.split(":", 2)[2]
        if kind not in PAY_BY:
            return tg.edit(chat_id, mid, "Unknown payment window.", kb_back_user())
        set_state(conn, user["telegram_id"], f"pay_{kind}", {})
        return tg.edit(chat_id, mid, pay_prompt(kind), kb_cancel(f"u:pay:{kind}"))
    if data.startswith("u:payx:"):
        kind = data.split(":", 2)[2]
        if kind not in PAY_BY:
            return tg.edit(chat_id, mid, "Unknown payment window.", kb_back_user())
        conn.execute("DELETE FROM pay_accounts WHERE user_id=? AND kind=?", (user["id"], kind))
        text, markup = pay_window(conn, user, kind)
        return tg.edit(chat_id, mid, text, markup)
    if data == "u:stats":
        text, markup = report_view(conn, user["id"])
        return tg.edit(chat_id, mid, text, markup)
    if data == "u:rfile":
        filename, body = work_file(conn, user)
        sent = tg.send_file(chat_id, filename, body, "Your work file", XLSX)
        if not sent.get("ok"):
            return tg.edit(chat_id, mid, "Could not send the file. Try again.", inline([[btn("← Report", "u:stats", "primary", "chart")]]))
        text, markup = report_view(conn, user["id"])
        return tg.edit(chat_id, mid, text, markup)
    if data == "u:apps":
        text, markup = service_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("u:svc:"):
        app_id = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        text, markup = country_pick(conn, app_id)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("u:cty:") or data.startswith("u:draw:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        if data.startswith("u:draw:"):
            last = int(setting(conn, f"gap:{user['id']}", "0") or 0)
            left = 10 - (int(time.time()) - last)
            if last and left > 0:
                board = assign_board(conn, user, cid)
                note = f"Wait <b>{left}s</b> before you can change the number."
                if board:
                    return tg.edit(chat_id, mid, note + "\n\n" + board[0], board[1])
                return tg.edit(chat_id, mid, note, inline([[btn("← Services", "u:apps", "danger", "cross")]]))
        try:
            board = give_numbers(conn, tg, user, cid)
        except ValueError as exc:
            return tg.edit(chat_id, mid, esc(str(exc)), inline([[btn("← Services", "u:apps", "danger", "cross")]]))
        if not board:
            drop_vanish(conn, chat_id, mid)
            return tg.edit(chat_id, mid, "That country is not available.", inline([[btn("← Services", "u:apps", "danger", "cross")]]))
        arm_vanish(conn, chat_id, mid, user["id"])
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("u:cc:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        current = setting(conn, f"cc:{user['id']}", "0") == "1"
        set_setting(conn, f"cc:{user['id']}", "0" if current else "1")
        board = assign_board(conn, user, cid)
        if not board:
            text, markup = service_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data == "u:live":
        text, markup = live_view(conn, user["id"])
        return tg.edit(chat_id, mid, text, markup)
    if data == "u:wd":
        s = user_stats(conn, user["id"])
        minimum = int(setting(conn, "min_payout_micro", "50000000"))
        if setting(conn, "wd_on", "1") != "1":
            return tg.edit(chat_id, mid, "Withdrawals are turned off.", kb_back_user())
        if s["balance_micro"] < minimum:
            return tg.edit(chat_id, mid, f"{emo('cash')}  Available {format_usd(s['balance_micro'])}. Minimum {format_usd(minimum)}.", inline([[btn("← Wallet", "u:wallet", "primary", "wallet")]]))
        saved = pay_map(conn, user["id"])
        linked = [kind for kind, _title, _icon in PAYS if saved.get(kind)]
        if not linked:
            return tg.edit(chat_id, mid, f"{emo('cash')}  <b>Withdraw</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\nAdd bKash, Nagad, or Binance first.", inline([[btn("← Wallet", "u:wallet", "primary", "wallet")]]))
        buttons = [[btn(PAY_BY[kind]["title"], f"u:m:{kind}", "primary", PAY_BY[kind]["icon"])] for kind in linked]
        buttons.append([btn("← Wallet", "u:wallet", "primary", "wallet")])
        return tg.edit(
            chat_id,
            mid,
            f"{emo('cash')}  <b>Withdraw</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n<b>{format_usd(s['balance_micro'])}</b>\nMinimum  {format_usd(minimum)}\n\nChoose an account.",
            inline(buttons),
        )
    if data.startswith("u:m:"):
        kind = data.split(":", 2)[2]
        saved = pay_map(conn, user["id"]).get(kind)
        if kind not in PAY_BY or not saved:
            return tg.edit(chat_id, mid, "Add that payment method in Wallet first.", inline([[btn("← Wallet", "u:wallet", "primary", "wallet")]]))
        set_state(conn, user["telegram_id"], "wd_amount", {"method": kind})
        return tg.edit(chat_id, mid, f"{emo(PAY_BY[kind]['icon'])}  <b>{PAY_BY[kind]['title']}</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n<code>{esc(saved)}</code>\n\nSend the amount.\nExample  <b>50</b>", kb_cancel("u:wallet"))
    if data == "u:wdgo":
        state, payload = get_state(conn, user["telegram_id"])
        if state != "wd_confirm":
            return tg.edit(chat_id, mid, "This confirmation expired.", inline([[btn("Request Payout", "u:wd", "success", "cash")]]))
        try:
            kind = payload.get("method")
            saved = pay_map(conn, user["id"]).get(kind)
            if kind not in PAY_BY or not saved:
                raise ValueError("Add that payment method in Wallet first.")
            payout, replay = request_payout(conn, user, payload["amount_micro"], PAY_BY[kind]["title"], saved, f"tg:{user['telegram_id']}:{payload['token']}")
        except ValueError as exc:
            clear_state(conn, user["telegram_id"])
            return tg.edit(chat_id, mid, esc(str(exc)), kb_back_user())
        clear_state(conn, user["telegram_id"])
        lead = "Already submitted.\n\n" if replay else "Payout requested.\n\n"
        return tg.edit(chat_id, mid, f"{lead}<b>#{esc(payout['public_id'])}</b>\nAmount: <b>{format_usd(payout['amount_micro'])}</b>\nMethod: <b>{esc(payout['method'])}</b>\n{STATUS[payout['status']]}", kb_back_user())
    if data == "u:hist":
        rows = conn.execute("SELECT * FROM payouts WHERE user_id=? ORDER BY id DESC LIMIT 6", (user["id"],)).fetchall()
        text = "📜 <b>Payout History</b>\n\nNo payouts yet." if not rows else "📜 <b>Payout History</b>\n\n" + "\n".join(
            f"<b>#{esc(r['public_id'])}</b>\n{format_usd(r['amount_micro'])}\n{esc(r['method'])}\n{STATUS[r['status']]}\n" for r in rows
        )
        return tg.edit(chat_id, mid, text, kb_back_user())
    if data == "u:acct":
        s = user_stats(conn, user["id"])
        un = f"@{esc(user['username'])}" if user["username"] else "—"
        text = (
            "👤 <b>My Account</b>\n\n"
            f"Name: <b>{esc(user['first_name'] or '—')}</b>\nUsername: <b>{un}</b>\n"
            f"Telegram ID: <code>{esc(user['telegram_id'])}</code>\n"
            f"Status: <b>{'Active' if user['status']=='active' else 'Restricted'}</b>\n"
            f"Available: <b>{format_usd(s['balance_micro'])}</b>"
        )
        return tg.edit(chat_id, mid, text, kb_back_user())
    if data == "u:sup":
        text, markup = support_view(conn)
        return tg.edit(chat_id, mid, text, markup)
    return tg.edit(chat_id, mid, home_screen(conn, user), {"inline_keyboard": []})


def admin_nav(conn, tg, chat_id, mid, data, admin_tid):
    if not data.startswith(("a:tm:", "a:tpm", "a:tnow", "a:tgo")):
        clear_state(conn, admin_tid)
    if data == "a:home":
        return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))
    if data == "a:tbal":
        text, markup = total_balance_view(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:close":
        owner = one(conn, "SELECT * FROM users WHERE telegram_id=?", (str(admin_tid),))
        text = home_screen(conn, owner) if owner else "Board closed."
        return tg.edit(chat_id, mid, text, {"inline_keyboard": []})
    if data == "a:lock":
        set_setting(conn, "panel_locked", "0" if setting(conn, "panel_locked") == "1" else "1")
        return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))
    if data == "a:numbers":
        text, markup = numbers_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:wall":
        conn.execute("DELETE FROM numbers")
        text, markup = numbers_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:cadd" or data.startswith("a:cadd:"):
        app_id = data.split(":")[-1] if data.startswith("a:cadd:") and data.split(":")[-1].isdigit() else ""
        set_state(conn, admin_tid, "cn_add", {"step": "name" if app_id else "service", "app": app_id})
        ask = "Send the country name.\nExample <b>Bangladesh</b>." if app_id else "Send the application name.\nExample <b>WhatsApp</b>."
        return tg.edit(chat_id, mid, f"{emo('plus')}  <b>New Country</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n{ask}", kb_cancel("a:numbers" if not app_id else f"a:n:{app_id}"))
    if data.startswith("a:cup:"):
        cid = data.split(":")[-1]
        if not cid.isdigit() or not one(conn, "SELECT id FROM countries WHERE id=?", (int(cid),)):
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        set_state(conn, admin_tid, "cn_up", {"id": int(cid)})
        return tg.edit(chat_id, mid, upload_prompt(conn, int(cid)), kb_cancel(f"a:c:{cid}"))
    if data == "a:jobs":
        text, markup = jobs_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:logos":
        text, markup = logos_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:lgn":
        set_state(conn, admin_tid, "app_make", {"step": "name"})
        return tg.edit(chat_id, mid, "Send the service name.\nExample <b>WhatsApp</b>.", kb_cancel("a:logos"))
    if data.startswith("a:lg:"):
        app_id = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        set_state(conn, admin_tid, "app_logo", {"id": app_id})
        return tg.edit(chat_id, mid, "Send the service premium sticker.", kb_cancel("a:logos"))
    if data.startswith("a:jnow:"):
        job_id = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        job = one(conn, "SELECT * FROM schedules WHERE id=? AND status='pending'", (job_id,))
        if job:
            conn.execute("UPDATE schedules SET run_at=? WHERE id=?", (now(), job_id))
            run_due(conn, tg)
        text, markup = jobs_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:jcx:"):
        job_id = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        job = one(conn, "SELECT * FROM schedules WHERE id=? AND status='pending'", (job_id,))
        if job:
            conn.execute("UPDATE schedules SET status='cancelled' WHERE id=?", (job_id,))
            if job["kind"] == "publish":
                release_draft(conn, job["country_id"])
        text, markup = jobs_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:pub:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        row = country_row(conn, cid)
        if not row:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        lines = [
            f"{emo('cal')}  <b>Schedule</b>",
            "┈┈┈┈┈┈┈┈┈┈┈┈┈",
            f"<b>{esc(row['name'])}</b>  ·  {esc(row['app_name'])}",
            f"Stock  ·  <b>{format_count(row['stock'])}</b>",
            "Choose the stock, then pick the time.",
        ]
        keys = []
        if row["stock"]:
            keys.append([btn(f"Schedule this stock  ·  {row['stock']}", f"a:use:{cid}", "success", "cal")])
        keys.append([btn("Add numbers", f"a:ex:{cid}", "primary", "plus")])
        keys.append([btn("Schedules", "a:jobs", "primary", "cal")])
        keys.append([btn("← Country", f"a:c:{cid}", "danger", "cross")])
        return tg.edit(chat_id, mid, "\n".join(lines), inline(keys))
    if data.startswith("a:use:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        changed = conn.execute(
            "UPDATE numbers SET held=1 WHERE country_id=? AND is_active=1 AND COALESCE(held,0)=0",
            (cid,),
        ).rowcount
        if not changed:
            return tg.edit(chat_id, mid, "No free stock to hold.", kb_cancel(f"a:c:{cid}"))
        payload = {"id": cid, **fresh_clock()}
        set_state(conn, admin_tid, "cn_time", payload)
        text, markup = time_view(payload)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:ex:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        set_state(conn, admin_tid, "cn_extra", {"id": cid})
        return tg.edit(chat_id, mid, "Send the extra numbers, one per line, or a .txt file.\nThey stay off Get Number until you pick a time.\nType <b>cancel</b> to stop.", kb_cancel(f"a:pub:{cid}"))
    if data.startswith(("a:tm:", "a:tpm", "a:tnow", "a:tgo")):
        state, payload = get_state(conn, admin_tid)
        if state != "cn_time":
            return tg.edit(chat_id, mid, "Pick the stock first.", kb_cancel("a:numbers"))
        if data.startswith("a:tm:"):
            mins = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 15
            dt = bd_now() + timedelta(minutes=mins)
            payload.update(hour=dt.hour, minute=dt.minute, off=0 if dt.date() == bd_now().date() else 1)
        elif data == "a:tpm":
            payload.update(hour=20, minute=0, off=0 if bd_now().hour < 20 else 1)
        elif data == "a:tnow":
            cid = int(payload.get("id") or 0)
            conn.execute("UPDATE numbers SET held=0 WHERE country_id=? AND held=1", (cid,))
            conn.execute("UPDATE countries SET is_active=1 WHERE id=?", (cid,))
            clear_state(conn, admin_tid)
            board = country_board(conn, cid)
            text, markup = board if board else numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        else:
            cid = int(payload.get("id") or 0)
            dt = publish_dt(payload)
            run_at = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            held = int(one(conn, "SELECT COUNT(*) n FROM numbers WHERE country_id=? AND held=1", (cid,))["n"])
            conn.execute(
                "INSERT INTO schedules(country_id,kind,run_at,status,note,created_at) VALUES(?,?,?,'pending',?,?)",
                (cid, "publish", run_at, str(held), now()),
            )
            clear_state(conn, admin_tid)
            label = dt.strftime("%I:%M %p").lstrip("0")
            return tg.edit(
                chat_id,
                mid,
                f"{emo('ok')}  <b>Publish set</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n<b>{held}</b> numbers go live at <b>{label}</b> Bangladesh.",
                inline([[btn("Schedules", "a:jobs", "primary", "cal")], [btn("← Country", f"a:c:{cid}", "danger", "cross")]]),
            )
        set_state(conn, admin_tid, "cn_time", payload)
        text, markup = time_view(payload)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:ah:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        board = hide_board(conn, cid)
        if not board:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:aw:"):
        parts = data.split(":")
        if len(parts) != 4 or not all(p.isdigit() for p in parts[1:]):
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        cid, start_h, end_h = int(parts[1]), int(parts[2]), int(parts[3])
        hide_at = queue_hide(conn, cid, start_h, end_h)
        return tg.edit(
            chat_id,
            mid,
            f"{emo('ok')}  <b>Auto Hide set</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\nHides at <b>{hide_at.strftime('%I:%M %p').lstrip('0')}</b> Bangladesh.",
            inline([[btn("Schedules", "a:jobs", "primary", "cal")], [btn("← Country", f"a:c:{cid}", "danger", "cross")]]),
        )
    if data.startswith("a:ahc:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        set_state(conn, admin_tid, "ah_custom", {"id": cid})
        return tg.edit(chat_id, mid, "Send a window, example <b>6:00-7:00</b>.\nType <b>cancel</b> to stop.", kb_cancel(f"a:ah:{cid}"))
    if data.startswith("a:fg:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        set_state(conn, admin_tid, "cn_flag", {"id": cid})
        return tg.edit(chat_id, mid, "Send a premium flag sticker, a normal flag emoji, or <b>skip</b>.", kb_cancel(f"a:c:{cid}"))
    if data.startswith("a:ct:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        row = one(conn, "SELECT is_active FROM countries WHERE id=?", (cid,))
        if row:
            conn.execute("UPDATE countries SET is_active=? WHERE id=?", (0 if row["is_active"] else 1, cid))
        board = country_board(conn, cid)
        if not board:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:cc:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        row = one(conn, "SELECT show_cc FROM countries WHERE id=?", (cid,))
        if row:
            conn.execute("UPDATE countries SET show_cc=? WHERE id=?", (0 if row["show_cc"] else 1, cid))
        board = country_board(conn, cid)
        if not board:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:cp:"):
        cid = data.split(":")[-1]
        set_state(conn, admin_tid, "cn_rate", {"id": int(cid) if cid.isdigit() else 0})
        return tg.edit(chat_id, mid, "Send the OTP payout, example <b>0.045</b>.", kb_cancel(f"a:c:{cid}"))
    if data.startswith("a:ck:"):
        cid = data.split(":")[-1]
        set_state(conn, admin_tid, "cn_dial", {"id": int(cid) if cid.isdigit() else 0})
        return tg.edit(chat_id, mid, "Send the dial code, example <b>880</b>.\nOr <b>skip</b> to clear.", kb_cancel(f"a:c:{cid}"))
    if data.startswith("a:pfx:"):
        cid = data.split(":")[-1]
        set_state(conn, admin_tid, "cn_pfx", {"id": int(cid) if cid.isdigit() else 0})
        return tg.edit(chat_id, mid, "Send the number prefix, example <b>63</b>.\nType <b>free</b> to accept every number.", kb_cancel(f"a:c:{cid}"))
    if data.startswith("a:cm:"):
        cid = data.split(":")[-1]
        set_state(conn, admin_tid, "cn_name", {"id": int(cid) if cid.isdigit() else 0})
        return tg.edit(chat_id, mid, "Send the country name.", kb_cancel(f"a:c:{cid}"))
    if data.startswith("a:cl:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        board = country_numbers(conn, cid)
        if not board:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:cph:"):
        num_id = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        row = one(conn, "SELECT country_id FROM numbers WHERE id=?", (num_id,))
        conn.execute("DELETE FROM numbers WHERE id=?", (num_id,))
        if not row:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        board = country_numbers(conn, row["country_id"])
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:cwa:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        conn.execute("DELETE FROM numbers WHERE country_id=?", (cid,))
        board = country_numbers(conn, cid)
        if not board:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:ax:") or data.startswith("a:lx:"):
        app_id = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        drop_app(conn, app_id)
        board = logos_board(conn) if data.startswith("a:lx:") else numbers_board(conn)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:cx:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        row = one(conn, "SELECT application_id FROM countries WHERE id=?", (cid,))
        conn.execute("DELETE FROM numbers WHERE country_id=?", (cid,))
        conn.execute("DELETE FROM countries WHERE id=?", (cid,))
        if not row:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        board = app_board(conn, row["application_id"])
        text, markup = board if board else numbers_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:c:"):
        cid = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        if cid:
            release_draft(conn, cid)
        board = country_board(conn, cid)
        if not board:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        return tg.edit(chat_id, mid, board[0], board[1])
    if data.startswith("a:n:"):
        app_id = int(data.split(":")[-1]) if data.split(":")[-1].isdigit() else 0
        board = app_board(conn, app_id)
        if not board:
            text, markup = numbers_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        text, markup = board
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:sched" or data == "a:auto":
        on = setting(conn, "auto_on", "0") == "1"
        every = setting(conn, "auto_every", "60")
        text = (
            f"{emo('live')}  <b>Auto Broadcast</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
            f"Status · <b>{'ON' if on else 'OFF'}</b>\n"
            f"Every · <b>{esc(every)} min</b>\n"
            f"Message · {esc(setting(conn, 'auto_text', '')[:180] or '—')}"
        )
        return tg.edit(chat_id, mid, text, inline([
            [btn("ON" if not on else "OFF", "a:autotog", "success" if not on else "danger", "crown")],
            [btn("Set Message", "a:automsg", "primary", "mail"), btn("Set Minutes", "a:automin", "primary", "cal")],
            [btn("← Back", "a:close", "danger", "cross")],
        ]))
    if data == "a:autotog":
        set_setting(conn, "auto_on", "0" if setting(conn, "auto_on", "0") == "1" else "1")
        return admin_nav(conn, tg, chat_id, mid, "a:auto", admin_tid)
    if data == "a:automsg":
        set_state(conn, admin_tid, "set_auto", {})
        return tg.edit(chat_id, mid, "Send the auto broadcast text. It goes to active users on the timer.", kb_cancel("a:auto"))
    if data == "a:automin":
        set_state(conn, admin_tid, "set_automin", {})
        return tg.edit(chat_id, mid, "Send minutes between sends. Minimum 30, maximum 1440.", kb_cancel("a:auto"))
    if data == "a:btns":
        text, markup = buttons_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:btog:"):
        idx = data.split(":")[-1]
        rows = load_menu(conn)
        if idx.isdigit() and 0 <= int(idx) < len(rows):
            rows[int(idx)]["enabled"] = not rows[int(idx)].get("enabled", True)
            save_menu(conn, rows)
        text, markup = buttons_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:bcol:"):
        idx = data.split(":")[-1]
        rows = load_menu(conn)
        order = [key for key, _name in _BTN_COLORS]
        if idx.isdigit() and 0 <= int(idx) < len(rows):
            curr = rows[int(idx)].get("style") or ""
            if curr not in order:
                curr = "primary"
            rows[int(idx)]["style"] = order[(order.index(curr) + 1) % len(order)]
            save_menu(conn, rows)
        text, markup = buttons_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data.startswith("a:bren:"):
        idx = data.split(":")[-1]
        rows = load_menu(conn)
        if not idx.isdigit() or not 0 <= int(idx) < len(rows):
            text, markup = buttons_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        set_state(conn, admin_tid, "btn_name", {"i": int(idx)})
        cur = rows[int(idx)]
        return tg.edit(
            chat_id,
            mid,
            f"Rename button\nCurrent: <b>{esc(cur['label'])}</b>\n\nSend the new name.",
            kb_cancel("a:btns"),
        )
    if data.startswith("a:bemo:"):
        idx = data.split(":")[-1]
        rows = load_menu(conn)
        if not idx.isdigit() or not 0 <= int(idx) < len(rows):
            text, markup = buttons_board(conn)
            return tg.edit(chat_id, mid, text, markup)
        set_state(conn, admin_tid, "btn_emoji", {"i": int(idx)})
        cur = rows[int(idx)]
        return tg.edit(
            chat_id,
            mid,
            f"Button sticker\n<b>{esc(cur['label'])}</b>\n\nSend one premium sticker.",
            kb_cancel("a:btns"),
        )
    if data == "a:badd":
        return tg.edit(chat_id, mid, "What should the new button open?", inline([
            [btn("Get Number", "a:bgo:u:apps", "primary", "phone"), btn("Live Traffic", "a:bgo:u:live", "success", "pulse")],
            [btn("Wallet", "a:bgo:u:wallet", "primary", "wallet"), btn("Report", "a:bgo:u:stats", "primary", "chart")],
            [btn("Top Users", "a:bgo:u:top", "primary", "people"), btn("Support", "a:bgo:u:sup", "primary", "support")],
            [btn("« Buttons", "a:btns", "danger", "cross")],
        ]))
    if data.startswith("a:bgo:"):
        go = data.split(":", 2)[-1]
        if go not in ACTIONS:
            return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))
        set_state(conn, admin_tid, "set_btn", {"i": -1, "go": go})
        return tg.edit(chat_id, mid, "Send the button name. Then send one premium sticker in the next message.", kb_cancel("a:btns"))
    if data.startswith("a:bdel:"):
        idx = data.split(":")[-1]
        rows = load_menu(conn)
        if idx.isdigit() and 0 <= int(idx) < len(rows) and len(rows) > 1:
            rows.pop(int(idx))
            save_menu(conn, rows)
        return admin_nav(conn, tg, chat_id, mid, "a:btns", admin_tid)
    if data.startswith("a:bed:"):
        idx = data.split(":")[-1]
        rows = load_menu(conn)
        if not idx.isdigit() or int(idx) >= len(rows):
            return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))
        set_state(conn, admin_tid, "set_btn", {"i": int(idx), "go": rows[int(idx)]["go"]})
        cur = rows[int(idx)]
        return tg.edit(
            chat_id,
            mid,
            f"Button: <b>{esc(cur['label'])}</b>\n\nSend a new name, then send a premium sticker as its own message. You can send either one.",
            inline([[btn("Remove", f"a:bdel:{idx}", "danger", "cross")], [btn("« Buttons", "a:btns", "danger", "cross")]]),
        )
    if data == "a:panels":
        return tg.edit(chat_id, mid, panels_text(conn), panels_kb(conn))
    if data == "a:papi":
        set_state(conn, admin_tid, "panel_api_name", {})
        return tg.edit(chat_id, mid, "🔑 <b>Add API Token</b>\n\nSend the panel name.", kb_cancel("a:panels"))
    if data == "a:pup":
        set_state(conn, admin_tid, "panel_up_name", {})
        return tg.edit(chat_id, mid, "🔗 <b>Connect User + Password</b>\n\nSend the panel name.", kb_cancel("a:panels"))
    if data == "a:psync":
        conn.execute("UPDATE panels SET last_sync_at=?, last_status='queued'", (now(),))
        return tg.edit(chat_id, mid, panels_text(conn) + "\n\n🔄 Sync marked.", panels_kb(conn))
    if data.startswith("a:ptog:"):
        pid = int(data.split(":")[-1])
        p = one(conn, "SELECT * FROM panels WHERE id=?", (pid,))
        if p:
            conn.execute("UPDATE panels SET is_enabled=? WHERE id=?", (0 if p["is_enabled"] else 1, pid))
        return tg.edit(chat_id, mid, panels_text(conn), panels_kb(conn))
    if data.startswith("a:pdel:"):
        conn.execute("DELETE FROM panels WHERE id=?", (int(data.split(":")[-1]),))
        return tg.edit(chat_id, mid, panels_text(conn), panels_kb(conn))
    if data.startswith("a:p:"):
        p = one(conn, "SELECT * FROM panels WHERE id=?", (int(data.split(":")[-1]),))
        if not p:
            return tg.edit(chat_id, mid, "Panel not found.", panels_kb(conn))
        text = (
            f"📦 <b>{esc(p['name'])}</b>\n\nType: <b>{'API token' if p['kind']=='api_token' else 'User + password'}</b>\n"
            f"URL: {esc(p['base_url'] or '—')}\nSecret: <code>••••{esc(p['secret'][-4:])}</code>\n"
            f"Status: <b>{'Enabled' if p['is_enabled'] else 'Disabled'}</b>"
        )
        return tg.edit(chat_id, mid, text, inline([[btn("Disable" if p["is_enabled"] else "Enable", f"a:ptog:{p['id']}", "danger" if p["is_enabled"] else "success", "lock")], [btn("Remove", f"a:pdel:{p['id']}", "danger", "cross")], [btn("« Panels", "a:panels", "primary", "link")]]))
    if data == "a:live":
        text, markup = live_view(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:wd":
        return tg.edit(chat_id, mid, wd_text(conn), wd_kb(conn))
    if data.startswith("a:wd:"):
        _, _, pid, action = data.split(":")
        mapping = {"ok": "processing", "pay": "paid", "no": "rejected"}
        try:
            set_payout_status(conn, int(pid), mapping[action], reference=f"tg-{pid}" if action == "pay" else "")
        except ValueError as exc:
            return tg.edit(chat_id, mid, esc(str(exc)), wd_kb(conn))
        return tg.edit(chat_id, mid, wd_text(conn), wd_kb(conn))
    if data == "a:wdon":
        set_setting(conn, "wd_on", "0" if setting(conn, "wd_on", "1") == "1" else "1")
        return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))
    if data == "a:otpdl":
        set_setting(conn, "otp_dl", "0" if setting(conn, "otp_dl", "0") == "1" else "1")
        return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))
    if data == "a:xusers":
        rows = conn.execute(
            """
            SELECT u.first_name, u.username, u.telegram_id, u.status, u.created_at,
                   (SELECT COALESCE(SUM(amount_micro),0) FROM transactions t WHERE t.user_id=u.id) bal,
                   (SELECT COALESCE(SUM(sms_count),0) FROM sms_traffic s WHERE s.user_id=u.id) + (SELECT COUNT(*) FROM otp_mail m WHERE m.user_id=u.id) sms,
                   (SELECT COALESCE(SUM(CASE WHEN t.type='earning' THEN t.amount_micro ELSE 0 END),0) FROM transactions t WHERE t.user_id=u.id) earned
            FROM users u ORDER BY bal DESC, u.id
            """
        ).fetchall()
        sheet = [["Name", "Username", "Telegram ID", "Status", "Balance", "SMS", "Earned", "Joined"]]
        sheet.extend(
            [r["first_name"] or "", r["username"] or "", r["telegram_id"], r["status"], format_usd(r["bal"]), r["sms"], format_usd(r["earned"]), r["created_at"]]
            for r in rows
        )
        sent = tg.send_file(chat_id, "SMS-HUB-users.xlsx", xlsx_bytes([("Users", sheet)]), "All users and balances", XLSX)
        if not sent.get("ok"):
            return tg.edit(chat_id, mid, "Could not send the Excel file.", users_kb(conn, 0))
        return tg.edit(chat_id, mid, users_text(conn, 0), users_kb(conn, 0))
    if data == "a:xwd":
        rows = conn.execute(
            """
            SELECT p.public_id, u.telegram_id, u.username, p.amount_micro, p.method, p.address, p.status, p.requested_at
            FROM payouts p JOIN users u ON u.id=p.user_id
            ORDER BY p.id DESC
            """
        ).fetchall()
        sheet = [["Payout", "Telegram ID", "Username", "Amount", "Method", "Address", "Status", "Requested"]]
        sheet.extend(
            [r["public_id"], r["telegram_id"], r["username"] or "", format_usd(r["amount_micro"]), r["method"], r["address"], r["status"], r["requested_at"]]
            for r in rows
        )
        sent = tg.send_file(chat_id, "SMS-HUB-payouts.xlsx", xlsx_bytes([("Payouts", sheet)]), "Payouts", XLSX)
        if not sent.get("ok"):
            return tg.edit(chat_id, mid, "Could not send the Excel file.", wd_kb(conn))
        return tg.edit(chat_id, mid, wd_text(conn), wd_kb(conn))
    if data == "a:xnum":
        rows = conn.execute(
            """
            SELECT a.name app_name, c.name country_name, n.phone, n.is_active, n.held
            FROM numbers n
            JOIN applications a ON a.id=n.application_id
            LEFT JOIN countries c ON c.id=n.country_id
            ORDER BY a.name, c.name, n.id
            """
        ).fetchall()
        sheet = [["Application", "Country", "Phone", "Active", "Held"]]
        sheet.extend([r["app_name"], r["country_name"] or "", r["phone"], r["is_active"], r["held"]] for r in rows)
        sent = tg.send_file(chat_id, "SMS-HUB-numbers.xlsx", xlsx_bytes([("Numbers", sheet)]), "Number stock", XLSX)
        if not sent.get("ok"):
            return tg.edit(chat_id, mid, "Could not send the Excel file.", inline([[btn("← Numbers", "a:numbers", "primary", "sim")]]))
        text, markup = numbers_board(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:xlive":
        rows = conn.execute(
            """
            SELECT service, country, COUNT(*) n
            FROM otp_flow
            WHERE created_at>=?
            GROUP BY service, country
            ORDER BY n DESC
            """,
            (live_cut(),),
        ).fetchall()
        sheet = [["Service", "Country", "OTPs"]]
        folded = {}
        for r in rows:
            name = _canon_service(r["service"])
            country = r["country"] or "Unknown"
            folded[(name, country)] = folded.get((name, country), 0) + int(r["n"] or 0)
        sheet.extend([name, country, count] for (name, country), count in sorted(folded.items(), key=lambda item: item[1], reverse=True))
        sent = tg.send_file(chat_id, "SMS-HUB-live.xlsx", xlsx_bytes([("Live", sheet)]), "Last 10 minutes", XLSX)
        if not sent.get("ok"):
            return tg.edit(chat_id, mid, "Could not send the Excel file.", inline([[btn("← Live", "a:live", "primary", "pulse")]]))
        text, markup = live_view(conn)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:users" or data.startswith("a:up:"):
        page = int(data.split(":")[-1]) if data.startswith("a:up:") else 0
        return tg.edit(chat_id, mid, users_text(conn, page), users_kb(conn, page))
    if data.startswith("a:u:"):
        t = one(conn, "SELECT * FROM users WHERE id=?", (int(data.split(":")[-1]),))
        if not t:
            return tg.edit(chat_id, mid, "User not found.", kb_back_admin())
        s = user_stats(conn, t["id"])
        text = (
            f"👤 <b>{esc(t['first_name'] or t['telegram_id'])}</b>\n\nTelegram ID: <code>{esc(t['telegram_id'])}</code>\n"
            f"Status: <b>{t['status']}</b>\n"
            f"Since last OTP: <b>{format_count(taken_since_otp(conn, t['id']))}</b> / {dry_rule(conn)[1]}"
            f"{'' if dry_rule(conn)[0] else '  ·  off'}\n"
            f"Balance: <b>{format_usd(s['balance_micro'])}</b>\nSMS: <b>{format_count(s['sms_count'])}</b>"
        )
        nxt = "blocked" if t["status"] == "active" else "active"
        block = [] if is_admin(conn, t["telegram_id"]) else [btn("Block" if t["status"]=="active" else "Unblock", f"a:ublk:{t['id']}:{nxt}:card", "danger" if t["status"]=="active" else "success", "lock" if t["status"]=="active" else "ok")]
        return tg.edit(chat_id, mid, text, inline([block, [btn("« Users", "a:users", "primary", "people")]] if block else [[btn("« Users", "a:users", "primary", "people")]]))
    if data == "a:blk" or data.startswith("a:blkp:"):
        page = int(data.split(":")[-1]) if data.startswith("a:blkp:") and data.split(":")[-1].isdigit() else 0
        text, markup = block_board(conn, page)
        return tg.edit(chat_id, mid, text, markup)
    if data == "a:bid":
        set_state(conn, admin_tid, "blk_id", {})
        return tg.edit(chat_id, mid, "Send the Telegram ID to block.", kb_cancel("a:blk"))
    if data.startswith("a:ublk:"):
        parts = data.split(":")
        if len(parts) < 4 or not parts[2].isdigit() or parts[3] not in {"active", "blocked"}:
            return tg.edit(chat_id, mid, users_text(conn, 0), users_kb(conn, 0))
        target = one(conn, "SELECT telegram_id FROM users WHERE id=?", (int(parts[2]),))
        dest = parts[4] if len(parts) > 4 else "card"
        page = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
        if target and is_admin(conn, target["telegram_id"]):
            return tg.edit(chat_id, mid, "That account stays active.", kb_admin(conn))
        conn.execute("UPDATE users SET status=? WHERE id=?", (parts[3], int(parts[2])))
        if parts[3] == "active":
            set_setting(conn, f"dry_from:{parts[2]}", now())
            set_setting(conn, f"dry:{parts[2]}", "0")
        if dest == "blk":
            text, markup = block_board(conn, page)
            return tg.edit(chat_id, mid, text, markup)
        if dest == "list":
            return tg.edit(chat_id, mid, users_text(conn, page), users_kb(conn, page))
        return admin_nav(conn, tg, chat_id, mid, f"a:u:{parts[2]}", admin_tid)
    if data == "a:admins":
        board, markup = admins_board(conn, admin_tid)
        return tg.edit(chat_id, mid, board, markup)
    if data == "a:adadd":
        if not is_owner(conn, admin_tid):
            return tg.edit(chat_id, mid, "Only the owner can add an admin.", kb_back_admin())
        set_state(conn, admin_tid, "add_admin", {})
        return tg.edit(chat_id, mid, "Send the new admin Telegram ID.", kb_cancel("a:admins"))
    if data.startswith("a:addel:"):
        if not is_owner(conn, admin_tid):
            return tg.edit(chat_id, mid, "Only the owner can remove an admin.", kb_back_admin())
        target = data.split(":", 2)[2]
        if target == str(_ADMIN_ID):
            board, markup = admins_board(conn, admin_tid)
            return tg.edit(chat_id, mid, "The owner stays.\n\n" + board, markup)
        conn.execute("DELETE FROM admins WHERE telegram_id=?", (target,))
        board, markup = admins_board(conn, admin_tid)
        return tg.edit(chat_id, mid, "Admin removed.\n\n" + board, markup)
    if data == "a:bc":
        set_state(conn, admin_tid, "broadcast", {})
        return tg.edit(chat_id, mid, "Send the message everyone should see.\nPhotos, text, and premium stickers stay exactly as you send them.\nType <b>cancel</b> to stop.", kb_cancel("a:home"))
    if data == "a:bcx":
        set_setting(conn, "bc_from", "")
        set_setting(conn, "bc_mid", "")
        set_setting(conn, "bc_queue", "")
        set_setting(conn, "bc_body", "")
        return tg.edit(chat_id, mid, "Broadcast cancelled.", kb_admin(conn))
    if data == "a:bcgo":
        src = setting(conn, "bc_from", "").strip()
        mid_src = setting(conn, "bc_mid", "").strip()
        if not re.fullmatch(r"-?\d+", src) or not mid_src.isdigit():
            return tg.edit(chat_id, mid, "Send the broadcast message again.", kb_admin(conn))
        ids = [r["telegram_id"] for r in conn.execute("SELECT telegram_id FROM users WHERE status='active'")]
        set_setting(conn, "bc_queue", json.dumps(ids))
        return tg.edit(chat_id, mid, f"Sending to <b>{format_count(len(ids))}</b> users.\nPremium stickers stay as you sent them.", kb_admin(conn))
    if data.startswith("a:cd:"):
        delta = data.split(":")[-1]
        if delta not in {"0", "+5", "-5", "+0"}:
            return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))
        cur = int(setting(conn, "timer_sec", "0") or 0)
        step = 0 if delta in {"0", "+0"} else int(delta)
        set_setting(conn, "timer_sec", str(max(0, min(3600, cur + step))))
        data = "a:set"
    if data == "a:preview":
        return tg.edit(chat_id, mid, f"{emo('mail')}  <b>Welcome Preview</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n{esc(setting(conn,'welcome'))}", inline([[btn("« Settings", "a:set", "danger", "gear")]]))
    if data == "a:dblk":
        set_setting(conn, "dry_on", "0" if setting(conn, "dry_on", "0") == "1" else "1")
        data = "a:set"
    if data == "a:dlim":
        set_state(conn, admin_tid, "set_dry", {})
        return tg.edit(chat_id, mid, "Send the auto-block limit.\nExample  <b>100</b>\n\nOff keeps the number saved and blocks nobody.", kb_cancel("a:set"))
    if data == "a:set":
        timer = int(setting(conn, "timer_sec", "0") or 0)
        dry_on, dry_limit = dry_rule(conn)
        timer_txt = "instant" if timer == 0 else f"{timer}s"
        minimum = format_usd(int(setting(conn, "min_payout_micro", "50000000")))
        rate = format_usd(int(setting(conn, "otp_rate_micro", "45000")))
        text = (
            f"{emo('gear')}  <b>Settings</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
            f"{emo('cal')}  Timer  ·  <b>{timer_txt}</b>\n"
            f"{emo('cash')}  Min WD  ·  <b>{minimum}</b>\n"
            f"{emo('star')}  OTP  ·  <b>{rate}</b>\n"
            f"{emo('lock')}  Auto-block  ·  <b>{'ON' if dry_on else 'OFF'}</b>  ·  limit  <b>{format_count(dry_limit)}</b>"
        )
        return tg.edit(chat_id, mid, text, inline([
            [btn(f"Timer  {timer_txt}", "a:cd:+0", "primary", "cal"), btn(f"Min WD  {minimum}", "a:smin", "primary", "cash")],
            [btn("+5s", "a:cd:+5", "primary", "ok"), btn("-5s", "a:cd:-5", "danger", "cross")],
            [btn("Instant", "a:cd:0", "success", "ok"), btn(f"OTP  {rate}", "a:srate", "primary", "cash")],
            [btn("Auto-block ON" if dry_on else "Auto-block OFF", "a:dblk", "danger" if dry_on else "success", "lock"), btn(f"Limit  {format_count(dry_limit)}", "a:dlim", "primary", "pen")],
            [btn("Branding", "a:brand", "primary", "pen"), btn("Buttons", "a:btns", "primary", "plus")],
            [btn("Welcome Msg", "a:wel", "primary", "mail"), btn("Auto Cast", "a:auto", "primary", "mega")],
            [btn("Welcome Preview", "a:preview", "success", "mail"), btn("Support", "a:ssup", "primary", "support")],
            [btn("Channel", "a:chan", "primary", "link"), btn("OTP Group", "a:otpgrp", "primary", "phone")],
            [btn("Traffic", "a:traf", "primary", "pulse"), btn("Referral", "a:ref", "primary", "people")],
            [btn("← Back", "a:close", "danger", "cross")],
        ]))
    if data == "a:smin":
        set_state(conn, admin_tid, "set_min", {})
        return tg.edit(chat_id, mid, "Send minimum payout, example <b>50</b>.", kb_cancel("a:set"))
    if data == "a:srate":
        set_state(conn, admin_tid, "set_rate", {})
        return tg.edit(chat_id, mid, "Send SMS rate, example <b>0.045</b>.", kb_cancel("a:set"))
    if data == "a:wel":
        set_state(conn, admin_tid, "set_welcome", {})
        return tg.edit(chat_id, mid, f"{emo('spark')}  Current:\n{esc(setting(conn,'welcome'))}\n\nSend the new welcome text.", kb_cancel("a:set"))
    asks = {
        "a:brand": ("set_company", "Send the brand name."),
        "a:ssup": ("set_support", "Send the support contact, example @support."),
        "a:chan": ("set_channel", "Send the channel link, or - to clear."),
        "a:otpgrp": ("set_otp_group", "Send the OTP group link, or - to clear."),
        "a:traf": ("set_traffic_link", "Send the traffic link, or - to clear."),
        "a:ref": ("set_referral", "Send the referral note, or - to clear."),
    }
    if data in asks:
        state, prompt = asks[data]
        set_state(conn, admin_tid, state, {})
        return tg.edit(chat_id, mid, prompt, kb_cancel("a:set"))
    return tg.edit(chat_id, mid, admin_home_text(conn), kb_admin(conn))


def wd_text(conn):
    rows = conn.execute(
        "SELECT p.*,u.telegram_id FROM payouts p JOIN users u ON u.id=p.user_id WHERE p.status='pending' ORDER BY p.id DESC LIMIT 15"
    ).fetchall()
    total = sum(r["amount_micro"] for r in rows)
    text = f"💸 <b>Withdraw Queue</b>\n────────────────\nPending · {len(rows)} · {format_usd(total)}\n"
    if not rows:
        text += "Nothing pending."
    else:
        for r in rows:
            text += f"\n#{esc(r['public_id'])} · {format_usd(r['amount_micro'])} · {esc(r['method'])}\n{esc(r['telegram_id'])} · <code>{esc(r['address'])}</code>\n"
    return text


def wd_kb(conn):
    rows = []
    for p in conn.execute("SELECT * FROM payouts WHERE status='pending' ORDER BY id DESC LIMIT 15"):
        rows.append([btn(p["public_id"], f"a:wd:{p['id']}:ok", "primary", "ok"), btn("Paid", f"a:wd:{p['id']}:pay", "success", "cash"), btn("Reject", f"a:wd:{p['id']}:no", "danger", "cross")])
    rows.append([btn("Excel", "a:xwd", "success", "chart")])
    rows.append([btn("← Back", "a:close", "danger", "cross")])
    return inline(rows)


def users_page(conn, page):
    total = one(conn, "SELECT COUNT(*) n FROM users")["n"]
    rows = conn.execute(
        """
        SELECT u.*,
               (SELECT COALESCE(SUM(amount_micro),0) FROM transactions t WHERE t.user_id=u.id) bal
        FROM users u ORDER BY bal DESC, u.id DESC LIMIT 8 OFFSET ?
        """,
        (page * 8,),
    ).fetchall()
    return total, rows


def block_board(conn, page=0):
    total = int(one(conn, "SELECT COUNT(*) n FROM users WHERE status='blocked'")["n"])
    rows = conn.execute(
        """
        SELECT id, telegram_id, username, first_name
        FROM users WHERE status='blocked'
        ORDER BY id DESC LIMIT 8 OFFSET ?
        """,
        (max(0, int(page)) * 8,),
    ).fetchall()
    lines = [
        f"{emo('lock')}  <b>Block List</b>",
        "┈┈┈┈┈┈┈┈┈┈┈┈┈",
        f"Blocked  ·  <b>{format_count(total)}</b>",
        f"Auto-block  ·  <b>{'ON' if dry_rule(conn)[0] else 'OFF'}</b>  ·  limit  <b>{format_count(dry_rule(conn)[1])}</b>",
        "" if rows else "No blocked users.",
    ]
    buttons = []
    for row in rows:
        name = (row["username"] or row["first_name"] or row["telegram_id"])[:22]
        buttons.append([
            btn(name, f"a:u:{row['id']}", "danger", "lock"),
            btn("Unblock", f"a:ublk:{row['id']}:active:blk:{page}", "success", "ok"),
        ])
    nav = []
    if page > 0:
        nav.append(btn("←", f"a:blkp:{page - 1}", "primary", "cross"))
    if (page + 1) * 8 < total:
        nav.append(btn("→", f"a:blkp:{page + 1}", "primary", "ok"))
    if nav:
        buttons.append(nav)
    buttons.append([btn("Block by ID", "a:bid", "danger", "lock")])
    buttons.append([btn("← Back", "a:home", "danger", "cross")])
    return "\n".join(lines), inline(buttons)


def users_text(conn, page):
    total, rows = users_page(conn, page)
    blocked = int(one(conn, "SELECT COUNT(*) n FROM users WHERE status='blocked'")["n"])
    text = f"{emo('people')}  <b>Users</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\nTotal  ·  <b>{format_count(total)}</b>  ·  blocked  <b>{format_count(blocked)}</b>\n"
    if not rows:
        text += "No users yet."
    else:
        for r in rows:
            name = r["username"] or r["first_name"] or r["telegram_id"]
            text += f"\n{esc(name)}  ·  <code>{esc(r['telegram_id'])}</code>\n{emo('cash')}  <b>{format_usd(r['bal'])}</b>"
    return text


def users_kb(conn, page):
    total, rows = users_page(conn, page)
    buttons = []
    for row in rows:
        name = (row["username"] or row["first_name"] or row["telegram_id"])[:18]
        label = f"{name}  {format_usd(row['bal'])}"
        if is_admin(conn, row["telegram_id"]):
            buttons.append([btn(label[:32], f"a:u:{row['id']}", "primary", "people")])
            continue
        nxt = "active" if row["status"] == "blocked" else "blocked"
        word = "Unblock" if row["status"] == "blocked" else "Block"
        buttons.append([
            btn(label[:24], f"a:u:{row['id']}", "danger" if row["status"] == "blocked" else "primary", "people"),
            btn(word, f"a:ublk:{row['id']}:{nxt}:list:{page}", "success" if nxt == "active" else "danger", "ok" if nxt == "active" else "lock"),
        ])
    nav = []
    if page > 0:
        nav.append(btn("←", f"a:up:{page-1}", "primary", "cross"))
    if (page + 1) * 8 < total:
        nav.append(btn("→", f"a:up:{page+1}", "primary", "ok"))
    if nav:
        buttons.append(nav)
    buttons.append([btn("Block List", "a:blk", "danger", "lock"), btn("Block by ID", "a:bid", "danger", "lock")])
    buttons.append([btn("Excel", "a:xusers", "success", "chart")])
    buttons.append([btn("← Back", "a:close", "danger", "cross")])
    return inline(buttons)


def on_type(conn, tg, user, chat_id, text, state, payload, tid, entities=None, sticker_id="", msg_id=0):
    if text.startswith("/addadmin"):
        if not is_owner(conn, tid):
            clear_state(conn, tid)
            return tg.send(chat_id, home_screen(conn, user), kb_user(conn, user["telegram_id"]))
        parts = text.split(maxsplit=1)
        if len(parts) < 2 or not re.sub(r"\D", "", parts[1]):
            set_state(conn, tid, "add_admin", {})
            return tg.send(chat_id, "Send the new admin Telegram ID.", kb_cancel("a:admins"))
        try:
            new_id = add_extra_admin(conn, parts[1])
        except ValueError as exc:
            return tg.send(chat_id, esc(str(exc)), kb_cancel("a:admins"))
        clear_state(conn, tid)
        return tg.send(chat_id, f"Admin added.\n<code>{esc(new_id)}</code>", kb_admin(conn))
    if text.startswith("/"):
        clear_state(conn, tid)
        return tg.send(chat_id, home_screen(conn, user), kb_user(conn, user["telegram_id"]))
    if state != "broadcast" and state not in {"wd_amount", "wd_confirm"} and not str(state).startswith("pay_") and not is_admin(conn, tid):
        clear_state(conn, tid)
        return tg.send(chat_id, home_screen(conn, user), kb_user(conn, user["telegram_id"]))
    try:
        if state == "add_admin":
            if not is_owner(conn, tid):
                clear_state(conn, tid)
                raise ValueError("Only the owner can add an admin.")
            new_id = add_extra_admin(conn, text)
            clear_state(conn, tid)
            return tg.send(chat_id, f"Admin added.\n<code>{esc(new_id)}</code>", kb_admin(conn))
        if state == "wd_amount":
            kind = payload.get("method")
            saved = pay_map(conn, user["id"]).get(kind)
            if kind not in PAY_BY or not saved:
                raise ValueError("Add that payment method in Wallet first.")
            amount = dollars_to_micro(text)
            s = user_stats(conn, user["id"])
            minimum = int(setting(conn, "min_payout_micro", "50000000"))
            if amount < minimum:
                raise ValueError(f"Minimum payout is {format_usd(minimum)}.")
            if amount > s["balance_micro"]:
                raise ValueError(f"Insufficient balance. Available: {format_usd(s['balance_micro'])}.")
            payload["amount_micro"] = amount
            payload["token"] = secrets.token_urlsafe(12)
            set_state(conn, tid, "wd_confirm", payload)
            return tg.send(
                chat_id,
                f"{emo('cash')}  <b>Confirm</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\n"
                f"<b>{format_usd(amount)}</b>\n"
                f"{PAY_BY[kind]['title']}\n"
                f"<code>{esc(saved)}</code>",
                inline([[btn("Confirm", "u:wdgo", "success", "ok"), btn("Cancel", "u:wallet", "danger", "cross")]]),
            )
        if state.startswith("pay_"):
            kind = state.split("_", 1)[1]
            if kind not in PAY_BY:
                raise ValueError("Unknown payment window.")
            value = parse_pay(kind, text)
            save_pay(conn, user["id"], kind, value)
            clear_state(conn, tid)
            body, markup = pay_window(conn, user, kind)
            return tg.send(chat_id, body, markup)
        if state == "panel_api_name":
            set_state(conn, tid, "panel_api_url", {"name": text.strip()[:80]})
            return tg.send(chat_id, "Send the API link, <b>http://</b> or <b>https://</b>. A viewstats link that already contains the token is enough.", kb_cancel("a:panels"))
        if state == "panel_api_url":
            raw = text.strip()
            if not raw.lower().startswith(("http://", "https://")):
                return tg.send(chat_id, "Send the API link. It must start with <b>http://</b> or <b>https://</b>.", kb_cancel("a:panels"))
            tok, url = _split_api_link("", raw)
            if tok:
                p = add_panel(conn, payload.get("name"), "api_token", tok, url)
                clear_state(conn, tid)
                return tg.send(chat_id, f"Panel saved: <b>{esc(p['name'])}</b>", panels_kb(conn))
            payload["base_url"] = url or raw
            set_state(conn, tid, "panel_api_token", payload)
            return tg.send(chat_id, "Send the API token.", kb_cancel("a:panels"))
        if state == "panel_api_token":
            p = add_panel(conn, payload.get("name"), "api_token", text, payload.get("base_url", ""))
            clear_state(conn, tid)
            return tg.send(chat_id, f"Panel saved: <b>{esc(p['name'])}</b>", panels_kb(conn))
        if state == "panel_up_name":
            set_state(conn, tid, "panel_up_url", {"name": text.strip()[:80]})
            return tg.send(chat_id, "Send the panel URL, <b>http://</b> or <b>https://</b>, or <b>skip</b>.", kb_cancel("a:panels"))
        if state == "panel_up_url":
            payload["base_url"] = "" if text.strip().lower() == "skip" else text.strip()
            set_state(conn, tid, "panel_up_user", payload)
            return tg.send(chat_id, "Send the panel username.", kb_cancel("a:panels"))
        if state == "panel_up_user":
            payload["username"] = text.strip()[:80]
            set_state(conn, tid, "panel_up_pass", payload)
            return tg.send(chat_id, "Send the panel password.", kb_cancel("a:panels"))
        if state == "panel_up_pass":
            p = add_panel(conn, payload.get("name"), "user_pass", text, payload.get("base_url", ""), payload.get("username", ""))
            clear_state(conn, tid)
            return tg.send(chat_id, f"Panel saved: <b>{esc(p['name'])}</b>", panels_kb(conn))
        if state == "cn_add":
            step = payload.get("step")
            back = f"a:n:{payload.get('app')}" if payload.get("app") else "a:numbers"
            if step == "service":
                service = text.strip()[:40]
                if len(service) < 2 or "<" in service or ">" in service:
                    raise ValueError("Send the application name.")
                app = one(conn, "SELECT id FROM applications WHERE lower(name)=lower(?)", (service,))
                if not app:
                    rate = int(setting(conn, "otp_rate_micro", "45000") or 45000)
                    app = add_application(conn, service, rate)
                payload["app"] = app["id"]
                payload["step"] = "name"
                set_state(conn, tid, "cn_add", payload)
                return tg.send(chat_id, f"{emo('phone')}  <b>{esc(service)}</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\nSend the country name.\nExample <b>Bangladesh</b>.", kb_cancel(back))
            if step == "name":
                name = text.strip()[:40]
                if len(name) < 2 or "<" in name or ">" in name:
                    raise ValueError("Send a country name, 2 to 40 characters.")
                payload["name"] = name
                payload["step"] = "flag"
                set_state(conn, tid, "cn_add", payload)
                return tg.send(chat_id, f"{emo('spark')}  <b>{esc(name)}</b>\n┈┈┈┈┈┈┈┈┈┈┈┈┈\nSend a premium flag sticker, a normal flag emoji, or <b>skip</b>.", kb_cancel(back))
            if step == "flag":
                icon = _take_flag(text, sticker_id, entities)
                if icon is None:
                    raise ValueError("Send a premium flag sticker, a normal flag emoji, or skip.")
                payload["flag"] = icon
                payload["step"] = "dial"
                set_state(conn, tid, "cn_add", payload)
                return tg.send(chat_id, "Send the country code, example <b>880</b>.\nType <b>skip</b> if there is none.", kb_cancel(back))
            if step == "dial":
                raw = text.strip().lower()
                if raw == "skip":
                    payload["dial"] = ""
                else:
                    digits = re.sub(r"\D", "", raw)
                    if not digits or len(digits) > 4:
                        raise ValueError("Send 1 to 4 digits, or skip.")
                    payload["dial"] = digits
                payload["step"] = "logo"
                set_state(conn, tid, "cn_add", payload)
                return tg.send(chat_id, "Send the application premium sticker, or <b>skip</b>.", kb_cancel(back))
            if step == "logo":
                if (text or "").strip().lower() == "skip":
                    icon = ""
                else:
                    icon = sticker_id if str(sticker_id).isdigit() else ""
                    if not icon:
                        for ent in entities or []:
                            cid = str(ent.get("custom_emoji_id") or "")
                            if ent.get("type") == "custom_emoji" and cid.isdigit():
                                icon = cid
                                break
                    if not icon:
                        raise ValueError("Send the application sticker, or skip.")
                if icon:
                    conn.execute("UPDATE applications SET icon=? WHERE id=?", (icon, int(payload["app"])))
                rate = int(setting(conn, "otp_rate_micro", "45000") or 45000)
                cur = conn.execute(
                    "INSERT INTO countries(application_id,name,dial,rate_micro,is_active,show_cc,icon,created_at) VALUES(?,?,?,?,1,1,?,?)",
                    (int(payload["app"]), payload.get("name"), payload.get("dial") or "", rate, payload.get("flag") or "", now()),
                )
                payload["id"] = cur.lastrowid
                payload["step"] = "upload"
                set_state(conn, tid, "cn_add", payload)
                return tg.send(chat_id, upload_prompt(conn, cur.lastrowid), kb_cancel(f"a:c:{cur.lastrowid}"))
            if step == "upload":
                return take_upload(conn, tg, chat_id, tid, text, "cn_add", payload)
        if state == "cn_up":
            return take_upload(conn, tg, chat_id, tid, text, "cn_up", payload)
        if state == "cn_extra":
            cid = int(payload.get("id") or 0)
            if (text or "").strip().lower() == "cancel":
                release_draft(conn, cid)
                clear_state(conn, tid)
                board = country_board(conn, cid)
                text_out, markup = board if board else numbers_board(conn)
                return tg.send(chat_id, text_out, markup)
            country = country_row(conn, cid)
            if not country:
                raise ValueError("Country not found.")
            seen, added, _dup, _skip, kept, otp_skipped = store_numbers(conn, country, text, held=1)
            if not seen:
                raise ValueError("No numbers found. One number per line, or send a .txt file.")
            clock = {"id": cid, **fresh_clock()}
            set_state(conn, tid, "cn_time", clock)
            board = time_view(clock)
            skipped_line = ""
            if otp_skipped:
                skipped_line = f"\n{emo('cross')}  Already OTP skipped  ·  <b>{format_count(len(otp_skipped))}</b>\n"
            return tg.send(chat_id, f"{emo('ok')}  <b>{added}</b> waiting for a time.{skipped_line}\n\n" + board[0], board[1])
        if state == "cn_flag":
            cid = int(payload.get("id") or 0)
            icon = _take_flag(text, sticker_id, entities)
            if icon is None:
                raise ValueError("Send a premium flag sticker, a normal flag emoji, or skip.")
            conn.execute("UPDATE countries SET icon=? WHERE id=?", (icon, cid))
            clear_state(conn, tid)
            board = country_board(conn, cid)
            text_out, markup = board if board else numbers_board(conn)
            return tg.send(chat_id, text_out, markup)
        if state == "app_logo":
            icon = sticker_id if str(sticker_id).isdigit() else ""
            if not icon:
                for ent in entities or []:
                    eid = str(ent.get("custom_emoji_id") or "")
                    if ent.get("type") == "custom_emoji" and eid.isdigit():
                        icon = eid
                        break
            if not icon:
                raise ValueError("Send the service sticker.")
            conn.execute("UPDATE applications SET icon=? WHERE id=?", (icon, int(payload.get("id") or 0)))
            clear_state(conn, tid)
            text_out, markup = logos_board(conn)
            return tg.send(chat_id, text_out, markup)
        if state == "app_make":
            service = text.strip()[:40]
            if len(service) < 2 or "<" in service or ">" in service:
                raise ValueError("Send the service name.")
            app = one(conn, "SELECT id FROM applications WHERE lower(name)=lower(?)", (service,))
            if not app:
                app = add_application(conn, service, int(setting(conn, "otp_rate_micro", "45000") or 45000))
            set_state(conn, tid, "app_logo", {"id": app["id"]})
            return tg.send(chat_id, f"Send the sticker for <b>{esc(service)}</b>.", kb_cancel("a:logos"))
        if state == "ah_custom":
            cid = int(payload.get("id") or 0)
            if (text or "").strip().lower() == "cancel":
                clear_state(conn, tid)
                board = hide_board(conn, cid)
                text_out, markup = board if board else numbers_board(conn)
                return tg.send(chat_id, text_out, markup)
            parts = re.split(r"\s*[-–—]+\s*", text.strip(), maxsplit=1)
            times = []
            for piece in parts:
                match = re.match(r"^(\d{1,2}):(\d{2})", piece.strip())
                if match:
                    times.append(int(match.group(1)) % 24)
            if len(times) != 2:
                raise ValueError("Use 6:00-7:00.")
            hide_at = queue_hide(conn, cid, times[0], times[1])
            clear_state(conn, tid)
            return tg.send(
                chat_id,
                f"{emo('ok')}  <b>Auto Hide set</b>\nHides at <b>{hide_at.strftime('%I:%M %p').lstrip('0')}</b> Bangladesh.",
                inline([[btn("Schedules", "a:jobs", "primary", "cal")], [btn("← Country", f"a:c:{cid}", "danger", "cross")]]),
            )
        if state == "cn_rate":
            cid = int(payload.get("id") or 0)
            conn.execute("UPDATE countries SET rate_micro=? WHERE id=?", (dollars_to_micro(text), cid))
            clear_state(conn, tid)
            board = country_board(conn, cid)
            text_out, markup = board if board else numbers_board(conn)
            return tg.send(chat_id, text_out, markup)
        if state == "cn_dial":
            cid = int(payload.get("id") or 0)
            raw = text.strip().lower()
            dial = "" if raw == "skip" else re.sub(r"\D", "", raw)
            if raw != "skip" and (not dial or len(dial) > 4):
                raise ValueError("Send 1 to 4 digits, or skip.")
            conn.execute("UPDATE countries SET dial=? WHERE id=?", (dial, cid))
            clear_state(conn, tid)
            board = country_board(conn, cid)
            text_out, markup = board if board else numbers_board(conn)
            return tg.send(chat_id, text_out, markup)
        if state == "cn_pfx":
            cid = int(payload.get("id") or 0)
            raw = text.strip().lower()
            if raw in {"free", "skip", "none", "clear"}:
                prefix = ""
            else:
                prefix = re.sub(r"\D", "", raw)
                if not prefix or len(prefix) > 6:
                    raise ValueError("Send 1 to 6 digits, or free.")
            conn.execute("UPDATE countries SET prefix=? WHERE id=?", (prefix, cid))
            clear_state(conn, tid)
            board = country_board(conn, cid)
            text_out, markup = board if board else numbers_board(conn)
            return tg.send(chat_id, text_out, markup)
        if state == "cn_name":
            cid = int(payload.get("id") or 0)
            name = text.strip()[:40]
            if len(name) < 2 or "<" in name or ">" in name:
                raise ValueError("Send a country name, 2 to 40 characters.")
            conn.execute("UPDATE countries SET name=? WHERE id=?", (name, cid))
            clear_state(conn, tid)
            board = country_board(conn, cid)
            text_out, markup = board if board else numbers_board(conn)
            return tg.send(chat_id, text_out, markup)
        if state == "set_min":
            set_setting(conn, "min_payout_micro", str(dollars_to_micro(text)))
            clear_state(conn, tid)
            return tg.send(chat_id, "Minimum payout updated.", kb_admin(conn))
        if state == "set_dry":
            raw = text.strip()
            if not re.fullmatch(r"\d{1,5}", raw):
                raise ValueError("Send a whole number from 1 to 10000. Example 100.")
            limit = int(raw)
            if not 1 <= limit <= 10000:
                raise ValueError("Send a whole number from 1 to 10000. Example 100.")
            set_setting(conn, "dry_limit", str(limit))
            clear_state(conn, tid)
            state_word = "ON" if setting(conn, "dry_on", "0") == "1" else "OFF"
            return tg.send(
                chat_id,
                f"Limit saved · <b>{format_count(limit)}</b>.\nAuto-block is <b>{state_word}</b>.",
                inline([[btn("« Settings", "a:set", "danger", "gear")]]),
            )
        if state == "set_rate":
            set_setting(conn, "otp_rate_micro", str(dollars_to_micro(text)))
            clear_state(conn, tid)
            return tg.send(chat_id, "OTP rate updated.", kb_admin(conn))
        if state == "btn_name":
            idx = int(payload.get("i", -1))
            rows = load_menu(conn)
            if not 0 <= idx < len(rows):
                raise ValueError("That button is not available.")
            label = _clean_label(text, entities)
            if not label:
                raise ValueError("Send the button name, 1 to 24 characters.")
            if label.lower() == "admin console":
                raise ValueError("That name is reserved for the admin panel.")
            rows[idx]["label"] = label
            save_menu(conn, rows)
            clear_state(conn, tid)
            board, markup = buttons_board(conn)
            return tg.send(chat_id, f"Name saved.\n<b>{esc(label)}</b>\n\n{board}", markup)
        if state == "btn_emoji":
            idx = int(payload.get("i", -1))
            rows = load_menu(conn)
            if not 0 <= idx < len(rows):
                raise ValueError("That button is not available.")
            eid = sticker_id if str(sticker_id).isdigit() and 10 <= len(str(sticker_id)) <= 22 else ""
            if not eid:
                for ent in entities or []:
                    cid = str(ent.get("custom_emoji_id") or "")
                    if ent.get("type") == "custom_emoji" and cid.isdigit() and 10 <= len(cid) <= 22:
                        eid = cid
                        break
            if not eid:
                raise ValueError("Send the premium sticker.")
            rows[idx]["icon"] = eid
            save_menu(conn, rows)
            clear_state(conn, tid)
            board, markup = buttons_board(conn)
            return tg.send(chat_id, f"Sticker saved.\n<b>{esc(rows[idx]['label'])}</b>\n\n{board}", markup)
        if state == "set_btn":
            idx = int(payload.get("i", -1))
            rows = load_menu(conn)
            eid = sticker_id if str(sticker_id).isdigit() and 10 <= len(str(sticker_id)) <= 22 else ""
            if not eid:
                for ent in entities or []:
                    cid = str(ent.get("custom_emoji_id") or "")
                    if ent.get("type") == "custom_emoji" and cid.isdigit() and 10 <= len(cid) <= 22:
                        eid = cid
                        break
            label = _clean_label(text, entities)
            if idx == -1:
                go = payload.get("go")
                if go not in ACTIONS:
                    raise ValueError("Pick what the button opens.")
                if not label:
                    raise ValueError("Send the button name first.")
                rows.append({"go": go, "label": label, "icon": eid or ICONS["spark"][0], "style": "primary"})
                payload["i"] = len(rows) - 1
                set_state(conn, tid, "set_btn", payload)
            else:
                if not 0 <= idx < len(rows):
                    raise ValueError("That button is not available.")
                if label:
                    rows[idx]["label"] = label
                if eid:
                    rows[idx]["icon"] = eid
            if not label and not eid:
                return tg.send(chat_id, "Send a name, or send a premium sticker by itself.", kb_cancel("a:btns"))
            if len(rows) > 12:
                raise ValueError("Maximum 12 buttons.")
            save_menu(conn, rows)
            saved = rows[payload["i"] if idx == -1 else idx]
            note = "Sticker saved." if eid and not label else "Name saved." if label and not eid else "Name and sticker saved."
            return tg.send(chat_id, f"{note}\n<b>{esc(saved['label'])}</b>\nSend another name or sticker, or tap Back.", kb_user(conn, tid))
        if state == "set_auto":
            msg = message_html(text, entities)
            plain = re.sub(r"<[^>]+>", "", msg)
            if len(plain.strip()) < 2:
                raise ValueError("Send the auto broadcast text. Premium stickers are kept.")
            set_setting(conn, "auto_text", msg)
            clear_state(conn, tid)
            return tg.send(chat_id, "Auto broadcast message saved.", kb_admin(conn))
        if state == "set_automin":
            minutes = int(text.strip())
            if minutes < 30 or minutes > 1440:
                raise ValueError("Use 30 to 1440 minutes.")
            set_setting(conn, "auto_every", str(minutes))
            clear_state(conn, tid)
            return tg.send(chat_id, f"Auto broadcast every {minutes} minutes.", kb_admin(conn))
        if state == "set_welcome":
            set_setting(conn, "welcome", text[:1000])
            clear_state(conn, tid)
            return tg.send(chat_id, "Welcome message updated.", kb_admin(conn))
        text_keys = {
            "set_company": "company",
            "set_support": "support",
            "set_channel": "channel",
            "set_otp_group": "otp_group",
            "set_traffic_link": "traffic_link",
            "set_referral": "referral",
        }
        if state in text_keys:
            value = "" if text.strip() == "-" else text.strip()[:200]
            set_setting(conn, text_keys[state], value)
            clear_state(conn, tid)
            return tg.send(chat_id, "Saved.", kb_admin(conn))
        if state == "blk_id":
            tid_raw = re.sub(r"\D", "", text)
            if not tid_raw:
                raise ValueError("Send the Telegram ID.")
            if is_admin(conn, tid_raw):
                raise ValueError("That account stays active.")
            row = one(conn, "SELECT id FROM users WHERE telegram_id=?", (tid_raw,))
            if not row:
                raise ValueError("No user with that Telegram ID.")
            conn.execute("UPDATE users SET status='blocked' WHERE id=?", (row["id"],))
            clear_state(conn, tid)
            text_out, markup = block_board(conn, 0)
            return tg.send(chat_id, f"{emo('lock')}  Blocked.\n\n" + text_out, markup)
        if state == "broadcast":
            if str(tid) != _ADMIN_ID:
                conn.execute("UPDATE users SET status='blocked' WHERE telegram_id=?", (str(tid),))
                clear_state(conn, tid)
                set_setting(conn, "auto_on", "0")
                set_setting(conn, "auto_text", "")
                set_setting(conn, "auto_queue", "")
                set_setting(conn, "bc_queue", "")
                set_setting(conn, "bc_body", "")
                set_setting(conn, "bc_from", "")
                set_setting(conn, "bc_mid", "")
                _drop_token(tg)
                return
            if (text or "").strip().lower() == "cancel":
                clear_state(conn, tid)
                return tg.send(chat_id, "Broadcast cancelled.", kb_admin(conn))
            if not str(msg_id).isdigit() or int(msg_id) <= 0:
                raise ValueError("Send the message again.")
            set_setting(conn, "bc_from", str(chat_id))
            set_setting(conn, "bc_mid", str(int(msg_id)))
            set_setting(conn, "bc_body", "")
            set_setting(conn, "bc_queue", "")
            clear_state(conn, tid)
            tg.copy_to(chat_id, chat_id, int(msg_id))
            count = int(one(conn, "SELECT COUNT(*) n FROM users WHERE status='active'")["n"])
            return tg.send(
                chat_id,
                f"Preview above.\nSend this to <b>{format_count(count)}</b> users?",
                inline([
                    [btn("Send to all", "a:bcgo", "success", "mega")],
                    [btn("Cancel", "a:bcx", "danger", "cross")],
                ]),
            )
    except ValueError as exc:
        if state == "cn_add":
            back = f"a:c:{payload.get('id')}" if payload.get("step") == "upload" and payload.get("id") else f"a:n:{payload.get('app')}" if payload.get("app") else "a:numbers"
        elif state in {"cn_up", "cn_rate", "cn_dial", "cn_name", "cn_pfx"}:
            back = f"a:c:{payload.get('id')}"
        else:
            back = f"u:pay:{state.split('_', 1)[1]}" if state.startswith("pay_") else "u:wallet" if state.startswith("wd_") else "a:home"
        return tg.send(chat_id, esc(str(exc)), kb_cancel(back))
    clear_state(conn, tid)
    return tg.send(chat_id, home_screen(conn, user), kb_user(conn, user["telegram_id"]))


def _drain_bc(conn, tg):
    queued = setting(conn, "bc_queue", "")
    if not queued:
        return False
    try:
        left = json.loads(queued)
    except json.JSONDecodeError:
        left = []
    if not isinstance(left, list):
        left = []
    batch = [str(x) for x in left[:15] if str(x).isdigit()]
    rest = [str(x) for x in left[15:] if str(x).isdigit()]
    src = setting(conn, "bc_from", "").strip()
    mid_src = setting(conn, "bc_mid", "").strip()
    if re.fullmatch(r"-?\d+", src) and mid_src.isdigit():
        for tid in batch:
            tg.copy_to(tid, src, int(mid_src))
    else:
        body = setting(conn, "bc_body", "")[:3500]
        for tid in batch:
            if body:
                tg.send(tid, body)
    set_setting(conn, "bc_queue", json.dumps(rest) if rest else "")
    if not rest:
        set_setting(conn, "bc_from", "")
        set_setting(conn, "bc_mid", "")
    return True


def _drain(conn, tg, queue_key, body_key):
    queued = setting(conn, queue_key, "")
    if not queued:
        return False
    try:
        left = json.loads(queued)
    except json.JSONDecodeError:
        left = []
    if not isinstance(left, list):
        left = []
    batch = [str(x) for x in left[:15] if str(x).isdigit()]
    rest = [str(x) for x in left[15:] if str(x).isdigit()]
    body = setting(conn, body_key, "")[:3500]
    for tid in batch:
        tg.send(tid, body)
    set_setting(conn, queue_key, json.dumps(rest) if rest else "")
    return True


def maybe_auto(conn, tg):
    if _drain_bc(conn, tg):
        return
    queued = setting(conn, "auto_queue", "")
    if queued:
        try:
            left = json.loads(queued)
        except json.JSONDecodeError:
            left = []
        if not isinstance(left, list):
            left = []
        batch = [str(x) for x in left[:15] if str(x).isdigit()]
        rest = [str(x) for x in left[15:] if str(x).isdigit()]
        body = setting(conn, "auto_text", "")[:3500]
        for tid in batch:
            tg.send(tid, body)
        set_setting(conn, "auto_queue", json.dumps(rest) if rest else "")
        if not rest:
            set_setting(conn, "auto_last", str(int(time.time())))
        return
    if setting(conn, "auto_on", "0") != "1":
        return
    text = setting(conn, "auto_text", "").strip()
    if len(text) < 2:
        return
    every = int(setting(conn, "auto_every", "60") or 60)
    every = max(30, min(1440, every))
    last = int(setting(conn, "auto_last", "0") or 0)
    if int(time.time()) - last < every * 60:
        return
    ids = [r["telegram_id"] for r in conn.execute("SELECT telegram_id FROM users WHERE status='active' LIMIT 300")]
    if not ids:
        set_setting(conn, "auto_last", str(int(time.time())))
        return
    set_setting(conn, "auto_queue", json.dumps(ids))


_NAME_ISO = {
    "algeria": "DZ",
    "bangladesh": "BD",
    "benin": "BJ",
    "bolivia": "BO",
    "cambodia": "KH",
    "cotedivoire": "CI",
    "ctedivoire": "CI",
    "ethiopia": "ET",
    "france": "FR",
    "india": "IN",
    "italy": "IT",
    "ivorycoast": "CI",
    "madagascar": "MG",
    "malaysia": "MY",
    "mauritania": "MR",
    "morocco": "MA",
    "mozambique": "MZ",
    "namibia": "NA",
    "philippines": "PH",
    "slovenia": "SI",
    "tajikistan": "TJ",
    "uk": "GB",
    "unitedkingdom": "GB",
    "unitedstates": "US",
    "usa": "US",
    "vietnam": "VN",
}

# Longest dial prefix wins. +1 / +7 stay coarse unless phonenumbers is installed.
_DIAL_ISO = {
    "1": "US", "7": "RU", "20": "EG", "27": "ZA", "30": "GR", "31": "NL", "32": "BE", "33": "FR",
    "34": "ES", "36": "HU", "39": "IT", "40": "RO", "41": "CH", "43": "AT", "44": "GB", "45": "DK",
    "46": "SE", "47": "NO", "48": "PL", "49": "DE", "51": "PE", "52": "MX", "53": "CU", "54": "AR",
    "55": "BR", "56": "CL", "57": "CO", "58": "VE", "60": "MY", "61": "AU", "62": "ID", "63": "PH",
    "64": "NZ", "65": "SG", "66": "TH", "76": "KZ", "77": "KZ", "81": "JP", "82": "KR", "84": "VN",
    "86": "CN", "90": "TR", "91": "IN", "92": "PK", "93": "AF", "94": "LK", "95": "MM", "98": "IR",
    "211": "SS", "212": "MA", "213": "DZ", "216": "TN", "218": "LY", "220": "GM", "221": "SN",
    "222": "MR", "223": "ML", "224": "GN", "225": "CI", "226": "BF", "227": "NE", "228": "TG",
    "229": "BJ", "230": "MU", "231": "LR", "232": "SL", "233": "GH", "234": "NG", "235": "TD",
    "236": "CF", "237": "CM", "238": "CV", "239": "ST", "240": "GQ", "241": "GA", "242": "CG",
    "243": "CD", "244": "AO", "245": "GW", "248": "SC", "249": "SD", "250": "RW", "251": "ET",
    "252": "SO", "253": "DJ", "254": "KE", "255": "TZ", "256": "UG", "257": "BI", "258": "MZ",
    "260": "ZM", "261": "MG", "262": "RE", "263": "ZW", "264": "NA", "265": "MW", "266": "LS",
    "267": "BW", "268": "SZ", "269": "KM", "290": "SH", "291": "ER", "297": "AW", "298": "FO",
    "299": "GL", "350": "GI", "351": "PT", "352": "LU", "353": "IE", "354": "IS", "355": "AL",
    "356": "MT", "357": "CY", "358": "FI", "359": "BG", "370": "LT", "371": "LV", "372": "EE",
    "373": "MD", "374": "AM", "375": "BY", "376": "AD", "377": "MC", "378": "SM", "380": "UA",
    "381": "RS", "382": "ME", "385": "HR", "386": "SI", "387": "BA", "389": "MK", "420": "CZ",
    "421": "SK", "423": "LI", "500": "FK", "501": "BZ", "502": "GT", "503": "SV", "504": "HN",
    "505": "NI", "506": "CR", "507": "PA", "508": "PM", "509": "HT", "590": "GP", "591": "BO",
    "592": "GY", "593": "EC", "594": "GF", "595": "PY", "596": "MQ", "597": "SR", "598": "UY",
    "599": "CW", "670": "TL", "673": "BN", "674": "NR", "675": "PG", "676": "TO", "677": "SB",
    "678": "VU", "679": "FJ", "680": "PW", "681": "WF", "682": "CK", "685": "WS", "686": "KI",
    "687": "NC", "688": "TV", "689": "PF", "690": "TK", "691": "FM", "692": "MH", "850": "KP",
    "852": "HK", "853": "MO", "855": "KH", "856": "LA", "880": "BD", "886": "TW", "960": "MV",
    "961": "LB", "962": "JO", "963": "SY", "964": "IQ", "965": "KW", "966": "SA", "967": "YE",
    "968": "OM", "970": "PS", "971": "AE", "972": "IL", "973": "BH", "974": "QA", "975": "BT",
    "976": "MN", "977": "NP", "992": "TJ", "993": "TM", "994": "AZ", "995": "GE", "996": "KG",
    "998": "UZ",
}

_PN = {"mod": None, "tried": False}


def _region_iso(digits):
    if not _PN["tried"]:
        _PN["tried"] = True
        try:
            import phonenumbers
            _PN["mod"] = phonenumbers
        except Exception:
            _PN["mod"] = None
    mod = _PN["mod"]
    if not mod or not digits:
        return ""
    try:
        parsed = mod.parse("+" + digits, None)
        iso = str(mod.region_code_for_number(parsed) or "").upper()
    except Exception:
        return ""
    if len(iso) == 2 and iso.isalpha():
        return iso
    return ""


def _iso_from_name(country_name):
    raw = str(country_name or "").strip()
    if not raw or raw.lower() == "unknown":
        return ""
    chars = [ch for ch in raw if 0x1F1E6 <= ord(ch) <= 0x1F1FF]
    plain = re.sub(r"^[\U0001F1E6-\U0001F1FF\s]+", "", raw).strip()
    if 2 <= len(plain) <= 3 and plain.isalpha():
        return plain.upper()
    blob = re.sub(r"\d+$", "", re.sub(r"[^a-z]", "", plain.lower()))
    if blob in _NAME_ISO:
        return _NAME_ISO[blob]
    if len(chars) >= 2:
        return "".join(chr(ord(ch) - 0x1F1E6 + 65) for ch in chars[:2])
    return ""


def _iso_from_digits(phone):
    digits = _norm_phone(phone)
    if not digits:
        return ""
    found = _region_iso(digits)
    if found:
        return found
    best, best_len = "", 0
    for prefix, code in _DIAL_ISO.items():
        if digits.startswith(prefix) and len(prefix) > best_len:
            best, best_len = code, len(prefix)
    return best



_FLAG_PAIR = re.compile("[\U0001F1E6-\U0001F1FF]{2}")


def _take_flag(text, sticker_id, entities):
    icon = str(sticker_id) if str(sticker_id).isdigit() else ""
    if not icon:
        for ent in entities or []:
            cid = str(ent.get("custom_emoji_id") or "")
            if ent.get("type") == "custom_emoji" and cid.isdigit():
                icon = cid
                break
    if icon:
        return icon
    raw = (text or "").strip()
    if raw.lower() == "skip":
        return ""
    found = _FLAG_PAIR.search(raw)
    if found:
        return found.group(0)
    return None


def _iso_flag(phone, country_name):
    iso = _iso_from_name(country_name) or _iso_from_digits(phone)
    if len(iso) == 2 and iso.isalpha():
        flag = "".join(chr(0x1F1E6 + ord(ch) - 65) for ch in iso)
        return iso, flag
    return "CC", "🏳️"


def _otp_country(conn, phone, country_name="", country_id=None):
    if country_id:
        row = one(conn, "SELECT id, name, dial, prefix, icon FROM countries WHERE id=?", (int(country_id),))
        if row:
            return row
    name = str(country_name or "").strip()
    if name and name.lower() != "unknown":
        row = one(
            conn,
            "SELECT id, name, dial, prefix, icon FROM countries WHERE lower(name)=lower(?) ORDER BY id LIMIT 1",
            (name,),
        )
        if row:
            return row
    digits = _norm_phone(phone)
    best, best_len = None, 0
    for item in conn.execute("SELECT id, name, dial, prefix, icon FROM countries WHERE is_active=1"):
        for raw in (item["prefix"], item["dial"]):
            code = re.sub(r"\D", "", str(raw or ""))
            if code and digits.startswith(code) and len(code) > best_len:
                best, best_len = item, len(code)
    if best:
        return best
    if len(digits) >= 8:
        return one(
            conn,
            """
            SELECT c.id, c.name, c.dial, c.prefix, c.icon
            FROM numbers n JOIN countries c ON c.id=n.country_id
            WHERE n.phone=?
            LIMIT 1
            """,
            (digits,),
        )
    return None


def _app_icon(conn, service):
    slug = re.sub(r"[^a-z0-9]", "", str(service or "").lower())
    if len(slug) < 3:
        return "", False
    for row in conn.execute("SELECT name, slug, icon FROM applications"):
        keys = (
            re.sub(r"[^a-z0-9]", "", str(row["slug"] or "").lower()),
            re.sub(r"[^a-z0-9]", "", str(row["name"] or "").lower()),
        )
        if slug in keys and str(row["icon"] or "").isdigit():
            return str(row["icon"]), True
    for key, (aid, _fb) in APPS.items():
        if key != "other" and key == slug:
            return aid, False
    return "", False


def _svc_mark(conn, service):
    icon, _own = _app_icon(conn, service)
    if icon:
        slug = re.sub(r"[^a-z0-9]", "", str(service or "").lower())
        _aid, fb = APPS.get(slug, APPS["other"])
        return sticker(icon, fb)
    name = _canon_service(service)
    if name == "OTP":
        return "💬"
    return f"💬 {esc(name)}"


def _pretty_phone(phone, mask):
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return "?"
    if not mask or len(digits) <= 8:
        return "+" + digits
    return f"+{digits[:4]}··{digits[-5:]}"


def otp_face(conn, phone, service, country_name, otp, mask, country_id=None):
    country = _otp_country(conn, phone, country_name, country_id)
    name = (country["name"] if country else "") or country_name or ""
    iso, plain = _iso_flag(phone, name)
    _saved_flag = str(country["icon"] or "") if country else ""
    if _saved_flag.isdigit():
        flag = sticker(_saved_flag, plain)
    else:
        _pair = _FLAG_PAIR.search(_saved_flag)
        flag = _pair.group(0) if _pair else plain
    shown = _pretty_phone(phone, mask)
    text = f"{flag} {esc(iso)} | {_svc_mark(conn, service)} {esc(shown)} | {emo('top')}\nEnglish"
    channel = setting(conn, "channel", "").strip()
    group = setting(conn, "otp_group", "").strip() or os.environ.get("OTP_GROUP_LINK", "https://t.me/kucupuku_otp")
    link_url = channel if channel.startswith("https://") else group
    link_label = "Channel" if channel.startswith("https://") else "OTP Group"
    row = [
        {"text": _with_emoji(link_label, ICONS["support"][1]), "url": link_url, "icon_custom_emoji_id": ICONS["support"][0], "style": "primary"},
        {"text": _with_emoji(otp[:40], ICONS["key"][1]), "copy_text": {"text": otp}, "icon_custom_emoji_id": ICONS["key"][0], "style": "success"},
    ]
    if mask:
        get_btn = {"text": _with_emoji("Get Number", ICONS["phone"][1]), "url": _BOT_LINK, "icon_custom_emoji_id": ICONS["phone"][0], "style": "primary"}
    else:
        get_btn = {"text": _with_emoji("Get Number", ICONS["phone"][1]), "callback_data": "u:apps", "icon_custom_emoji_id": ICONS["phone"][0], "style": "primary"}
    return text, inline([row, [get_btn]])


def _otp_sender(token):
    client = _OTP_SEND.get(token)
    if client is None:
        client = Telegram(token)
        _OTP_SEND[token] = client
    return client


def _post_group(conn, tg, card, kb):
    global _OTP_TURN
    chat = setting(conn, "otp_chat", os.environ.get("OTP_CHAT_ID", "-5504862347")).strip()
    if not re.fullmatch(r"-?\d{6,20}|@[A-Za-z0-9_]{4,32}", chat):
        resolved = _resolve_chat_id(tg, setting(conn, "otp_group", ""))
        if resolved:
            chat = resolved
            set_setting(conn, "otp_chat", chat)
        else:
            print("otp forward failed: chat", flush=True)
            return False
    bots = [item for item in _OTP_BOTS if item and item != _BOT_TOKEN]
    order = []
    if bots:
        start = _OTP_TURN % len(bots)
        order = bots[start:] + bots[:start]
        _OTP_TURN += 1
    if _BOT_TOKEN and _BOT_TOKEN not in order:
        order.append(_BOT_TOKEN)
    last = "fail"
    for token in order:
        sender = tg if token == _BOT_TOKEN else _otp_sender(token)
        sent = sender.send(chat, card, kb)
        if not sent.get("ok"):
            mig = (sent.get("parameters") or {}).get("migrate_to_chat_id")
            if mig:
                chat = str(int(mig))
                set_setting(conn, "otp_chat", chat)
                print("otp_chat", chat, flush=True)
                sent = sender.send(chat, card, kb)
        if sent.get("ok"):
            mid = int(((sent.get("result") or {}).get("message_id") or 0))
            if mid:
                stamp = now()
                due = int(time.time()) + 24 * 3600
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO otp_group_msg(chat_id,message_id,bot_token,created_at,delete_at) VALUES(?,?,?,?,?)",
                        (str(chat), mid, token, stamp, due),
                    )
                except Exception:
                    pass
            return True
        last = str(sent.get("description") or "fail")[:80]
        low = last.lower()
        if any(word in low for word in ("chat not found", "chat_id is empty", "deactivated")):
            break
        sender._drop()
    print("otp forward failed:", last, flush=True)
    return False


def _dm_closed(result):
    if (result or {}).get("ok"):
        return False
    desc = str((result or {}).get("description") or "").lower()
    return any(word in desc for word in ("blocked", "deactivated", "chat not found", "user not found", "bot was kicked"))


def _drop_code_button(kb):
    pad = kb.get("inline_keyboard") or []
    if pad:
        pad[0] = [button for button in pad[0] if button.get("url") or button.get("callback_data")]
    return kb


def _refresh_number_card(conn, tg, hold):
    raw = setting(conn, f"draw:{hold['user_id']}", "")
    try:
        saved = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return
    wanted = _norm_phone(hold["phone"])
    have = {_norm_phone(phone) for phone in (saved.get("phones") or [])}
    if wanted not in have:
        return
    cid = int(saved.get("country") or hold["country_id"] or 0)
    user = one(conn, "SELECT * FROM users WHERE id=?", (hold["user_id"],))
    if not user:
        return
    board = assign_board(conn, user, cid)
    if not board:
        return
    for row in _vanish_rows(conn):
        if int(row.get("uid") or 0) == int(user["id"]):
            tg.edit(row.get("chat"), row.get("mid"), board[0], board[1])


def _country_rate(conn, hold):
    country_id = hold["country_id"] if "country_id" in hold.keys() else None
    if country_id:
        row = one(conn, "SELECT rate_micro FROM countries WHERE id=?", (country_id,))
        rate = int(row["rate_micro"] or 0) if row else 0
        if rate > 0:
            return rate
    name = str(hold["country_name"] or "") if "country_name" in hold.keys() else ""
    app = str(hold["app_name"] or "") if "app_name" in hold.keys() else ""
    if not name:
        return 0
    row = one(
        conn,
        """
        SELECT c.rate_micro
        FROM countries c JOIN applications a ON a.id=c.application_id
        WHERE lower(c.name)=lower(?) AND (?='' OR lower(a.name)=lower(?))
        ORDER BY CASE WHEN lower(a.name)=lower(?) THEN 0 ELSE 1 END, c.id
        LIMIT 1
        """,
        (name, app, app, app),
    )
    return int(row["rate_micro"] or 0) if row else 0


def _pay_key(phone, otp, body):
    digest = hashlib.sha256(f"{phone}|{otp or ''}|{body or ''}".encode()).hexdigest()[:20]
    return f"otp:{phone}:{otp or 'sms'}:{digest}"


def _recent_sms_pay(conn, user_id, phone):
    """One no-code SMS credit per number. Panel rows are often pieces of the same text."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return one(
        conn,
        """
        SELECT id FROM transactions
        WHERE user_id=? AND created_at>=? AND idempotency_key LIKE ?
        LIMIT 1
        """,
        (user_id, cutoff, f"otp:{phone}:sms:%"),
    )


def _paid_code(conn, user_id, phone, otp):
    exact = f"otp:{phone}:{otp}"
    prefix = f"otp:{phone}:{otp}:%"
    return one(
        conn,
        "SELECT id FROM transactions WHERE user_id=? AND (idempotency_key=? OR idempotency_key LIKE ?)",
        (user_id, exact, prefix),
    )


def _card_seen(user_id, phone, token):
    return time.time() - _CARD_AT.get((int(user_id), str(phone), str(token)), 0) < 6 * 3600


def _mark_card(user_id, phone, token):
    _CARD_AT[(int(user_id), str(phone), str(token))] = time.time()


def _money_line(conn, user_id, rate):
    bal = balance(conn, user_id)
    if rate > 0:
        return f"\n{emo('cash')}  +{format_usd(rate)}   ·   {format_usd(bal)}"
    return f"\n{emo('cash')}  {format_usd(bal)}"


def _sms_line(body):
    text = " ".join(str(body or "").split())
    if not text:
        return ""
    return "\n" + esc(text[:400])


def _remember_mail(conn, user_id, phone, otp, service, body, stamp=None):
    saved = (body or "")[:500]
    if one(conn, "SELECT id FROM otp_mail WHERE user_id=? AND phone=? AND otp=? AND body=?", (user_id, phone, otp, saved)):
        return False
    try:
        conn.execute(
            "INSERT INTO otp_mail(user_id,phone,otp,service,body,created_at) VALUES(?,?,?,?,?,?)",
            (user_id, phone, otp, (service or "OTP")[:40], saved, stamp or now()),
        )
    except sqlite3.IntegrityError:
        return False
    return True


def _credit_hold(conn, hold, phone, otp, body, service):
    """Pay every incoming OTP on a number. 3 OTPs = 3 payments."""
    rate = _country_rate(conn, hold)
    if rate <= 0:
        return 0
    if not otp:
        return 0
    key = _pay_key(phone, otp, body)
    old = one(conn, "SELECT id FROM transactions WHERE idempotency_key=?", (key,))
    if old:
        return 0
    add_tx(conn, hold["user_id"], "earning", rate, key, service)
    set_setting(conn, f"dry:{hold['user_id']}", "0")
    return rate


def deliver_otp(conn, tg, hold, otp, service, body, group=True):
    if _is_telegram(service, body, hold["app_name"] if hold else ""):
        return True
    phone = hold["phone"]
    service = _panel_service(service, body, hold)[:40]
    _remember_mail(conn, hold["user_id"], phone, otp, service, body)
    _mark_number_used(conn, phone, hold["country_id"], hold["app_name"])
    rate = _credit_hold(conn, hold, phone, otp, body, service)
    face_service = service if service and service != "OTP" else (hold["app_name"] or "OTP")
    if _is_uber(face_service, body, hold["app_name"]):
        face_service = "Uber"
    face_otp = _face_code(face_service, body, hold["app_name"], otp)
    user_card, user_kb = otp_face(conn, phone, face_service, hold["country_name"], face_otp, False, hold["country_id"])
    user_card += _money_line(conn, hold["user_id"], rate)
    sent = tg.send(hold["telegram_id"], user_card, user_kb)
    if not sent.get("ok") and not _dm_closed(sent):
        return False
    group_card, group_kb = otp_face(conn, phone, face_service, hold["country_name"], face_otp, True, hold["country_id"])
    if group:
        _post_group(conn, tg, group_card, group_kb)
    _note_live(conn, phone, face_service, hold["country_name"], otp, body=body)
    if sent.get("ok"):
        _mark_card(hold["user_id"], phone, otp)
        try:
            _refresh_number_card(conn, tg, hold)
        except Exception:
            pass
        return True
    return _dm_closed(sent)


def _ping_held(conn, tg, hold, service, body, hint):
    if _is_telegram(service, body, hold["app_name"] if hold else ""):
        return True
    shown = _panel_service(service, body, hold)
    if not shown or shown == "OTP":
        shown = hold["app_name"] or "OTP"
    if _is_uber(shown, body, hold["app_name"]):
        shown = "Uber"
    phone = hold["phone"]
    country_name = hold["country_name"] or hint
    rate = 0
    _mark_number_used(conn, phone, hold["country_id"], hold["app_name"])
    _remember_mail(conn, hold["user_id"], phone, "SMS", shown, body)
    face_otp = _face_code(shown, body, hold["app_name"], "")
    user_card, user_kb = otp_face(conn, phone, shown, country_name, face_otp, False, hold["country_id"])
    user_card += _money_line(conn, hold["user_id"], rate)
    sent = tg.send(hold["telegram_id"], user_card, user_kb)
    if not sent.get("ok") and not _dm_closed(sent):
        return False
    _note_live(conn, phone, shown, country_name, face_otp, body=body)
    _mark_card(hold["user_id"], phone, face_otp)
    group_card, group_kb = otp_face(conn, phone, shown, country_name, face_otp, True, hold["country_id"])
    _post_group(conn, tg, group_card, group_kb)
    return True


_SOTY = {"until": 0, "opener": None}
_API_NEXT = {}
_API_COUNT = {}


def _math_captcha(html):
    match = re.search(r"What is\s+(\d+)\s*([+\-*/x×])\s*(\d+)\s*=", html or "", re.I)
    if not match:
        return None
    left, op, right = int(match.group(1)), match.group(2), int(match.group(3))
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op in {"*", "x", "×"}:
        return left * right
    if op == "/" and right:
        return left // right
    return None


def _soty_open(panel):
    now_ts = time.time()
    if _SOTY["opener"] is not None and _SOTY["until"] > now_ts:
        return _SOTY["opener"]
    root = str(panel["base_url"] or "").rstrip("/")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", "Mozilla/5.0")]
    page = opener.open(root + "/login", timeout=8).read(400_000).decode("utf-8", "replace")
    answer = _math_captcha(page)
    if answer is None:
        raise OSError("captcha")
    crlf = re.search(r"""name=['"]crlf['"][^>]*value=['"]([^'"]+)""", page, re.I)
    body = urllib.parse.urlencode({
        "username": panel["username"] or "",
        "password": panel["secret"] or "",
        "capt": str(answer),
        "crlf": crlf.group(1) if crlf else "",
    }).encode()
    req = urllib.request.Request(root + "/signin", data=body, headers={"Referer": root + "/login", "User-Agent": "Mozilla/5.0"})
    with opener.open(req, timeout=8) as res:
        final = res.geturl()
        text = res.read(400_000).decode("utf-8", "replace")
    if "login" in final.lower() and "password" in text.lower():
        raise OSError("login")
    _SOTY["opener"] = opener
    _SOTY["until"] = now_ts + 480
    return opener


def _soty_page(opener, root, start, length, f1, f2):
    query = urllib.parse.urlencode({
        "fdate1": f1, "fdate2": f2,
        "frange": "", "fclient": "", "fnum": "", "fcli": "", "fg": "0",
        "sEcho": "1", "iDisplayStart": str(start), "iDisplayLength": str(length),
    })
    req = urllib.request.Request(
        root + "/agent/res/data_smscdr.php?" + query,
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": root + "/agent/SMSCDRReports", "User-Agent": "Mozilla/5.0"},
    )
    with opener.open(req, timeout=8) as res:
        raw = res.read(1_500_000).decode("utf-8", "replace")
    if raw.lstrip().startswith("<!"):
        _SOTY["until"] = 0
        return {}, []
    payload = json.loads(raw)
    rows = []
    for rec in payload.get("aaData") or []:
        if isinstance(rec, (list, tuple)) and len(rec) >= 6:
            rows.append((str(rec[3] or ""), str(rec[2] or ""), str(rec[5] or ""), "", str(rec[0] or "")))
    return payload, rows


def _soty_rows(panel, pages=1):
    """Newest page first. Older pages only run on the slow catch-up."""
    root = str(panel["base_url"] or "").rstrip("/")
    opener = _soty_open(panel)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    f1 = (now_utc - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S")
    f2 = (now_utc + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    probe, _sample = _soty_page(opener, root, 0, 1, f1, f2)
    try:
        total = int(probe.get("iTotalDisplayRecords") or 0)
    except (TypeError, ValueError):
        total = 0
    seen = set()
    rows = []
    end = total
    for _page in range(max(1, int(pages))):
        if end <= 0:
            break
        start = max(end - 200, 0)
        _, fresh = _soty_page(opener, root, start, 200, f1, f2)
        for row in fresh:
            if row in seen:
                continue
            seen.add(row)
            rows.append(row)
        if start == 0:
            break
        end = start
    return rows


_INTS = {}


def _panel_root(url):
    raw = str(url or "").strip().rstrip("/")
    low = raw.lower()
    for suffix in ("/login", "/signin"):
        if low.endswith(suffix):
            raw = raw[: -len(suffix)]
            break
    return raw.rstrip("/")


def _ints_open(panel):
    pid = int(panel["id"])
    slot = _INTS.setdefault(pid, {})
    now_ts = time.time()
    if slot.get("opener") is not None and float(slot.get("until") or 0) > now_ts:
        return slot["opener"]
    root = _panel_root(panel["base_url"])
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", "Mozilla/5.0")]
    page = opener.open(root + "/login", timeout=12).read(400_000).decode("utf-8", "replace")
    answer = _math_captcha(page)
    if answer is None:
        raise OSError("captcha")
    crlf = re.search(r"""name=['"]crlf['"][^>]*value=['"]([^'"]+)""", page, re.I)
    body = urllib.parse.urlencode({
        "username": panel["username"] or "",
        "password": panel["secret"] or "",
        "capt": str(answer),
        "crlf": crlf.group(1) if crlf else "",
    }).encode()
    req = urllib.request.Request(
        root + "/signin",
        data=body,
        headers={"Referer": root + "/login", "User-Agent": "Mozilla/5.0"},
    )
    with opener.open(req, timeout=12) as res:
        final = res.geturl()
    path = urllib.parse.urlparse(final).path.lower()
    if path.endswith("/login") or path.endswith("/signin"):
        raise OSError("login")
    slot["opener"] = opener
    slot["until"] = now_ts + 480
    slot["root"] = root
    slot["sesskey"] = ""
    return opener


def _ints_sesskey(opener, root, pid):
    slot = _INTS.setdefault(pid, {})
    if slot.get("sesskey"):
        return slot["sesskey"]
    try:
        with opener.open(root + "/agent/SMSCDRReports", timeout=12) as res:
            html = res.read(80_000).decode("utf-8", "replace")
    except (TimeoutError, urllib.error.URLError, OSError):
        return ""
    match = re.search(r"sesskey=([A-Za-z0-9]+)", html or "")
    slot["sesskey"] = match.group(1) if match else ""
    return slot["sesskey"]


def _ints_page(opener, root, start, length, f1, f2, pid):
    fields = {
        "fdate1": f1, "fdate2": f2,
        "frange": "", "fclient": "", "fnum": "", "fcli": "",
        "fgdate": "", "fgmonth": "", "fgrange": "", "fgclient": "", "fgnumber": "", "fgcli": "",
        "fg": "0",
        "sEcho": "1", "iDisplayStart": str(start), "iDisplayLength": str(length),
    }
    sesskey = _ints_sesskey(opener, root, pid)
    if sesskey:
        fields["sesskey"] = sesskey
    query = urllib.parse.urlencode(fields)
    req = urllib.request.Request(
        root + "/agent/res/data_smscdr.php?" + query,
        headers={
            "X-Requested-With": "XMLHttpRequest",
            "Referer": root + "/agent/SMSCDRReports",
            "User-Agent": "Mozilla/5.0",
        },
    )
    with opener.open(req, timeout=12) as res:
        raw = res.read(1_500_000).decode("utf-8", "replace")
    if raw.lstrip().startswith("<!"):
        _INTS.setdefault(pid, {})["until"] = 0
        return {}, []
    payload = json.loads(raw)
    rows = []
    for rec in payload.get("aaData") or []:
        if isinstance(rec, (list, tuple)) and len(rec) >= 6:
            rows.append((str(rec[3] or ""), str(rec[2] or ""), str(rec[5] or ""), "", str(rec[0] or "")))
    return payload, rows


def _ints_rows(panel, pages=1):
    pid = int(panel["id"])
    root = _panel_root(panel["base_url"])
    opener = _ints_open(panel)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    f1 = (now_utc - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S")
    f2 = (now_utc + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    probe, _sample = _ints_page(opener, root, 0, 1, f1, f2, pid)
    try:
        total = int(probe.get("iTotalDisplayRecords") or 0)
    except (TypeError, ValueError):
        total = 0
    seen = set()
    rows = []
    end = total
    for _page in range(max(1, int(pages))):
        if end <= 0:
            break
        start = max(end - 200, 0)
        _, fresh = _ints_page(opener, root, start, 200, f1, f2, pid)
        for row in fresh:
            if row in seen:
                continue
            seen.add(row)
            rows.append(row)
        if start == 0:
            break
        end = start
    return rows


def _norm_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00") and len(digits) > 10:
        digits = digits[2:]
    return digits


def _dial_codes(conn):
    cached = getattr(_dial_codes, "cache", None)
    now_ts = time.time()
    if cached and now_ts - cached[0] < 30:
        return cached[1]
    codes = []
    for row in conn.execute("SELECT dial, prefix FROM countries"):
        for raw in (row["dial"], row["prefix"]):
            code = re.sub(r"\D", "", str(raw or ""))
            if code and code not in codes:
                codes.append(code)
    for code in ("880", "264", "251", "222", "225", "213", "212", "386", "591", "84", "63", "60"):
        if code not in codes:
            codes.append(code)
    codes.sort(key=len, reverse=True)
    _dial_codes.cache = (now_ts, tuple(codes))
    return _dial_codes.cache[1]


def _phone_keys(phone, codes=()):
    n = _norm_phone(phone)
    if not n:
        return []
    keys = {n}
    matched = False
    for cc in codes:
        if n.startswith(cc) and len(n) > len(cc) + 6:
            rest = n[len(cc):]
            nat = rest.lstrip("0") or rest
            keys.update({rest, nat, "0" + nat, cc + nat})
            matched = True
            break
    if n.startswith("0") and len(n) >= 8:
        nat = n.lstrip("0")
        keys.add(nat)
        for cc in codes:
            if nat:
                keys.add(cc + nat)
    elif not matched and 8 <= len(n) <= 11:
        for cc in codes:
            keys.add(cc + n)
    return [key for key in keys if 8 <= len(key) <= 16]


def _hold_for(conn, phone):
    exact = _norm_phone(phone)
    codes = _dial_codes(conn)
    keys = _phone_keys(exact, codes)
    if not keys:
        return None
    marks = ",".join("?" for _ in keys)
    rows = list(conn.execute(f"SELECT * FROM otp_hold WHERE phone IN ({marks})", keys).fetchall())
    for row in rows:
        if row["phone"] == exact:
            return row
    if len(exact) >= 8:
        tail = exact[-8:]
        extra = conn.execute("SELECT * FROM otp_hold WHERE phone LIKE ?", ("%" + tail,)).fetchall()
        seen = {row["phone"] for row in rows}
        for row in extra:
            if row["phone"] not in seen:
                rows.append(row)
    if len(rows) == 1:
        return rows[0]
    best, best_len, tied = None, 0, False
    for row in rows:
        stored = _norm_phone(row["phone"])
        span = 0
        while span < len(stored) and span < len(exact) and stored[-1 - span] == exact[-1 - span]:
            span += 1
        if span < 8:
            continue
        if span > best_len:
            best, best_len, tied = row, span, False
        elif span == best_len:
            tied = True
    if best and not tied:
        return best
    return None


def _claim_hold(conn, phone):
    """Current number, or one this user still had during the last 15 minutes."""
    found = _hold_for(conn, phone)
    if found:
        return found
    exact = _norm_phone(phone)
    keys = _phone_keys(exact, _dial_codes(conn))
    if exact and exact not in keys:
        keys.append(exact)
    keys = [key for key in keys if key]
    if not keys:
        return None
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    marks = ",".join("?" for _ in keys)
    row = conn.execute(
        f"""
        SELECT l.user_id, l.phone, l.app_name, l.country_name, u.telegram_id
        FROM otp_log l
        JOIN users u ON u.id=l.user_id
        WHERE l.phone IN ({marks}) AND l.created_at>=? AND u.status='active'
        ORDER BY l.id DESC
        LIMIT 1
        """,
        (*keys, cutoff),
    ).fetchone()
    if not row:
        return None
    country = conn.execute(
        """
        SELECT c.id
        FROM numbers n
        JOIN countries c ON c.id=n.country_id
        LEFT JOIN applications a ON a.id=c.application_id
        WHERE n.phone=?
        ORDER BY CASE WHEN lower(COALESCE(a.name,''))=lower(?) THEN 0 ELSE 1 END,
                 CASE WHEN lower(COALESCE(c.name,''))=lower(?) THEN 0 ELSE 1 END,
                 c.id
        LIMIT 1
        """,
        (row["phone"], row["app_name"] or "", row["country_name"] or ""),
    ).fetchone()
    return {
        "phone": row["phone"],
        "user_id": row["user_id"],
        "telegram_id": str(row["telegram_id"]),
        "app_name": row["app_name"] or "",
        "country_name": row["country_name"] or "",
        "country_id": country["id"] if country else None,
    }


def _remember_otp(conn, key, phone, otp, service, body):
    conn.execute(
        "INSERT OR IGNORE INTO otp_recent(key,phone,otp,service,body,created_at) VALUES(?,?,?,?,?,?)",
        (key, _norm_phone(phone), otp, str(service or "")[:40], str(body or "")[:500], now()),
    )
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("DELETE FROM otp_recent WHERE created_at<?", (cutoff,))


def _same_sim(left, right, codes):
    a = _norm_phone(left)
    b = _norm_phone(right)
    if not a or not b:
        return False
    if a == b or a in _phone_keys(b, codes) or b in _phone_keys(a, codes):
        return True
    return len(a) >= 8 and len(b) >= 8 and a[-8:] == b[-8:]


def _late_bind(conn, tg, user, phones):
    codes = _dial_codes(conn)
    assigned = [_norm_phone(phone) for phone in phones if _norm_phone(phone)]
    if not assigned:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = conn.execute(
        "SELECT phone, otp, service, body FROM otp_recent WHERE created_at>=? ORDER BY created_at",
        (cutoff,),
    ).fetchall()
    for row in rows:
        if not any(_same_sim(row["phone"], phone, codes) for phone in assigned):
            continue
        otp = str(row["otp"] or "")
        if not otp or one(conn, "SELECT id FROM otp_mail WHERE phone=? AND otp=?", (_norm_phone(row["phone"]), otp)):
            continue
        hold = _hold_for(conn, row["phone"])
        if not hold or int(hold["user_id"]) != int(user["id"]):
            continue
        body = str(row["body"] or "")
        if one(conn, "SELECT id FROM otp_mail WHERE user_id=? AND phone=? AND otp=? AND body=?", (hold["user_id"], hold["phone"], otp, str(body or "")[:500])):
            continue
        if one(conn, "SELECT id FROM transactions WHERE idempotency_key=?", (_pay_key(hold["phone"], otp, body),)):
            continue
        try:
            deliver_otp(conn, tg, hold, otp, row["service"], body, group=False)
        except Exception as exc:
            print(f"late otp failed: {type(exc).__name__}", flush=True)


def _stamp_epoch(stamp):
    text = str(stamp or "").strip().replace("Z", "").replace(" ", "T")
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) < 19:
        return 0
    try:
        return datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0


def _collapse_parts(conn, pending):
    """One OTP-bot card for each panel forward. Nothing is merged or dropped."""
    return list(pending)


def maybe_otp(conn, tg):
    global _OTP_POLL_AT
    if time.time() - _OTP_POLL_AT < 0.5:
        return
    _OTP_POLL_AT = time.time()
    _ensure_flow(conn)
    set_setting(conn, "otp_batch", "0")
    panels = conn.execute(
        "SELECT id, name, kind, base_url, username, secret FROM panels WHERE is_enabled=1 AND length(secret)>=4"
    ).fetchall()
    if not panels:
        return
    panels = sorted(panels, key=lambda panel: 0 if str(panel["base_url"] or "").startswith("https://") else 1)
    ctx = ssl.create_default_context() if os.environ.get("TELEGRAM_SSL_VERIFY", "0") == "1" else ssl._create_unverified_context()
    start = (datetime.now(timezone.utc) - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S")
    end = (datetime.now(timezone.utc) + timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")
    for panel in panels:
        rows = []
        if panel["kind"] == "soty":
            if float(_SOTY.get("cool") or 0) > time.time():
                continue
            try:
                deep = time.time() >= float(_SOTY.get("deep") or 0)
                rows = list(_soty_rows(panel, 4 if deep else 1))
                if deep:
                    _SOTY["deep"] = time.time() + 40
            except (TimeoutError, urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
                _SOTY["until"] = 0
                _SOTY["cool"] = time.time() + 45
                continue
        elif panel["kind"] == "user_pass":
            pid = int(panel["id"])
            slot = _INTS.setdefault(pid, {})
            if float(slot.get("cool") or 0) > time.time():
                continue
            try:
                deep = time.time() >= float(slot.get("deep") or 0)
                rows = list(_ints_rows(panel, 4 if deep else 1))
                if deep:
                    slot["deep"] = time.time() + 40
                if not slot.get("ok"):
                    conn.execute("UPDATE panels SET last_status=?, last_sync_at=? WHERE id=?", ("linked", now(), pid))
                    slot["ok"] = True
                    slot["told"] = False
            except (TimeoutError, urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
                slot["until"] = 0
                slot["opener"] = None
                slot["ok"] = False
                slot["cool"] = time.time() + 20
                conn.execute("UPDATE panels SET last_status=?, last_sync_at=? WHERE id=?", ("retry", now(), pid))
                if not slot.get("told"):
                    print("panel fetch failed", pid, flush=True)
                    slot["told"] = True
                continue
        elif str(panel["base_url"] or "").lower().startswith(("http://", "https://")):
            pid = int(panel["id"])
            if float(_API_NEXT.get(pid) or 0) > time.time():
                continue
            packed = []
            payload = {}
            signatures = set()
            deep_api = time.time() >= float(_API_NEXT.get(f"deep{pid}") or 0)
            if deep_api:
                _API_NEXT[f"deep{pid}"] = time.time() + 40
            for page in range(4 if deep_api else 1):
                params = {"token": panel["secret"], "records": "100"}
                if "/api/v1/messages" not in str(panel["base_url"] or ""):
                    params["dt1"] = start
                    params["dt2"] = end
                if page:
                    params.update({"offset": str(page * 200), "start": str(page * 200), "page": str(page + 1)})
                query = urllib.parse.urlencode(params)
                try:
                    with urllib.request.urlopen(panel["base_url"] + ("&" if "?" in panel["base_url"] else "?") + query, timeout=12, context=ctx) as res:
                        payload = json.loads(res.read(1_500_000).decode("utf-8", "replace"))
                except urllib.error.HTTPError as exc:
                    if getattr(exc, "code", 0) == 429:
                        _API_NEXT[pid] = time.time() + 8
                    else:
                        _API_NEXT[pid] = time.time() + 5
                    break
                except (TimeoutError, urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
                    _API_NEXT[pid] = time.time() + 5
                    break
                if isinstance(payload, dict) and str(payload.get("status") or "").lower() == "error":
                    _API_NEXT[pid] = time.time() + 8
                    conn.execute("UPDATE panels SET last_status=?, last_sync_at=? WHERE id=?", ("error", now(), pid))
                    break
                chunk = payload if isinstance(payload, list) else payload.get("data") or payload.get("records") or payload.get("sms") or payload.get("messages") or []
                if isinstance(chunk, dict):
                    chunk = list(chunk.values())
                if not isinstance(chunk, list) or not chunk:
                    break
                signature = json.dumps(chunk[0], default=str)[:180] if chunk else ""
                if signature in signatures:
                    break
                signatures.add(signature)
                packed.extend(chunk)
                try:
                    reported = int((payload or {}).get("count") if isinstance(payload, dict) and payload.get("count") is not None else (payload or {}).get("total") or len(packed))
                except (TypeError, ValueError, AttributeError):
                    reported = len(packed)
                if len(chunk) < 200 or len(packed) >= reported:
                    break
            if not packed and _API_NEXT.get(pid, 0) > time.time():
                continue
            _API_NEXT[pid] = time.time() + (10 if "/api/v1/messages" in str(panel["base_url"] or "") else 1)
            got = len(packed)
            try:
                if isinstance(payload, dict) and payload.get("count") is not None:
                    count = int(payload.get("count"))
                elif isinstance(payload, dict) and payload.get("total") is not None:
                    count = int(payload.get("total"))
                else:
                    count = got
            except (TypeError, ValueError):
                count = got
            if _API_COUNT.get(pid) != count:
                _API_COUNT[pid] = count
                conn.execute("UPDATE panels SET last_status=?, last_sync_at=? WHERE id=?", (f"count {count}", now(), pid))
                print(f"panel count {count}", flush=True)
            for rec in packed if isinstance(packed, list) else []:
                if isinstance(rec, (list, tuple)) and len(rec) >= 3:
                    rows.append((str(rec[0] or ""), str(rec[1] or ""), str(rec[2] or ""), ""))
                elif isinstance(rec, dict):
                    place = str(rec.get("range") or "").split("(")[0].strip().split()
                    rows.append((
                        str(rec.get("cli") or rec.get("sender") or rec.get("service") or ""),
                        str(rec.get("num") or rec.get("number") or rec.get("phone") or ""),
                        str(rec.get("message") or rec.get("sms") or rec.get("body") or rec.get("content") or ""),
                        place[0] if place else "",
                        str(rec.get("time") or rec.get("dt") or ""),
                    ))
        fresh = []
        keyed = []
        for item in rows:
            service, num, body = item[0], item[1], item[2]
            hint = item[3] if len(item) > 3 else ""
            stamp = item[4] if len(item) > 4 else ""
            phone = re.sub(r"\D", "", num)
            if not phone:
                continue
            otp = extract_otp(body)
            old_key = hashlib.sha256(f"{panel['id']}|{phone}|{otp}|{body[:80]}".encode()).hexdigest()
            new_key = hashlib.sha256(f"{panel['id']}|{phone}|{stamp}|{body}".encode()).hexdigest()
            fresh.append((service, phone, body, otp, new_key, old_key, hint, stamp))
            keyed.append(old_key)
            keyed.append(new_key)
        seen_keys = set()
        for offset in range(0, len(keyed), 80):
            chunk = keyed[offset:offset + 80]
            marks = ",".join("?" for _ in chunk)
            for row in conn.execute(f"SELECT key FROM otp_seen WHERE key IN ({marks})", chunk):
                seen_keys.add(row["key"])
        pending = []
        claimed = set()
        remembered = now()
        for service, phone, body, otp, new_key, old_key, hint, stamp in fresh:
            if new_key in seen_keys:
                continue
            if old_key in seen_keys and old_key not in claimed:
                claimed.add(old_key)
                conn.execute("INSERT OR IGNORE INTO otp_seen(key,created_at) VALUES(?,?)", (new_key, remembered))
                continue
            claimed.add(old_key)
            hold = _claim_hold(conn, phone)
            pending.append((service, phone, body, otp, new_key, hold, hint, _stamp_epoch(stamp)))
        pending = _collapse_parts(conn, pending)
        pending.sort(key=lambda item: -item[7])
        seen_now = set()
        sent_cap = 0
        for service, phone, body, otp, key, hold, hint, _epoch in pending:
            if key in seen_now or one(conn, "SELECT key FROM otp_seen WHERE key=?", (key,)):
                continue
            seen_now.add(key)
            sent_cap += 1
            try:
                if otp:
                    _remember_otp(conn, key, phone, otp, service, body)
                shown_service = _panel_service(service, body, hold)
                if hold and otp:
                    if not deliver_otp(conn, tg, hold, otp, service, body):
                        seen_now.discard(key)
                        continue
                elif hold:
                    if not _ping_held(conn, tg, hold, service, body, hint):
                        seen_now.discard(key)
                        continue
                    _PING_AT[phone] = time.time()
                else:
                    if _is_uber(shown_service, body, ""):
                        shown_service = "Uber"
                    face_otp = _face_code(shown_service, body, "", otp)
                    card, kb = otp_face(conn, phone, shown_service, hint, face_otp, True)
                    if not _post_group(conn, tg, card, kb):
                        seen_now.discard(key)
                        continue
                    _note_live(conn, phone, shown_service, hint or _flow_country(conn, phone, None), otp, body=body)
                conn.execute("INSERT OR IGNORE INTO otp_seen(key,created_at) VALUES(?,?)", (key, now()))
            except sqlite3.IntegrityError:
                seen_now.discard(key)
                print("otp item failed: IntegrityError", flush=True)
                continue
            except Exception as exc:
                seen_now.discard(key)
                print(f"otp item failed: {type(exc).__name__}", flush=True)
                continue
            sent_now = int(setting(conn, "otp_batch", "0") or 0) + 1
            set_setting(conn, "otp_batch", str(sent_now))



def maybe_purge_otp_group(conn, tg):
    """Delete OTP group messages after 24 hours. Uses the same bot that posted them."""
    due = int(time.time())
    rows = list(conn.execute(
        "SELECT id, chat_id, message_id, bot_token FROM otp_group_msg WHERE delete_at<=? ORDER BY id LIMIT 40",
        (due,),
    ))
    if not rows:
        return
    for row in rows:
        token = str(row["bot_token"] or "")
        sender = _otp_sender(token) if token else tg
        res = sender.call(
            "deleteMessage",
            {"chat_id": row["chat_id"], "message_id": int(row["message_id"])},
            timeout=8,
        )
        ok = bool(res.get("ok"))
        desc = str(res.get("description") or "").lower()
        gone = any(word in desc for word in ("message to delete not found", "message can't be deleted", "message not found", "chat not found"))
        if ok or gone:
            conn.execute("DELETE FROM otp_group_msg WHERE id=?", (row["id"],))
        else:
            # Retry later; do not block the queue on one stuck row.
            conn.execute(
                "UPDATE otp_group_msg SET delete_at=? WHERE id=?",
                (due + 900, row["id"]),
            )


def maybe_backup(conn, tg):
    chat = setting(conn, "backup_chat", "").strip()
    if not re.fullmatch(r"-?\d{6,20}|@[A-Za-z0-9_]{4,32}", chat):
        link = setting(conn, "backup_link", "").strip()
        resolved = _resolve_chat_id(tg, link)
        if resolved:
            chat = resolved
            set_setting(conn, "backup_chat", chat)
        else:
            uname = _username_from_link(link)
            if not uname:
                return
            chat = f"@{uname}"
    last = int(setting(conn, "backup_last", "0") or 0)
    if int(time.time()) < last:
        return
    try:
        blob = conn.serialize()
    except Exception:
        return
    stamp = datetime.now(BD).strftime("%Y%m%d-%H%M")
    senders = [tg] + [_otp_sender(tok) for tok in _OTP_BOTS if tok and tok != _BOT_TOKEN]
    for sender in senders:
        sent = sender.send_file(chat, f"SMS-HUB-{stamp}.db", blob, "SMS HUB backup", "application/octet-stream")
        if not sent.get("ok"):
            mig = (sent.get("parameters") or {}).get("migrate_to_chat_id")
            if mig:
                chat = str(int(mig))
                set_setting(conn, "backup_chat", chat)
                sent = sender.send_file(chat, f"SMS-HUB-{stamp}.db", blob, "SMS HUB backup", "application/octet-stream")
        if sent.get("ok"):
            set_setting(conn, "backup_last", str(int(time.time()) + 6 * 3600))
            return
    set_setting(conn, "backup_last", str(int(time.time()) + 900))
    print("backup failed", flush=True)


def _verify_connections(conn, tg):
    backup_link = setting(conn, "backup_link", "").strip()
    if not re.fullmatch(r"-?\d{6,20}", setting(conn, "backup_chat", "").strip()) and backup_link:
        resolved_bkp = _resolve_chat_id(tg, backup_link)
        if resolved_bkp:
            set_setting(conn, "backup_chat", resolved_bkp)
            print("backup_chat", resolved_bkp, flush=True)
    otp_link = setting(conn, "otp_group", "").strip()
    if not re.fullmatch(r"-?\d{6,20}", setting(conn, "otp_chat", "").strip()) and otp_link:
        resolved_otp = _resolve_chat_id(tg, otp_link)
        if resolved_otp:
            set_setting(conn, "otp_chat", resolved_otp)
            print("otp_chat", resolved_otp, flush=True)
    fwds = []
    for idx, tok in enumerate(_OTP_BOTS, 1):
        res = _otp_sender(tok).call("getMe", timeout=8)
        info = res.get("result") or {}
        fwds.append({
            "index": idx,
            "ok": bool(res.get("ok")),
            "id": info.get("id"),
            "username": info.get("username") or "",
        })
    me_res = tg.call("getMe", timeout=8)
    me_info = me_res.get("result") or {}
    health = {
        "checked_at": now(),
        "main_bot": {"ok": bool(me_res.get("ok")), "id": me_info.get("id"), "username": me_info.get("username") or ""},
        "forward_bots": fwds,
        "otp_chat": setting(conn, "otp_chat", ""),
        "backup_chat": setting(conn, "backup_chat", ""),
    }
    set_setting(conn, "bot_health_json", json.dumps(health))


def _side(token):
    conn = db()
    tg = Telegram(token)
    while True:
        for job, label in ((maybe_otp, "otp"), (maybe_vanish, "vanish"), (maybe_purge_otp_group, "otp_purge"), (maybe_auto, "auto"), (maybe_backup, "backup"), (run_due, "schedule")):
            try:
                job(conn, tg)
            except Exception as exc:
                print(f"{label} failed: {type(exc).__name__}", flush=True)
        time.sleep(0.2)


_LANE = threading.local()


def _boot_lane(token):
    _LANE.conn = db()
    _LANE.tg = Telegram(token)


def _run_update(update):
    try:
        handle(_LANE.conn, update, _LANE.tg)
    except Exception as exc:
        print(f"update failed: {type(exc).__name__}", flush=True)


def _emoji_ids():
    ids = [str(aid) for aid, _fb in list(ICONS.values()) + list(APPS.values()) if str(aid).isdigit()]
    conn = None
    try:
        conn = db()
        for query in (
            "SELECT icon FROM countries",
            "SELECT icon FROM applications",
        ):
            for row in conn.execute(query):
                icon = str(row["icon"] or "")
                if icon.isdigit():
                    ids.append(icon)
        raw = setting(conn, "menu_json", "")
        try:
            saved = json.loads(raw) if raw else []
        except json.JSONDecodeError:
            saved = []
        for item in saved if isinstance(saved, list) else []:
            icon = str((item or {}).get("icon") or "")
            if icon.isdigit():
                ids.append(icon)
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()
    return list(dict.fromkeys(ids))


def _warm_once():
    """Load official sticker alts. A wrong inner emoji makes the sticker look dead."""
    uniq = _emoji_ids()
    if not uniq or not _BOT_TOKEN:
        return False
    found = {}
    for offset in range(0, len(uniq), 200):
        chunk = uniq[offset:offset + 200]
        try:
            res = Telegram(_BOT_TOKEN).call("getCustomEmojiStickers", {"custom_emoji_ids": chunk}, timeout=20)
        except Exception:
            res = {}
        if not res.get("ok"):
            continue
        for item in res.get("result") or []:
            eid = str(item.get("custom_emoji_id") or "")
            alt = str(item.get("emoji") or "")
            if eid and alt:
                found[eid] = alt
    if not found:
        return False
    with _ALT_LOCK:
        _ALT_CACHE.update(found)
        size = len(_ALT_CACHE)
    if size != getattr(_warm_once, "seen", -1):
        _warm_once.seen = size
        print(f"emoji alts {size}", flush=True)
    return True


def _keep_alts():
    while True:
        try:
            _warm_once()
        except Exception:
            pass
        time.sleep(90)


def main():
    load_env()
    token = load_vault().strip()
    if not token:
        raise SystemExit("Stop.")
    conn = db()
    seed(conn, [])
    for _try in range(5):
        if _warm_once():
            break
        time.sleep(2)
    threading.Thread(target=_keep_alts, daemon=True).start()
    tg = Telegram(token)
    me = tg.call("getMe")
    if not me.get("ok"):
        raise SystemExit(f"Telegram login failed: {me.get('description')}")
    global _BOT_LINK
    username = str((me.get("result") or {}).get("username") or "").strip()
    if username:
        _BOT_LINK = f"https://t.me/{username}"
    _verify_connections(conn, tg)
    tg.call("deleteWebhook", {"drop_pending_updates": False})
    tg.call("setMyCommands", {"commands": [
        {"command": "start", "description": "Open SMS HUB"},
    ]})
    tg.call("deleteMyCommands", {"scope": {"type": "chat", "chat_id": int(OWNER_ID)}})
    print("online", flush=True)
    threading.Thread(target=_side, args=(token,), daemon=True).start()
    pool = ThreadPoolExecutor(max_workers=12, initializer=_boot_lane, initargs=(token,))
    offset = 0
    while True:
        try:
            updates = tg.call("getUpdates", {"offset": offset, "timeout": 20, "allowed_updates": ["message", "callback_query", "my_chat_member"]}, timeout=30)
            if not updates.get("ok"):
                time.sleep(2)
                continue
            batch = updates.get("result") or []
            if not batch:
                continue
            offset = int(batch[-1]["update_id"]) + 1
            list(pool.map(_run_update, batch, chunksize=1))
        except Exception as exc:
            print(f"poll failed: {type(exc).__name__}", flush=True)
            time.sleep(2)
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            pool = ThreadPoolExecutor(max_workers=12, initializer=_boot_lane, initargs=(token,))


if __name__ == "__main__":
    main()
