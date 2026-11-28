"""Read-only FastConnect v3 REST client shared by the collector and EOD check."""
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from radar import BLOCKS, load_env

BASE = "https://api.ssi.com.vn/api/v3/"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(route, *, params=None, payload=None, token=None):
    url = BASE + route
    if params:
        url += "?" + urlencode(params)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    with build_opener(NoRedirect()).open(Request(url, data=data, headers=headers), timeout=15) as response:
        if response.status == 204:
            return {"code": 204, "data": []}
        return json.load(response)


def credentials():
    load_env()
    key, secret = (os.getenv(name, "").strip() for name in ("SSI_API_KEY", "SSI_API_SECRET"))
    if not key or not secret:
        raise ValueError("Thiếu SSI_API_KEY hoặc SSI_API_SECRET trong .env.")
    return {"apiKey": key, "apiSecret": secret}


def authenticate(keys):
    try:
        result = request("auth/token", payload=keys)
    except HTTPError as error:
        if error.code in {400, 401, 403}:
            raise PermissionError("SSI từ chối thông tin xác thực.") from None
        raise
    token = result.get("accessToken")
    if not isinstance(token, str) or not token:
        raise PermissionError("SSI không cấp token dữ liệu thị trường.")
    return token


def securities_catalog(token):
    catalog = {}
    for board in BLOCKS:
        data = request("data/securitiesByBoard", params={"board": board}, token=token)
        if not isinstance(data, list) or not data:
            raise ValueError("SSI không trả danh mục " + board)
        catalog[board] = data
    return catalog
