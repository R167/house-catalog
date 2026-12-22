# House Catalog

A house catalog keeps what is known about a house: its rooms, breakers, outlets, appliances and how they connect, with a measured 3D model. This is the home of what fills it: an iPhone app, a skill for Claude Code with a library for its slowest step, and an integration for Home Assistant.

| Folder | What it is | You need |
|---|---|---|
| [`app/`](app/README.md) | **Room Capture**, the iPhone app that records a walk: photos, depth, video, the path of the camera and what you say | An iPhone Pro with LiDAR, iOS 26 or later |
| [`skill/`](skill/SKILL.md) | **house-capture**, the skill for Claude Code that reads the walks and builds and checks the model, with its scripts and an example house | Claude Code, Python 3.11 to 3.15 |
| [`core/`](core/README.md) | **The library** in Rust, with a Python module, that turns the depth of a walk into one point cloud. The skill works without it, more slowly | Nothing, or a Rust compiler to build it |
| [`custom_components/house_catalog/`](custom_components/house_catalog/README.md) | **House Catalog for Home Assistant**, which shows your lights, locks and leak sensors in the catalog and, if you allow it, turns lights on and off | Home Assistant 2026.11 or later |

The catalog server itself is not in this repository. The app and the integration need an account on one. The skill's scripts also work without it, on walks and readings in a folder.

## How it fits together

1. You walk through the rooms with Room Capture and tap Capture at what matters. The recording stays on the phone until you upload or share it.
2. Claude Code, with the skill, takes the walls, openings and heights out of the recording, asks you for the few laser measurements that are missing, and builds the model.
3. The catalog shows the model and the records: rooms, breakers, outlets, appliances and how they connect.
4. Home Assistant sends the catalog the state of the devices in the rooms that you choose.

## Install

**Home Assistant.** Under Settings, Marketplace, select **Add from link** and enter `https://github.com/R167/house-catalog`. Install House Catalog, then add it under Settings, Devices & services. [All steps, and what is sent](custom_components/house_catalog/README.md).

**The skill.** In Claude Code:

    /plugin marketplace add R167/house-catalog
    /plugin install house-capture@house-catalog

The scripts need some Python packages: see [Set it up](skill/references/local.md#set-it-up).

**Room Capture.** Our build goes out by invitation through TestFlight and sends to our catalog. For your own catalog, [build it with Xcode](app/README.md#set-up).

## License

Apache 2.0
