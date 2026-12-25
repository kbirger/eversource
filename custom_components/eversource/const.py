"""Constants for the Eversource integration."""

from datetime import timedelta

DOMAIN = "eversource"

CONF_TOTP_SECRET = "totp_secret"
CONF_ACCOUNT = "account"
CONF_TOWN_ID = "town_id"
CONF_TOWN_NAME = "town_name"
CONF_RATE_CLASS = "rate_class"
CONF_AREA = "area"

# The library cache lasts 24 hours, so most updates make no request.
UPDATE_INTERVAL = timedelta(hours=6)
