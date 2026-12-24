import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead, InvalidURL
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import bot  # noqa: E402

TELEGRAM = {"bot_token": "1:abc", "chat_id": "42"}
DISCORD = {"webhook_url": "https://discord.com/api/webhooks/1/abc"}
SLACK = {"webhook_url": "https://hooks.slack.com/services/T/B/abc"}
CHAIR = {"place": "Austin, Texas", "words": "herman miller aeron", "radius_km": 60, "price_max": 600}
DESK = {"place": "Austin, Texas", "words": "standing desk"}


def listing(number, title="Herman Miller Aeron", minutes_old=0, **changes):
    posted = datetime.now(timezone.utc) - timedelta(minutes=minutes_old)
    return {
        "id": str(number),
        "url": f"https://www.facebook.com/marketplace/item/{number}",
        "title": title,
        "price": {"amount": 450.0, "currency": "USD", "was": None},
        "posted_at": posted.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "place": {"name": "Austin, Texas", "distance_km": 12.4},
    } | changes


class FakeWeb:
    """Stands in for Crawlbench and the three channels."""

    def __init__(self):
        self.listings = {}
        self.refusals = {}
        self.searches = []
        self.messages = []

    def refuse(self, host, *answers):
        """Each answer is (status, body, headers), or an exception. The last one repeats."""
        self.refusals[host] = list(answers)

    def open(self, request, timeout):
        url = urlparse(request.full_url)
        if url.hostname == "api.crawlbench.com":
            self.searches.append((parse_qs(url.query), request.headers))
        answers = self.refusals.get(url.hostname)
        if answers:
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(answer, Exception):
                raise answer
            if answer:
                status, body, headers = answer
                raise HTTPError(request.full_url, status, "", headers, io.BytesIO(body.encode()))
        if url.hostname == "api.crawlbench.com":
            words = parse_qs(url.query)["query"][0]
            return io.BytesIO(json.dumps({"data": self.listings.get(words, [])}).encode())
        self.messages.append((request.full_url, json.loads(request.data)))
        return io.BytesIO(b"")


