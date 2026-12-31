# Changelog

## 0.6.0

- Covers follow the sun: choose where the windows of each room face
- They close shortly before the sun comes in on a warm day, and open again once it has left
- In winter, covers open to let the sun heat the room
- A sensor with the rain total of the day can be used: it only rains while the total goes up

## 0.5.0

- Laundry: hour by hour drying simulation, with the time it will be dry and when to bring it in
- Laundry: settings for the sun, the wind, the roof and the usual load
- New airing sensor, with the rooms to air and the mould risk
- Forecasts work again: they were read in a way that Home Assistant removed in 2024
- Notifications: far fewer and shorter, grouped by advice, quiet at night
- The confidence is lower when there is no forecast
- Rain no longer closes the covers during the day
- A rain sensor now wins over the weather service
- The Configure button is back, and optional entities can be left empty
- The export and import actions work again
- States, settings and notifications in English and French
- Temperatures in °F and wind in other units are converted
- Requires Home Assistant 2026.3
