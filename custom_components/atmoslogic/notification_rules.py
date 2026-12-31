"""Notification helpers for AtmosLogic."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .models import AtmosLogicConfig, AtmosLogicRecommendation


@dataclass(slots=True)
class AtmosLogicNotification:
    """Notification payload built from a recommendation transition."""

    key: str
    message: str


TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "indoor": "inside {}",
        "outdoor": "outside {}",
        "wind": "wind {} km/h",
        "humidity": "outside humidity {}%",
        "window_open": "Open the windows now{}.",
        "window_close": "Close the windows{}.",
        "cover_open": "Open the covers{}.",
        "cover_close": "Close the covers{}.",
        "room_window_open": "{}: open the windows now{}.",
        "room_window_close": "{}: close the windows{}.",
        "room_cover_open": "{}: open the covers{}.",
        "room_cover_close": "{}: close the covers{}.",
        "laundry": "Good time to hang the laundry outside{}.",
        "laundry_plan": "Good time to hang the laundry outside: dry around {}, bring it in before {}.",
        "summary": "AtmosLogic summary: ",
        "mode": "mode {}",
        "score": "score {}",
        "priority_room": "room to look at first: {}",
        "next_action": "next action: {}",
        "active_rooms": "rooms: ",
        "room": "Room",
        "comfort": "comfort",
        "cool_house": "cool the house",
        "heat_house": "heat the house",
        "preserve_cool": "keep the house cool",
        "preserve_heat": "keep the heat in",
        "ventilate": "ventilate",
        "close_windows": "close the windows",
        "open_windows": "open the windows",
        "close_covers": "close the covers",
        "open_covers": "open the covers",
        "hang_laundry": "hang the laundry",
        "none": "nothing to do",
    },
    "fr": {
        "indoor": "intérieur {}",
        "outdoor": "extérieur {}",
        "wind": "vent {} km/h",
        "humidity": "humidité extérieure {} %",
        "window_open": "Ouvrez les fenêtres maintenant{}.",
        "window_close": "Fermez les fenêtres{}.",
        "cover_open": "Ouvrez les volets{}.",
        "cover_close": "Fermez les volets{}.",
        "room_window_open": "{} : ouvrez les fenêtres maintenant{}.",
        "room_window_close": "{} : fermez les fenêtres{}.",
        "room_cover_open": "{} : ouvrez les volets{}.",
        "room_cover_close": "{} : fermez les volets{}.",
        "laundry": "Bon moment pour étendre le linge dehors{}.",
        "laundry_plan": "Bon moment pour étendre le linge dehors : sec vers {}, à rentrer avant {}.",
        "summary": "Résumé AtmosLogic : ",
        "mode": "mode {}",
        "score": "score {}",
        "priority_room": "pièce prioritaire {}",
        "next_action": "action suivante : {}",
        "active_rooms": "pièces : ",
        "room": "Pièce",
        "comfort": "confort",
        "cool_house": "rafraîchir la maison",
        "heat_house": "chauffer la maison",
        "preserve_cool": "préserver la fraîcheur",
        "preserve_heat": "préserver la chaleur",
        "ventilate": "ventiler",
        "close_windows": "fermer les fenêtres",
        "open_windows": "ouvrir les fenêtres",
        "close_covers": "fermer les volets",
        "open_covers": "ouvrir les volets",
        "hang_laundry": "étendre le linge",
        "none": "aucune action",
    },
}


def _texts(language: str | None) -> dict[str, str]:
    return TEXTS.get((language or "en").split("-")[0], TEXTS["en"])


def _is_rising(previous: bool | None, current: bool) -> bool:
    return current and not bool(previous)


def _format_temperature(value: Any) -> str | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if number.is_integer():
        return f"{int(number)} °C"
    return f"{number:.1f} °C"


def _format_numeric(value: Any) -> str | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if number.is_integer():
        return str(int(number))
    return f"{number:.1f}"


def _inputs_summary(recommendation: AtmosLogicRecommendation, texts: dict[str, str]) -> str:
    inputs = recommendation.details.get("inputs", {})
    parts: list[str] = []

    indoor = _format_temperature(inputs.get("indoor_temperature"))
    outdoor = _format_temperature(inputs.get("outdoor_temperature"))
    if indoor is not None:
        parts.append(texts["indoor"].format(indoor))
    if outdoor is not None:
        parts.append(texts["outdoor"].format(outdoor))

    wind = _format_numeric(inputs.get("wind_speed"))
    if wind is not None:
        parts.append(texts["wind"].format(wind))

    humidity = _format_numeric(inputs.get("outdoor_humidity"))
    if humidity is not None:
        parts.append(texts["humidity"].format(humidity))

    if not parts:
        return ""
    return " (" + ", ".join(parts) + ")"


def _label(value: str, texts: dict[str, str]) -> str:
    if value == "laundry":
        value = "hang_laundry"
    return texts.get(value, value.replace("_", " "))


def _laundry_message(recommendation: AtmosLogicRecommendation, texts: dict[str, str], details: str) -> str:
    plan = recommendation.details.get("laundry_plan") or {}
    dry_at, before = plan.get("dry_at"), plan.get("bring_in_before")
    if dry_at and before:
        # ISO dates in local time: keep hours and minutes.
        return texts["laundry_plan"].format(dry_at[11:16], before[11:16])
    return texts["laundry"].format(details)


def _room_summary_label(room: Mapping[str, Any], texts: dict[str, str]) -> str:
    name = str(room.get("name") or texts["room"]).strip() or texts["room"]
    return f"{name}: {_label(str(room.get('next_action_recommended') or 'none'), texts)}"


def _summary_message(home_summary: Mapping[str, Any], texts: dict[str, str]) -> str | None:
    parts: list[str] = []

    home_mode = home_summary.get("home_mode")
    if isinstance(home_mode, str) and home_mode:
        parts.append(texts["mode"].format(_label(home_mode, texts)))

    global_score = home_summary.get("global_score")
    if global_score is not None:
        parts.append(texts["score"].format(global_score))

    priority_room = home_summary.get("priority_room")
    if isinstance(priority_room, str) and priority_room:
        parts.append(texts["priority_room"].format(priority_room))

    next_action = home_summary.get("next_action_recommended")
    if isinstance(next_action, str) and next_action and next_action != "none":
        parts.append(texts["next_action"].format(_label(next_action, texts)))

    rooms = home_summary.get("rooms")
    if isinstance(rooms, list):
        active_rooms = [
            _room_summary_label(room, texts)
            for room in rooms
            if isinstance(room, Mapping) and str(room.get("next_action_recommended") or "none") != "none"
        ]
        if active_rooms:
            parts.append(texts["active_rooms"] + "; ".join(active_rooms))

    if not parts:
        return None

    return texts["summary"] + " | ".join(parts) + "."


def _room_notifications(
    config: AtmosLogicConfig,
    previous_rooms: Mapping[str, AtmosLogicRecommendation],
    current_rooms: Mapping[str, AtmosLogicRecommendation],
    texts: dict[str, str],
) -> list[AtmosLogicNotification]:
    notifications: list[AtmosLogicNotification] = []

    for room_key, current_room in current_rooms.items():
        previous_room = previous_rooms.get(room_key)
        if previous_room is None:
            continue

        room_name = str(current_room.details.get("room", {}).get("name") or room_key)
        details = _inputs_summary(current_room, texts)

        if config.notify_window_open and _is_rising(previous_room.open_windows_recommended, current_room.open_windows_recommended):
            notifications.append(
                AtmosLogicNotification(
                    key=f"room_{room_key}_window_open",
                    message=texts["room_window_open"].format(room_name, details),
                )
            )

        if config.notify_window_close and _is_rising(previous_room.close_windows_recommended, current_room.close_windows_recommended):
            notifications.append(
                AtmosLogicNotification(
                    key=f"room_{room_key}_window_close",
                    message=texts["room_window_close"].format(room_name, details),
                )
            )

        if config.notify_cover_open and _is_rising(previous_room.open_covers_recommended, current_room.open_covers_recommended):
            notifications.append(
                AtmosLogicNotification(
                    key=f"room_{room_key}_cover_open",
                    message=texts["room_cover_open"].format(room_name, details),
                )
            )

        if config.notify_cover_close and _is_rising(previous_room.close_covers_recommended, current_room.close_covers_recommended):
            notifications.append(
                AtmosLogicNotification(
                    key=f"room_{room_key}_cover_close",
                    message=texts["room_cover_close"].format(room_name, details),
                )
            )

    return notifications


def build_notification_batch(
    config: AtmosLogicConfig,
    previous: AtmosLogicRecommendation | None,
    current: AtmosLogicRecommendation,
    *,
    previous_room_recommendations: Mapping[str, AtmosLogicRecommendation] | None = None,
    current_room_recommendations: Mapping[str, AtmosLogicRecommendation] | None = None,
    home_summary: Mapping[str, Any] | None = None,
    language: str | None = "en",
) -> list[AtmosLogicNotification]:
    """Build notifications for rising recommendations."""

    if not config.notifications_enabled:
        return []
    if previous is None:
        return []

    texts = _texts(language)
    notifications: list[AtmosLogicNotification] = []
    details = _inputs_summary(current, texts)

    if config.notify_room_recommendations and previous_room_recommendations is not None and current_room_recommendations is not None:
        notifications.extend(
            _room_notifications(config, previous_room_recommendations, current_room_recommendations, texts)
        )

    if config.notify_window_open and _is_rising(previous.open_windows_recommended, current.open_windows_recommended):
        notifications.append(
            AtmosLogicNotification(
                key="window_open",
                message=texts["window_open"].format(details),
            )
        )

    if config.notify_window_close and _is_rising(previous.close_windows_recommended, current.close_windows_recommended):
        notifications.append(
            AtmosLogicNotification(
                key="window_close",
                message=texts["window_close"].format(details),
            )
        )

    if config.notify_cover_open and _is_rising(previous.open_covers_recommended, current.open_covers_recommended):
        notifications.append(
            AtmosLogicNotification(
                key="cover_open",
                message=texts["cover_open"].format(details),
            )
        )

    if config.notify_cover_close and _is_rising(previous.close_covers_recommended, current.close_covers_recommended):
        notifications.append(
            AtmosLogicNotification(
                key="cover_close",
                message=texts["cover_close"].format(details),
            )
        )

    if config.notify_laundry_good and _is_rising(previous.good_for_laundry, current.good_for_laundry):
        notifications.append(
            AtmosLogicNotification(
                key="laundry_good",
                message=_laundry_message(current, texts, details),
            )
        )

    if config.notify_summary and notifications and home_summary is not None:
        summary = _summary_message(home_summary, texts)
        if summary is not None:
            notifications.insert(
                0,
                AtmosLogicNotification(
                    key="summary",
                    message=summary,
                ),
            )

    return notifications
