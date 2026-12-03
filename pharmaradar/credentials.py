"""Write-only OS credential settings. There is deliberately no file fallback."""

import base64
import hashlib
import json
import os
import re
import sys
from urllib.request import Request, build_opener, HTTPRedirectHandler

from .packages import Problem

SERVICE = "PharmaRadar"
ID = "OPENFDA_API_KEY"


def vault():
    # Pin the backend. Auto-discovery may choose third-party plaintext backends.
    try:
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring as Backend
        elif sys.platform == "darwin":
            from keyring.backends.macOS import Keyring as Backend
        elif sys.platform == "linux":
            from keyring.backends.SecretService import Keyring as Backend
        else:
            return None
        if Backend.priority > 0:
            return Backend()
    except Exception:
        pass
    return None


def current():
    env = os.getenv(ID)
    if env:
        return env, "Переменная окружения", False
    try:
        backend = vault()
        if backend:
            return backend.get_password(SERVICE, ID), "Хранилище ОС", True
    except Exception:
        pass
    return None, "Хранилище ОС недоступно", False


def settings():
    value, storage, editable = current()
    return [
        dict(
            id=ID,
            name="openFDA",
            description="Необязательный ключ для повышенного лимита запросов к маркировке FDA в карте терапии.",
            configured=bool(value),
            storage=storage,
            editable=editable,
        )
    ]


def change(ident, value):
    if ident != ID:
        raise Problem("Неизвестный источник.")
    if value is not None and not re.fullmatch(r"[a-zA-Z0-9_-]{6,256}", value):
        raise Problem("Недопустимый формат ключа.")
    previous, _, editable = current()
    if not editable:
        raise Problem("Разблокируй хранилище ОС и проверь переменные окружения.")
    try:
        backend = vault()
        if value is not None:
            backend.set_password(SERVICE, ID, value)
        elif previous:
            backend.delete_password(SERVICE, ID)
    except Exception:
        raise Problem("Хранилище ОС отклонило изменение.") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def discovery_loader(url):
    from radar.therapy_discovery import FDA, get_json

    if not url.startswith(FDA + "?"):
        return get_json(url)
    value = current()[0]
    if not value:
        return get_json(url)
    try:
        encoded = base64.b64encode((value + ":").encode()).decode("ascii")
        request = Request(url)
        request.add_unredirected_header("Authorization", "Basic " + encoded)
        with build_opener(NoRedirect()).open(request, timeout=20) as f:
            raw = f.read(12_000_001)
        if len(raw) > 12_000_000 or value.encode() in raw or encoded.encode() in raw:
            raise ValueError
        return json.loads(raw), hashlib.sha256(raw).hexdigest()
    except Exception:
        raise OSError("openFDA не вернул данные. Проверь ключ или лимит запросов.") from None
