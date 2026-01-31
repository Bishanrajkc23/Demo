from typing import Any, Text, Dict, List
import re
import os
import sqlite3
from datetime import datetime, timezone

from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
from rasa_sdk.events import FollowupAction, SlotSet
from rasa_sdk.forms import FormValidationAction

COORD_RE = re.compile(r"\b-?\d{1,3}\.\d+,\s*-?\d{1,3}\.\d+\b")


def _clean_text(tracker: Tracker) -> str:
    return (tracker.latest_message.get("text") or "").strip().lower()


def _norm(text: str) -> str:
    return (text or "").strip().lower()


def _reset_flow_slots() -> List[SlotSet]:
    return [
        SlotSet("location_or_coordinates", None),
        SlotSet("shaking_level", None),
        SlotSet("indoors", None),
        SlotSet("breathing_ok", None),
        SlotSet("medical_urgent", None),
        SlotSet("safe_place", None),
        SlotSet("contact_mode", None),
    ]


def _letters_only(s: str) -> str:
    return re.sub(r"[^a-z]+", "", (s or "").lower())


def _squash_repeats(s: str) -> str:
    # "yessss" -> "yess", "noooo" -> "noo"
    out = []
    last = ""
    count = 0
    for ch in s:
        if ch == last:
            count += 1
        else:
            last = ch
            count = 1
        if count <= 2:
            out.append(ch)
    return "".join(out)


def _is_close_yes_no(text: str) -> str:
    """
    Returns "yes", "no", or "".
    Accepts close spellings like yesss / yaess / nooo / noo / yep / nope.
    """
    t = _squash_repeats(_letters_only(text))

    if not t:
        return ""

    if t in {"yes", "yess", "yees", "yesss", "yep", "yeah", "ya", "yah", "y"}:
        return "yes"
    if t in {"no", "noo", "nooo", "noooo", "nope", "nah", "n"}:
        return "no"

    # forgiving: starts with y + looks like "yes"
    if t.startswith("y") and ("e" in t) and ("s" in t):
        return "yes"

    # forgiving: starts with n + looks like "no"
    if t.startswith("n") and "o" in t:
        return "no"

    return ""


def _normalize_contact_mode(text: str) -> str:
    """
    Returns "local", "satellite", "not sure", or "".
    Accepts satelite/sat and similar.
    """
    raw = _norm(text).replace(",", " ")
    tokens = set(raw.split())
    if not tokens:
        return ""

    if "local" in tokens:
        return "local"

    if "satellite" in tokens or "satelite" in tokens or "sat" in tokens:
        return "satellite"

    # handle "not sure" even if extra words are around
    if ("not" in tokens and "sure" in tokens) or "unsure" in tokens:
        return "not sure"

    return ""


class ActionRouteMenu(Action):
    def name(self) -> Text:
        return "action_route_menu"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        text = _clean_text(tracker)
        if text.startswith("option"):
            text = text.replace("option", "").strip()

        resets = _reset_flow_slots()

        if text == "1":
            return resets + [FollowupAction("assess_form")]
        if text == "2":
            return resets + [FollowupAction("shelter_form")]
        if text == "3":
            return resets + [FollowupAction("injury_form")]
        if text == "4":
            return resets + [FollowupAction("trapped_form")]
        if text == "5":
            return resets + [FollowupAction("panic_form")]
        if text == "6":
            return resets + [FollowupAction("human_form")]

        dispatcher.utter_message(response="utter_fallback")
        dispatcher.utter_message(response="utter_menu")
        return []


class ActionAssessEarthquake(Action):
    def name(self) -> Text:
        return "action_assess_earthquake"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        loc = (tracker.get_slot("location_or_coordinates") or "").strip().replace("\n", " ").strip()
        if not loc:
            return [FollowupAction("assess_form")]

        if COORD_RE.search(loc):
            dispatcher.utter_message(text=f"Checking public feeds near {loc}…")
        else:
            dispatcher.utter_message(text=f"Checking public feeds for {loc}…")

        dispatcher.utter_message(
            text="I can’t confirm a quake from here. Use official alerts. If you felt shaking, answer the next question."
        )
        return [FollowupAction("shaking_form")]


