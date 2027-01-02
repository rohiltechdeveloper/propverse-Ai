"""Keyword fallback for the service type when the AI is unavailable or unsure."""
import re

_WORDS = (
    ("ac_technician", r"ac|a/c|air ?con\w*|cooling|hvac"),
    ("appliance_repair", r"fridge|refrigerator|washing machine|oven|microwave|dishwasher|geyser"),
    ("plumber", r"leak\w*|pipe\w*|tap|drain\w*|toilet|flush|sink|water|plumb\w*"),
    ("electrician", r"electric\w*|socket|switch\w*|wire|wiring|fan|light\w*|power|mcb|short circuit|spark\w*"),
    ("pest_control", r"cockroach\w*|pest\w*|rats?|termite\w*|bed ?bugs?|ants?|mosquito\w*"),
    ("carpenter", r"door|window frame|cupboard|wardrobe|furniture|hinge|carpent\w*"),
    ("painter", r"paint\w*"),
    ("cleaner", r"clean\w*"),
    ("gardener", r"garden\w*|lawn|plants?"),
)


def guess_service_type(text: str) -> str:
    low = (text or "").lower()
    for service, words in _WORDS:
        if re.search(rf"\b(?:{words})\b", low):
            return service
    return "general"
