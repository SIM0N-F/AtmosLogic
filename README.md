# AtmosLogic

<p align="center">
  <img src="custom_components/atmoslogic/brand/logo.png" alt="AtmosLogic logo" width="420">
</p>

**Weather-Based Environmental Advisor for Home Assistant**

AtmosLogic is a Home Assistant custom integration that turns indoor climate data, outdoor weather data, and a few user preferences into simple recommendations:

- open or close windows
- open or close covers
- whether the home is in a comfortable, cooling, heating, or preserve mode
- when to hang the laundry, when it will be dry and when to bring it in
- which rooms need a few minutes of fresh air

This version is intentionally advisory only. It does not control any equipment directly. Instead, it exposes a small set of rich `sensor` entities that you can reuse in your own Home Assistant automations.

## Features

- HACS-compatible custom integration
- Config Flow setup from the Home Assistant UI
- No YAML required
- Pure recommendation engine separated from Home Assistant code
- English and French translations
- Basic unit tests
- GitHub Actions validation workflow

## Installation

### Option 1: HACS custom repository

1. Add this repository as a custom repository in HACS.
2. Choose the category `Integration`.
3. Install `AtmosLogic`.
4. Restart Home Assistant.
5. Go to **Settings > Devices & services > Add integration** and configure AtmosLogic.

### Option 2: Manual installation

1. Copy the `custom_components/atmoslogic/` directory into your Home Assistant `custom_components/` folder.
2. Restart Home Assistant.
3. Add the integration from **Settings > Devices & services**.

## Configuration

AtmosLogic asks for:

- indoor temperature entity
- outdoor temperature entity
- target temperature, default `21 °C`

Optional inputs:

- indoor humidity entity
- outdoor humidity entity
- rain entity
- average wind entity
- wind gust entity
- brightness or solar radiation entity
- climate entity
- weather entity

Optional tuning:

- comfort margin, default `0.5 °C`
- strong wind threshold
- high humidity threshold
- rain threshold
- mode: `auto`, `summer`, or `winter`
- laundry module toggle
- windows module toggle
- covers module toggle
- optional binary sensors toggle
- notifications toggle
- per-rule notification toggles for windows, covers, and laundry
- where your clothesline is (sun, wind, roof) and your usual load
- optional Home Assistant rooms, discovered from your Areas and linked to the temperature sensor configured on each Area
- export/import services for backup and restore

After the integration is created, you can reopen its options from **Settings > Devices & services > AtmosLogic > Configure** to adjust thresholds and feature toggles.
The configuration dialog now starts with a small menu, so the room management panel is separate from the rest of the settings.
You can add, remove, or edit monitored Areas from that dedicated Rooms panel, then link a temperature sensor for each one.
You can also reconfigure the integration from the device page when Home Assistant exposes the reconfigure action for the device.

## Laundry

AtmosLogic simulates the drying hour by hour. It starts with your own sensors (the weather now), then follows the hourly forecast of the weather entity.

For each hour it computes how much water the sun, the wind and the dry air take from the fabric. The laundry must be dry before the rain and before the dew of the evening. So it never tells you to hang it at night, or an hour before.

In **Configure > Clothesline**, set:

- the sun: all day, morning only, afternoon only, or always in the shade
- the wind: open, normal or sheltered
- if it is protected from the rain
- your usual load: light, normal or heavy

`sensor.atmoslogic_laundry` says if it would dry when hung now. Its attributes give the details, for the usual load and in `loads` for the three of them:

| Attribute | Meaning |
|---|---|
| `dries_if_hung_now` | Dry in time if hung now |
| `dry_at` | When it would be dry |
| `dry_percent` | How dry it would be at the end |
| `bring_in_before`, `bring_in_reason` | When to bring it in, because of `rain` or `night` |
| `best_start`, `best_dry_at` | The next good time, within 3 days |

Your weather entity needs an hourly forecast. Without it, AtmosLogic falls back on the older and simpler score.

The drying times are estimates. The fabric, the spin speed and the space between clothes also matter.

## Covers

In **Configure > Rooms**, choose where the windows of each room face. AtmosLogic then computes when the sun reaches them:

- on a warm day, it advises to close the covers shortly before the sun comes in, and to open them once it has left
- in winter, it advises to open them while the sun can heat the room
- a passing cloud changes nothing
- strong wind always closes them

