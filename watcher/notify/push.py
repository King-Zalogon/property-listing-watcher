"""Instant push channels (Issue #239): a Telegram bot and ntfy, one rich message per unit.

A ``PushMessage`` is channel-neutral; each channel renders it its own way. Transports are plain
callables ``(method, url, json=..., headers=...) -> status code``, so tests pass a fake one and
nothing leaves the machine. These go to the owner's own bot/topic, never to a crawled site.
"""
import html
from dataclasses import dataclass, field

from django.conf import settings


@dataclass
class PushMessage:
    title: str                 # "NEW · Departamento · Villa Urquiza · USD 78.500"
    lines: list = field(default_factory=list)   # facts, deal, why it matched
    url: str = ""              # the source listing
    app_url: str = ""          # our page for it (web viewer, else the local app)
    photo_url: str = ""        # the source's main photo URL (never downloaded or stored)
    tags: tuple = ("house",)

    def text(self):
        return "\n".join(line for line in self.lines if line)


def httpx_transport(method, url, json=None, headers=None):
    import httpx

    response = httpx.request(method, url, json=json, headers=headers or {}, timeout=20)
    return response.status_code


class TelegramChannel:
    """Bot API ``sendPhoto`` (caption, max 1024 chars) or ``sendMessage``; HTML parse mode."""

    name = "telegram"
    CAPTION_MAX = 1024

    def __init__(self, token, chat_id, transport=httpx_transport):
        self.token, self.chat_id, self.transport = token, chat_id, transport

    def render(self, msg):
        links = " · ".join(f'<a href="{html.escape(u, quote=True)}">{label}</a>'
                           for label, u in (("Ver", msg.app_url), ("Fuente", msg.url)) if u)
        body = "\n".join([f"<b>{html.escape(msg.title)}</b>", html.escape(msg.text()), links]).strip()
        return body

    def send(self, msg):
        body = self.render(msg)
        base = f"https://api.telegram.org/bot{self.token}"
        if msg.photo_url and len(body) <= self.CAPTION_MAX:
            payload = {"chat_id": self.chat_id, "photo": msg.photo_url, "caption": body, "parse_mode": "HTML"}
            if self.transport("POST", f"{base}/sendPhoto", json=payload) < 300:
                return True
            # A photo Telegram can't fetch must not lose the alert: fall back to text.
        payload = {"chat_id": self.chat_id, "text": body, "parse_mode": "HTML",
                   "disable_web_page_preview": not msg.photo_url}
        return self.transport("POST", f"{base}/sendMessage", json=payload) < 300


class NtfyChannel:
    """ntfy JSON publish: title, message, click (our page), attach (the photo URL), a source button."""

    name = "ntfy"

    def __init__(self, server, topic, token="", transport=httpx_transport):
        self.server, self.topic, self.token, self.transport = server, topic, token, transport

    def render(self, msg):
        payload = {"topic": self.topic, "title": msg.title, "message": msg.text() or msg.title,
                   "tags": list(msg.tags)}
        if msg.app_url or msg.url:
            payload["click"] = msg.app_url or msg.url
        if msg.photo_url:
            payload["attach"] = msg.photo_url
        if msg.url:
            payload["actions"] = [{"action": "view", "label": "Fuente", "url": msg.url}]
        return payload

    def send(self, msg):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        return self.transport("POST", self.server, json=self.render(msg), headers=headers) < 300


def configured_channels(transport=httpx_transport):
    """The channels PW_PUSH turns on that have their secrets; [] = push alerts are off."""
    w = settings.WATCHER
    channels = []
    for name in w.get("PUSH_CHANNELS", []):
        if name == "telegram" and w.get("TELEGRAM_BOT_TOKEN") and w.get("TELEGRAM_CHAT_ID"):
            channels.append(TelegramChannel(w["TELEGRAM_BOT_TOKEN"], w["TELEGRAM_CHAT_ID"], transport))
        elif name == "ntfy" and w.get("NTFY_TOPIC"):
            channels.append(NtfyChannel(w["NTFY_URL"], w["NTFY_TOPIC"], w.get("NTFY_TOKEN", ""), transport))
    return channels