class BotTest(unittest.TestCase):
    def setUp(self):
        self.web = FakeWeb()
        self.sleeps = []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory_file = Path(folder.name) / "memory.db"
        self.enterContext(mock.patch("urllib.request.urlopen", self.web.open))
        self.enterContext(mock.patch("time.sleep", self.sleeps.append))
        self.log = self.enterContext(redirect_stdout(io.StringIO()))

    def start(self, searches=(CHAIR,), **settings):
        """A bot as it is after a start or a restart: only the memory file carries over."""
        settings = settings or {"telegram": TELEGRAM}
        memory = bot.Memory(self.memory_file)
        self.addCleanup(memory.db.close)
        return bot.Bot({"api_key": "cb_live_x", "check_every_minutes": 60, "searches": list(searches)} | settings, memory)

    def hosts(self):
        return [urlparse(address).hostname for address, _ in self.web.messages]

    def texts(self):
        texts = [body.get("text") or body.get("content") for _, body in self.web.messages]
        self.web.messages.clear()
        return texts

    def test_the_first_check_sends_one_message_and_no_listing(self):
        self.web.listings = {CHAIR["words"]: [listing(n) for n in range(96)], DESK["words"]: [listing(200)]}
        self.start([CHAIR, DESK]).check()
        self.assertEqual(self.texts(), ["It works. Listings already up: 97. You get a message for each new one."])

    def test_a_new_listing_is_sent_once_even_after_a_restart(self):
        self.web.listings[CHAIR["words"]] = [listing(1)]
        self.start().check()
        self.web.listings[CHAIR["words"]] = [listing(3, "Third"), listing(2, "Second"), listing(1)]
        self.texts()
        self.start().check()
        self.assertEqual([text.split("\n")[0] for text in self.texts()], ["Second", "Third"])
        self.start().check()
        self.assertEqual(self.texts(), [])

    def test_a_listing_two_searches_find_is_sent_once(self):
        bot_ = self.start([CHAIR, DESK])
        bot_.check()
        self.texts()
        self.web.listings = {CHAIR["words"]: [listing(5)], DESK["words"]: [listing(5)]}
        bot_.check()
        self.assertEqual(len(self.texts()), 1)

    def test_an_old_listing_facebook_shows_late_is_not_sent(self):
        bot_ = self.start()
        bot_.check()
        self.texts()
        self.web.listings[CHAIR["words"]] = [listing(1, minutes_old=60 * 24 * 90)]
        bot_.check()
        self.assertEqual(self.texts(), [])

    def test_a_search_or_a_channel_added_later_starts_with_its_own_message(self):
        self.web.listings = {CHAIR["words"]: [listing(1)], DESK["words"]: [listing(2), listing(3)]}
        self.start().check()
        self.texts()
        self.start([CHAIR, DESK], telegram=TELEGRAM, discord=DISCORD).check()
        self.assertEqual(self.hosts(), ["api.telegram.org", "discord.com"])
        self.assertEqual(
            self.texts(), [f"It works. Listings already up: {count}. You get a message for each new one." for count in (2, 3)]
        )

    def test_a_channel_or_a_search_that_comes_back_does_not_send_what_it_missed(self):
        both = {"telegram": TELEGRAM, "discord": DISCORD}
        self.start([CHAIR, DESK], **both).check()
        self.start([CHAIR], telegram=TELEGRAM).check()
        self.texts()
        self.web.listings = {CHAIR["words"]: [], DESK["words"]: [listing(n) for n in range(40)]}
        self.start([CHAIR, DESK], **both).check()
        self.assertEqual(
            self.texts(), ["It works. Listings already up: 40. You get a message for each new one."] * 2
        )

    def test_a_search_sends_the_settings_and_the_key(self):
        self.start().check()
        params, headers = self.web.searches[0]
        self.assertEqual(
            {name: values[0] for name, values in params.items()},
            {
                "place": "Austin, Texas", "query": "herman miller aeron", "match": "words", "newest": "true",
                "max_pages": "1", "radius_km": "60", "price_max": "600",
            },
        )
        self.assertEqual(headers["Authorization"], "Bearer cb_live_x")

    def test_no_credits_is_said_once_with_the_link_and_the_bot_slows_down(self):
        bot_ = self.start()
        self.assertEqual(bot_.check(), 60)
        self.texts()
        self.web.refuse("api.crawlbench.com", (402, '{"error":{"code":"credits_exhausted","message":"None left."}}', {}))
        self.assertEqual(bot_.check(), 360)
        self.assertEqual(self.start().check(), 360)
        self.assertEqual(
            self.texts(),
            ["Your Crawlbench credits ran out, so alerts are paused. Add credits: https://crawlbench.com/pricing#marketplace-api"],
        )
        self.assertEqual(self.sleeps, [])

        self.web.refusals.clear()
        self.assertEqual(bot_.check(), 60)
        self.web.refuse("api.crawlbench.com", (402, "{}", {}))
        bot_.check()
        self.assertEqual(len(self.texts()), 1)

    def test_no_credits_stops_the_other_searches_too(self):
        self.web.refuse("api.crawlbench.com", (402, "{}", {}))
        self.start([CHAIR, DESK]).check()
        self.assertEqual(len(self.web.searches), 1)

    def test_a_wrong_key_says_what_to_do(self):
        self.web.refuse("api.crawlbench.com", (401, "{}", {}))
        self.assertEqual(self.start().check(), 360)
        self.assertEqual(
            self.texts(),
            ["Crawlbench refused your api_key, so alerts are paused. Copy it again into settings.toml and restart."],
        )

    def test_a_right_key_with_no_credits_says_so_after_a_wrong_key(self):
        self.web.refuse("api.crawlbench.com", (401, "{}", {}), (402, "{}", {}))
        self.start().check()
        self.start().check()
        self.assertEqual(self.texts(), [bot.KEY_REFUSED, bot.NO_CREDITS])

    def test_a_key_that_may_not_search_says_why(self):
        why = "This key is for Crawlbench Deals."
        self.web.refuse("api.crawlbench.com", (403, json.dumps({"error": {"message": why}}), {}))
        self.assertEqual(self.start().check(), 360)
        self.assertEqual(self.texts(), [f"Alerts are paused. Crawlbench says: {why}"])

    def test_when_facebook_does_not_answer_the_bot_waits_and_tries_again(self):
        busy = (503, '{"error":{"message":"Facebook did not answer. Try again in 30 seconds."}}', {"Retry-After": "30"})
        self.web.refuse("api.crawlbench.com", busy, None)
        self.start().check()
        self.assertEqual(self.sleeps, [30])
        self.assertEqual(len(self.texts()), 1)

    def test_after_three_tries_it_says_why_and_leaves_it_for_the_next_check(self):
        busy = (503, '{"error":{"message":"Facebook did not answer. Try again in 30 seconds."}}', {"Retry-After": "30"})
        self.web.refuse("api.crawlbench.com", busy)
        self.assertEqual(self.start().check(), 60)
        self.assertEqual(len(self.web.searches), 3)
        self.assertEqual(self.texts(), [])
        self.assertIn("herman miller aeron in Austin, Texas: Facebook did not answer.", self.log.getvalue())

    def test_no_connection_is_not_a_crash(self):
        for error in (URLError("offline"), IncompleteRead(b"{")):
            self.web.refuse("api.crawlbench.com", error)
            self.start().check()
            self.assertIn(f"No connection ({type(error).__name__})", self.log.getvalue())

    def test_a_refused_message_names_the_channel_and_is_sent_when_the_channel_works(self):
        bot_ = self.start(telegram=TELEGRAM, discord=DISCORD)
        bot_.check()
        self.texts()
        self.web.listings[CHAIR["words"]] = [listing(7)]
        self.web.refuse("api.telegram.org", (401, '{"description":"Unauthorized"}', {}))
        bot_.check()
        self.assertEqual(self.hosts(), ["discord.com"])
        self.assertIn("telegram did not take the message. Check [telegram] in settings.toml.", self.log.getvalue())
        self.assertNotIn("1:abc", self.log.getvalue())

        self.web.messages.clear()
        self.web.refusals.clear()
        bot_.check()
        self.assertEqual(self.hosts(), ["api.telegram.org"])

    def test_a_message_whose_reply_never_comes_is_not_sent_again(self):
        bot_ = self.start()
        bot_.check()
        self.web.listings[CHAIR["words"]] = [listing(7)]
        with mock.patch.object(self.web, "open", wraps=self.web.open) as sent:
            self.web.refuse("api.telegram.org", TimeoutError("timed out"))
            with mock.patch("urllib.request.urlopen", sent):
                bot_.check()
                bot_.check()
        to_telegram = [call for call in sent.call_args_list if "telegram" in call.args[0].full_url]
        self.assertEqual(len(to_telegram), 1)

    def test_a_secret_is_never_in_the_log(self):
        self.start(discord={"webhook_url": "https://discord.com/api/web hooks/SECRET"}).check()
        with mock.patch("urllib.request.urlopen", side_effect=InvalidURL("bad URL .../SECRET")):
            self.start(discord={"webhook_url": "https://discord.com/SECRET"}).check()
        self.assertNotIn("SECRET", self.log.getvalue())

    def test_each_channel_gets_its_own_message(self):
        title = "<!channel> [Free] *Aeron* & more"
        bot_ = self.start(telegram=TELEGRAM, discord=DISCORD, slack=SLACK)
        bot_.check()
        self.texts()
        self.web.listings[CHAIR["words"]] = [listing(8, title)]
        bot_.check()
        rest = "\n450 USD · Austin, Texas, 12 km away\nhttps://www.facebook.com/marketplace/item/8"
        self.assertEqual(
            self.web.messages,
            [
                ("https://api.telegram.org/bot1:abc/sendMessage", {"chat_id": "42", "text": title + rest}),
                (DISCORD["webhook_url"], {
                    "content": r"<!channel> \[Free\] \*Aeron\* & more" + rest,
                    "allowed_mentions": {"parse": []},
                }),
                (SLACK["webhook_url"], {"text": "&lt;!channel&gt; [Free] *Aeron* &amp; more" + rest}),
            ],
        )

    def test_a_price_cut_and_missing_facts_read_well(self):
        cut = listing(1, price={"amount": 1200.0, "currency": "CAD", "was": 1500.0}, place={"name": "Toronto", "distance_km": None})
        self.assertEqual(bot.describe(cut).split("\n")[1], "1,200 CAD (was 1,500) · Toronto")
        bare = listing(1, price={"amount": None, "currency": None, "was": None}, place={"name": None, "distance_km": None})
        self.assertEqual(bot.describe(bare).split("\n")[1], "No price · Place not shown")

    def test_with_no_channel_it_writes_to_the_terminal(self):
        self.start(telegram={}).check()
        self.assertIn("It works. Listings already up: 0.", self.log.getvalue())


