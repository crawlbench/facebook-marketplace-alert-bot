"""Sends new Facebook Marketplace listings to Telegram, Discord or Slack.

Reads settings.toml and remembers what it sent in memory.db, both next to this file.
"""

import http.client
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("The bot needs Python 3.11 or later. Get it at https://www.python.org/downloads or run: docker compose up")

HERE = Path(__file__).parent
SEARCH_URL = "https://api.crawlbench.com/v1/marketplace/search"
ADD_CREDITS_URL = "https://crawlbench.com/pricing#marketplace-api"
GET_KEY_URL = "https://crawlbench.com/marketplace-api/signup"
SEARCH_SETTINGS = {"place", "words", "radius_km", "price_max"}
CHANNEL_SETTINGS = {"telegram": {"bot_token", "chat_id"}, "discord": {"webhook_url"}, "slack": {"webhook_url"}}
PAUSED_MINUTES = 6 * 60
NO_CREDITS = f"Your Crawlbench credits ran out, so alerts are paused. Add credits: {ADD_CREDITS_URL}"
KEY_REFUSED = "Crawlbench refused your api_key, so alerts are paused. Copy it again into settings.toml and restart."


class CallFailed(Exception):
    """A request got no answer, or the answer was no."""

    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


class Paused(Exception):
    """The key is refused or has no credits left, so calling again soon is no use."""


def log(text):
    print(f"{datetime.now():%H:%M} {text}", flush=True)


def call(url, body=None, headers={}):
    """Sends a request and returns the answer's text. Tries three times when the other side is busy."""
    data = json.dumps(body).encode() if body else None
    headers = {"User-Agent": "facebook-marketplace-alert-bot", "Content-Type": "application/json"} | headers
    for tries_left in (2, 1, 0):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=60) as answer:
                return answer.read().decode()
        except urllib.error.HTTPError as error:
            failed = CallFailed(error.code, error.read().decode(errors="replace"))
            wait = float(error.headers.get("Retry-After") or 5)
        except (OSError, http.client.HTTPException, ValueError) as error:
            if body and isinstance(error, (TimeoutError, ConnectionError)):
                return ""  # The message went out and only the reply is missing. Sending again could repeat it.
            # Only the error's name: its text can hold the address, and a channel's address holds its secret.
            failed = CallFailed(None, f"No connection ({type(error).__name__})")
            wait = 5
        if not tries_left or (failed.status and failed.status < 500 and failed.status != 429):
            raise failed
        time.sleep(wait)


# Crawlbench


def find_listings(api_key, search):
    """The newest listings for one search, oldest first. Costs 1 credit."""
    params = {"place": search["place"], "query": search["words"], "match": "words", "newest": "true", "max_pages": 1}
    params |= {name: search[name] for name in ("radius_km", "price_max") if name in search}
    try:
        answer = call(f"{SEARCH_URL}?{urllib.parse.urlencode(params)}", headers={"Authorization": f"Bearer {api_key}"})
    except CallFailed as error:
        if error.status == 402:
            raise Paused(NO_CREDITS)
        if error.status == 401:
            raise Paused(KEY_REFUSED)
        if error.status == 403:
            raise Paused(f"Alerts are paused. Crawlbench says: {error_message(error)}")
        raise CallFailed(error.status, error_message(error))
    return json.loads(answer)["data"][::-1]


