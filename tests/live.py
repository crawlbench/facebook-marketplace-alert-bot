"""One real search with the key in CB_KEY. Fails when the answer no longer has what the bot reads. Costs 1 credit."""

import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import bot  # noqa: E402

listings = bot.find_listings(os.environ["CB_KEY"], {"place": "Austin, Texas", "words": "chair", "radius_km": 60})
if not listings:
    sys.exit("No chair for sale near Austin: the search is broken.")
for listing in listings:
    assert listing["id"].isdigit() and listing["url"].endswith(listing["id"]), listing["id"]
    assert listing["posted_at"] is None or datetime.fromisoformat(listing["posted_at"]), listing["id"]
    assert len(bot.describe(listing).split("\n")) == 3, listing["id"]
print(f"{len(listings)} listings, each with what the bot reads.")
