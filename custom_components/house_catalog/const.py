"""Names, and the one address that this integration talks to."""

import os

DOMAIN = "house_catalog"

# The only place that anything is sent to. The variable is for tests.
ADDRESS = os.environ.get("HOUSE_CATALOG_ADDRESS", "https://house-ingest.ext.r167.dev")

# Whose commands are run: the catalog's public keys (Ed25519, the 32 bytes in base64)
# by key ID. They are here, beside the address, and are never taken from the catalog's
# answers. There can be two while one replaces the other. With none, every command is
# refused.
COMMAND_KEYS: dict[str, str] = {
    # TODO(release): the catalog's production key goes here, as "key ID": "base64".
}

# Of the config entry: data
CONF_KEY = "key"
CONF_SOURCE = "source_id"
CONF_HOUSE = "house"
# and options.
CONF_ROOMS = "rooms"
CONF_CONTROL = "control"
CONF_ASSISTANTS = "assistants"

# In CONF_ROOMS, for what is in no area.
NO_AREA = "no_area"