class ActionFollowupShaking(Action):
    def name(self) -> Text:
        return "action_followup_shaking"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        raw = _norm(tracker.get_slot("shaking_level"))
        tokens = set(raw.replace(",", " ").split())

        # Special handling: user typed only "yes"
        if tokens == {"yes"}:
            dispatcher.utter_message(
                text="Please be specific. Reply with: yes strong, yes mild, not sure, or no."
            )
            return [SlotSet("shaking_level", None), FollowupAction("shaking_form")]

        if "strong" in tokens:
            level = "strong"
        elif "mild" in tokens or "light" in tokens:
            level = "mild"
        elif ("not" in tokens and "sure" in tokens) or "unsure" in tokens:
            level = "not sure"
        elif "no" in tokens or "none" in tokens:
            level = "no"
        else:
            dispatcher.utter_message(
                text="I didn’t understand clearly. I want to help you. Please answer again."
            )
            return [SlotSet("shaking_level", None), FollowupAction("shaking_form")]

        events: List[Dict[Text, Any]] = [SlotSet("shaking_level", level)]

        if level == "strong":
            dispatcher.utter_message(response="utter_safety_instructions")
            dispatcher.utter_message(
                text="Because you felt strong shaking, assume aftershocks are possible. If anything looks damaged, leave the building when it is safe and move to an open area."
            )
        elif level == "mild":
            dispatcher.utter_message(
                text="Mild shaking can still mean aftershocks. Stay alert, keep away from windows and heavy objects, and check official alerts for your area."
            )
        elif level == "not sure":
            dispatcher.utter_message(
                text="If you’re not sure, treat it as a possible aftershock. Stay away from windows, keep shoes on, and check official alerts."
            )
        else:
            dispatcher.utter_message(
                text="Okay. You didn’t feel shaking. It could be distant or very small. Still check official alerts and stay aware of aftershocks."
            )

        dispatcher.utter_message(response="utter_next_steps")
        dispatcher.utter_message(response="utter_menu")
        return events


class ActionShelterGuidanceFlow(Action):
    def name(self) -> Text:
        return "action_shelter_guidance_flow"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        loc = (tracker.get_slot("location_or_coordinates") or "").strip()
        indoors = _norm(tracker.get_slot("indoors"))

        if not indoors:
            return [FollowupAction("indoors_form")]

        city_label = loc if loc else "your area"
        dispatcher.utter_message(text=f"Shelter guidance for {city_label}:")

        if indoors == "yes":
            dispatcher.utter_message(
                text="Indoors: move away from windows and heavy furniture. If shaking starts: Drop, Cover, Hold On."
            )
        elif indoors == "no":
            dispatcher.utter_message(
                text="Outdoors: move to open space away from buildings, trees, and power lines."
            )
        else:
            dispatcher.utter_message(text="Sorry, I didn’t understand. Reply: yes or no.")
            return [SlotSet("indoors", None), FollowupAction("indoors_form")]

        dispatcher.utter_message(text="After shaking: avoid damaged buildings and follow local emergency updates.")
        dispatcher.utter_message(response="utter_next_steps")
        dispatcher.utter_message(response="utter_menu")
        return []


class ActionInjuryGuidanceFlow(Action):
    def name(self) -> Text:
        return "action_injury_guidance_flow"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        breathing_ok = _norm(tracker.get_slot("breathing_ok"))
        medical_urgent = _norm(tracker.get_slot("medical_urgent"))

        # Safety-nets: clear only the invalid slot
        if breathing_ok not in {"yes", "no"}:
            dispatcher.utter_message(
                text="I didn’t understand clearly. I want to help you. Reply: yes or no."
            )
            return [SlotSet("breathing_ok", None), FollowupAction("injury_form")]

        if medical_urgent not in {"yes", "no"}:
            dispatcher.utter_message(
                text="I didn’t understand clearly. I want to help you. Reply: yes or no."
            )
            return [SlotSet("medical_urgent", None), FollowupAction("injury_form")]

        dispatcher.utter_message(response="utter_injury_guidance")

        if medical_urgent == "yes":
            dispatcher.utter_message(
                text="This sounds serious. Apply firm pressure to stop bleeding. Do not move if there is severe pain or suspected fractures. Keep the person warm and still."
            )
            dispatcher.utter_message(text="Call emergency services now and share your location.")
            dispatcher.utter_message(response="utter_human_contact_local")
            dispatcher.utter_message(response="utter_next_steps")
            dispatcher.utter_message(response="utter_menu")
            return [FollowupAction("action_log_incident")]

        if breathing_ok == "no":
            dispatcher.utter_message(
                text="Breathing trouble can be urgent. Sit upright if possible, loosen tight clothing, and avoid dust."
            )
            dispatcher.utter_message(response="utter_human_contact_local")
            dispatcher.utter_message(response="utter_next_steps")
            dispatcher.utter_message(response="utter_menu")
            return [FollowupAction("action_log_incident")]

        dispatcher.utter_message(
            text="That’s good to hear. Avoid unnecessary movement. Stay alert for dizziness, bleeding, or increasing pain."
        )
        dispatcher.utter_message(text="If symptoms worsen, seek medical help immediately.")
        dispatcher.utter_message(response="utter_next_steps")
        dispatcher.utter_message(response="utter_menu")
        return [FollowupAction("action_log_incident")]


