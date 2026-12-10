"""The Bot Limit's bounds, in a module of their own so Organizations and Tiers can name
them without importing Agents."""

# How many Bots a Parent Agent may hold starts here at every layer (an Organization's own,
# its Tier's, the platform's default), and can be set no higher than MAX_BOT_LIMIT: a Bot's
# slot names its ports, trigger BOT_TRIGGER_BASE_PORT + slot and live BOT_LIVE_BASE_PORT +
# slot (8100 and 8110), and past 10 the two meet.
DEFAULT_BOT_LIMIT = 5
MAX_BOT_LIMIT = 10
