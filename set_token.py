"""Save main bot token, forward bot tokens, and admin credentials for SMS HUB."""
import ctypes
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOX = HERE / "d.bin"


def _load_env():
    for env_path in (HERE / ".env", HERE.parent / ".env"):
        if not env_path.exists():
            continue
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _dpapi_lock(data: bytes) -> bytes:
    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]

    src = ctypes.create_string_buffer(data, len(data))
    incoming = DATA_BLOB(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    outgoing = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(incoming), None, None, None, None, 0, ctypes.byref(outgoing)):
        raise OSError("dpapi")
    try:
        return ctypes.string_at(outgoing.pbData, outgoing.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(outgoing.pbData)


def write_vault(token: str, admin_id: str, password: str, forward_bots: list[str]) -> None:
    token = token.strip()
    admin_id = admin_id.strip()
    forwards = [item.strip() for item in forward_bots if item.strip() and ":" in item.strip()]
    if ":" not in token or not admin_id.isdigit():
        raise SystemExit("Need a BotFather token and a numeric Telegram user id.")
    pw_bytes = (password or "changeme12").encode()
    if len(pw_bytes) < 8:
        raise SystemExit("Admin password must be at least 8 characters.")
    salt = secrets.token_bytes(16)
    iters = 200_000
    digest = hashlib.pbkdf2_hmac("sha256", pw_bytes, salt, iters)
    packed = {
        "a": token,
        "b": forwards,
        "c": salt.hex(),
        "d": digest.hex(),
        "e": iters,
        "f": max(8, len(pw_bytes)),
        "g": admin_id,
    }
    raw = json.dumps(packed).encode()
    if os.name == "nt":
        raw = _dpapi_lock(raw)
    BOX.write_bytes(raw)
    if os.name != "nt":
        BOX.chmod(0o600)


def main():
    _load_env()
    if len(sys.argv) >= 3:
        token = sys.argv[1].strip()
        admin_id = sys.argv[2].strip()
        password = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("ADMIN_PASSCODE", "changeme12")
        fwd_raw = sys.argv[4] if len(sys.argv) > 4 else os.environ.get("FORWARD_BOT_TOKENS", "")
    else:
        token = os.environ.get("MAIN_BOT_TOKEN", "").strip()
        admin_id = os.environ.get("ADMIN_TELEGRAM_ID", "").strip()
        password = os.environ.get("ADMIN_PASSCODE", "") or "changeme12"
        fwd_raw = os.environ.get("FORWARD_BOT_TOKENS", "")
    if not token or not admin_id:
        print("Usage: python3 set_token.py BOT_TOKEN ADMIN_TELEGRAM_ID [admin_password] [fwd_token1,fwd_token2]")
        raise SystemExit(2)
    forwards = [item.strip() for item in fwd_raw.replace("\n", ",").split(",") if item.strip()]
    write_vault(token, admin_id, password, forwards)
    print(f"Saved vault for SMS HUB ({len(forwards)} forward bots configured).")


if __name__ == "__main__":
    main()