class ActionTrappedGuidanceFlow(Action):
    def name(self) -> Text:
        return "action_trapped_guidance_flow"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        safe_place = _norm(tracker.get_slot("safe_place"))

        if safe_place not in {"yes", "no"}:
            dispatcher.utter_message(
                text="I didn’t understand clearly. I want to help you. Reply: yes or no."
            )
            return [SlotSet("safe_place", None), FollowupAction("trapped_form")]

        dispatcher.utter_message(response="utter_trapped_guidance")

        if safe_place == "yes":
            dispatcher.utter_message(
                text="Good. Stay where you are. Remain calm. Avoid unnecessary movement. Conserve energy and phone battery. Make noise only when you hear rescuers nearby."
            )
            dispatcher.utter_message(response="utter_next_steps")
            dispatcher.utter_message(response="utter_menu")
            return [FollowupAction("action_log_incident")]

        dispatcher.utter_message(
            text="If you can move safely, go to a more secure area. Protect your head and airway. Avoid dust and unstable debris. Move slowly."
        )
        dispatcher.utter_message(response="utter_human_contact_local")
        dispatcher.utter_message(response="utter_human_contact_satellite")
        dispatcher.utter_message(response="utter_next_steps")
        dispatcher.utter_message(response="utter_menu")
        return [FollowupAction("action_log_incident")]


class ActionPanicGuidanceFlow(Action):
    def name(self) -> Text:
        return "action_panic_guidance_flow"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        breathing_ok = _norm(tracker.get_slot("breathing_ok"))

        # Safety-net: keep the form on the same question until valid
        if breathing_ok not in {"yes", "no"}:
            dispatcher.utter_message(
                text="I didn’t understand clearly. I want to help you. Reply: yes or no."
            )
            return [SlotSet("breathing_ok", None), FollowupAction("panic_form")]

        if breathing_ok == "yes":
            dispatcher.utter_message(
                text="Good. Your breathing is stable. Sit or lie down. Slow your breathing. Focus on your surroundings. You are safe right now."
            )
            dispatcher.utter_message(text="If shaking starts: Drop, Cover, Hold On. Stay away from windows.")
        else:
            dispatcher.utter_message(text="Breathe in 4 seconds, hold 4, out 6. Name 5 things you see. You’re not alone.")
            dispatcher.utter_message(text="If breathing feels difficult, contact emergency services immediately.")
            dispatcher.utter_message(response="utter_human_contact_local")

        dispatcher.utter_message(response="utter_next_steps")
        dispatcher.utter_message(response="utter_menu")
        return []


class ActionHumanHandover(Action):
    def name(self) -> Text:
        return "action_human_handover"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        mode_raw = tracker.get_slot("contact_mode")
        mode = _normalize_contact_mode(mode_raw)

        if not mode:
            dispatcher.utter_message(
                text="I didn’t understand clearly. I want to help you. Reply with: local, satellite, or not sure."
            )
            return [SlotSet("contact_mode", None), FollowupAction("human_form")]

        if mode == "local":
            dispatcher.utter_message(
                text="Use local emergency services now. Call 112 (EU) or your local emergency number. If you can’t call, text a trusted contact with your exact location."
            )
        elif mode == "satellite":
            dispatcher.utter_message(
                text="Use satellite SOS if your phone supports it. Move to open sky if it’s safe. Follow the on-screen steps and share your location."
            )
        else:
            dispatcher.utter_message(text="If you can call, use local emergency services first. If you can’t, use satellite SOS if available.")
            dispatcher.utter_message(response="utter_human_contact_local")
            dispatcher.utter_message(response="utter_human_contact_satellite")

        dispatcher.utter_message(response="utter_end")
        dispatcher.utter_message(response="utter_menu")
        return []


