import re

SERVICE_TYPES = {
    "plumber": "Plumber",
    "electrician": "Electrician",
    "painter": "Painter",
    "carpenter": "Carpenter",
    "ac_technician": "AC Repair",
    "cleaner": "Cleaner",
    "pest_control": "Pest Control",
    "gardener": "Gardener",
    "appliance_repair": "Appliance Repair",
    "acting_driver": "Acting Driver",
}

TIME_SLOTS = ("morning", "afternoon", "evening")

# Canonical customer-app <-> backend DB skill mappings (preserving existing keys)
APP_TO_DB_SKILL: dict[str, str] = {
    "plumbing": "plumber",
    "electrical": "electrician",
    "ac_repair": "ac_technician",
    "hvac": "ac_technician",
    "hvac_technician": "ac_technician",
    "cleaning": "cleaner",
    "painting": "painter",
    "carpentry": "carpenter",
    "pest_control": "pest_control",
    "pest": "pest_control",
    "gardening": "gardener",
    "appliance": "appliance_repair",
    "appliance_repair": "appliance_repair",
    "handyman": "general",
    "general_maintenance": "general",
}

DB_TO_APP_SKILL: dict[str, str] = {
    "plumber": "plumbing",
    "electrician": "electrical",
    "ac_technician": "ac_repair",
    "cleaner": "cleaning",
    "painter": "painting",
    "carpenter": "carpentry",
    "general": "handyman",
}

BACKEND_SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "plumber": ("plumber", "plumbing"),
    "plumbing": ("plumbing", "plumber"),
    "electrician": ("electrician", "electrical"),
    "electrical": ("electrical", "electrician"),
    "ac_technician": ("ac_technician", "ac_repair", "hvac", "hvac_technician"),
    "ac_repair": ("ac_repair", "ac_technician", "hvac", "hvac_technician"),
    "hvac": ("hvac", "hvac_technician", "ac_technician", "ac_repair"),
    "hvac_technician": ("hvac_technician", "hvac", "ac_technician", "ac_repair"),
    "carpenter": ("carpenter", "carpentry"),
    "carpentry": ("carpentry", "carpenter"),
    "painter": ("painter", "painting"),
    "painting": ("painting", "painter"),
    "cleaner": ("cleaner", "cleaning", "hygiene_remediation"),
    "cleaning": ("cleaning", "cleaner", "hygiene_remediation"),
    "hygiene_remediation": ("hygiene_remediation", "cleaning", "cleaner"),
    "gardener": ("gardener", "gardening"),
    "gardening": ("gardening", "gardener"),
    "pest_control": ("pest_control", "pest"),
    "pest": ("pest", "pest_control"),
    "appliance_repair": ("appliance_repair", "appliance", "appliance_technician"),
    "appliance": ("appliance", "appliance_repair", "appliance_technician"),
    "appliance_technician": ("appliance_technician", "appliance_repair", "appliance"),
    "acting_driver": ("acting_driver",),
    "general": ("general", "general_maintenance", "handyman"),
    "handyman": ("handyman", "general_maintenance", "general"),
    "general_maintenance": ("general_maintenance", "handyman", "general"),
}


def normalize_skill_token(value: str) -> str:
    cleaned = re.sub(r"[\s\-/]+", "_", value.strip().lower())
    return re.sub(r"_+", "_", cleaned).strip("_")


def normalize_skill_to_db(skill: str) -> str:
    token = normalize_skill_token(skill)
    return APP_TO_DB_SKILL.get(token, token)


def normalize_skill_to_app(skill: str) -> str:
    token = normalize_skill_token(skill)
    return DB_TO_APP_SKILL.get(token, token)
