"""Names, and the one address that this integration talks to."""

import os

DOMAIN = "house_catalog"

# The only place that anything is sent to. The variable is for tests.
ADDRESS = os.environ.get("HOUSE_CATALOG_ADDRESS", "https://house-ingest.ext.r167.dev")

# Of the config entry: data
CONF_KEY = "key"
CONF_SOURCE = "source_id"
CONF_HOUSE = "house"
# and options.
CONF_ROOMS = "rooms"

# In CONF_ROOMS, for what is in no area.
NO_AREA = "no_area"
