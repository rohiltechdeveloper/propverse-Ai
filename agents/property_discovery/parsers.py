"""Deterministic natural-language parsers for Dubai real-estate search extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Optional

from schemas.property_discovery_schema import (
    AreaUnit,
    BudgetPeriod,
    FurnishingStatus,
    LandUseCategory,
    NormalizedListingType,
    is_land_category,
)

# Canonical Dubai communities & aliases (community_canonical -> (neighbourhood_or_parent, aliases))
_DUBAI_COMMUNITY_ENTRIES: tuple[tuple[str, Optional[str], tuple[str, ...]], ...] = (
    ("Dubai Hills Estate", "Dubai Hills", ("dubai hills estate", "dubai hills")),
    ("Dubai Marina", None, ("dubai marina",)),
    ("Downtown Dubai", None, ("downtown dubai", "downtown")),
    ("Business Bay", None, ("business bay",)),
    ("Palm Jumeirah", None, ("palm jumeirah", "the palm jumeirah")),
    ("Jumeirah Village Circle", None, ("jumeirah village circle", "jvc")),
    ("Jumeirah Village Triangle", None, ("jumeirah village triangle", "jvt")),
    ("Jumeirah Lake Towers", None, ("jumeirah lake towers", "jlt")),
    ("Jumeirah Beach Residence", "Dubai Marina", ("jumeirah beach residence", "jbr")),
    ("Arabian Ranches", None, ("arabian ranches",)),
    ("Dubai Silicon Oasis", None, ("dubai silicon oasis", "dso")),
    ("Dubai Sports City", None, ("dubai sports city", "sports city")),
    ("International City", None, ("international city",)),
    ("Al Barsha", None, ("al barsha", "barsha")),
    ("Deira", None, ("deira",)),
    ("Bur Dubai", None, ("bur dubai",)),
    ("DIFC", None, ("difc", "dubai international financial centre", "dubai international financial center")),
    ("Dubai Creek Harbour", None, ("dubai creek harbour", "dubai creek harbor", "creek harbour")),
    ("Dubai South", None, ("dubai south",)),
    ("Meydan", None, ("meydan", "meydan city")),
    ("Motor City", None, ("motor city",)),
    ("Discovery Gardens", None, ("discovery gardens",)),
    ("Dubai Investment Park", None, ("dubai investment park", "dip")),
    ("Al Quoz", None, ("al quoz",)),
    ("Ras Al Khor", None, ("ras al khor",)),
    ("Mirdif", None, ("mirdif",)),
    ("Dubai Festival City", None, ("dubai festival city", "festival city")),
    ("Dubai Production City", None, ("dubai production city", "impz")),
    ("Dubai Industrial City", None, ("dubai industrial city",)),
    ("Dubai Maritime City", None, ("dubai maritime city",)),
    ("Jumeirah", None, ("jumeirah",)),
)

# Longest phrase patterns checked before generic single words
_CATEGORY_PHRASE_RULES: tuple[tuple[str, str], ...] = (
    # Land & plots (explicit types before generic land/plot)
    (r"\bresidential\s+plots?\b", "residential_plot"),
    (r"\bresidential\s+land\b", "residential_land"),
    (r"\bcommercial\s+plots?\b", "commercial_plot"),
    (r"\bcommercial\s+land\b", "commercial_land"),
    (r"\bindustrial\s+plots?\b", "industrial_plot"),
    (r"\bindustrial\s+land\b", "industrial_land"),
    (r"\bdevelopment\s+(?:land|plots?)\b", "development_land"),
    (r"\bmixed[\s\-]+use\s+(?:land|plots?)\b", "mixed_use_land"),
    (r"\binvestment\s+(?:land|plots?)\b", "investment_land"),
    (r"\bagricultural\s+(?:land|plots?)\b|\bfarm\s+land\b", "agricultural_land"),
    (r"\b(?:empty|vacant|open)\s+(?:land|plots?)\b|\bland\s+plots?\b", "empty_land"),
    # Buildings & mixed-use & multi-word
    (r"\bwhole\s+buildings?\b|\bentire\s+buildings?\b|\bfull\s+buildings?\b", "whole_building"),
    (r"\bresidential\s+buildings?\b|\bapartment\s+buildings?\b", "residential_building"),
    (r"\bcommercial\s+(?:buildings?|towers?)\b|\boffice\s+buildings?\b", "commercial_building"),
    (r"\bindustrial\s+buildings?\b", "industrial_building"),
    (r"\bmixed[\s\-]+use\s+(?:propert(?:y|ies)|buildings?|developments?)\b", "mixed_use_property"),
    (r"\bstaff\s+(?:accommodation|housing)\b", "staff_accommodation"),
    (r"\blabou?r\s+camps?\b", "labour_camp"),
    (r"\bhotel\s+apartments?\b|\bserviced\s+apartments?\b", "hotel_apartment"),
    # Commercial
    (r"\bco[\s\-]*working(?:\s+spaces?)?\b", "coworking_space"),
    (r"\bbusiness\s+cent(?:re|er)s?\b|\bserviced\s+offices?\b", "business_centre"),
    (r"\bretail\s+(?:shops?|spaces?|units?)\b|\bstorefronts?\b|\bshops?\b", "retail_shop"),
    (r"\bcommercial\s+offices?\b|\boffice\s+spaces?\b|\bfitted\s+offices?\b|\boffices?\b", "office"),
    (r"\bcommercial\s+(?:units?|spaces?)\b", "commercial_unit"),
    (r"\bshowrooms?\b", "showroom"),
    # Industrial
    (r"\blogistics\s+(?:facilit(?:y|ies)|hubs?|warehouses?)\b", "logistics_facility"),
    (r"\bstorage\s+warehouses?\b|\bwarehouses?\b", "warehouse"),
    (r"\b(?:cold\s+)?storage\s+facilit(?:y|ies)\b", "storage_facility"),
    (r"\bindustrial\s+(?:units?|spaces?)\b", "industrial_unit"),
    (r"\bfactor(?:y|ies)\b|\bmanufacturing\s+plants?\b", "factory"),
    (r"\bworkshops?\b", "workshop"),
    # Residential
    (r"\bstudio(?:\s+(?:apartments?|flats?))?\b", "studio"),
    (r"\bpenthouses?\b", "penthouse"),
    (r"\btown[\s\-]*houses?\b|\brow\s+houses?\b", "townhouse"),
    (r"\bvillas?\b", "villa"),
    (r"\bduplex(?:es)?\b", "duplex"),
    (r"\bapartments?\b|\bflats?\b|\bcondos?\b|\bcondominiums?\b|\bbhk\b", "apartment"),
    # Generic hotel and land/plot fallbacks
    (r"\bhotels?\b", "hotel"),
    (r"\b(?:land|plots?)\b", "empty_land"),
)

_CURRENCY_SYMBOL_TO_ISO: dict[str, str] = {
    "aed": "AED",
    "dhs": "AED",
    "dh": "AED",
    "dirham": "AED",
    "dirhams": "AED",
    "usd": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "$": "USD",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "£": "GBP",
    "sar": "SAR",
}

_CURRENCY_PATTERN = (
    r"(?:AED|USD|EUR|GBP|SAR|Dhs?|Dirhams?|Dollars?|Euros?|\$|€|£)"
)
_NUM_WITH_SUFFIX = (
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?:\s*(?P<suffix>million|mn|mln|m|thousand|k)\b)?"
)
_BETWEEN_BUDGET_RE = re.compile(
    rf"(?i)\b(?:between|from)\s+(?:{_CURRENCY_PATTERN}\s*)?"
    rf"(?P<n1>\d{{1,3}}(?:,\d{{3}})+|\d+(?:\.\d+)?)(?:\s*(?P<s1>million|mn|mln|m|thousand|k)\b)?"
    rf"(?:\s*{_CURRENCY_PATTERN})?\s+(?:and|to|\-)\s+(?:{_CURRENCY_PATTERN}\s*)?"
    rf"(?P<n2>\d{{1,3}}(?:,\d{{3}})+|\d+(?:\.\d+)?)(?:\s*(?P<s2>million|mn|mln|m|thousand|k)\b)?"
    rf"(?:\s*{_CURRENCY_PATTERN})?"
)
_UPPER_BUDGET_RE = re.compile(
    rf"(?i)\b(?:under|below|less\s+than|up\s+to|upto|at\s+most|max(?:imum)?(?:\s+budget)?(?:\s+of)?|within|budget\s+(?:of|is|around)?)\s*"
    rf"(?:{_CURRENCY_PATTERN}\s*)?{_NUM_WITH_SUFFIX}(?:\s*{_CURRENCY_PATTERN})?"
)
_LOWER_BUDGET_RE = re.compile(
    rf"(?i)\b(?:above|over|more\s+than|at\s+least|min(?:imum)?(?:\s+budget)?(?:\s+of)?|starting\s+(?:from|at))\s*"
    rf"(?:{_CURRENCY_PATTERN}\s*)?{_NUM_WITH_SUFFIX}(?:\s*{_CURRENCY_PATTERN})?"
)
_EXACT_BUDGET_RE = re.compile(
    rf"(?i)(?:\b(?P<cue>exactly|budget|price|rent|around|approx(?:imately)?)\s+(?:of\s+|is\s+)?)?(?:(?P<cur_pre>{_CURRENCY_PATTERN})\s+)?"
    rf"{_NUM_WITH_SUFFIX}\s*(?P<cur_post>{_CURRENCY_PATTERN})?"
    rf"(?!\s*(?:sq\.?\s*(?:ft|m)|sqft|sqm|sf|square\s+(?:feet|met)|bed(?:room)?s?|br|bhk|bath(?:room)?s?|parking|spaces?|floors?)\b)"
)

_CURRENCY_TOKEN_RE = re.compile(rf"(?i)(?:\b(AED|USD|EUR|GBP|SAR|Dhs?|Dirhams?|Dollars?|Euros?)\b|([\$€£]))")

_AREA_UNIT_PATTERN = r"(sq\.?\s*ft\.?|square\s+feet|sqft|sf|sq\.?\s*m\.?|square\s+met(?:re|er)s?|sqm)"
_AREA_NUM = r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(thousand|k)?"

_AREA_BETWEEN_RE = re.compile(
    rf"(?i)\b(?:between|from)\s+{_AREA_NUM}\s*(?:and|to|\-)\s*{_AREA_NUM}\s*{_AREA_UNIT_PATTERN}\b"
)
_AREA_MIN_RE = re.compile(
    rf"(?i)\b(?:at\s+least|min(?:imum)?|over|above|\>\=)\s*{_AREA_NUM}\s*{_AREA_UNIT_PATTERN}\b"
)
_AREA_MAX_RE = re.compile(
    rf"(?i)\b(?:under|below|up\s+to|at\s+most|max(?:imum)?)\s*{_AREA_NUM}\s*{_AREA_UNIT_PATTERN}\b"
)
_AREA_SINGLE_RE = re.compile(
    rf"(?i)\b{_AREA_NUM}\s*{_AREA_UNIT_PATTERN}\b"
)

_BEDROOM_RE = re.compile(
    r"(?i)(?:\b(?:at\s+least\s+)?(\d{1,2})\s*[-\s]*(?:bed(?:room)?s?|br|bhk)\b)"
)
_BATHROOM_RE = re.compile(r"(?i)\b(?:at\s+least\s+)?(\d{1,2})\s*[-\s]*(?:bath(?:room)?s?)\b")
_PARKING_SPACES_RE = re.compile(r"(?i)\b(\d{1,3})\s*(?:covered\s+)?parking(?:\s+spaces?|\s+slots?|\s+bays?)?\b")

_AMENITY_RULES: tuple[tuple[str, str], ...] = (
    (r"\bswimming\s+pool\b|\bprivate\s+pool\b|\bpool\b", "Swimming pool"),
    (r"\bgym\b|\bfitness\s+(?:centre|center)\b", "Gym"),
    (r"\bbalcon(?:y|ies)\b", "Balcony"),
    (r"\b24/7\s+security\b|\bsecurity\b|\bgated\b", "Security"),
    (r"\bprivate\s+garden\b|\bgarden\b", "Garden"),
    (r"\bpet[\s\-]*friendly\b|\bpets?\s+allowed\b", "Pet friendly"),
    (r"\bsea\s+view\b|\bocean\s+view\b|\bwater\s*front\b|\bmarina\s+view\b", "Sea view"),
    (r"\bmetro\s+(?:access|station|nearby|close)\b|\bnear\s+metro\b", "Metro access"),
    (r"\bmaid'?s?\s+room\b", "Maid's room"),
    (r"\bwheelchair\b|\baccessible\b|\bstep[\s\-]*free\b|\bdisability\s+access\b", "Accessibility support"),
)

_FLOOR_PREF_RE = re.compile(r"(?i)\b(high\s+floor|low\s+floor|mid\s+floor|ground\s+floor|top\s+floor)\b")
_BUY_INTENT_RE = re.compile(r"(?i)\b(?:buy|buying|purchase|purchasing|for\s+sale|to\s+own|acquire)\b")
_RENT_INTENT_RE = re.compile(r"(?i)\b(?:rent|renting|rental|lease|leasing|to\s+let|for\s+rent|tenancy)\b")


@dataclass
class DeterministicExtractionDraft:
    location: Optional[str] = None
    city: Optional[str] = None
    community: Optional[str] = None
    neighbourhood: Optional[str] = None
    preferred_locations: list[str] = field(default_factory=list)
    min_budget: Optional[float] = None
    max_budget: Optional[float] = None
    currency: Optional[str] = None
    budget_period: Optional[BudgetPeriod] = None
    property_category: Optional[str] = None
    bedrooms: Optional[int] = None
    bathrooms: Optional[int] = None
    minimum_area: Optional[float] = None
    maximum_area: Optional[float] = None
    area_unit: Optional[AreaUnit] = None
    furnishing: Optional[FurnishingStatus] = None
    parking_required: Optional[bool] = None
    minimum_parking_spaces: Optional[int] = None
    amenities: list[str] = field(default_factory=list)
    additional_preferences: list[str] = field(default_factory=list)
    land_use_category: Optional[LandUseCategory] = None
    preferred_development_type: Optional[str] = None
    detected_query_intent: Optional[str] = None  # "sale" | "rent" | "ambiguous" | None


def _scale_number(num_str: str, suffix: Optional[str]) -> Optional[float]:
    try:
        base = float(num_str.replace(",", ""))
    except ValueError:
        return None
    if not suffix:
        return base
    low = suffix.lower().strip()
    if low in ("m", "mn", "mln", "million"):
        return base * 1_000_000.0
    if low in ("k", "thousand"):
        return base * 1_000.0
    return base


def _normalize_area_unit(raw_unit: str) -> AreaUnit:
    low = raw_unit.lower().replace(" ", "")
    if "m" in low and ("sqm" in low or "sq.m" in low or "met" in low):
        return "sqm"
    return "sqft"


def detect_query_listing_intent(text: str) -> Optional[str]:
    """Return 'sale', 'rent', 'ambiguous', or None strictly based on explicit query intent cues."""
    has_buy = bool(_BUY_INTENT_RE.search(text))
    has_rent = bool(_RENT_INTENT_RE.search(text))
    if has_buy and has_rent:
        return "ambiguous"
    if has_buy:
        return "sale"
    if has_rent:
        return "rent"
    return None


def _parse_currency(text: str) -> Optional[str]:
    match = _CURRENCY_TOKEN_RE.search(text)
    if not match:
        return None
    raw = (match.group(1) or match.group(2) or "").strip().lower()
    return _CURRENCY_SYMBOL_TO_ISO.get(raw)


def _parse_budget_period(text: str) -> Optional[BudgetPeriod]:
    low = text.lower()
    if any(p in low for p in ("per year", "/year", "yearly", "annual", "annually", "p.a")):
        return "annual"
    if any(p in low for p in ("per month", "/month", "monthly")):
        return "monthly"
    return None


def _parse_locations(text: str) -> tuple[Optional[str], Optional[str], Optional[str], Optional[str], list[str]]:
    low = text.lower()
    matched_entries: list[tuple[int, str, Optional[str], str]] = []

    for canonical, parent, aliases in _DUBAI_COMMUNITY_ENTRIES:
        for alias in aliases:
            pattern = re.compile(rf"(?<!\w){re.escape(alias)}(?!\w)", re.I)
            m = pattern.search(low)
            if m:
                matched_text = text[m.start() : m.end()].strip()
                matched_entries.append((m.start(), canonical, parent, matched_text))
                break

    matched_entries.sort(key=lambda item: item[0])
    # Deduplicate overlapping spans (e.g., "Dubai Marina" vs "Marina" or "Dubai Hills Estate" vs "Dubai Hills")
    preferred: list[str] = []
    seen_canon: set[str] = set()
    primary_canon: Optional[str] = None
    primary_parent: Optional[str] = None
    primary_raw: Optional[str] = None

    for _, canon, parent, raw_txt in matched_entries:
        if canon.lower() in seen_canon:
            continue
        seen_canon.add(canon.lower())
        preferred.append(raw_txt if len(raw_txt) >= 3 else canon)
        if primary_canon is None:
            primary_canon = canon
            primary_parent = parent
            primary_raw = raw_txt

    has_dubai = bool(re.search(r"(?<!\w)dubai(?!\w)", low))
    city: Optional[str] = "Dubai" if (has_dubai or primary_canon is not None) else None

    if primary_canon:
        location = primary_raw or primary_canon
        community = primary_canon
        neighbourhood = primary_parent or (primary_canon if primary_parent is None and len(preferred) > 1 else None)
    elif has_dubai:
        location = "Dubai"
        community = None
        neighbourhood = None
        if not preferred:
            preferred = ["Dubai"]
    else:
        location = None
        community = None
        neighbourhood = None

    return location, city, community, neighbourhood, preferred[:10]


def run_deterministic_extraction(text: str) -> DeterministicExtractionDraft:
    """Extract deterministic fields reliably from natural-language Dubai property requests."""
    draft = DeterministicExtractionDraft()
    low = text.lower()

    draft.detected_query_intent = detect_query_listing_intent(text)
    draft.currency = _parse_currency(text)
    draft.budget_period = _parse_budget_period(text)

    # Category (longest match first)
    for pattern, canon_cat in _CATEGORY_PHRASE_RULES:
        if re.search(pattern, low):
            draft.property_category = canon_cat
            break

    # Locations
    loc, city, comm, neigh, pref_locs = _parse_locations(text)
    draft.location = loc
    draft.city = city
    draft.community = comm
    draft.neighbourhood = neigh
    draft.preferred_locations = pref_locs

    # Budget parsing
    between_m = _BETWEEN_BUDGET_RE.search(text)
    if between_m:
        v1 = _scale_number(between_m.group("n1"), between_m.group("s1"))
        v2 = _scale_number(between_m.group("n2"), between_m.group("s2"))
        # If first omits suffix while second has M/k (e.g., "between 1 and 2 million")
        if between_m.group("s1") is None and between_m.group("s2") is not None:
            v1 = _scale_number(between_m.group("n1"), between_m.group("s2"))
        if v1 is not None and v2 is not None:
            draft.min_budget = min(v1, v2)
            draft.max_budget = max(v1, v2)
    else:
        upper_m = _UPPER_BUDGET_RE.search(text)
        lower_m = _LOWER_BUDGET_RE.search(text)
        if upper_m:
            draft.max_budget = _scale_number(upper_m.group("num"), upper_m.group("suffix"))
        if lower_m:
            draft.min_budget = _scale_number(lower_m.group("num"), lower_m.group("suffix"))
        if upper_m is None and lower_m is None:
            for em in _EXACT_BUDGET_RE.finditer(text):
                has_cue = bool(em.group("cue"))
                has_cur = bool(em.group("cur_pre") or em.group("cur_post"))
                has_scale = bool(em.group("suffix"))
                if has_cur or has_scale or has_cue:
                    val = _scale_number(em.group("num"), em.group("suffix"))
                    if val is not None:
                        draft.max_budget = val
                        if re.search(r"(?i)\bexactly\b", text):
                            draft.min_budget = val
                        break

    # Area parsing
    a_bet = _AREA_BETWEEN_RE.search(text)
    if a_bet:
        a1 = _scale_number(a_bet.group(1), a_bet.group(2) or a_bet.group(4))
        a2 = _scale_number(a_bet.group(3), a_bet.group(4))
        if a1 is not None and a2 is not None:
            draft.minimum_area = min(a1, a2)
            draft.maximum_area = max(a1, a2)
        draft.area_unit = _normalize_area_unit(a_bet.group(5))
    else:
        a_min = _AREA_MIN_RE.search(text)
        a_max = _AREA_MAX_RE.search(text)
        if a_min:
            draft.minimum_area = _scale_number(a_min.group(1), a_min.group(2))
            draft.area_unit = _normalize_area_unit(a_min.group(3))
        if a_max:
            draft.maximum_area = _scale_number(a_max.group(1), a_max.group(2))
            draft.area_unit = draft.area_unit or _normalize_area_unit(a_max.group(3))
        if a_min is None and a_max is None:
            a_single = _AREA_SINGLE_RE.search(text)
            if a_single:
                draft.minimum_area = _scale_number(a_single.group(1), a_single.group(2))
                draft.area_unit = _normalize_area_unit(a_single.group(3))

    # Bedrooms / Bathrooms / Furnishing (ignored if category is Land)
    if not is_land_category(draft.property_category):
        bed_m = _BEDROOM_RE.search(text)
        if bed_m:
            draft.bedrooms = int(bed_m.group(1))
        elif draft.property_category == "studio":
            draft.bedrooms = 0

        bath_m = _BATHROOM_RE.search(text)
        if bath_m:
            draft.bathrooms = int(bath_m.group(1))

        if re.search(r"\bsemi[\s\-]*furnished\b", low):
            draft.furnishing = "semi_furnished"
        elif re.search(r"\bun[\s\-]*furnished\b|\bnot\s+furnished\b", low):
            draft.furnishing = "unfurnished"
        elif re.search(r"\bfurnished\b", low):
            draft.furnishing = "furnished"

    # Parking
    p_spaces = _PARKING_SPACES_RE.search(text)
    if p_spaces:
        draft.parking_required = True
        draft.minimum_parking_spaces = int(p_spaces.group(1))
    elif re.search(r"\b(?:covered\s+)?parking\b", low):
        draft.parking_required = True

    # Amenities & Floor / Accessibility preferences
    for pat, label in _AMENITY_RULES:
        if re.search(pat, low) and label not in draft.amenities:
            draft.amenities.append(label)

    floor_m = _FLOOR_PREF_RE.search(text)
    if floor_m:
        draft.additional_preferences.append(floor_m.group(1).strip().capitalize())

    # Land-specific attributes
    if is_land_category(draft.property_category) or re.search(r"\b(?:plot|land)\b", low):
        if draft.property_category in ("residential_plot", "residential_land") or re.search(r"\bresidential\b", low):
            draft.land_use_category = "residential"
        elif draft.property_category in ("commercial_plot", "commercial_land") or re.search(r"\bcommercial\b", low):
            draft.land_use_category = "commercial"
        elif draft.property_category in ("industrial_plot", "industrial_land") or re.search(r"\bindustrial\b", low):
            draft.land_use_category = "industrial"
        elif draft.property_category == "mixed_use_land" or re.search(r"\bmixed[\s\-]+use\b", low):
            draft.land_use_category = "mixed_use"
        elif draft.property_category == "development_land" or re.search(r"\bdevelopment\b", low):
            draft.land_use_category = "development"
        elif draft.property_category == "investment_land" or re.search(r"\binvestment\b", low):
            draft.land_use_category = "investment"
        elif draft.property_category == "agricultural_land" or re.search(r"\bagricultural\b", low):
            draft.land_use_category = "agricultural"

        dev_prefs: list[str] = []
        if re.search(r"\bcorner\s+(?:plot|land)\b", low):
            dev_prefs.append("corner plot")
        if re.search(r"\broad\s+access\b|\bmain\s+road\b", low):
            dev_prefs.append("road access")
        if dev_prefs:
            draft.preferred_development_type = ", ".join(dev_prefs)
            for dp in dev_prefs:
                if dp.capitalize() not in draft.additional_preferences:
                    draft.additional_preferences.append(dp.capitalize())

    return draft