The room sensor shows it in `sun_on_windows`: sun on the windows `now`, `until` when, or its `next_start`. Trees, houses and roof overhangs are not known.

Without directions, AtmosLogic uses the same advice for every room.

## Airing

`sensor.atmoslogic_airing` compares the water in the air inside and outside. Cold air holds little water: even on a wet winter day, a few minutes with the windows open can dry a room.

The humidity sensor of each room is found alone: the one chosen in the Area, or the one on the same device as the temperature sensor. The attributes give the rooms to air, for how long, and an estimate of the mould risk on a cold wall.

## Entities

### Sensors

- `sensor.atmoslogic_home`
- `sensor.atmoslogic_laundry`
- `sensor.atmoslogic_airing`
- one `sensor.atmoslogic_<area>` per configured Home Assistant Area
  - each room sensor exposes the current mode plus detailed attributes

### Binary sensors

- optional, disabled by default
- `binary_sensor.atmoslogic_open_windows_recommended`
- `binary_sensor.atmoslogic_close_windows_recommended`
- `binary_sensor.atmoslogic_open_covers_recommended`
- `binary_sensor.atmoslogic_close_covers_recommended`
- `binary_sensor.atmoslogic_good_for_laundry`
  - these expose custom Material Design icons such as `mdi:window-open-variant`

## Notifications

AtmosLogic can also send notifications automatically when a recommendation becomes active.

The messages are short, and AtmosLogic only writes when there is something to do:

- an advice must hold for 15 minutes before it is sent
- "close the windows" is only sent after "open the windows", and "open the covers" only after "close the covers"
- rooms with the same advice share one message
- the laundry is mentioned once a day at most
- nothing is sent between 23:00 and 7:00, except to close the windows before rain or strong wind

For example:

> **Open the windows**
> Bedroom, Office · 19° outside

Each kind of advice can be turned off, and you can choose between one advice per room or one for the home.

If the standard `notify.notify` service is not available, AtmosLogic falls back to a persistent notification so you still see the alert inside Home Assistant.

For quick access from the device page, the notification settings are available in a dedicated Notifications panel and as config switches inside the AtmosLogic device.

Notifications are in French if Home Assistant is in French, and in English otherwise.

Room management lives in the dedicated `Rooms` panel in the integration options, where you can add or edit one temperature sensor per Home Assistant Area.

If you prefer, you can still use the exposed sensors and binary sensors inside your own Home Assistant automations.

Room recommendations follow the Areas configured in Home Assistant. For each selected area, AtmosLogic uses the temperature sensor selected in the dedicated Rooms panel, and falls back to the Home Assistant Area temperature sensor when available.

## Export and Import

AtmosLogic exposes two Home Assistant services:

- `atmoslogic.export_configuration`
- `atmoslogic.import_configuration`

`export_configuration` creates a persistent notification containing a JSON backup of the selected config entry.

`import_configuration` accepts that JSON back and either:

- creates a new AtmosLogic config entry, or
- replaces an existing one if you pass `entry_id`

This is useful for moving a setup between Home Assistant instances or restoring a known-good configuration.

## Quick logic summary

- If indoor temperature is above target plus margin, the integration favors cooling.
- If indoor temperature is below target minus margin, it favors heating.
- Windows close when rain or strong wind is detected.
- Covers close when it is hot outside and the home needs cooling, or in strong wind. Rain alone does not close them.
- Covers open when the home needs heating and sunlight is available.
- Laundry is rated by the drying simulation described above.

## Development

The recommendation logic lives in:

- [`custom_components/atmoslogic/recommendation_engine.py`](custom_components/atmoslogic/recommendation_engine.py)

The Home Assistant-facing layer lives in:

- [`custom_components/atmoslogic/coordinator.py`](custom_components/atmoslogic/coordinator.py)
- [`custom_components/atmoslogic/sensor.py`](custom_components/atmoslogic/sensor.py)
- [`custom_components/atmoslogic/binary_sensor.py`](custom_components/atmoslogic/binary_sensor.py)

Run the basic tests with:

```bash
python -m unittest discover -s tests -p "test_*.py"
pip install pytest-homeassistant-custom-component
python -m pytest tests/ha -o asyncio_mode=auto
```

## Notes

- This is a first functional version, not a complete automation platform.
- It is designed to stay advisory so you can build your own automations on top of the recommendation entities.
