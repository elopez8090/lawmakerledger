"""Names for each state and its legislative chambers.

Open States calls chambers "upper", "lower" or "legislature" (one-chamber
bodies). These tables turn those codes into the names people search for.
"""

STATES = {
    "al": "Alabama", "ak": "Alaska", "az": "Arizona", "ar": "Arkansas",
    "ca": "California", "co": "Colorado", "ct": "Connecticut", "de": "Delaware",
    "dc": "District of Columbia", "fl": "Florida", "ga": "Georgia", "hi": "Hawaii",
    "id": "Idaho", "il": "Illinois", "in": "Indiana", "ia": "Iowa", "ks": "Kansas",
    "ky": "Kentucky", "la": "Louisiana", "me": "Maine", "md": "Maryland",
    "ma": "Massachusetts", "mi": "Michigan", "mn": "Minnesota", "ms": "Mississippi",
    "mo": "Missouri", "mt": "Montana", "ne": "Nebraska", "nv": "Nevada",
    "nh": "New Hampshire", "nj": "New Jersey", "nm": "New Mexico", "ny": "New York",
    "nc": "North Carolina", "nd": "North Dakota", "oh": "Ohio", "ok": "Oklahoma",
    "or": "Oregon", "pa": "Pennsylvania", "pr": "Puerto Rico", "ri": "Rhode Island",
    "sc": "South Carolina", "sd": "South Dakota", "tn": "Tennessee", "tx": "Texas",
    "ut": "Utah", "vt": "Vermont", "va": "Virginia", "wa": "Washington",
    "wv": "West Virginia", "wi": "Wisconsin", "wy": "Wyoming",
}

# Name of the lower chamber where it isn't "House of Representatives".
LOWER_NAMES = {
    "ca": "Assembly", "nv": "Assembly", "ny": "Assembly", "wi": "Assembly",
    "nj": "General Assembly", "md": "House of Delegates",
    "va": "House of Delegates", "wv": "House of Delegates",
    "pr": "House of Representatives",
}

# One-chamber bodies.
UNICAMERAL_NAMES = {"ne": "Legislature", "dc": "Council"}

# Title used before a member's name, by chamber.
LOWER_TITLES = {
    "ca": "Assemblymember", "nv": "Assemblymember", "ny": "Assemblymember",
    "wi": "Representative", "nj": "Assemblymember", "md": "Delegate",
    "va": "Delegate", "wv": "Delegate",
}


def chamber_name(state: str, chamber: str) -> str:
    if chamber == "upper":
        return "Senate"
    if chamber == "legislature":
        return UNICAMERAL_NAMES.get(state, "Legislature")
    return LOWER_NAMES.get(state, "House of Representatives")


def chamber_slug(state: str, chamber: str) -> str:
    """URL piece for a chamber: senate, house, assembly, delegates, legislature, council."""
    if chamber == "upper":
        return "senate"
    if chamber == "legislature":
        return UNICAMERAL_NAMES.get(state, "Legislature").lower()
    name = LOWER_NAMES.get(state, "House")
    if "Delegates" in name:
        return "house"
    if "Assembly" in name:
        return "assembly"
    return "house"


def member_title(state: str, chamber: str) -> str:
    if chamber == "upper":
        return "Senator"
    if chamber == "legislature":
        return "Councilmember" if state == "dc" else "Senator"
    return LOWER_TITLES.get(state, "Representative")
