"""Decide which notifications are worth sending, and write them.

The advice of each room can change many times a day. A notification is only
useful when there is something to do, so:

- an advice must hold for a while before it is announced
- "close" is only said after "open" was said, and the reverse for the covers
- rooms with the same advice share one line
- nothing is sent at night, except to close the windows before rain or wind
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .models import AtmosLogicConfig, AtmosLogicRecommendation

HOLD = timedelta(minutes=15)
# Advice nearly ready joins the message that is about to leave.
JOIN = timedelta(minutes=5)
REPEAT = timedelta(hours=2)
FORGET = timedelta(hours=12)
QUIET_FROM = 23
QUIET_UNTIL = 7
HOME = "home"
URGENT_REASONS = ("strong_wind_detected", "rain_detected")

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "window_open": "Open the windows",
        "window_close": "Close the windows",
        "cover_open": "Open the covers",
        "cover_close": "Close the covers",
        "laundry": "Hang the laundry",
        "outside": "{}° outside",
        "sun_until": "sun until {}",
        "sun_left": "the sun has left",
        "strong_wind_detected": "strong wind",
        "rain_detected": "rain",
        "dry": "dry around {}, bring it in before {}",
        "good": "good conditions outside",
        "home": "Home",
        "comfort": "comfort",
        "cool_house": "cool the house",
        "heat_house": "heat the house",
        "preserve_cool": "keep the house cool",
        "preserve_heat": "keep the heat in",
        "ventilate": "ventilate",
        "colon": ": ",
    },
    "fr": {
        "window_open": "Ouvrir les fenêtres",
        "window_close": "Fermer les fenêtres",
        "cover_open": "Ouvrir les volets",
        "cover_close": "Fermer les volets",
        "laundry": "Étendre le linge",
        "outside": "{}° dehors",
        "sun_until": "soleil jusqu’à {}",
        "sun_left": "le soleil est passé",
        "strong_wind_detected": "vent fort",
        "rain_detected": "pluie",
        "dry": "sec vers {}, à rentrer avant {}",
        "good": "bonnes conditions dehors",
        "home": "Maison",
        "comfort": "confort",
        "cool_house": "rafraîchir",
        "heat_house": "chauffer",
        "preserve_cool": "garder la fraîcheur",
        "preserve_heat": "garder la chaleur",
        "ventilate": "ventiler",
        "colon": " : ",
    },
}


@dataclass(slots=True, frozen=True)
class AtmosLogicNotification:
    """One message, ready to send."""

    title: str
    message: str


@dataclass(slots=True)
class _Advice:
    """What a recommendation currently asks for one topic."""

    action: str | None
    reason: str | None = None


def _advice(topic: str, recommendation: AtmosLogicRecommendation) -> _Advice:
    if topic == "laundry":
        return _Advice("laundry" if recommendation.good_for_laundry else None)
    if topic == "window":
        opened, closed = recommendation.open_windows_recommended, recommendation.close_windows_recommended
    else:
        opened, closed = recommendation.open_covers_recommended, recommendation.close_covers_recommended
    if closed:
        reasons = (recommendation.details.get("reasons") or {}).get(topic) or []
        return _Advice(f"{topic}_close", next((reason for reason in URGENT_REASONS if reason in reasons), None))
    return _Advice(f"{topic}_open" if opened else None)


def _is_quiet(now: datetime) -> bool:
    return now.hour >= QUIET_FROM or now.hour < QUIET_UNTIL


class NotificationPlanner:
    """Remember what was said, to only say what is new."""

    def __init__(self) -> None:
        self._since: dict[str, tuple[str | None, datetime]] = {}
        self._said: dict[str, tuple[str, datetime]] = {}

    def as_dict(self) -> dict[str, list[str]]:
        """Return what was said, to keep it over a restart."""

        return {key: [action, when.isoformat()] for key, (action, when) in self._said.items()}

    def restore(self, data: Mapping[str, Any] | None) -> None:
        """Load what was said before a restart."""

        for key, value in (data or {}).items():
            try:
                self._said[key] = (str(value[0]), datetime.fromisoformat(value[1]))
            except (IndexError, KeyError, TypeError, ValueError):
                continue

    def _is_news(self, topic: str, key: str, action: str, since: datetime, now: datetime) -> bool:
        said = self._said.get(key)
        if topic == "laundry":
            return said is None or said[1].astimezone(now.tzinfo).date() != now.date()
        if said is not None and said[0] == action:
            # Say it again only after a real break, half a day later.
            return since > said[1] and now - said[1] >= FORGET
        if action in ("window_close", "cover_open"):
            # Nobody was asked to do the opposite: nothing to undo.
            return said is not None
        return said is None or now - said[1] >= REPEAT

    def update(
        self,
        config: AtmosLogicConfig,
        now: datetime,
        home: AtmosLogicRecommendation,
        rooms: Mapping[str, AtmosLogicRecommendation] | None = None,
        *,
        language: str | None = "en",
    ) -> AtmosLogicNotification | None:
        """Return the message to send now, if any."""

        if not config.notifications_enabled:
            self._since.clear()
            return None

        places = dict(rooms or {}) if config.notify_room_recommendations else {}
        targets = [("laundry", HOME, home)]
        for topic in ("window", "cover"):
            targets += [(topic, key, room) for key, room in (places or {HOME: home}).items()]

        ready: list[tuple[str, str, str, AtmosLogicRecommendation, _Advice, bool]] = []
        for topic, place, recommendation in targets:
            key = f"{topic}:{place}"
            advice = _advice(topic, recommendation)
            if key not in self._since or self._since[key][0] != advice.action:
                self._since[key] = (advice.action, now)
            since = self._since[key][1]
            if advice.action is None or not self._is_news(topic, key, advice.action, since, now):
                continue
            urgent = advice.reason is not None
            if _is_quiet(now) and not urgent:
                continue
            if urgent or now - since >= JOIN:
                ready.append((topic, place, key, recommendation, advice, urgent or now - since >= HOLD))

        if not any(item[5] for item in ready):
            return None

        wanted = {
            "window_open": config.notify_window_open,
            "window_close": config.notify_window_close,
            "cover_open": config.notify_cover_open,
            "cover_close": config.notify_cover_close,
            "laundry": config.notify_laundry_good,
        }
        groups: dict[str, list[tuple[str, AtmosLogicRecommendation, _Advice]]] = {}
        for _topic, place, key, recommendation, advice, _due in ready:
            assert advice.action is not None
            self._said[key] = (advice.action, now)
            if wanted[advice.action]:
                groups.setdefault(advice.action, []).append((place, recommendation, advice))
        return _write(config, home, groups, TEXTS.get((language or "en").split("-")[0], TEXTS["en"]))


def _write(
    config: AtmosLogicConfig,
    home: AtmosLogicRecommendation,
    groups: Mapping[str, list[tuple[str, AtmosLogicRecommendation, _Advice]]],
    texts: Mapping[str, str],
) -> AtmosLogicNotification | None:
    if not groups:
        return None

    lines = [
        (texts[action], _details(action, groups[action], texts))
        for action in ("window_close", "window_open", "cover_close", "cover_open", "laundry")
        if action in groups
    ]
    if config.notify_summary:
        lines.append((texts["home"], texts.get(home.home_mode, home.home_mode)))
    if len(lines) == 1:
        title, details = lines[0]
        return AtmosLogicNotification(title, details[:1].upper() + details[1:])
    return AtmosLogicNotification(
        "AtmosLogic", "\n".join(f"{title}{texts['colon']}{details}" for title, details in lines)
    )


def _details(
    action: str,
    items: list[tuple[str, AtmosLogicRecommendation, _Advice]],
    texts: Mapping[str, str],
) -> str:
    recommendation = items[0][1]
    if action == "laundry":
        plan = recommendation.details.get("laundry_plan") or {}
        dry_at, before = plan.get("dry_at"), plan.get("bring_in_before")
        # ISO dates in local time: keep hours and minutes.
        return texts["dry"].format(dry_at[11:16], before[11:16]) if dry_at and before else texts["good"]

    names = [
        str((room.details.get("room") or {}).get("name") or place) for place, room, _advice in items if place != HOME
    ]
    reason = next((advice.reason for _place, _room, advice in items if advice.reason), None)
    outside = (recommendation.details.get("inputs") or {}).get("outdoor_temperature")
    cover = (recommendation.details.get("reasons") or {}).get("cover") or []
    until = max(((room.details.get("window_sun") or {}).get("until") or "" for _place, room, _advice in items))
    if reason:
        why = texts[reason]
    elif action == "cover_close" and "sun_on_windows" in cover and until:
        why = texts["sun_until"].format(until[11:16])
    elif action == "cover_open" and "sun_left_windows" in cover:
        why = texts["sun_left"]
    elif outside is not None:
        why = texts["outside"].format(round(float(outside)))
    else:
        why = ""
    return " · ".join(part for part in (", ".join(names), why) if part) or texts["home"]
