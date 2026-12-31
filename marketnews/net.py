"""通信。拒否されたら回避せず、失敗として扱う。"""
import json
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from .config import USER_AGENT

MAX_BYTES = 20_000_000


class FetchError(Exception):
    """画面に出してよい説明だけを持つ。URLにはキーが含まれうるため入れない。"""


def fetch(url, body=None, timeout=40):
    headers = {"User-Agent": USER_AGENT}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(
                urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
            raw = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code}") from None
    except (OSError, ValueError) as e:
        raise FetchError(f"通信エラー（{type(e).__name__}）") from None
    if len(raw) > MAX_BYTES:
        raise FetchError("応答が大きすぎる")
    return raw


def parse_xml(raw):
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise FetchError("想定外のXML")
    try:
        return ET.fromstring(raw.strip())
    except (ET.ParseError, LookupError, ValueError):
        raise FetchError("XMLを読めない") from None
