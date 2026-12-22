# House Capture

Make a measured 3D model of your house, and a list of what is in it, by walking through it with an iPhone. Claude Code turns the walks and your laser readings into both. A house catalog keeps them, and Home Assistant adds what your devices are doing.

| Folder | What it is | You need |
|---|---|---|
| [`app/`](app/README.md) | **Room Capture**, the iPhone app that records a walk: photos, depth, video, the path of the camera and what you say | An iPhone Pro with LiDAR, iOS 26 or later |
| [`skill/`](skill/SKILL.md) | **The skill for Claude Code** that reads the walks and builds and checks the model, with its scripts and an example house | Claude Code, Python 3.11 to 3.15 |
| [`custom_components/house_catalog/`](custom_components/house_catalog/README.md) | **House Catalog for Home Assistant**, which shows your lights, locks and leak sensors in the catalog and, if you allow it, turns lights on and off | Home Assistant 2026.11 or later |

The catalog itself is a server that is not in this repository. The app and the integration need an account on one. The skill's scripts also work without it, on walks and readings in a folder.

## How it fits together

1. You walk through the rooms with Room Capture and tap Capture at what matters. The recording stays on the phone until you upload or share it.
2. Claude Code, with the skill, takes the walls, openings and heights out of the recording, asks you for the few laser measurements that are missing, and builds the model.
3. The catalog shows the model and the records: rooms, breakers, outlets, appliances and how they connect.
4. Home Assistant sends the catalog the state of the devices in the rooms that you choose.

## Install

**Home Assistant.** Under Settings, Marketplace, select **Add from link** and enter `https://github.com/R167/house-capture`. Install House Catalog, then add it under Settings, Devices & services. [All steps, and what is sent](custom_components/house_catalog/README.md).

**The skill.** In Claude Code:

    /plugin marketplace add R167/house-capture
    /plugin install house-capture@house-capture

The scripts need some Python packages: see [Set it up](skill/references/local.md#set-it-up).

**Room Capture.** Our build goes out by invitation through TestFlight and sends to our catalog. For your own catalog, [build it with Xcode](app/README.md#set-up).

## License

Apache 2.0