def error_message(error):
    try:
        return json.loads(str(error))["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return str(error)


def describe(listing):
    price, place = listing["price"], listing["place"]
    cost = f"{price['amount']:,.0f} {price['currency']}" if price["amount"] else "No price"
    if price["was"]:
        cost += f" (was {price['was']:,.0f})"
    where = place["name"] or "Place not shown"
    if place["distance_km"]:
        where += f", {place['distance_km']:.0f} km away"
    return f"{listing['title']}\n{cost} · {where}\n{listing['url']}"


# Channels


def telegram(settings, text):
    call(f"https://api.telegram.org/bot{settings['bot_token']}/sendMessage", {"chat_id": settings["chat_id"], "text": text})


def discord(settings, text):
    text = re.sub(r"([\\*_`~|\[\]])", r"\\\1", text)
    call(settings["webhook_url"], {"content": text, "allowed_mentions": {"parse": []}})


def slack(settings, text):
    call(settings["webhook_url"], {"text": text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")})


def terminal(settings, text):
    print(f"\n{text}\n", flush=True)


CHANNELS = {"telegram": telegram, "discord": discord, "slack": slack, "terminal": terminal}


# The bot


class Memory:
    """What the bot already did, in a file, so a restart repeats nothing."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS done (channel TEXT, kind TEXT, what TEXT, at TEXT, PRIMARY KEY (channel, kind, what))"
        )

    def add(self, channel, kind, what):
        """True when this is the first time."""
        now = datetime.now(timezone.utc).isoformat()
        return self.db.execute("INSERT OR IGNORE INTO done VALUES (?, ?, ?, ?)", (channel, kind, what, now)).rowcount == 1

    def remove(self, channel, kind, what):
        self.db.execute("DELETE FROM done WHERE channel = ? AND kind = ? AND what = ?", (channel, kind, what))

    def all(self, kind):
        """When each one was added, by channel and what."""
        rows = self.db.execute("SELECT channel, what, at FROM done WHERE kind = ?", (kind,))
        return {(channel, what): datetime.fromisoformat(at) for channel, what, at in rows}


class Bot:
    def __init__(self, settings, memory):
        self.settings = settings
        self.memory = memory
        self.channels = [name for name in CHANNEL_SETTINGS if settings.get(name)] or ["terminal"]
        self.searches = {json.dumps(search, sort_keys=True): search for search in settings["searches"]}
        for channel, name in memory.all("search"):
            if channel not in self.channels or name not in self.searches:
                memory.remove(channel, "search", name)  # If it comes back later, it starts fresh.

    def check(self):
        """Runs every search and sends what is new. Returns the minutes to wait before the next check."""
        found, paused = {}, None
        for name, search in self.searches.items():
            title = f"{search['words']} in {search['place']}"
            try:
                found[name] = find_listings(self.settings["api_key"], search)
                log(f"{title}: {len(found[name])} listings")
            except Paused as reason:
                paused = str(reason)
                log("Paused: no credits left, or the key was refused.")
                break
            except CallFailed as error:
                log(f"{title}: {error}")

        for channel in self.channels:
            try:
                self.deliver(channel, found, paused)
            except CallFailed as error:
                log(f"{channel} did not take the message. Check [{channel}] in settings.toml. It said: {error}")

        minutes = self.settings["check_every_minutes"]
        return max(minutes, PAUSED_MINUTES) if paused else minutes

    def deliver(self, channel, found, paused):
        started = self.memory.all("search")
        starting = [name for name in found if (channel, name) not in started]
        if starting:
            count = sum(len(found[name]) for name in starting)
            self.send(channel, f"It works. Listings already up: {count}. You get a message for each new one.")
        for name in starting:
            for listing in found[name]:
                self.memory.add(channel, "listing", listing["id"])
            self.memory.add(channel, "search", name)

        for name, listings in found.items():
            for listing in listings if name not in starting else []:
                # Facebook sometimes shows an old listing late. It is not new.
                posted = listing["posted_at"] and datetime.fromisoformat(listing["posted_at"])
                if not posted or posted > started[channel, name] - timedelta(hours=1):
                    self.send_once(channel, "listing", listing["id"], describe(listing))

        if paused:
            self.send_once(channel, "pause", paused, paused)
        elif found:
            for _, reason in self.memory.all("pause"):
                self.memory.remove(channel, "pause", reason)

    def send(self, channel, text):
        CHANNELS[channel](self.settings.get(channel), text)

    def send_once(self, channel, kind, what, text):
        """Remembers before it sends, so a crash can never send twice. Forgets when the channel says no."""
        if not self.memory.add(channel, kind, what):
            return
        try:
            self.send(channel, text)
        except CallFailed:
            self.memory.remove(channel, kind, what)
            raise


def load_settings(path):
    if not path.exists():
        sys.exit("There is no settings.toml. Copy settings.example.toml to settings.toml and fill it in.")
    try:
        settings = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        sys.exit(f"settings.toml has a typing mistake: {error}")
    if problem := find_mistake(settings):
        sys.exit(f"settings.toml: {problem}")
    return settings


def find_mistake(settings):
    """Tidies the settings and returns what is wrong with them, if anything."""
    settings["api_key"] = str(settings.get("api_key", "")).strip()
    if not settings["api_key"]:
        return f"api_key is empty. Get one with 100 free credits: {GET_KEY_URL}"

    minutes = settings.setdefault("check_every_minutes", 60)
    if type(minutes) is not int or minutes < 1:
        return "check_every_minutes must be a whole number, 1 or more."

    for channel, names in CHANNEL_SETTINGS.items():
        filled = {name: str(value).strip() for name, value in settings.get(channel, {}).items() if value}
        settings[channel] = filled
        if filled and filled.keys() != names:
            return f"[{channel}] needs {' and '.join(sorted(names))}, and nothing else."
        if not filled.get("webhook_url", "https://").startswith("https://"):
            return f"The webhook_url in [{channel}] must start with https://"

    searches = settings.get("searches")
    if not searches or type(searches) is not list:
        return "It needs a [[searches]] block, with two brackets on each side."
    for search in searches:
        if not search.get("place") or not search.get("words"):
            return "Every [[searches]] block needs a place and words."
        if unknown := search.keys() - SEARCH_SETTINGS:
            return f"A search has {', '.join(sorted(unknown))}. It can have {', '.join(sorted(SEARCH_SETTINGS))}."


def main():
    bot = Bot(load_settings(HERE / "settings.toml"), Memory(HERE / "memory.db"))
    log(f"Sending to {', '.join(bot.channels)}.")
    while True:
        minutes = bot.check()
        log(f"Next check in {minutes} minutes.")
        time.sleep(minutes * 60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Stopped.")