class SettingsTest(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.toml"
            if text is not None:
                path.write_text(text)
            return bot.load_settings(path)

    def refused(self, text):
        with self.assertRaises(SystemExit) as stopped:
            self.load(text)
        return str(stopped.exception)

    def test_the_example_works_once_it_has_a_key(self):
        example = (ROOT / "settings.example.toml").read_text()
        settings = self.load(example.replace('api_key = ""', 'api_key = " cb_live_x\\n"'))
        self.assertEqual(settings, {
            "api_key": "cb_live_x", "check_every_minutes": 60, "searches": [CHAIR], "telegram": {}, "discord": {}, "slack": {},
        })
        self.assertIn("api_key is empty", self.refused(example))

    def test_a_mistake_is_named(self):
        self.assertIn("There is no settings.toml", self.refused(None))
        self.assertIn("typing mistake", self.refused("api_key = "))
        search = '\n[[searches]]\nplace = "Austin"\nwords = "desk"\n'
        for text, words in {
            "": "needs a [[searches]] block",
            search.replace("[[searches]]", "[searches]"): "needs a [[searches]] block",
            '[[searches]]\nplace = "Austin"': "needs a place and words",
            search + "max_price = 5": "A search has max_price.",
            "check_every_minutes = 0" + search: "check_every_minutes must be a whole number",
            'check_every_minutes = "15"' + search: "check_every_minutes must be a whole number",
            '[telegram]\nbot_token = "1:a"\nchat_id = ""' + search: "[telegram] needs bot_token and chat_id",
            '[slack]\nwebhook = "https://x"' + search: "[slack] needs webhook_url",
            '[discord]\nwebhook_url = "discord.com/x"' + search: "[discord] must start with https://",
        }.items():
            with self.subTest(words):
                self.assertIn(words, self.refused(f'api_key = "x"\n{text}'))


class OldPythonTest(unittest.TestCase):
    def test_says_which_python_it_needs(self):
        old = "import sys; sys.modules['tomllib'] = None; import bot"
        run = subprocess.run([sys.executable, "-c", old], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertTrue(run.stderr.startswith("The bot needs Python 3.11 or later."), run.stderr)


if __name__ == "__main__":
    unittest.main()