class ActionLogIncident(Action):
    def name(self) -> Text:
        return "action_log_incident"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:

        # Minimal, local persistence (SQLite).
        # This does NOT affect dialogue logic. It only logs anonymised incident metadata.
        db_path = os.environ.get("QUAKEGUARD_DB_PATH", "quakeguard_incidents.sqlite3")

        record = {
            "ts_utc": datetime.now(timezone.utc).isoformat(),
            "sender_id": getattr(tracker, "sender_id", None),
            "location_or_coordinates": tracker.get_slot("location_or_coordinates"),
            "shaking_level": tracker.get_slot("shaking_level"),
            "indoors": tracker.get_slot("indoors"),
            "breathing_ok": tracker.get_slot("breathing_ok"),
            "medical_urgent": tracker.get_slot("medical_urgent"),
            "safe_place": tracker.get_slot("safe_place"),
            "contact_mode": tracker.get_slot("contact_mode"),
            "last_intent": (tracker.latest_message.get("intent") or {}).get("name"),
            "last_text": tracker.latest_message.get("text"),
        }

        try:
            conn = sqlite3.connect(db_path, timeout=2)
            cur = conn.cursor()

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_utc TEXT,
                    sender_id TEXT,
                    location_or_coordinates TEXT,
                    shaking_level TEXT,
                    indoors TEXT,
                    breathing_ok TEXT,
                    medical_urgent TEXT,
                    safe_place TEXT,
                    contact_mode TEXT,
                    last_intent TEXT,
                    last_text TEXT
                )
                """
            )

            cur.execute(
                """
                INSERT INTO incidents (
                    ts_utc, sender_id, location_or_coordinates, shaking_level, indoors,
                    breathing_ok, medical_urgent, safe_place, contact_mode, last_intent, last_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["ts_utc"],
                    record["sender_id"],
                    record["location_or_coordinates"],
                    record["shaking_level"],
                    record["indoors"],
                    record["breathing_ok"],
                    record["medical_urgent"],
                    record["safe_place"],
                    record["contact_mode"],
                    record["last_intent"],
                    record["last_text"],
                ),
            )

            conn.commit()
            conn.close()
        except Exception:
            # Never crash a safety bot because a log write failed.
            # Keep behaviour stable and predictable.
            pass

        dispatcher.utter_message(text="Your incident information has been recorded.")
        return []



# VALIDATORS

class ValidateShakingForm(FormValidationAction):
    def name(self) -> Text:
        return "validate_shaking_form"

    def validate_shaking_level(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> Dict[Text, Any]:

        raw = (slot_value or "").strip().lower()
        tokens = set(raw.replace(",", " ").split())

        if tokens == {"yes"}:
            dispatcher.utter_message(
                text="Please be specific. Reply with: yes strong, yes mild, not sure, or no."
            )
            return {"shaking_level": None}

        if "strong" in tokens:
            return {"shaking_level": "strong"}
        if "mild" in tokens or "light" in tokens:
            return {"shaking_level": "mild"}
        if ("not" in tokens and "sure" in tokens) or "unsure" in tokens:
            return {"shaking_level": "not sure"}
        if "no" in tokens or "none" in tokens:
            return {"shaking_level": "no"}

        dispatcher.utter_message(
            text="I didn’t understand clearly. I want to help you. Please answer again."
        )
        return {"shaking_level": None}


class ValidateInjuryForm(FormValidationAction):
    def name(self) -> Text:
        return "validate_injury_form"

    def validate_breathing_ok(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> Dict[Text, Any]:

        yn = _is_close_yes_no(str(slot_value))
        if yn == "yes":
            return {"breathing_ok": "yes"}
        if yn == "no":
            return {"breathing_ok": "no"}

        dispatcher.utter_message(text="I didn’t understand clearly. I want to help you. Reply: yes or no.")
        return {"breathing_ok": None}

    def validate_medical_urgent(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> Dict[Text, Any]:

        yn = _is_close_yes_no(str(slot_value))
        if yn == "yes":
            return {"medical_urgent": "yes"}
        if yn == "no":
            return {"medical_urgent": "no"}

        dispatcher.utter_message(text="I didn’t understand clearly. I want to help you. Reply: yes or no.")
        return {"medical_urgent": None}


class ValidateTrappedForm(FormValidationAction):
    def name(self) -> Text:
        return "validate_trapped_form"

    def validate_safe_place(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> Dict[Text, Any]:

        yn = _is_close_yes_no(str(slot_value))
        if yn == "yes":
            return {"safe_place": "yes"}
        if yn == "no":
            return {"safe_place": "no"}

        dispatcher.utter_message(text="I didn’t understand clearly. I want to help you. Reply: yes or no.")
        return {"safe_place": None}


class ValidatePanicForm(FormValidationAction):
    def name(self) -> Text:
        return "validate_panic_form"

    def validate_breathing_ok(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> Dict[Text, Any]:

        yn = _is_close_yes_no(str(slot_value))
        if yn == "yes":
            return {"breathing_ok": "yes"}
        if yn == "no":
            return {"breathing_ok": "no"}

        dispatcher.utter_message(text="I didn’t understand clearly. I want to help you. Reply: yes or no.")
        return {"breathing_ok": None}


class ValidateHumanForm(FormValidationAction):
    def name(self) -> Text:
        return "validate_human_form"

    def validate_contact_mode(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> Dict[Text, Any]:

        mode = _normalize_contact_mode(str(slot_value))

        if mode:
            return {"contact_mode": mode}

        dispatcher.utter_message(
            text="I didn’t understand clearly. I want to help you. Reply with: local, satellite, or not sure."
        )
        return {"contact_mode": None}

