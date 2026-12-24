# Facebook Marketplace alert bot

Sends each new Facebook Marketplace listing for your searches to Telegram, Discord or Slack. For people who want alerts from their own code. No Facebook login, no browser.

![A new listing in a chat: Herman Miller Aeron Chairs, 330 USD, Cedar Park, Texas](docs/alert.png)

## Which one do I need?

| You want | Use |
| --- | --- |
| Alerts from your own code, in Telegram, Discord or Slack | [facebook-marketplace-alert-bot](https://github.com/crawlbench/facebook-marketplace-alert-bot) |
| Marketplace inside Claude, ChatGPT or Cursor | [facebook-marketplace-mcp](https://github.com/crawlbench/facebook-marketplace-mcp) |
| Listings in your own app, a sheet or n8n | [facebook-marketplace-scraper-api](https://github.com/crawlbench/facebook-marketplace-scraper-api) |
| Alerts with a price check, an assistant and a team, and nothing to run | [Crawlbench Deals](https://crawlbench.com/signup?utm_source=github&utm_campaign=facebook-marketplace-alert-bot) |

## Start in three steps

You need [Docker](https://docs.docker.com/get-started/get-docker/), or Python 3.11 or later.

1. [Sign up](https://crawlbench.com/marketplace-api/signup?utm_source=github&utm_campaign=facebook-marketplace-alert-bot) and copy your key. You get 100 free credits, no card.

2. Get the bot and make your settings file.

   ```bash
   git clone https://github.com/crawlbench/facebook-marketplace-alert-bot.git
   cd facebook-marketplace-alert-bot
   cp settings.example.toml settings.toml
   ```

   Open `settings.toml`, paste your key in `api_key`, and change the search to what you want.

3. Start it.

   ```bash
   docker compose up
   ```

   Without Docker: `python3 bot.py`

The first check remembers what is already up and sends one "It works" message. After that you get one message for each new listing. With no channel filled in, messages show in the terminal.

To leave it running, press Ctrl+C, then run `docker compose up -d`. To see what it says, run `docker compose logs -f`. A restart never sends a listing twice.

## Connect a channel

Fill in one or more in `settings.toml`, then run `docker compose restart`.

**Telegram**

1. Write `/newbot` to [@BotFather](https://t.me/BotFather) and copy the token into `bot_token`.
2. Send your new bot any message.
3. Open `https://api.telegram.org/bot<your token>/getUpdates` and copy the number after `"chat":{"id":` into `chat_id`.

**Discord:** in your channel's settings open Integrations, then Webhooks. Make one and copy its URL into `webhook_url`.

**Slack:** make an [incoming webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/) for your channel and copy its URL into `webhook_url`.

## What it costs

Each check costs 1 credit for each search. A check that gets no answer is free.

| One search, checked every | Credits a day | Credits in 30 days |
| --- | --- | --- |
| 60 minutes (the default) | 24 | 720 |
| 15 minutes | 96 | 2,880 |
| 5 minutes | 288 | 8,640 |

So 100 free credits last one search about 4 days at the default. The $39 a month plan has 25,000 credits: two searches every 5 minutes use 17,280. [See all plans](https://crawlbench.com/pricing?utm_source=github&utm_campaign=facebook-marketplace-alert-bot#marketplace-api).

## Settings

| Setting | What it does |
| --- | --- |
| `api_key` | Your Crawlbench key. |
| `check_every_minutes` | How often it checks. 60 when left out. |
| `place` | A city with its state or country, like `Austin, Texas` or `Melbourne, Australia`. |
| `words` | A listing must have all of them in its title or description. |
| `radius_km` | Optional. How far from the place, 1 to 500. 60 km is about 37 miles. |
| `price_max` | Optional. The highest price, in the place's own currency. |

For more searches, add more `[[searches]]` blocks.

## Common errors

| It says | What to do |
| --- | --- |
| Your Crawlbench credits ran out | [Add credits](https://crawlbench.com/pricing?utm_source=github&utm_campaign=facebook-marketplace-alert-bot#marketplace-api). The bot tries again every 6 hours, or at once when you restart it. |
| Crawlbench refused your api_key | Copy the key again into `settings.toml` and restart. |
| Facebook could not be read just now | Nothing. It cost no credit, and the next check reads again. |
| place matches several places | Use one of the names it lists in `place`. |
| telegram did not take the message | Check that channel's lines in `settings.toml`. A listing that is still up is sent once the channel works. |

## When Deals is the better choice

This bot tells you a listing is new. It does not tell you if the price is good. [Crawlbench Deals](https://crawlbench.com/signup?utm_source=github&utm_campaign=facebook-marketplace-alert-bot) shows each listing next to the usual price, has an assistant that reviews it, lets a team share the work, and runs without a computer of yours.

## Help

Open an issue here, or [write to us](https://crawlbench.com/contact?utm_source=github&utm_campaign=facebook-marketplace-alert-bot).

Not affiliated with Meta or Facebook. [MIT licence](LICENSE).
