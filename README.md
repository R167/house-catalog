# House Catalog for Home Assistant

Shows in a house catalog what your devices show in Home Assistant: which lights are on, whether the doors are locked, where a leak sensor is wet. You choose the rooms. It sends to `https://house-ingest.ext.r167.dev`, and the catalog gets no access to your Home Assistant.

This version can't control any device. A later one will be able to turn on and off the lights and switches that you choose for it. That will be a list of its own in the settings of House Catalog, empty at first: sharing a room will not let the catalog control anything in it.

You need Home Assistant 2026.11 or later, and an admin of your house in the catalog, which may be you.

## Install

Home Assistant 2026.11 and later have HACS built in, as the Marketplace. Add this repository there as a custom repository:

1. Under Settings, Marketplace, select **Add from link**, enter `https://github.com/R167/house-catalog-homeassistant`, and select **Add**. If you have not connected a GitHub account, it asks you to do that first.
2. Open House Catalog in the list and install it. Restart Home Assistant if it asks you to. After copying by hand, always restart it.
3. Under Settings, Devices & services, choose Add integration, then House Catalog.
4. Choose **Approve in the browser**, and approve in the catalog. If you opened Home Assistant at an address that the internet can reach, the catalog asks an admin once whether to save that address for the house, and then the browser comes straight back. Otherwise it returns through My Home Assistant, which may ask you for the address. If you sign in to the catalog in another browser, choose **Use a code**: an admin of the house gets one in the catalog under Data sources. It works once, for one hour.
5. Choose the rooms to share.

Without the Marketplace, copy `custom_components/house_catalog` into the `custom_components` folder of your configuration, and go on with step 2. Then you also copy every update.

## What is sent

When you connect, the version of House Catalog and an ID made from the ID of your installation, which can't be turned back into it. The version is sent again each time it starts or connects anew, so that the catalog shows the one you have now. If you approve in the browser, also the address at which you opened Home Assistant. After that, only from the rooms you chose. "No area" is one of them, and is off at first. A room that you add to Home Assistant later is not shared until you choose it.

| | When | What |
|---|---|---|
| Devices | At the start and when they change | Name, room, floor, maker, model, serial number, network (MAC) address, and the names and IDs of the entities below |
| Values | When they change, within 5 seconds. Temperature, humidity and power once a minute, if they changed | Only of devices that have a record in the catalog |

Entities that are shared:

- on or off: lights, switches, fans, humidifiers and media players
- locks, doors, windows, garage doors, gates, blinds and valves
- leak sensors
- what a thermostat does, such as heating
- temperature, humidity and power

If a device is in a room that you did not choose, but one of its entities is in a room that you did, that entity is sent with the name of the device.

It keeps one connection to the catalog open, so while nothing changes, nothing of the above is sent. After an interruption everything in the table is sent again. If no connection can be kept open, it sends each change by itself, a short sign of life every minute and everything every hour, and tries the connection again after 10 to 20 minutes.

## What is never sent

- People, phones, cars, tags, and what your router says about the devices on your network
- Cameras, motion and presence
- Alarms, calendars and lists
- What a media player plays
- Entities that you hid or disabled, settings, and anything else not listed above
- Your street address, your users, and the name of your Home Assistant

The whole list is in [`shared.py`](custom_components/house_catalog/shared.py). An entity that `_kind` doesn't know there is not sent.

Everybody with access to your house in the catalog sees what you share. Locks and lights say something about whether somebody is at home.

## Security

- The connection has a key that can only send, and only for this house. Home Assistant stores it like the passwords of other integrations, in `.storage/core.config_entries` and in your backups.
- An admin of the house can replace the key or remove this Home Assistant in the catalog. The old key stops at once.
- Everything goes over HTTPS to `https://house-ingest.ext.r167.dev`, which is set in [`const.py`](custom_components/house_catalog/const.py). It opens no port, and this version takes no commands: over the open connection the catalog can only answer, and say that something changed there, such as which devices have a record.
- Like every custom integration, it runs with full access to your Home Assistant. It is about 1,300 lines and needs no other packages, so you or Claude Code can read all of it before you install it, and the changes before you update.

A prompt for Claude Code, in a copy of this repository:

> Read every file in custom_components/house_catalog. Tell me what leaves my Home Assistant, where it goes, and whether anything there contradicts the README.

## When something is wrong

If nothing arrives for a few minutes, Home Assistant shows the last error under Settings, Repairs. **Download diagnostics** in the menu of House Catalog has the last error, when it last sent something, whether the connection is open or why not, and how many devices are shared. It has no key, no names and no values.

After an outage, at most 5 minutes later, everything is sent again as it is then. What changed during it is not sent later.

If the catalog no longer accepts the key, Home Assistant asks you to connect again. Your rooms stay.

## Change the rooms

Settings, Devices & services, House Catalog, then the gear. An AI assistant that is connected to your Home Assistant and may change its settings can do it for you: the field is `rooms`, with the IDs of the areas, and `no_area`. The devices and values of a room that you untick are deleted from the catalog.

## Stop sending

To stop for a while, choose **Disable** in the menu of House Catalog under Settings, Devices & services. Nothing is sent until you enable it again. What was already sent stays in the catalog.

To stop for good:

1. Settings, Devices & services, House Catalog, then **Delete** in its menu. The key stops at once, and nothing is sent after that.
2. Uninstall House Catalog in the Marketplace, or delete the folder `custom_components/house_catalog`. Then restart Home Assistant.
3. To delete what was already sent, an admin removes this source in the catalog, under Data sources.

## Development

[`protocol/ingest.proto`](protocol/ingest.proto) describes every message, and [`protocol/returns.json`](protocol/returns.json) the addresses to which the catalog sends the browser back without having saved them. Both are copies of the catalog's.

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-test.txt
.venv/bin/pytest
```

The tests send to `tests/receiver.py`, which checks each message against `ingest.proto`. It also runs by itself, to try a Home Assistant with `HOUSE_CATALOG_ADDRESS=http://localhost:8099`.

## License

Apache 2.0
