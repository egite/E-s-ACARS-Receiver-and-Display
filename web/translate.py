"""Plain-English translation of normalized ACARS/VDL2 messages.

translate(msg, raw) returns {"category", "summary", "details"}:
  category: atc | position | flight | request | crew | maintenance | data | encoded | link | other
  summary:  one English sentence
  details:  list of short "what we could read" strings (may be empty)

Only fields whose meaning is well established are interpreted; anything else is
described by what kind of message it is, and the original text stays available.

message_type(msg) files each message under one entry of MESSAGE_TYPES (per source), which is
what the "Message types" dialog lets people pick from.
"""
import collections

import airports
import re

# (type, label, description, shown by default, sources it can occur on)
MESSAGE_TYPE_DEFS = [
    ("atc", "ATC datalink (CPDLC)", "Pilot–controller messages: requests, WILCO/ROGER, connect/disconnect", True, "AV"),
    ("position", "Position reports", "Automated and flight-computer position/progress reports", True, "AV"),
    ("flight", "Flight events", "Takeoff/landing, ETA, flight-computer reports and replies", True, "AV"),
    ("request", "Crew requests", "ATIS, weather and landing-data requests", True, "AV"),
    ("crew", "Crew & dispatch text", "Free-text messages between crew, dispatch and maintenance", True, "AV"),
    ("maintenance", "Maintenance alerts", "Fault reports and maintenance messages", True, "AV"),
    ("data", "Engine & aircraft data", "Condition monitoring, weather observations, health reports", True, "AV"),
    ("encoded", "Encoded airline data", "Proprietary encoded or compressed airline messages", True, "AV"),
    ("linktest", "Link tests & acknowledgements", "ACARS messages without text (_d, Q0, …)", False, "AV"),
    ("status", "Ground station & link status", "Ground station squitters and datalink status advisories", False, "AV"),
    ("partial", "Partial message blocks", "Pieces of multi-block messages before reassembly", False, "AV"),
    ("ack", "Link acknowledgements", "VDL2 supervisory frames (Receive Ready etc.)", False, "V"),
    ("handoff", "Ground station handoffs", "VDL2 XID frames, often carrying the aircraft's position", False, "V"),
    ("connection", "Connection control", "VDL2 connect/disconnect frames (DISC, DM, SABM, UA…)", False, "V"),
    ("network", "ATN network traffic", "X.25 / CLNP network frames carried over VDL2", False, "V"),
    ("other", "Unclassified", "Anything that doesn't fit the types above", True, "AV"),
]
SOURCE_CODES = {"ACARS": "A", "VDL2": "V"}
MESSAGE_TYPES = [
    {"key": f"{source}:{t}", "source": source, "type": t, "label": label, "description": desc, "default": default}
    for source, code in SOURCE_CODES.items()
    for t, label, desc, default, sources in MESSAGE_TYPE_DEFS if code in sources
]
CONTENT_TYPES = {"atc", "position", "flight", "request", "crew", "maintenance", "data", "encoded"}
STATUS_LABELS = {"SQ", "SA", "5V"}


def message_type(msg):
    """Type key such as 'ACARS:position' or 'VDL2:handoff'; 'other' is the catch-all bucket."""
    kind, label = msg.get("kind"), msg.get("label")
    category = (msg.get("english") or {}).get("category")
    if kind == "partial":
        t = "partial"
    elif kind == "xid":
        t = "handoff"
    elif kind == "atn":
        t = "network"
    elif label in STATUS_LABELS:
        t = "status"
    elif kind == "link" and msg.get("source") == "VDL2" and label is None:
        t = {"S": "ack", "U": "connection"}.get(msg.get("frame"), "other")
    elif kind == "link" or category == "link":
        t = "linktest"
    else:
        t = category if category in CONTENT_TYPES else "other"
    return f"{msg.get('source')}:{t}"

# ------------------------------------------------------------------ helpers

def hhmmss(s):
    s = s.strip()
    if re.fullmatch(r"\d{6}", s):
        return f"{s[0:2]}:{s[2:4]}:{s[4:6]} UTC"
    if re.fullmatch(r"\d{4}", s):
        return f"{s[0:2]}:{s[2:4]} UTC"
    return s


def latlon(lat, lon):
    return f"{abs(lat):.2f}°{'N' if lat >= 0 else 'S'} {abs(lon):.2f}°{'E' if lon >= 0 else 'W'}"


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def feet(v):
    try:
        return f"{int(v):,} ft"
    except (TypeError, ValueError):
        return None


def fl(v):
    v = v.strip()
    return f"FL{int(v)}" if v.isdigit() else v


def sentence(s):
    s = re.sub(r"\s+", " ", s.strip())
    return s[:1].upper() + s[1:].lower() if s else s


def pos_detail(msg):
    p = msg.get("position")
    return latlon(p["lat"], p["lon"]) if p else None


ICAO_AP = r"[A-Z]{4}"


def route_in(text):
    m = re.search(rf"(?<![A-Z])(K[A-Z]{{3}}|C[A-Z]{{3}}|P[A-Z]{{3}}|M[A-Z]{{3}})[ ,/]?(K[A-Z]{{3}}|C[A-Z]{{3}}|P[A-Z]{{3}}|M[A-Z]{{3}})(?![A-Z])", text)
    return (m.group(1), m.group(2)) if m and m.group(1) != m.group(2) else None


def wordlike(word):
    """Pronounceable-ish: has a vowel and no long consonant runs (rejects encoded gibberish)."""
    w = word.upper()
    if len(w) <= 4:  # abbreviations (MNR, PDX, WX) are normal in crew text
        return True
    return len(w) <= 14 and re.search(r"[AEIOUY]", w) and not re.search(r"[^AEIOUY\d]{5,}", w)


def free_text_lines(text):
    """Lines (or comma-separated fields) that read like human-written words rather than data.

    Returned with their original spacing: reflow() reads the line length to tell a
    hard wrap from a break the crew typed, so stripping here would lose that."""
    out = []
    for line in re.split(r"[\r\n]+", text):
        for raw in (line.split(",") if "," in line else [line]):
            chunk = raw.strip()
            words = re.findall(r"[A-Za-z]{2,}", chunk)
            letters = sum(len(w) for w in words)
            if len(words) >= 2 and letters >= 8 and letters / max(len(chunk.replace(" ", "")), 1) >= 0.75 \
                    and not re.search(r"[a-z]", chunk) and sum(map(bool, map(wordlike, words))) >= 0.8 * len(words):
                out.append(raw)
    return out


MCDU_COLUMNS = 24  # width of the free-text box crews type into on these fleets

# Everyday words and the shorthand crews lean on, used only to tell a wrapped word from
# two whole ones when a line happens to end flush with the last column. Deliberately
# excludes single letters and word endings (S, T, ED, ING), which are exactly what the far
# half of a wrap looks like, and anything that is also a prefix of a longer word a crew
# might type out (MIN of MINUTES, CONT of CONTINUE).
COMMON_WORDS = set("""
ABOUT AFTER ALL ALSO AN AND ANY ARE AS AT BACK BE BEEN BEST BETTER BUT BY CAN DO DOWN
EVEN FEW FOR FROM GET GO GOOD GOT GREAT HAS HAVE HERE HOW IF IN INTO IS IT ITS JUST KEEP
KNOW LAST LET LIKE LOOK MAKE ME MORE MOST MUCH MY NEAR NEED NEW NEXT NICE NO NOT NOW OF
OFF OKAY ON ONE ONLY OR OUR OUT OVER PLEASE PLS REALLY RIGHT SAME SEE SEEMS SEND SHOULD
SINCE SO SOME SOON STILL SURE TAKE THAN THANK THANKS THAT THE THEM THEN THERE THEY THIS
THRU TIME TO TOO UP US VERY VIA WANT WAS WAY WE WELL WERE WHAT WHEN WHERE WHICH WHILE WHY
WILL WITH WOULD YES YOU YOUR
ATC CHOP LGT LT MOD OCNL THX TURB USE WX
""".split())


def reflow(lines):
    """Re-join ACARS free text that the aircraft hard-wrapped at the field width.

    The break falls wherever the character count runs out, mid-word as often as not,
    so CONSIOSNESS arrives as "CON" then "SIOSNESS". A line filled to the last column
    is one of those wraps and glues straight onto the next; a short line is where the
    crew stopped typing, and gets a space. Lines must arrive unstripped - their length
    is the whole signal - and a block that never reaches the last column is left alone,
    which keeps us from welding words together in text we only think was wrapped.
    """
    lines = [l for l in lines if l.strip()]
    if not lines:
        return ""
    wrapped = max(len(l) for l in lines) == MCDU_COLUMNS
    out = lines[0]
    for prev, line in zip(lines, lines[1:]):
        # A line can also end flush with the last column by chance, right on a word
        # boundary. Punctuation there settles it; otherwise an everyday word on either
        # side of the seam means we would be welding two whole words together.
        tail = re.findall(r"[A-Z0-9]+", prev)
        head = re.findall(r"[A-Z0-9]+", line)
        glue = (wrapped and len(prev) == MCDU_COLUMNS and prev[-1] not in ".,!?;:"
                and not ({tail[-1] if tail else ""} | {head[0] if head else ""}) & COMMON_WORDS)
        out += ("" if glue else " ") + line
    return re.sub(r" {2,}", " ", out).strip()


def looks_encoded(text):
    t = text.replace("\r", "").replace("\n", "")
    if len(t) < 16:
        return False
    odd = sum(1 for c in t if c in "()|&;$%'`<>{}[]^~*+=\\!\"#@:")
    mixed_case = re.search(r"[a-z]", t) and re.search(r"[A-Z]", t)
    base64ish = re.fullmatch(r"[A-Za-z0-9+/=]{40,}", t) and mixed_case
    tokens = re.findall(r"[A-Za-z]{4,}", t)
    gibberish = tokens and sum(not wordlike(x) for x in tokens) / len(tokens) > 0.4 and not free_text_lines(text)
    if digit_ratio(t) > 0.25:  # numeric telemetry, not an encoded blob
        return odd / len(t) > 0.15
    return odd / len(t) > 0.08 or bool(base64ish) or bool(gibberish) or \
        (mixed_case and not free_text_lines(text) and len(t) > 30)


def digit_ratio(text):
    t = re.sub(r"\s", "", text)
    return sum(c.isdigit() for c in t) / len(t) if t else 0


# A four-letter token in text we generated ourselves is an ICAO code; one inside the
# quotes of a crew message is whatever the crew typed, and is left alone.
ICAO_TOKEN = re.compile(r"(?<![A-Z0-9])([A-Z]{4})(?![A-Z0-9])")
# Three letters are too common in aviation shorthand (ETA, FOB, TAS) to name on sight, so
# IATA codes are only recognised either side of a route arrow, where nothing else appears.
IATA_ROUTE = re.compile(r"(?<![A-Z0-9])([A-Z]{3}) → ([A-Z]{3})(?![A-Z0-9])")
QUOTED = re.compile(r"“[^”]*”")


def name_airports(text):
    """Put the town after an ICAO code, so a route reads as places rather than codes."""
    if not text:
        return text
    out, at = [], 0
    for quote in QUOTED.finditer(text):           # step over the crew's own words
        out.append(_name(text[at:quote.start()]))
        out.append(quote.group(0))
        at = quote.end()
    out.append(_name(text[at:]))
    return "".join(out)


def _name(part):
    return IATA_ROUTE.sub(_route, ICAO_TOKEN.sub(_city, part))


def _city(match):
    town = airports.city(match.group(1))
    return f"{match.group(1)} {town}" if town else match.group(1)


def _route(match):
    def one(code):
        town = airports.city_iata(code)
        return f"{code} {town}" if town else code
    return f"{one(match.group(1))} → {one(match.group(2))}"


def result(category, summary, details=None, generic=False, position=None, tables=None):
    """generic=True marks fallback descriptions that didn't recognise the message format.

    position is for formats whose coordinates only appear once decoded, so parse_position
    can't see them in the raw text; the server range-checks it before using it.

    tables is for reports that carry many numbers: a list of table() results, shown on the
    page as a grid under the details."""
    out = {"category": category, "summary": name_airports(summary),
           "details": [name_airports(d) for d in (details or []) if d]}
    if position:
        out["position"] = position
    tables = [t for t in (tables or []) if t and t["rows"]]
    if tables:
        out["tables"] = tables
    if generic:
        out["generic"] = True
    return out


def column(label, unit="", fmt="{}", likely=False):
    """One table column: its heading, unit and how to print a value. likely=True marks a column
    identified only from its range and behaviour, with nothing outside the message to check it by."""
    return {"label": label, "unit": unit, "fmt": fmt, "likely": likely}


def table(columns, rows, caption=None, transpose=False):
    """A grid of numbers for the page. Each row holds one value per column; None prints blank.
    Values are formatted here, so the page shows exactly what the translator decided.
    transpose=True asks the page to draw columns as rows, for a few records with many fields
    (two engines, a dozen parameters); the data are the same either way."""
    def cell(col, v):
        if v is None:
            return ""
        return col["fmt"](v) if callable(col["fmt"]) else col["fmt"].format(v)
    out = {"columns": [{k: c[k] for k in ("label", "unit") if c[k]} | ({"likely": True} if c["likely"] else {})
                       for c in columns],
           "rows": [[cell(c, v) for c, v in zip(columns, row)] for row in rows]}
    if caption:
        out["caption"] = caption
    if transpose:
        out["transpose"] = True
    return out


# --------------------------------------------------------------------- CPDLC

CPDLC_PHRASES = {
    "WILCO": "Crew will comply with the ATC instruction (WILCO)",
    "ROGER": "Crew acknowledged the ATC message (ROGER)",
    "UNABLE": "Crew cannot comply with the ATC instruction (UNABLE)",
    "STANDBY": "Crew asked ATC to stand by",
    "AFFIRM": "Crew answered yes (AFFIRM)",
    "NEGATIVE": "Crew answered no (NEGATIVE)",
    "LOGICAL ACKNOWLEDGEMENT": "Avionics acknowledged receipt of a CPDLC message",
}


def walk(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, path + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, path + (i,))
    else:
        yield path, obj


def find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            found = find_key(v, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_key(v, key)
            if found is not None:
                return found
    return None


def cpdlc_value(path, value):
    key = str(path[-1]).lower()
    if "flight_level" in key or key == "fl":
        return f"FL{value}"
    if "alt" in key and isinstance(value, (int, float)):
        return f"{value:,} ft"
    if "speed" in key or key in ("mach",):
        return f"{key.replace('_', ' ')} {value}"
    return str(value)


def translate_cpdlc(raw):
    if raw is None:
        return None
    for direction, who in (("atc_downlink_msg", "Crew"), ("atc_uplink_msg", "ATC")):
        m = find_key(raw, direction)
        if not isinstance(m, dict):
            continue
        phrases = []
        for elem_key, elem in m.items():
            if not elem_key.startswith("atc_") or not isinstance(elem, dict):
                continue
            label = elem.get("choice_label")
            if not label:
                continue
            values = [cpdlc_value(p, v) for p, v in walk(elem.get("data") or {})
                      if str(p[-1]) not in ("choice", "choice_label")]
            if label.upper() in CPDLC_PHRASES and not values:
                phrases.append(CPDLC_PHRASES[label.upper()])
                continue
            if label.lower() == "[versionnumber]":
                phrases.append("Avionics reported their CPDLC version while connecting to ATC")
                continue
            text = sentence(label)
            for v in values:
                if "[" in text:
                    text = re.sub(r"\[[^\]]+\]", lambda _: v, text, count=1)
            phrases.append(f"{who}: “{text}”" if who == "ATC" else f"Crew request/report to ATC: “{text}”")
        if phrases:
            return result("atc", "; ".join(phrases), ["Controller–pilot datalink (CPDLC)"])
    msg_type = find_key(raw, "msg_type") or ""
    if "disconnect" in msg_type:
        return result("atc", "CPDLC session with ATC closed by the aircraft (disconnect)")
    if "cpdlc" in msg_type:
        return result("atc", "CPDLC message (contents could not be decoded)")
    if "adsc" in msg_type:
        lat, lon = find_key(raw, "lat"), find_key(raw, "lon")
        alt = find_key(raw, "alt")
        details = [latlon(lat, lon) if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) else None,
                   feet(alt) if alt is not None else None]
        return result("position", "ADS-C automatic position report to ATC", details)
    return None


def translate_decoded(msg):
    """What the archive kept of a libacars decode when the raw JSON is gone (the start-up
    rebuild): the line summarize_decoded wrote live - "WILCO", "REQUEST CLIMB TO [altitude]
    — flight_level: 320", "adsc msg — lat: 40.66, lon: -106.55, alt: 33000, ...". Read back
    the way translate_cpdlc reads the structure, so a replayed message says what it said."""
    decoded = msg.get("decoded") or ""
    if not decoded or decoded.startswith("Boeing OHMA"):
        return None
    head, _, rest = decoded.partition(" — ")
    pairs = re.findall(r"(\w+): ([^,]+)", rest)
    values = [cpdlc_value((k,), int(v) if re.fullmatch(r"-?\d+", v) else v) for k, v in pairs]
    if head.startswith("adsc"):
        fields = dict(pairs)
        try:
            lat, lon = float(fields["lat"]), float(fields["lon"])
        except (KeyError, ValueError):
            return result("position", "ADS-C automatic position report to ATC")
        alt = fields.get("alt")
        return result("position", "ADS-C automatic position report to ATC",
                      [latlon(lat, lon), feet(int(float(alt))) if alt else None],
                      position={"lat": round(lat, 4), "lon": round(lon, 4), "src": "ADS-C"})
    if msg.get("kind") != "cpdlc":
        return None
    if "disconnect" in head:
        return result("atc", "CPDLC session with ATC closed by the aircraft (disconnect)")
    who = "ATC" if msg.get("direction") == "up" else "Crew"
    phrases = []
    for label in [l.strip() for l in head.split(" / ") if l.strip()]:
        if label.upper() in CPDLC_PHRASES and not values:
            phrases.append(CPDLC_PHRASES[label.upper()])
            continue
        if label.lower() == "[versionnumber]":
            phrases.append("Avionics reported their CPDLC version while connecting to ATC")
            continue
        text = sentence(label)
        for v in values:
            if "[" in text:
                text = re.sub(r"\[[^\]]+\]", lambda _: v, text, count=1)
        phrases.append(f"{who}: “{text}”" if who == "ATC" else f"Crew request/report to ATC: “{text}”")
    if phrases:
        return result("atc", "; ".join(phrases), ["Controller–pilot datalink (CPDLC)"])
    return result("atc", "CPDLC message (contents could not be decoded)")


# ------------------------------------------------------------- FMC reports

FMC_CODES = {
    "PER": "Flight computer performance report",
    "PRG": "Flight progress report",
    "RESREQ": "Flight computer datalink acknowledgement",
    "REQPWI": "Crew requested predicted winds for the route",
    "PWI": "Predicted winds uplink",
    "REQFPN": "Crew requested a flight plan uplink",
    "FPN": "Flight plan",
    "INR": "Flight computer initialization request",
    "REQPOS": "Position report requested",
}


# Replies and requests between the flight computer and the airline, as ARINC 702A lays them
# out. A reply is RES (response) or REJ (rejection) followed by the IMI of the uplink it
# answers. A response carries AK (acknowledged: received) or AC (accepted: loaded) and a
# stimulus code; a rejection carries the time and an error type code. Only codes defined in
# the specification that occur in this receiver's traffic are named; the others (RESREQ's
# 470, RESPWI's 478 and 716 among them) are implementation-specific and shown as numbers.
FMC_UPLINKS = {"PWI": "predicted winds", "PWM": "wind update", "FPN": "flight plan", "POS": "position request",
               "PER": "performance data", "PRG": "progress request", "INR": "initialization data",
               "REQ": "request", "TWX": "text message", "MSG": "message", "LDI": "load data"}
FMC_STIMULUS = {"071": "company uplink acknowledged", "073": "company route data accepted",
                "085": "company wind data accepted", "091": "descent forecast accepted",
                "115": "uplink asking for a downlink", "301": "multi-level wind data accepted"}
FMC_REJECTION = {"003": "syntax error", "023": "unsolicited uplink", "027": "not allowed in descent",
                 "053": "not allowed in this flight phase", "101": "buffer full",
                 "109": "invalid format or range", "130": "no matching fix in the route",
                 "203": "not allowed without a valid position"}


def translate_fmc_exchange(body):
    m = re.match(r"(RES|REJ)([A-Z]{3})(?:/(AK|AC|RJ),(\d{2,3})|,\d{6},(\d{3}))?(?=[/,]|[0-9A-F]{4}$|$)", body)
    if m and (m[3] or m[5] or m[2] in FMC_UPLINKS):
        what = FMC_UPLINKS.get(m[2], f"{m[2]} uplink")
        if m[1] == "REJ" or m[3] == "RJ":
            reason = FMC_REJECTION.get(m[5] or "")
            code = m[5] or m[4]
            return result("flight", f"Flight computer rejected the {what} sent from the ground",
                          [f"Reason: {reason}" if reason else f"Error code {code}" if code else None])
        verb = "accepted" if m[3] == "AC" or not m[3] else "acknowledged"
        # Two-digit codes may be the hexadecimal form the specification also allows; not guessed at.
        meaning = FMC_STIMULUS.get(m[4]) if m[4] and len(m[4]) == 3 else None
        return result("flight", f"Flight computer {verb} the {what} sent from the ground",
                      [meaning[0].upper() + meaning[1:] if meaning else f"Code {m[4]}" if m[4] else None])
    m = re.match(r"REQPWI/", body)
    if m:
        fields = dict((f[:2], f[2:]) for f in body.split("/")[1:] if len(f) > 2)
        levels, _, points = fields.get("WQ", "").partition(":")
        details = [f"Winds at FL{', FL'.join(levels.split('.'))}" if levels else None,
                   f"Along {plural(len(points.split('.')), 'waypoint')}: {points.replace('.', ' ')}" if points else None,
                   f"Descent forecast from FL{fields['DQ']}" if re.fullmatch(r"\d{3}", fields.get("DQ", "")) else None,
                   f"Weather for {fields['WR'].replace('.', ', ')}" if fields.get("WR") else None]
        return result("flight", "Crew requested predicted winds for the route", details)
    return None


# ATS Facilities Notification, ARINC 622 chapter 3: the logon that tells an ATC centre which
# datalink services the aircraft has (ADS-C, CPDLC) before either is used. Sent under B0, or
# under H1 when the flight computer originates it:
#
#   /KUSA.AFN/FMHEJA18,..N18QS,A13FC2,131209/FPON40033W105048,1/FCOADS,01/FCOATC,01AEEC
#
# Header: centre address, FMH, flight, registration, ICAO address, time. FN_CON (contact)
# adds FPO, the position in degrees and tenths of minutes and the active-centre flag, and an
# FCO per application and version. Over the archive the position sits 0.43 km from ADS-B at
# the median (90% within 1.2 km), and the ICAO address matches the message's own in all 66
# that carry both.
AFN_APPS = {"ADS": "ADS-C", "ATC": "CPDLC", "AIF": "application interface"}


def translate_afn(text):
    # "/KUSA.AFN/", "KUSA.AFN/" or, from a peripheral, "#M1B/B0 KUSA.AFN/" (MFI before the centre)
    m = re.search(r"(?:^|[/ ])(\w{4,7})\.AFN/FMH([^,/]*),\.*([^,/]*)(?:,([0-9A-F]{6})?)?(?:,(\d{6}))?", text)
    if not m:
        return None
    centre, flight, reg, icao, at = m.groups()
    details = [f"Flight {flight.strip()}" if flight.strip() else None, reg.replace(" ", "") or None,
               f"ICAO {icao}" if icao else None, f"Sent {hhmmss(at)}" if at else None]
    pos = re.search(r"/FPO([NS])(\d\d)(\d\d)(\d)([EW])(\d{3})(\d\d)(\d),(\d)", text)
    position = None
    if pos:
        lat = (int(pos[2]) + (int(pos[3]) + int(pos[4]) / 10) / 60) * (-1 if pos[1] == "S" else 1)
        lon = (int(pos[6]) + (int(pos[7]) + int(pos[8]) / 10) / 60) * (-1 if pos[5] == "W" else 1)
        position = {"lat": lat, "lon": lon, "src": "AFN logon"}
        details.append(latlon(lat, lon))
    apps = [f"{AFN_APPS.get(a, a)} v{int(v)}" for a, v in re.findall(r"/FCO([A-Z]{3}),(\d\d)", text)]
    if apps:
        details.append("Offers " + ", ".join(apps))
    return result("atc", f"Datalink logon to ATC centre {centre}" if pos or apps else f"Datalink logon message ({centre})",
                  details, position=position)


# Position reports in airline layouts found on 21 October, each checked against the
# aircraft's own ADS-B over the archive.
#
#   83  KSFO,KEWR,301603, 40.39,-105.17,39002,261,  80.5, 43800       United, ANA, KLM
#       route, day/time, position, altitude, calibrated airspeed, heading, fuel on board.
#       403 reports: position 0.6 km from ADS-B, altitude 37 ft; the heading sits 7 degrees
#       from the ADS-B track (wind drift); the airspeed, turned into true airspeed through the
#       standard atmosphere, is 25 kt from ADS-B ground speed - a wind's worth - at Mach
#       0.59-0.86; and the fuel falls in all 47 consecutive pairs, ~10,800 lb an hour, a
#       widebody's burn.
#   16  /N041.70/W103.14/30002/0110/2317/11972/2347/                     Turkish
#       position, altitude, -, report time, fuel, ETA. 55 reports: position 1.7 km, altitude
#       18 ft, the first time 0.65 min before receipt and the second 37 min ahead; fuel
#       falls in all 33 pairs. Its units aren't known, so it is shown as sent.
#   19  POS SNY    /1643/14253/FL359/190041                              Porter
#       waypoint, time, fuel, flight level, wind. 64 reports: the wind shrinks the spread of
#       ground speeds from 33 kt to 11 through the wind triangle; fuel falls in all 19 pairs
#       at ~3,750 lb an hour, an Embraer E2's burn.
#   32  APR,V03,CX 209120260930 1,KDFW,PANC,N040.175,W105.568,40026, 483  Cathay
#       route, position, altitude, ground speed - but the position is 33 km behind ADS-B at
#       the median with no time to say when it was taken, so like American's trip reports it
#       is left off the map; altitude (14 ft) and route are shown.

def translate_position_formats(label, text, airline):
    if label == "83":
        m = re.match(r"(" + ICAO_AP + "),(" + ICAO_AP + r"),\d\d(\d\d)(\d\d), *(-?\d+\.\d+), *(-?\d+\.\d+), *(\d+),"
                     r" *(\d+), *(-?) *([\d.]+), *(\d+)", text)
        if m:
            lat, lon, heading = float(m[5]), float(m[6]), float(m[10]) * (-1 if m[9] else 1) % 360
            return result("position", f"Position report at {m[3]}:{m[4]} UTC, {feet(int(m[7]))}",
                          [f"Flight {m[1]} \u2192 {m[2]}", latlon(lat, lon), f"Calibrated airspeed {int(m[8])} kt",
                           f"Heading {heading:.0f}\u00b0", f"Fuel on board {int(m[11]):,} lb"],
                          position={"lat": lat, "lon": lon, "src": f"Label 83 report"})
    if label == "16":
        # Hemisphere letters or signs: "/N039.65/W104.66/" and "/+41.634/-105.260/".
        m = re.match(r"/([NS+-])(\d+\.\d+)/([EW+-])(\d+\.\d+)/(\d{4,5})/\d{4}/(\d{4})/(\d+)/(\d{4})/", text)
        if m:
            lat = float(m[2]) * (-1 if m[1] in "S-" else 1)
            lon = float(m[4]) * (-1 if m[3] in "W-" else 1)
            return result("position", f"Position report at {hhmmss(m[6])}, {feet(int(m[5]))}",
                          [latlon(lat, lon), f"ETA {hhmmss(m[8])}", f"Fuel {int(m[7]):,} (airline units)"],
                          position={"lat": lat, "lon": lon, "src": "Label 16 report"})
    if label == "19":
        m = re.match(r"POS (\S+) */(\d{4})/(\d+)/FL(\d{3})/(\d{3})(\d{3})", text)
        if m:
            return result("position", f"Position report over {m[1].lstrip('>')} at {hhmmss(m[2])}, FL{int(m[4])}",
                          [f"Fuel on board {int(m[3]):,} lb", f"Wind {m[5]}\u00b0 at {int(m[6])} kt"])
    if label == "32":
        m = re.match(r"APR,V\d\d,.*?,(" + ICAO_AP + "),(" + ICAO_AP + r"),[NS][\d.]+,[EW][\d.]+,(\d+)", text)
        if m:
            return result("position", f"Position report, {feet(int(m[3]))}", [f"Flight {m[1]} \u2192 {m[2]}"])
    if label == "49":
        # United ERDC (all 56 inbound to Denver) and CLER (all 38 outbound): route, then
        # altitude, calibrated airspeed and total air temperature. Altitude is ADS-B's to 16 ft;
        # Mach from airspeed and altitude, then static temperature from the total, give a true
        # airspeed 22 kt from ADS-B ground speed at the median and temperatures 2-16 C above
        # standard. What the two names stand for isn't known.
        # The four letters are a phase change in the PHASE_CODES pair notation: ICCL initial
        # climb to climb, CLER climb to en route, ERDC en route to descent, DCAP descent to
        # approach (EC is not known) - and the altitudes and directions fit: ICCL at ~7,000 ft
        # leaving Denver, ERDC at cruise inbound, DCAP at ~7,800 ft arriving.
        m = re.search(r"([A-Z]{2})([A-Z]{2})UAL\w* */\d\d(\d\d)(\d\d)(" + ICAO_AP + ")(" + ICAO_AP + r")\s*([+-])([ \d]{5})(\d{3}\.\d)([+-]) *([\d.]+)", text)  # fixed width: "+ 7193220.7+ 25.5"
        if m:
            change = " \u2192 ".join(PHASE_CODES.get(c, c) for c in (m[1], m[2]))
            return result("data", f"Flight phase report ({change}), {feet(int(m[8].strip()))}",
                          [f"Flight {m[5]} \u2192 {m[6]}", f"Recorded {m[3]}:{m[4]} UTC",
                           f"Calibrated airspeed {float(m[9]):.0f} kt",
                           f"Total air temperature {'-' if m[10] == '-' else ''}{m[11]}\u00b0C"])
    if label == "4T":
        m = re.match(r"ETA \w+/\d\d/\d\d (\w{3,4}) (\d\d)(\d\d)Z", text)
        if m:
            return result("flight", f"ETA {m[2]}:{m[3]} UTC at {m[1]}")
    if label == "4R":
        # Air Canada: "C311 ... 2<text>" is crew free text; "C32.. 1OS?FL" a coded report whose
        # flight level matches ADS-B but whose other numbers have nothing to check them by.
        m = re.match(r"C\w+\s+\d(OS[A-Z]FL) (\w+)/\d\d/\d\d (\w{3}) (\w{3}) +\d+ (\d\d)(\d\d)Z (\d{3})/", text)
        if m:
            return result("flight", f"Flight report at {m[5]}:{m[6]} UTC, FL{int(m[7])}", [f"Flight {m[3]} \u2192 {m[4]}"])
        m = re.match(r"C3\d\d\s+\d(.+)", text, re.S)
        if m and re.search(r"[A-Z]{2,}", m[1]):
            return result("crew", f"Crew message: \u201c{reflow([l for l in re.split(r'[\r\n]+', m[1]) if l.strip()])}\u201d")
    if label == "10" and airline == "BA":
        m = re.match(r"MET\d\d(\w{3,4})$", text)
        if m:
            return result("request", f"Crew requested weather for {m[1]}")
    if label == "14" and airline == "F9":
        # Frontier: count, flags, airport, HHMMSS, a value. The time falls 33-109 minutes after
        # receipt (10th-90th percentile), so it is the ETA at that airport; the value repeats
        # across a flight's messages and has nothing to check it by, so it isn't shown.
        m = re.match(r"\d,[^,]*,[^,]*,[YN],[YN],[YN],(" + ICAO_AP + r"),(\d\d)(\d\d)(\d\d),", text)
        if m and int(m[2]) < 24:
            return result("flight", f"ETA {m[2]}:{m[3]}:{m[4]} UTC at {m[1]}")
    if label == "4P":
        # The request for the runway data that comes back as 4N: 35 of 56 are followed by a
        # 4N from the same flight, 40 s later at the median.
        m = re.match(r"\d+,C,,\d,\d\d/\d\d,([A-Z]{3,4}),([A-Z]{3,4}),", text)
        if m:
            return result("request", f"Crew requested landing data for {m[2]}", [f"Flight {m[1]} \u2192 {m[2]}"])
    if label in ("3J", "3S"):
        # Sent half a minute before receipt, all 3J from Denver in the climb; what they are
        # for isn't known, so only the route and time are given.
        m = re.match(r"\d\d(\d\d)(\d\d) \d\d([A-Z]{3}) ([A-Z]{3})\b", text)
        if m:
            return result("flight", f"Flight message {m[3]} \u2192 {m[4]}", [f"Sent {m[1]}:{m[2]} UTC"])
    if "/CMUVER/" in text[:10]:
        return result("data", "Datalink unit software versions", [f"\u201c{reflow([l for l in text.splitlines() if l.strip()])}\u201d"])
    if label == "10" and airline == "FX":
        m = re.search(r"/WXREQ\s*/TYP \d/STA (\w{3,4})", text)
        if m:
            return result("request", f"Crew requested weather for {m[1]}")
        if re.search(r"/ACKMSG/", text):
            return result("link", "Acknowledged a message from the airline")
    return None


def translate_arinc620(label, text):
    """Standard downlinks whose text ARINC 620 fixes. The decoder has already taken off the
    message number and flight identifier (the specification's characters 1-10), so the text
    starts at its character 11."""
    if label == "Q3":  # Clock Update Advisory: time before reset, space, time after
        m = re.fullmatch(r"(\d\d)(\d\d) (\d\d)(\d\d)", text)
        if m:
            return result("flight", f"Aircraft clock reset from {m[1]}:{m[2]} to {m[3]}:{m[4]} UTC")
    if label == "QF":  # OFF/Destination Report: departure (IATA), OFF time, destination
        m = re.match(r"([A-Z0-9 ]{3})(\d\d)(\d\d)([A-Z0-9 ]{3})", text)
        if m and int(m[2]) < 24 and int(m[3]) < 60:
            dep, dest = m[1].strip(), m[4].strip()
            return result("flight", "Took off" + (f" from {dep}" if dep else "") + f" at {m[2]}:{m[3]} UTC" +
                          (f", bound for {dest}" if dest else ""))
    if label == "Q2":  # ETA Report: destination (IATA), ETA, fuel quantity in airline units
        m = re.match(r"([A-Z0-9 ]{3})(\d\d)(\d\d)([ \d]{4})?(.*)", text)
        if m and int(m[2]) < 24 and int(m[3]) < 60:
            dest = m[1].strip() or (re.search(r"/DS (\w{3,4})", m[5]) or [None, None])[1]
            return result("flight", f"ETA {m[2]}:{m[3]} UTC" + (f" at {dest}" if dest else ""),
                          [f"Fuel {int(m[4])} (airline units)" if m[4] and m[4].strip() else None])
    if label == "Q7":  # Delay Message: free text
        return result("flight", "Delay report" + (f": “{reflow([text])}”" if text.strip() else ""))
    if label == "HX":  # Undelivered Uplink Report: optional /addresses. then free text
        body = re.sub(r"^/[^.]*\.", "", text).strip()
        return result("link", "An uplink reached the aircraft but could not be passed to the system it was for",
                      [f"“{body}”" if body else None])
    if label == "5D":  # ATIS Request: the request is free text
        airport = re.search(r"(?<![A-Z])(" + ICAO_AP + r")", text)
        return result("request", f"Crew requested the ATIS for {airport[1]}" if airport else "Crew requested an ATIS")
    return None


def translate_posn(body):
    """ARINC 702 flight-computer position report: POSNlatlon,wpt,time,FL,next,eta,nextnext,temp,wind,..."""
    m = re.search(r"POSN([NS]?)(\d{2})(\d{2})(\d)([EW])(\d{3})(\d{2})(\d),([^,]*),(\d{6}),(\d{2,3}),([^,]*),(\d{6})?,([^,]*),([MP]\d{1,2}),(\d{4,6})", body)
    if not m:
        return None
    lat = (int(m[2]) + (int(m[3]) + int(m[4]) / 10) / 60) * (-1 if m[1] == "S" else 1)
    lon = (int(m[6]) + (int(m[7]) + int(m[8]) / 10) / 60) * (-1 if m[5] == "W" else 1)
    wpt, t_over, level, nxt, eta, then, temp, wind = m[9], m[10], m[11], m[12], m[13], m[14], m[15], m[16]
    temp_c = int(temp[1:]) * (-1 if temp[0] == "M" else 1)
    wdir, wspd = wind[:3], int(wind[3:])
    if re.fullmatch(r"[NS]\d{5}[EW]\d{6}", wpt):  # waypoint given as coordinates
        wpt = latlon((int(wpt[1:3]) + int(wpt[3:6]) / 600) * (-1 if wpt[0] == "S" else 1),
                     (int(wpt[7:10]) + int(wpt[10:13]) / 600) * (-1 if wpt[6] == "W" else 1))
    summary = f"Position report: over {wpt or latlon(lat, lon)} at {hhmmss(t_over)}, {fl(level)}"
    details = [latlon(lat, lon), (f"Next waypoint {nxt}" + (f" at {hhmmss(eta)}" if eta else "") + (f", then {then}" if then else "")) if nxt else None,
               f"Outside air {temp_c}°C", f"Wind {wdir}° at {wspd} kt"]
    # ARINC 702A puts fuel remaining after the wind, in the airline's units. Here they are
    # hundreds of pounds: over 5,342 consecutive pairs of reports from one flight the value
    # falls at 55-61 an hour for every narrowbody fleet (5,500-6,100 lb/h, an A320's or a
    # 737's burn), twice that for the Hawaiian and FedEx widebodies, and rises in two.
    fuel = re.match(r",(\d{2,4})(?=[0-9A-F]{4}$|[,/])", body[m.end():].strip())
    if fuel:
        details.append(f"Fuel remaining {int(fuel[1]) * 100:,} lb")
    route = re.search(r"/RI:DA:(" + ICAO_AP + r"):AA:(" + ICAO_AP + r")", body)
    if route:
        details.insert(0, f"Flight {route.group(1)} → {route.group(2)}")
    return result("position", summary, details)


# ------------------------------------------------------------ airline formats

UA_CODES = {
    "B6": "Crew requested landing performance data",
    "R3": "Crew requested a Howgozit (fuel and schedule progress) report",
    "C3": "Crew requested a gate assignment",
    "C4": "Crew message to dispatch",
    "ET": "Estimated arrival time report",
    "33": "Avionics system configuration report",
    "14": "Takeoff (OFF) report",
    "13": "Pushback (OUT) report",
    "15": "Landing (ON) report",
    "16": "Gate arrival (IN) report",
    "71": "Message to maintenance control",
}


def translate_united_slash(msg):
    short = re.match(r"/(\w\w) ([A-Z]{3})([A-Z]{3})(?:\s+(.*))?$", msg["text"], re.S)
    if short and short.group(1) in UA_CODES:
        code, orig, dest, rest = short.groups()
        rest = rest or ""
        details = [f"Flight {orig} → {dest}"]
        if code == "C4" and rest.strip():
            return result("crew", f"Crew message to dispatch: “{reflow(rest.splitlines())}”", details)
        summary = UA_CODES[code]
        rwy = re.match(r"([A-Z]{3}) R(\d\d[LRC]?)", rest)
        if code == "B6" and rwy:
            summary += f" for {rwy.group(1)} runway {rwy.group(2)}"
        if code == "C3":
            summary = f"Crew requested a gate assignment at {dest}"
        cat = "request" if code in ("B6", "R3", "C3") else "flight" if code in ("ET", "13", "14", "15", "16") else "data"
        return result(cat, summary, details)
    m = re.match(r"/(\w\w) (.{2,18}?)\s*/ ?(" + ICAO_AP + r")? ?(" + ICAO_AP + r")? ?(\d\d)? ?(\d{6})?(.*)", msg["text"], re.S)
    if not m:
        return None
    code, desc, orig, dest, _day, t, rest = m.groups()
    details = [f"Flight {orig} → {dest}" if orig and dest else None, f"Sent {hhmmss(t)}" if t else None]
    # Free-text messages to dispatch: header line, then the crew's words
    body = re.split(r"[\r\n]+", rest or "")[1:]
    if "DISP" in desc.upper() and any(line.strip() for line in body):
        return result("crew", f"Crew message to dispatch: “{reflow(body)}”", details)
    if code == "C3" or "GATE" in desc.upper():
        return result("request", f"Crew requested a gate assignment at {dest}" if dest else UA_CODES["C3"], details)
    if code == "R3" or "HOWGOZIT" in desc.upper():
        return result("request", UA_CODES["R3"], details)
    summary = UA_CODES.get(code) or sentence(desc)
    rwy = re.search(rf"({ICAO_AP}) R(\d\d[LRC]?)", rest or "")
    if rwy:
        summary += f" for {rwy.group(1)} runway {rwy.group(2)}"
    eon = re.search(r"EON (\d{4})", rest or "")
    if eon:
        summary += f": ETA {hhmmss(eon.group(1))}"
    off = re.search(r"/TIME (\d{4})", rest or "")
    if code == "14" and off:
        summary = f"Took off from {orig} at {hhmmss(off.group(1))}" + (f", bound for {dest}" if dest else "")
    cat = "flight" if code in ("ET", "13", "14", "15", "16") else "request" if code == "B6" else "data"
    return result(cat, summary, details)


def translate_skywest(msg):
    parts = [p.strip() for p in msg["text"].split(",")]
    if len(parts) < 4 or parts[0] != "P":
        return None
    label, text = msg["label"], msg["text"]
    stamp = parts[2]
    t = re.search(r"(\d\d:\d\d:\d\d)", stamp)
    when = f"{t.group(1)} UTC" if t else None
    if "METAR" in parts:
        stations = [p for p in parts[parts.index("METAR") + 1:] if re.fullmatch(ICAO_AP, p)]
        return result("request", f"Crew requested current weather (METAR) for {', '.join(stations) or 'a station'}",
                      [when])
    p = msg.get("position")
    if p:
        alt = None
        m = re.search(r"[NS] ?\d+\.\d+ [EW] ?\d+\.\d+,(\d{3,5}),", text)
        if m:
            alt = feet(m.group(1))
        return result("position", f"Position report: {latlon(p['lat'], p['lon'])}" + (f" at {alt}" if alt else ""),
                      [f"Reported {when}" if when else None])
    route = route_in(",".join(parts))
    words = free_text_lines(" ".join(q for q in parts if re.search(r"[A-Z]{2,} [A-Z]{2,}", q)))
    summary = "Flight status report" + (f", {route[0]} → {route[1]}" if route else "")
    if words:
        summary += f": “{reflow(words)}”"
    return result("crew" if words else "flight", summary, [when])


def translate_frontier(msg):
    text = msg["text"]
    m = re.match(r"POSN ?[\d.]+[EW][\d.]+, *\d+,(\d{6}),[^,]*,[^,]*, *[^,]*,[^,]*,(\d{6}),(" + ICAO_AP + ")", text)
    if m:
        return result("position", f"Position report at {hhmmss(m.group(1))}, heading for {m.group(3)}",
                      [pos_detail(msg), f"ETA {hhmmss(m.group(2))}"])
    m = re.match(r"[NS] ?\d{6}[EW]\d{7},[-\w]*,(\d{6}),", text)
    if m:
        return result("position", f"Position report at {hhmmss(m.group(1))}", [pos_detail(msg)])
    return None


# ------------------------------------------------- automated weather observations (AMDAR)
# Airlines send series of samples (position, time, altitude, temperature, wind). Each airline packs the
# same fields differently; the layouts below were matched against live traffic. Temperatures are whole
# degrees except where noted.

def _signed(sign, digits, tenths=False):
    value = int(digits) / (10 if tenths else 1)
    return -value if sign in "M-" else value


def weather_samples(text):
    """Returns (origin, destination, [sample dicts]) for known weather-observation formats, or None."""
    text = re.sub(r"^#[A-Z0-9]{2}B", "", text)  # H1 messages carry the sublabel inline ("#DFB", "#10B") when the decoder didn't split it
    # Delta *WOB (one observation a message): *WOB DTW PHX 5100F DDMM HHMMSS TAT SAT FL Mach ??
    # lat (DDMMm) lon (DDDMMm) wind ddd ff. "*WOBDTWPHX5100F 0511013143M230M52336081506N40577W101246263029:"
    # read against ADS-B over 1,300 reports: position 1 km off, flight level exact, and the
    # Mach, wind and track close the wind triangle on the ADS-B ground speed. The first
    # temperature is total, the second static (the one the wind map wants). Date and time
    # are sometimes dashes; the message's own time stands in then.
    m = re.match(r"\*WOB([A-Z]{3})([A-Z]{3})\d{4}[A-Z] (?:\d{4}|-{4})(\d{6}|-{6})[MP]\d{3}([MP])(\d{3})(\d{3})(\d{3})\d{2}"
                 r"([NS])(\d{2})(\d{3})([EW])(\d{3})(\d{3})(\d{3})(\d{3}):", text)
    if m:
        orig, dest, t, sg, sat, level, mach, ns, la, lam, ew, lo, lom, wd, ws = m.groups()
        sample = {"lat": (int(la) + int(lam) / 10 / 60) * (-1 if ns == "S" else 1),
                  "lon": (int(lo) + int(lom) / 10 / 60) * (-1 if ew == "W" else 1),
                  "time": t[:4] if t.isdigit() else "", "alt": int(level) * 100, "temp": _signed(sg, sat, True),
                  "wdir": int(wd), "wspd": int(ws), "mach": int(mach) / 1000}
        return orig, dest, [sample]
    # Boeing SB01 weather report (United, American, FedEx, BA, Swiss, Korean...): a header
    # "SB0122BA_N779UA  PHOGKDEN237" then rows " 38034-1049790807 36194-450205056098/9W022035":
    # lat and lon in thousandths, HHMM, altitude ft, temperature in tenths (a space for +),
    # wind ddd ff, then six characters and six digits not read. Same row as United's EB0032AA_.
    m = re.match(r"SB01\d\dBA_\S+\s+(" + ICAO_AP + ")(" + ICAO_AP + ")", text)
    if m:
        rows = re.findall(r"(-?\d{5})(-?\d{5,6})(\d{4}) (\d{5})([-+ ]\d{3})(\d{3})(\d{3})", text)
        samples = [{"lat": int(la) / 1000, "lon": int(lo) / 1000, "time": t, "alt": int(alt), "temp": int(temp) / 10,
                    "wdir": int(wd), "wspd": int(ws)} for la, lo, t, alt, temp, wd, ws in rows]
        return m.group(1), m.group(2), samples
    # Southwest ++765xx/++865xx (documented AMDAR layout): lat DDMM.m, lon, DDHHMM, alt ft, temp °C, wind, phase
    # United EB0116AB_ carries the same sample rows after a comma-separated header.
    m = re.match(r"\+\+\d+,[^,]*,[^,]*,\d{6},[^,]*,(" + ICAO_AP + "),(" + ICAO_AP + ")", text) or \
        re.match(r"ABS\d{3}[A-Z]{2}_\S+?,[^,]*,[^,]*,(" + ICAO_AP + "),(" + ICAO_AP + ")", text) or \
        re.match(r"EB\d{4}AB_[^\r\n]*?,(" + ICAO_AP + "),(" + ICAO_AP + "),", text) or \
        re.match(r"(?:[^\n]*\n)?()()[NS]\d{4}\.\d,[EW]\d{5}\.\d,\d{6}, ?\d+,", text)  # continuation block: samples only
    if m:
        rows = re.findall(r"([NS])(\d{2})(\d{2}\.\d),([EW])(\d{3})(\d{2}\.\d),\d\d(\d{4}), ?(\d+), ?(-?\d+\.\d),(\d{3}),(\d{3}),(\w\w)", text)
        samples = [{"lat": (int(a) + float(b) / 60) * (-1 if ns == "S" else 1),
                    "lon": (int(c) + float(d) / 60) * (-1 if ew == "W" else 1), "time": t, "alt": int(alt),
                    "temp": float(temp), "wdir": int(wd), "wspd": int(ws),
                    "phase": {"CL": "climb", "DC": "descent", "ER": "en route"}.get(ph)}
                   for ns, a, b, ew, c, d, t, alt, temp, wd, ws, ph in rows]
        return m.group(1), m.group(2), samples
    # Alaska: 402#.140926.171114….KSEA.KMCI.CR…#  then N42.6001.W103.9351.141711.#35021.-46.5.225.096.CR#
    m = re.search(r"\.\d{6}\.\d+\.(" + ICAO_AP + r")\.(" + ICAO_AP + r")\.[A-Z]{2}\.", text)
    if m and "#" in text:
        rows = re.findall(r"([NS])(\d+\.\d+)\.([EW])(\d+\.\d+)\.\d\d(\d{4})\.#(\d+)\.(-?\d+\.\d)\.(\d{3})\.(\d{3})\.", text)
        samples = [{"lat": float(la) * (-1 if ns == "S" else 1), "lon": float(lo) * (-1 if ew == "W" else 1),
                    "time": t, "alt": int(alt), "temp": float(temp), "wdir": int(wd), "wspd": int(ws)}
                   for ns, la, ew, lo, t, alt, temp, wd, ws in rows]
        return m.group(1), m.group(2), samples
    # United/Southwest ABS0nnDA: " 41350-1016991530038004-51-245053" lat, lon (thousandths), HHMM, alt ft, temp, wind
    m = re.match(r"ABS\d{3}[A-Z]{2}_.{0,14}?(" + ICAO_AP + ")(" + ICAO_AP + r")\s*\d*\s*[\r\n]", text)
    if m:
        rows = re.findall(r"(-?)(\d{5})(-?)(\d{6})(\d{4})(\d{6})([-+ ])(\d\d)([\d-])(\d{3})(\d{3})", text)
        samples = [{"lat": int(la) / 1000 * (-1 if s1 else 1), "lon": int(lo) / 1000 * (-1 if s2 else 1), "time": t,
                    "alt": int(alt), "temp": (int(td) + (int(tt) / 10 if tt.isdigit() else 0)) * (-1 if sg == "-" else 1),
                    "wdir": int(wd), "wspd": int(ws)}
                   for s1, la, s2, lo, t, alt, sg, td, tt, wd, ws in rows]
        return m.group(1), m.group(2), samples
    # Southwest 764xx, Alaska D3M, Delta/Northwest WX02: N39679W104669 1528 1033 P011 287021 (alt in tens of feet)
    # American D3B/D3M: the same rows after IATA codes with a space ("D3M130ORD DEN "), temperature in tenths
    # (M107 at 20,000 ft is -10.7°C; -107 is not a temperature).
    american = re.match(r"D3[BM]\d{3}([A-Z]{3}) ([A-Z]{3}) N\d{5}W", text)
    m = american or re.match(r"\d{5}\r?\n\d\dE\d\d(" + ICAO_AP + ")(" + ICAO_AP + ")", text) or \
        re.match(r"D3M\d{3}(" + ICAO_AP + ")(" + ICAO_AP + r")N\d{5}W", text) or \
        re.search(r"WX\d\dEN\d\d(" + ICAO_AP + ")(" + ICAO_AP + ")", text)
    if m:
        tenths = bool(american) or text.lstrip("/ ").startswith(("WX", "A3", "A2")) or "/WX" in text[:60]  # Delta format uses tenths
        rows = re.findall(r"N(\d{5})W(\d{6})(\d{4})(\d{4})([MP])(\d{3})(\d{3})(\d{3})", text)
        samples = [{"lat": int(la) / 1000, "lon": -int(lo) / 1000, "time": t, "alt": int(alt) * 10,
                    "temp": _signed(sg, tv, tenths), "wdir": int(wd), "wspd": int(ws)}
                   for la, lo, t, alt, sg, tv, wd, ws in rows]
        return m.group(1), m.group(2), samples
    # Alaska E330: E330KSEAKDEN then N40591W106515 0535 3033 M034 248023 G0009; continuation rows carry no time.
    # UPS E503: the same rows after IATA codes with spaces ("E503SLC SDF "), split by line breaks mid-row
    # (altitude within 300 ft of ADS-B at FL390, wind 289/51 against a 499 kt eastbound ground speed).
    m = re.match(r"E\d{3}(?:(" + ICAO_AP + ")(" + ICAO_AP + r")|([A-Z]{3}) ([A-Z]{3}) )N\d{5}W", text)
    if m:
        samples, t = [], ""
        for la, lo, when, alt, sg, tv, wd, ws in re.findall(r"N(\d{5})W(\d{6})(\d{4})?(\d{4})([MP])(\d{3})(\d{3})(\d{3})G",
                                                             re.sub(r"[\r\n]", "", text)):
            t = when or t
            samples.append({"lat": int(la) / 1000, "lon": -int(lo) / 1000, "time": t, "alt": int(alt) * 10,
                            "temp": _signed(sg, tv, tenths=bool(m.group(3))), "wdir": int(wd), "wspd": int(ws)})  # UPS: M567 is -56.7
        return m.group(1) or m.group(3), m.group(2) or m.group(4), samples
    # American A3E: A3E6 DDHHMM DEN ORD then N40285W104237 2876 M315 239058 G0009 ... - the D3B/D3M rows
    # (altitude in tens of feet, temperature in tenths) without a time each; the header's is used.
    m = re.match(r"A3E\d\d\d(\d{4})([A-Z]{3}) ([A-Z]{3}) N\d{5}W", text)
    if m:
        rows = re.findall(r"N(\d{5})W(\d{6})(\d{4})([MP])(\d{3})(\d{3})(\d{3})G", re.sub(r"[\r\n]", "", text))
        samples = [{"lat": int(la) / 1000, "lon": -int(lo) / 1000, "time": m.group(1), "alt": int(alt) * 10,
                    "temp": _signed(sg, tv, True), "wdir": int(wd), "wspd": int(ws)} for la, lo, alt, sg, tv, wd, ws in rows]
        return m.group(2), m.group(3), samples
    # Northwest *WXR: N40301W107444 0910 371 -505 197 048 00 (flight level, temperature in tenths); no route
    if text.startswith("*WXR"):
        rows = re.findall(r"N(\d{5})W(\d{6})(\d{4})(\d{3})([-+ ]\d{3})(\d{3})(\d{3})", text)
        samples = [{"lat": int(la) / 1000, "lon": -int(lo) / 1000, "time": t, "alt": int(level) * 100,
                    "temp": int(temp) / 10, "wdir": int(wd), "wspd": int(ws)}
                   for la, lo, t, level, temp, wd, ws in rows]
        return None, None, samples
    # United EB0032AA_: reg, route, then " 40370-1053961602 39000-5162000530107": lat, lon, HHMM, alt ft, temp tenths, wind
    m = re.match(r"EB\d{4}AA_ \S+ (" + ICAO_AP + ")(" + ICAO_AP + ")", text)
    if m:
        rows = re.findall(r"(-?\d{5})(-?\d{6})(\d{4}) (\d{5})([-+ ]\d{3})(\d{3})(\d{3})", text)
        samples = [{"lat": int(la) / 1000, "lon": int(lo) / 1000, "time": t, "alt": int(alt), "temp": int(temp) / 10,
                    "wdir": int(wd), "wspd": int(ws)} for la, lo, t, alt, temp, wd, ws in rows]
        return m.group(1), m.group(2), samples
    # Allegiant ABS071BA_: header line with tail and route, rows " 39750-1058341328 38012-513195 54": lat, lon, HHMM,
    # alt ft, temp (tenths, the tenths digit sometimes missing), wind direction, wind speed
    m = re.match(r"ABS\d{3}BA_\s*\S+\s+\d+(" + ICAO_AP + ")(" + ICAO_AP + ")", text)
    if m:
        rows = re.findall(r"(-?\d{5})(-?\d{6})(\d{4}) (\d{5})([-+ ]\d\d)([\d-])(\d{3}) ?(\d{2,3})", text)
        samples = [{"lat": int(la) / 1000, "lon": int(lo) / 1000, "time": t, "alt": int(alt),
                    "temp": int(td) + (int(tt) / 10 if tt.isdigit() else 0) * (-1 if td.startswith("-") else 1),
                    "wdir": int(wd), "wspd": int(ws)} for la, lo, t, alt, td, tt, wd, ws in rows]
        return m.group(1), m.group(2), samples
    return None


def hhmm(t):
    """"1412" or "141230" as 14:12 / 14:12:30; None when absent."""
    return f"{t[:2]}:{t[2:4]}" + (f":{t[4:6]}" if len(t) >= 6 else "") if t and t[:4].isdigit() else None


POSITION_COLUMN = column("Position", fmt=lambda p: latlon(*p))


def weather_table(samples):
    """Every sample of a weather profile, from the fields weather_samples already reads."""
    if len(samples) < 2:
        return None
    mach = any(s.get("mach") for s in samples)
    cols = [column("Time", "UTC"), POSITION_COLUMN, column("Altitude", "ft", "{:,}"), column("Outside air", "°C", "{:.1f}"),
            column("Wind", "°/kt", lambda w: f"{w[0]:03d}/{w[1]}")] + ([column("Mach", "", "{:.3f}")] if mach else [])
    return table(cols, [[hhmm(s.get("time")), (s["lat"], s["lon"]), s["alt"], s["temp"], (s["wdir"], s["wspd"])]
                        + ([s.get("mach")] if mach else []) for s in samples])


def translate_weather(msg):
    found = weather_samples(msg["text"])
    m = re.match(r"A3M\d{7}([A-Z]{3}) ([A-Z]{3})", msg["text"]) if not found else None
    if m:  # American: altitude (tens of ft), temperature (tenths), wind; no positions
        rows = re.findall(r"(\d{4})([MP])(\d{3})(\d{3})(\d{3})[GB]\d{4}", msg["text"])
        if rows:
            alts = [int(r[0]) * 10 for r in rows]
            alt, sign, temp, wdir, wspd = rows[-1]
            return result("data", f"Weather observations ({plural(len(rows), 'sample')}, {alts[0]:,} → {alts[-1]:,} ft)",
                          [f"Flight {m.group(1)} → {m.group(2)}",
                           f"Latest: {int(alt) * 10:,} ft, {_signed(sign, temp, True):.0f}°C, wind {wdir}° at {int(wspd)} kt"])
    if not found:
        return None
    orig, dest, samples = found
    details = [f"Flight {orig} → {dest}" if orig else None]
    if not samples:
        return result("data", "Automated weather observations along the route", details)
    first, last = samples[0], samples[-1]
    trend = "climbing" if last["alt"] > first["alt"] + 500 else "descending" if last["alt"] < first["alt"] - 500 else "level"
    alts = f"{first['alt']:,} → {last['alt']:,} ft" if trend != "level" else f"{last['alt']:,} ft"
    summary = f"Weather observations ({plural(len(samples), 'sample')}, {trend} {alts})".replace("level ", "at ")
    t = last["time"]
    details.append(f"Latest{f' {t[:2]}:{t[2:4]} UTC' if t else ''}: {last['alt']:,} ft, {last['temp']:.0f}°C, "
                   f"wind {last['wdir']:03d}° at {last['wspd']} kt" + (f", Mach {last['mach']:.3f}" if last.get("mach") else "") +
                   f", at {latlon(last['lat'], last['lon'])}")
    return result("data", summary, details, position={"lat": round(last["lat"], 4), "lon": round(last["lon"], 4),
                                                       "src": "Weather report"} if len(samples) == 1 else None,
                  tables=[weather_table(samples)])


# ------------------------------------------------- aircraft monitoring reports
# Engine/airframe monitoring layouts are airline-configured and unpublished, so only the parts that are
# unambiguous are read: report identity, route, flight phase, generation time, and trip-report samples.

PHASE_CODES = {"TKO": "takeoff", "TKOF": "takeoff", "TO": "takeoff", "CLB": "climb", "CLMB": "climb", "CL": "climb",
               "CRZ": "cruise", "CR": "cruise", "CRS": "cruise", "DES": "descent", "DESC": "descent", "DE": "descent", "DC": "descent",
               "APU": "APU", "LD": "landing", "AP": "approach", "ER": "en route", "IC": "initial climb"}


def translate_trip_report(text):
    hashed = re.findall(r"TRP#(\d{6})#(-?\d+\.\d+)#(-?\d+\.\d+)#(\d{3})#", text) or \
        re.findall(r"TRP (\d{6}) +(-?\d+\.\d+) +(-?\d+\.\d+) +(\d{3}) ", text)  # Alaska / American
    if hashed:
        t, lat, lon, level = hashed[-1]
        return result("data", f"Automated trip report (FL{int(level)} at {hhmmss(t)})",
                      [f"Position {latlon(float(lat), float(lon))}"], tables=[trip_table(hashed)])
    m = re.search(r"TRP (" + ICAO_AP + ") (" + ICAO_AP + ")", text)
    if not m:
        return None
    # Fields separated by commas ("/A1 003058, 38.2482,-107.9395,350,") or spaces ("/A1 005634  37.8666 -105.3102 390 ").
    # The spaced form went unread until 21 November; on 20 November its last sample sat 1.2 km
    # from the ADS-B fix and 12 ft from its altitude (8 reports within 3 minutes of a fix).
    rows = re.findall(r"/A\d+ (\d{6}),? +(-?\d+\.\d+)(?:, *| +)(-?\d+\.\d+)(?:, *| +)(\d{3})[, ]", text)
    details = [f"Flight {m.group(1)} → {m.group(2)}"]
    summary = "Automated trip report"
    if rows:
        t, lat, lon, level = rows[-1]
        summary += f" ({plural(len(rows), 'sample')}, latest FL{int(level)} at {hhmmss(t)})"
        details.append(f"Latest position {latlon(float(lat), float(lon))}")
    return result("data", summary, details, tables=[trip_table(rows)])


def trip_table(rows):
    """(HHMMSS, lat, lon, flight level) per trip-report sample, as a table when there are several."""
    if len(rows) < 2:
        return None
    return table([column("Time", "UTC"), POSITION_COLUMN, column("Flight level", "", "FL{}")],
                 [[hhmm(t), (float(lat), float(lon)), int(level)] for t, lat, lon, level in rows])


def translate_performance_table(text):
    """Southwest takeoff/climb performance tables: header, then time,phase,?,alt,speed,mach,…"""
    m = re.match(r"\w{5},\d{4},(B7[\w-]+),\d{6},\w+,(" + ICAO_AP + "),(" + ICAO_AP + r")[^\n]*\r?\n"
                 r"(\d\d\.\d\d\.\d\d),([A-Z]{2}),\d+,(\d{4,5}),(\d+\.\d),(\.\d+)", text)
    if not m:
        return None
    ac_type, orig, dest, t, phase, alt, speed, mach = m.groups()
    name = PHASE_CODES.get(phase, phase).capitalize()
    extras = [f"{int(alt):,} ft", f"{float(speed):.0f} kt", f"Mach {float(mach):.2f}"]
    if "FLAPS-UP" in text:
        extras.append("flaps up")
    return result("data", f"{name} performance report: {', '.join(extras)}",
                  [f"Flight {orig} → {dest}", f"{ac_type} · recorded {t.replace('.', ':')} UTC"])


def acms_header(body):
    """CC<tail>,SEP14,124704,KCLT,KDEN,1328 -> (generated time, origin, destination)."""
    m = re.search(r"CC\w+,[A-Z]{3}\d\d,(\d{6}), ?(\w{3,4}),(\w{4})", body)
    return (m.group(1), m.group(2) if len(m.group(2)) == 4 else "K" + m.group(2), m.group(3)) if m else None


def translate_tagged_weather(text):
    if not text.startswith("WEATHER/POSITION REPORT"):
        return None
    tags = dict(re.findall(r"([A-Z]{2,5}):\s*(-?[\w.]+)", text))
    parts = []
    if tags.get("ALT", "").isdigit():
        parts.append(f"{int(tags['ALT']):,} ft")
    if "MACH" in tags:
        parts.append(f"Mach {tags['MACH']}")
    if "SAT" in tags:
        parts.append(f"outside air {float(tags['SAT']):.0f}°C")
    gmt = re.search(r"GMT:\s*(\d\d:\d\d)", text)
    return result("data", "Weather/position report" + (f": {', '.join(parts)}" if parts else ""),
                  [f"Reported {gmt.group(1)} UTC" if gmt else None])


# United's 737 hydraulic report, HYDN: tail, date, route and flight, then up to twelve
# samples a few seconds apart, ~70 characters each with no separators to rely on (two
# fields run together once N1 reaches 100):
#
#   HYDN12221300926KPSPKDEN1010...  -8.0 39.78 39.84 76.69 76.72 -33.5  300310.731142800 56369
#       73.0 83.830603036   0.000   0.000:::AIRFALSE
#
# Read as total air temperature, N1 and N2 for each engine, static air temperature,
# altitude, Mach, gross weight, a sample counter, two hydraulic quantities, system A and B
# pressure, two unknowns, and an air/ground flag. No ADS-B pairs with these - they come
# over plain ACARS with no ICAO address, and hold a recorded window rather than the present
# - so the checks are physical: over 26,286 airborne samples total temperature equals
# static temperature x (1 + 0.2 Mach^2) to within 0.2 C (5th-95th percentile), static
# temperature tracks altitude at r=-0.982, altitude changes under 3,300 ft/min between
# samples at the 99th percentile, the 616 ground samples leaving Denver read 5,131 ft at the
# median, and the pressures stay within 3,008-3,088. Weight is in pounds: 104,000-168,000,
# a 737's range and twice its maximum in kilograms. The engine pairs agree to 0.07% at the
# median and the pairs move together at r=0.983; the first idles near 30% and the second
# near 73%, rising to about 96 and 99 at climb power, which is fan (N1) and core (N2) on a
# CFM56.
# Columns shared by the sampled reports below: altitude (blank on the ground), Mach, static
# and total air temperature, then the engine pairs (engine 1, engine 2).
SAMPLE_COLUMNS = [column("Altitude", "ft", "{:,}"), column("Mach", "", "{:.3f}"),
                  column("SAT", "°C", "{:.1f}"), column("TAT", "°C", "{:.1f}")]
ENGINE_COLUMNS = {"n1a": column("N1 #1", "%", "{:.2f}"), "n1b": column("N1 #2", "%", "{:.2f}"),
                  "n2a": column("N2 #1", "%", "{:.2f}"), "n2b": column("N2 #2", "%", "{:.2f}")}

HYDN_HEAD = re.compile(r"HYDN(\d{4,5})(\d{6})(" + ICAO_AP + ")(" + ICAO_AP + r")(\d{4})")
HYDN_ROW = re.compile(r"(-?\d+\.\d) *(\d+\.\d\d) *(\d+\.\d\d) *(\d+\.\d\d) *(\d+\.\d\d) *(-?\d+\.\d) *(-?\d+?)(0\.\d{3})"
                      r"(\d{6}) *(\d+) *(\d+\.\d) *(\d+\.\d)(\d{4})(\d{4}) *(-?\d+\.\d{3}) *(-?\d+\.\d{3})...(AIR|GND)(?:TRUE|FALSE)")


def translate_hydn(text):
    text = re.sub(r"#DFB|[\r\n]", "", text)
    head = HYDN_HEAD.match(text)
    if not head:
        return None
    rows = HYDN_ROW.findall(text)
    details = [f"Flight {head[3]} → {head[4]}", f"N{head[1]}"]
    if not rows:
        return result("data", "Hydraulic monitoring report", details)
    first, last = rows[0], rows[-1]
    alt = lambda r: "on the ground" if r[16] == "GND" else f"{int(r[6]):,} ft"
    span = alt(first) if alt(first) == alt(last) else f"{alt(first)} → {alt(last)}"
    details += [f"Mach {float(first[7]):.3f}" if first[16] == "AIR" else None,
                f"Outside air {float(first[5]):.1f}°C (total {float(first[0]):.1f}°C)",
                f"N1 {float(first[1]):.1f}/{float(first[2]):.1f}%, N2 {float(first[3]):.1f}/{float(first[4]):.1f}%",
                f"Hydraulic pressure A {int(first[12]):,} psi, B {int(first[13]):,} psi",
                f"Gross weight {int(first[8]):,} lb"]
    grid = table(SAMPLE_COLUMNS + [ENGINE_COLUMNS["n1a"], ENGINE_COLUMNS["n1b"], ENGINE_COLUMNS["n2a"], ENGINE_COLUMNS["n2b"],
                                   column("Hyd A", "psi", "{:,}"), column("Hyd B", "psi", "{:,}"),
                                   column("Hyd qty 1", "%", "{:.1f}", likely=True), column("Hyd qty 2", "%", "{:.1f}", likely=True),
                                   column("Weight", "lb", "{:,}")],
                 [[None if r[16] == "GND" else int(r[6]), float(r[7]) if r[16] == "AIR" else None, float(r[5]), float(r[0]),
                   float(r[1]), float(r[2]), float(r[3]), float(r[4]), int(r[12]), int(r[13]), float(r[10]), float(r[11]),
                   int(r[8])] for r in rows])
    return result("data", f"Hydraulic monitoring report ({plural(len(rows), 'sample')}), {span}", details, tables=[grid])


# Airbus A320-family engine cruise report A02, sent by American and United, tagged groups:
#
#   A02/A32002,1,1/CCN453UA,NOV14,034132,KABQ,KDEN,1741/C106,58737,5000,99,.../
#   CEN236,33004,269,760,1221,305,I23014/CNN220,33048,.../EC010929,00007,.../EE011893,.../
#   N11236,1237,3691,0765,0842,0252,08231/N2.../S113436,0498,1266,3910,07071,061/S2.../
#   T1101,085,00,029,37,164,05577,N246/T2.../V1.../X1...
#
# A3xx gives the model (A32002 is an A320). CC: tail, date, time, route, flight number. CE
# (and CN, a second snapshot a moment apart): total air temperature in tenths (N is minus),
# pressure altitude, calibrated airspeed, Mach x 1000, gross weight in hundreds of pounds,
# what is probably the centre of gravity in tenths of a percent of MAC, and the engine type,
# I for IAE V2500 or C for CFM56. EC and EE lead with the two engine serial numbers. Then
# one N, S and T group per engine, laid out by engine type.
#
# Checked on 539 reports from 14-20 November (443 IAE, 96 CFM; about half arrive with the
# engine groups, the rest without):
#   - Mach from the calibrated airspeed and altitude equals the reported Mach to 0.0007.
#   - The inlet total pressure (T group) equals the standard atmosphere's total pressure at
#     that altitude and Mach to 0.03% at the median (0.3% on CFM), and the inlet temperature
#     equals the total air temperature to 0.3 C.
#   - Compression: the booster exit temperature that the inlet temperature and the booster
#     pressure ratio give under the ideal-gas law tracks the reported one at r=0.979 (0.08
#     with the rows shuffled), and the compressor exit temperature from the booster exit and
#     PS3 at r=0.981 (CFM, from the inlet: 0.967). The ratios, 0.99 and 0.93, are what real
#     compressor efficiency does to the ideal.
#   - N1 corrected to the inlet temperature tracks the engine pressure ratio at r=0.988 and
#     corrected fuel flow at r=0.981 (CFM, against PS3: N2 0.939, fuel flow 0.940, booster
#     exit temperature 0.916). Fuel flow is pounds per hour: 2,760 per engine at the median,
#     an A320's cruise burn in pounds, twice it in kilograms.
#   - Gross weight orders the models: A319 134,000 lb, A320 141,000, A321 172,000 at the
#     median, each under its maximum.
#   - The serials: all 133 tails always report the same pair, and no serial appears on two.
# Marked likely, because their checks are weaker: N2 on IAE (r=0.859), EGT (0.771, 0.681),
# the exhaust pressure (its ratio to the inlet sits 2.6% above the shared EPR figure), the
# shared EPR/N1 figure itself (the same number for both engines, so perhaps a target), and
# the centre of gravity, which has nothing to check it by. The fan pressure, oil and
# vibration fields and the X groups are not read.
# Sent bare ("A02/A32002,1,1/CC...") or in Airbus's report wrapper ("A320,092169,1,1,TB000000/
# REP002,01,01,4/CC..."), with the same body from CC on.
A02_HEAD = re.compile(r"(?:A02/A3(\d)(\d)\d\d,\d,\d|A3(\d)(\d),\d{6},\d,\d,TB\d+\s*/REP002,[^/]*)/")
A02_ENGINE_TYPES = {"I": "IAE V2500", "C": "CFM56"}
STATION = {  # label, unit, format, likely - for the engine table
    "n1": ("N1", "%", "{:.1f}", False), "n2": ("N2", "%", "{:.1f}", None), "egt": ("EGT", "°C", "{:.1f}", True),
    "ff": ("Fuel flow", "lb/h", "{:,.0f}", False), "p2": ("Inlet P", "psia", "{:.3f}", False),
    "t2": ("Inlet T", "°C", "{:.1f}", False), "p25": ("Booster exit P", "psia", "{:.3f}", False),
    "t25": ("Booster exit T", "°C", "{:.1f}", False), "ps3": ("Compressor exit P", "psia", "{:.1f}", False),
    "t3": ("Compressor exit T", "°C", "{:.1f}", False), "p5": ("Exhaust P", "psia", "{:.3f}", True)}
# Per engine type: (group, field index, divisor) for each station value.
A02_LAYOUTS = {
    "I": {"n1": ("N", 3, 10), "n2": ("N", 4, 10), "egt": ("N", 2, 10), "ff": ("N", 5, 0.1), "p2": ("T", 6, 1000),
          "t2": ("T", 7, 10), "p25": ("S", 0, 1000), "t25": ("S", 1, 10), "ps3": ("S", 2, 10), "t3": ("S", 3, 10),
          "p5": ("S", 4, 1000), "shared": ("N", 0, 1000)},
    "C": {"n2": ("N", 2, 10), "egt": ("N", 3, 10), "ff": ("N", 4, 0.1), "p2": ("T", 5, 1000),
          "t25": ("S", 1, 10), "ps3": ("S", 2, 10), "t3": ("S", 3, 10), "shared": ("N", 0, 10)},
}


# Airbus A320-family report A37 (bare, "A37/A31937,1,1/...", or wrapped as REP037), mostly a
# climb: an identity group, an engine group, twelve flight-condition samples five seconds
# apart, then a pair of engine groups per sample:
#
#   C1N820UA,NOV14,034340,KDEN,KSAT,1022/C29000,I73014,51,.../
#   C30160,0095,08052,343,1315,034240/C4.../.../E4.../      TAT, SAT, altitude, Mach, weight, time
#   E50846,0913,1334,1,1,1/5E0847,0910,1333,1,1,0/E6...     engine 1 and 2: N1, N2, EPR, flags
#
# Checked on 706 reports from 14-20 November: Mach from the two temperatures equals the
# reported Mach to 0.0004 at the median (3,668 samples with both); the last sample's altitude,
# carried forward at the report's own climb rate to the moment of the ADS-B fix (72 s later
# at the median), lands 96 ft from it; weight orders the models as in A02 (A319 133,000 lb,
# A320 142,000, A321 172,000). On IAE engines (I) N2 against N1, both corrected to the total
# temperature, traces the spool line at r=0.997 and N1 tracks EPR at r=0.967 (both 0.00
# shuffled). The A321neo engine groups (W) hold two other numbers per engine that are not
# read: they are not two shaft speeds (r=-0.05 corrected), and read as fuel flow they
# predict twice the weight the samples lose. 89 reports in a shorter layout are not read.
A37_HEAD = re.compile(r"(?:A37/A3(\d)(\d)\d\d,\d,\d|A3(\d)(\d),\d{6},\d,\d,TB\d+\s*/REP037,[^/]*)/")
A37_SAMPLE_TAGS = ["C3", "C4", "C5", "C6", "C7", "C8", "C9", "C0", "E1", "E2", "E3", "E4"]


def translate_a37(text):
    head = A37_HEAD.match(text)
    if not head:
        return None
    parts = [(p[:2], p[2:].split(",")) for p in re.sub(r"[\r\n]", "", text)[head.end():].split("/") if len(p) >= 2]
    if [t for t, _ in parts[:14]] != ["C1", "C2"] + A37_SAMPLE_TAGS or len(parts[0][1]) < 6:
        return None
    c1, c2 = parts[0][1], parts[1][1]
    kind = c2[1][:1] if len(c2) > 1 else ""
    model = f"A3{head[1] or head[3]}{head[2] or head[4]}"
    engines = parts[14:38] if kind == "I" else []
    rows = []
    for i, (_, f) in enumerate(parts[2:14]):
        if len(f) < 6:
            continue
        row = [hhmm(f[5]) if re.fullmatch(r"\d{6}", f[5]) else None, acms_value(f, 2), acms_value(f, 3, 1000),
               acms_value(f, 1, 10), acms_value(f, 0, 10), acms_value(f, 4, 0.01)]
        if len(engines) == 24:
            e1, e2 = engines[2 * i][1], engines[2 * i + 1][1]
            row += [acms_value(e1, 0, 10), acms_value(e2, 0, 10), acms_value(e1, 1, 10), acms_value(e2, 1, 10),
                    acms_value(e1, 2, 1000), acms_value(e2, 2, 1000)]
        rows.append(row)
    cols = [column("Time", "UTC"), column("Altitude", "ft", "{:,.0f}"), column("Mach", "", "{:.3f}"),
            column("SAT", "°C", "{:.1f}"), column("TAT", "°C", "{:.1f}"), column("Weight", "lb", "{:,.0f}")]
    if len(engines) == 24:
        cols += [column(f"{name} #{n}", unit, fmt) for name, unit, fmt in (("N1", "%", "{:.1f}"), ("N2", "%", "{:.1f}"),
                                                                           ("EPR", "", "{:.3f}")) for n in (1, 2)]
    alts = [r[1] for r in rows if r[1] is not None]
    trend = ("climbing " if alts[-1] > alts[0] + 500 else "descending " if alts[-1] < alts[0] - 500 else "") if alts else ""
    span = (f"{alts[0]:,.0f} → {alts[-1]:,.0f} ft" if trend else f"{alts[-1]:,.0f} ft") if alts else ""
    details = [f"Flight {c1[3]} → {c1[4]}" if airports.city(c1[3]) and airports.city(c1[4]) else None,
               ", ".join(filter(None, [c1[0] if re.fullmatch(r"[A-Z0-9-]{3,8}", c1[0]) else None, model,
                                       "IAE V2500 engines" if kind == "I" else None])),
               f"Generated {hhmmss(c1[2])}" if re.fullmatch(r"\d{6}", c1[2]) else None]
    return result("data", f"Performance report (A37, {plural(len(rows), 'sample')}" + (f", {trend}{span})" if span else ")"),
                  details, tables=[table(cols, rows)])


def acms_groups(text):
    """An ACMS report's /-separated groups by their two-letter tag: {"CE": ["N236", "33004", ...]}."""
    groups = {}
    for part in re.sub(r"[\r\n]", "", text).split("/"):
        if len(part) >= 2:
            groups.setdefault(part[:2], part[2:].split(","))
    return groups


def acms_value(fields, i, divisor=1):
    """Field i as a number divided by divisor, with a leading N meaning minus; None for XX or absent."""
    m = re.fullmatch(r"(N?)(\d+)", fields[i].strip()) if i < len(fields) else None
    if not m:
        return None
    v = int(m[2]) / divisor
    return -v if m[1] else v


def translate_a02(text):
    head = A02_HEAD.match(text)
    if not head:
        return None
    g = acms_groups(text)
    cc, ce = g.get("CC", []), g.get("CE", [])
    if len(cc) < 5 or len(ce) < 7:
        return None
    model = f"A3{head[1] or head[3]}{head[2] or head[4]}"
    kind = ce[6][:1]
    tat, alt, cas, mach, weight, cg = (acms_value(ce, i, d) for i, d in enumerate((10, 1, 1, 1000, 0.01, 10)))
    details = [f"Flight {cc[3]} → {cc[4]}" if re.fullmatch(ICAO_AP, cc[3]) and re.fullmatch(ICAO_AP, cc[4]) else None,
               ", ".join(filter(None, [cc[0], model, f"{A02_ENGINE_TYPES[kind]} engines" if kind in A02_ENGINE_TYPES else None])),
               f"Generated {hhmmss(cc[2])}" if re.fullmatch(r"\d{6}", cc[2]) else None,
               f"Calibrated airspeed {cas:.0f} kt, total air temperature {tat:.1f}°C" if cas and tat is not None else None,
               f"Gross weight {weight:,.0f} lb" if weight else None,
               f"Centre of gravity {cg:.1f}% MAC (likely)" if cg else None]
    serials = [g[t][0] for t in ("EC", "EE") if g.get(t) and re.fullmatch(r"\d{6}", g[t][0])]
    if len(serials) == 2:
        details.append(f"Engine serials {serials[0]} and {serials[1]}")
    layout, rows = A02_LAYOUTS.get(kind), []
    for engine in "12":
        if layout and all(t + engine in g for t in "NST"):
            v = {k: acms_value(g[grp + engine], i, d) for k, (grp, i, d) in layout.items()}
            if v["p2"] and 2 < v["p2"] < 15:  # the inlet pressure anchors the layout; anything else is a different one
                rows.append((engine, v))
    grid = None
    if rows:
        shared = rows[0][1]["shared"]
        if shared:
            details.append(f"{'EPR' if kind == 'I' else 'N1'} {shared:.3f}" if kind == "I" else f"N1 {shared:.1f}%")
            details[-1] += " (likely; one figure for both engines)"
        keys = [k for k in STATION if k in layout]
        cols = [column("Engine")] + [column(STATION[k][0], STATION[k][1], STATION[k][2],
                                            likely=STATION[k][3] if STATION[k][3] is not None else kind == "I")
                                     for k in keys]
        grid = table(cols, [[f"Engine {engine}"] + [v[k] for k in keys] for engine, v in rows], transpose=True)
    summary = f"Engine cruise report (A02)" + (f", {feet(int(alt))}" if alt else "") + (f", Mach {mach:.3f}" if mach else "")
    return result("data", summary, details, tables=[grid])


# United's PNM4 performance report: header with tail, route and phase (CRS for cruise),
# then samples five seconds apart, laid out like
#
#   28989 28988    85    854335++++++ 71 -31.5  -5.810.728    93    9329---00001100
#
# two altitudes, N1 for each engine in six-wide columns, unknowns, static and total air
# temperature, a 1, Mach, then N2 for each engine, also six wide. The columns are fixed
# width and must be read that way: "    33    332225..." is N1 33 and 33, and an earlier
# pattern that split on digits read the second as 3. Over 3,116 samples (11-19 November)
# the N1 pair agrees to 0 at the median and 2 at the 99th percentile, the N2 pair to 1 at the
# 95th; N2 idles near 74 and reaches 99-100 at climb power, as on HYDN. In 140 samples the N2
# columns hold some other five-digit quantity and are left blank. Over 25,713 samples
# total temperature equals static x (1 + 0.2 Mach^2) to within 0.2 C (5th-95th percentile),
# static temperature tracks altitude at r=-0.987, and the two altitudes agree to 20 ft at
# the median. N1 runs 32-98% between the 5th and 95th percentile, idle to climb power.
PNM4_ROW = re.compile(r"(\d{5}) (\d{5})([ \d]{6})([ \d]{6})[\d+]{10} *\d+ +(-?\d+\.\d) +(-?\d+\.\d)1(0\.\d{3})(?:([ \d]{6})([ \d]{6}))?")


def translate_pnm4(text):
    text = re.sub(r"#DFB|[\r\n]", "", text)
    if not text.startswith("PNM4"):
        return None
    route = re.search(r"(" + ICAO_AP + ")(" + ICAO_AP + r")(CRS|CLMB|DESC|CLB|CRZ|DES|TKO)?", text[8:60])
    rows = PNM4_ROW.findall(text)
    details = [f"Flight {route[1]} \u2192 {route[2]}" if route else None]
    name = "Performance monitoring (PNM) report" + (f", {PHASE_CODES[route[3]]}" if route and route[3] else "")
    if not rows:
        return result("data", name, details)
    first, last = rows[0], rows[-1]
    span = f"{int(first[0]):,} ft" + ("" if first[0] == last[0] else f" \u2192 {int(last[0]):,} ft")
    details += [f"Mach {float(first[6]):.3f}",
                f"Outside air {float(first[4]):.1f}\u00b0C (total {float(first[5]):.1f}\u00b0C)",
                f"N1 {int(first[2])}/{int(first[3])}%"]
    n2 = lambda v: int(v) if v.strip().isdigit() and int(v) <= 110 else None  # noqa: E731
    whole = [dict(c, fmt="{}") for c in ENGINE_COLUMNS.values()]  # PNM4 gives whole percents
    grid = table(SAMPLE_COLUMNS + whole,
                 [[int(r[0]), float(r[6]), float(r[4]), float(r[5]), int(r[2]), int(r[3]), n2(r[7]), n2(r[8])] for r in rows])
    return result("data", f"{name} ({plural(len(rows), 'sample')}), {span}", details, tables=[grid])


# United's A86 report (header "A86BBSM25-H200-0003"): tail, date and time, flight, phase and
# route, then samples five seconds apart:
#
#   0811-00001100 27000206206CLSDCLSD 41 41 39 381  -260.090.083643550.694 79 79
#
# Altitude, static air temperature and Mach (the 27000, -26 and 0.694 above) are read; the
# rest - including the two CLSD valve states - is not. Over 5,222 samples temperature
# tracks altitude at r=-0.985, and on the 473 reports with an ADS-B fix the true airspeed
# that Mach and temperature give differs from ADS-B ground speed by 17 kt at the median,
# one wind's worth, against 64 kt with the reports shuffled. The last sample's altitude
# sits within 380 ft of ADS-B: the samples are a window recorded shortly before sending.
A86_ROW = re.compile(r"\d{4}[-0]00001100 +(\d{4,5})\d{6}(?:CLSD|OPEN){2} +\d+ +\d+ +\d+ +\d+ +(-?\d+?)\d\.\d\d\d\.\d\d\d{6}(\d\.\d{3}) ")


def translate_a86(text):
    text = re.sub(r"#DFB|[\r\n]", "", text)
    if not re.match(r"A86BB", text):
        return None
    tail = re.search(r"(N\d{1,5}[A-Z]{0,2}) \d{8}", text)
    leg = re.search(r"\d(ER|CL|CR|DC|TO|IC)(" + ICAO_AP + ")(" + ICAO_AP + r")\d", text)
    rows = A86_ROW.findall(text)
    name = "Aircraft monitoring report A86" + (f", {PHASE_CODES[leg[1]]}" if leg else "")
    details = [f"Flight {leg[2]} → {leg[3]}" if leg else None, tail[1] if tail else None]
    if not rows:
        return result("data", name, details)
    first, last = rows[0], rows[-1]
    span = f"{int(first[0]):,} ft" + ("" if first[0] == last[0] else f" → {int(last[0]):,} ft")
    details += [f"Mach {float(first[2]):.3f}", f"Outside air {int(first[1])}°C"]
    grid = table(SAMPLE_COLUMNS[:3], [[int(r[0]), float(r[2]), int(r[1])] for r in rows])
    return result("data", f"{name} ({plural(len(rows), 'sample')}), {span}", details, tables=[grid])


# United's takeoff engine reports, in two layouts:
#
#   TKON67827KDENKLAS30091356 ...      route, then day, month, hour, minute
#   TKO6134972149KDENKSMF093026142204  route, then month, day, year, hour, minute, second
#
# The rest is fixed-width engine data with nothing outside the message to check it by, and
# is not read. The time is the takeoff: in 98% of 878 reports it falls 0-10 minutes before
# the report was received, and every one leaves Denver, the airport this receiver sees
# aircraft climb out of.
TKO_HEADS = (re.compile(r"TKON\d{5}(" + ICAO_AP + ")(" + ICAO_AP + r")(?P<d>\d\d)(?P<mo>\d\d)(?P<h>\d\d)(?P<mi>\d\d)"),
             re.compile(r"TKO\d{10}(" + ICAO_AP + ")(" + ICAO_AP + r")(?P<mo>\d\d)(?P<d>\d\d)\d\d(?P<h>\d\d)(?P<mi>\d\d)(?P<s>\d\d)"))


def translate_takeoff(text):
    text = re.sub(r"#DFB|[\r\n]", "", text)
    m = next((m for p in TKO_HEADS if (m := p.match(text))), None)
    if not m or int(m["h"]) > 23 or int(m["mi"]) > 59 or not (airports.city(m[1]) and airports.city(m[2])):
        return None
    at = f"{m['h']}:{m['mi']}" + (f":{m['s']}" if m.groupdict().get("s") else "")
    return result("data", f"Takeoff engine report, {m[1]} → {m[2]}",
                  [f"Flight {m[1]} → {m[2]}", f"Took off {at} UTC",
                   "Derated takeoff" if "DERATE" in text else None])


# United's CRZN cruise report: tail digits, route, date and time, then a run of fixed-width
# numbers and, further on, the position written twice:
#
#   CRZN76529KHDNKDEN30091327 845  625-138 21004062013568022551SCR1... N403863N403863S1057386S1057386
#
# Some give the route as IATA codes instead ("CRZN343PN1483PHX ORD 30091525").
# Read: static air temperature (-13.8), altitude, Mach, weight, the flight (2255, plus a
# digit) and the position in ten-thousandths of a degree, the west longitude marked S.
# Checked over 483 reports: the flight matches the message's own in 480, altitude is
# ADS-B's to 12 ft at the median, every temperature is within 25 C of the standard
# atmosphere at its altitude, and the position sits 10 km from ADS-B at the median (90%
# within 17 km) - the distance flown in the minute or so between report and fix. Weight
# runs 104,000-235,000 lb across 737s and 757s.
CRZN_HEAD = re.compile(r"CRZN\d{5}(" + ICAO_AP + ")(" + ICAO_AP + r")\d\d\d\d(\d\d)(\d\d)")
CRZN_HEAD_IATA = re.compile(r"CRZN\w{5}[ \d]{4}([A-Z]{3}) ([A-Z]{3}) \d{4}(\d\d)(\d\d)")  # "CRZN343PN1483PHX ORD 30091525"
CRZN_DATA = re.compile(r"-?\d{1,3} *(-?\d{1,3}) +(\d{4,5})(\d{4})(\d{6})\d{4}\dSCR")
CRZN_POS = re.compile(r"([NS])(\d{6})\1\2([EWS])(\d{7})\3\4")


def translate_crzn(text):
    text = re.sub(r"#DFB|[\r\n]", "", text)
    head = CRZN_HEAD.match(text)
    known = airports.city if head else airports.city_iata
    head = head or CRZN_HEAD_IATA.match(text)
    if not head or not known(head[1]) or not known(head[2]):
        return None
    data, pos = CRZN_DATA.search(text[:80]), CRZN_POS.search(text)
    details = [f"Flight {head[1]} → {head[2]}", f"Recorded {head[3]}:{head[4]} UTC"]
    position = None
    if pos:
        lat = int(pos[2]) / 10000 * (-1 if pos[1] == "S" else 1)
        lon = int(pos[4]) / 10000 * (1 if pos[3] == "E" else -1)
        position = {"lat": lat, "lon": lon, "src": "United CRZN report"}
        details.append(latlon(lat, lon))
    summary = "Cruise performance report"
    if data:
        summary += f", {int(data[2]):,} ft, Mach {int(data[3]) / 1000:.3f}"
        details += [f"Outside air {int(data[1]) / 10:.1f}°C", f"Gross weight {int(data[4]):,} lb"]
    return result("data", summary, details, position=position)


def translate_crz(text):
    """United CRZnn cruise reports in the layouts translate_crzn doesn't know: a route-and-time
    header "CRZ01 14448 2201 KDENKJAC 110126 0137 ...", and the decimal one
    "CRZ10N638... KBW IKD 1110 1414 ...  -8.0-37.3 320020.787..." with total and static air
    temperature, altitude and Mach (its route columns are mangled, so they are not read)."""
    flat = re.sub(r"#DFB|[\r\n]", "", text)
    m = re.match(r"CRZ(\d\d)\d{9}(" + ICAO_AP + ")(" + ICAO_AP + r")(\d{6})(\d\d)(\d\d)", flat)
    if m and airports.city(m[2]) and airports.city(m[3]):
        return result("data", f"Cruise performance report (CRZ{m[1]})",
                      [f"Flight {m[2]} → {m[3]}", f"Recorded {m[5]}:{m[6]} UTC"])
    m = re.match(r"CRZ(\d\d)N\d{3,5}[A-Z]{0,2}\d*\s+\d*[A-Z]{3} [A-Z]{3} \d{4}(\d\d)(\d\d)\d*\s+(-?\d+\.\d)(-?\d+\.\d) (\d{5})(0\.\d{3})", flat)
    if m:
        return result("data", f"Cruise performance report (CRZ{m[1]}), {int(m[6]):,} ft, Mach {float(m[7]):.3f}",
                      [f"Outside air {float(m[5]):.1f}°C (total {float(m[4]):.1f}°C)", f"Recorded {m[2]}:{m[3]} UTC"])
    return None


UNITED_PHASES = {"ER": "en route", "DC": "descent", "CL": "climb", "TO": "takeoff", "PO": "power-on", "CR": "cruise"}


def translate_united_engine(text):
    """United's engine reports, which carry the flight and route in a header:

      <370>FEG / 9  N38950UAL1141   KSFOKEWR011126085940 106ER415104 13 /  270022953735  -24 40769-105596  820BSM...
        a report type in angle brackets, tail and flight, route, date DDMMYY, time, a phase, then a
        line with the flight level, a temperature, the position (three decimals) and what looks
        like a vertical speed: here 40.77N 105.60W at 08:59:40 with the aircraft at 40.86N
        104.90W four minutes later, east-bound.
      /ILNGE7X.CLB006UA N249732UAL2303   261101065402KLAXKEWR-112060...
        a climb (CLB) or cruise (SCR) report with the same identity fields and a date YYMMDD.
      BLDN19136300909042611 1685 -23.50 -50.5  370060.778 150 ... KSFOKEWR ...
        total and static air temperature, flight level and Mach, then engine columns.
      A53A / N9025R 30090518  67 272 / 36077KSJCKMDWESBSM23-H200-0005 ...
        tail, date and route, then engine columns.
    Only the identity, time, phase and the readable numbers are taken."""
    body = re.sub(r"^/[A-Z0-9]{7}\.", "", text)
    m = re.match(r"<(\d{3})>([A-Z])EG\s*\d*\s*(N\d{3,5}[A-Z]{0,2})(UAL\d+)\s+(?:(" + ICAO_AP + ")(" + ICAO_AP + r")(\d{6})(\d{6})\s*\d*([A-Z]{2})?)?", body)
    if m:
        phase = UNITED_PHASES.get(m[9] or "")
        details = [f"Flight {m[4]} ({m[3]})" + (f", {m[5]} → {m[6]}" if m[5] else "")]
        position = None
        if m[8]:
            details.append(f"Generated {hhmmss(m[8])}")
        line = re.search(r"\n ?(\d{3})\d{9}\s+(-?\d+)\s+(\d{5})(-\d{6})", body)
        if line:
            lat, lon = int(line[3]) / 1000, int(line[4]) / 1000
            details += [f"FL{int(line[1])}, {latlon(lat, lon)}"]
            position = {"lat": lat, "lon": lon, "src": "United engine report"}
        return result("data", f"Engine report <{m[1]}>{m[2]}" + (f", {phase}" if phase else ""), details, position=position)
    m = re.match(r"(CLB|SCR)(\d{3})UA (N\d{3,5}[A-Z]{0,2})\d?(UAL\d+)\s+(\d{6})(\d{6})(" + ICAO_AP + ")(" + ICAO_AP + ")", body)
    if m:
        kind = "climb" if m[1] == "CLB" else "cruise"
        return result("data", f"Engine {kind} report ({m[1]}{m[2]})",
                      [f"Flight {m[4]} ({m[3]}), {m[7]} → {m[8]}", f"Generated {hhmmss(m[6])}"])
    m = re.match(r"(A5\dA)\r?\n(?:[^\r\n]*\r?\n)?.*?(N\d{3,5}[A-Z]{0,2})", text, re.S)
    if m and "BSM" in text:
        return result("data", f"Engine monitoring report {m[1]}", [glued_route(text), f"Aircraft {m[2]}"])
    return None


# United's 757 bleed-air report BLDN (it was read as an engine report numbered by the first
# two digits of the tail until 21 November). A header, then samples:
#
#   BLDN1712614110525++++  969 -26.50 -54.4  370040.798 524 2053201149
#    86.75 86.1900011 28.06 28.91  37002CRS 00000NORMNORM1.5961.595  259  307RUN RUN NORM724BNORMPCOTUNDRTEMP    NORMALNORMAL
#
# Header: the tail's digits (N17126), total and static air temperature, altitude, Mach,
# gross weight, flight number (climb reports give a four-digit altitude). Cruise sample: N1 and EPR for each engine, the two bleed duct
# pressures, altitude, phase, the two precooler outlet temperatures, and a twelve-letter
# trigger naming why the sample was taken. Checked on 43 reports (295 samples), 14-20 Nov:
#   - the tail is the message's registration in 43 of 43, the flight its flight in 42
#   - Mach from the two temperatures equals the reported Mach to 0.0004
#   - sample altitude is ADS-B's to 10 ft at the median; weight runs 175,000-244,000 lb
#   - N1 corrected to the total temperature tracks EPR at r=0.985 (RB211s are EPR engines)
#   - the triggers name the fields: on DUCTPRESSPLT (duct pressure split) the two duct
#     pressures differ by 15.7 psi at the median against 0.9 otherwise; on PCOTUNDRTEMP
#     (precooler outlet under temperature) the lower temperature reads 258 against 312+
#     otherwise, which is an under-temperature only in Fahrenheit.
# Climb reports lay their samples out differently, with valve states (CLSON ON ON ON), and
# those samples are not read.
BLDN_HEAD = re.compile(r"BLDN(\d{5})\d{8}[+ \d]{4} *-?\d+ +(-?\d+\.\d\d) +(-?\d+\.\d) +(\d{4,5})(0\.\d{3}) *\d+ +(\d{6})(\d{4})")
BLDN_ROW = re.compile(r"(\d+\.\d\d) *(\d+\.\d\d)\d{5} *(-?\d+\.\d\d) *(-?\d+\.\d\d) +(-?\d{3,5})[A-Z][A-Z0-9 ]{3}\d{5}[A-Z]{8}"
                      r"(\d\.\d{3})(\d\.\d{3}) *(-?\d+|/+) *(-?\d+|/+)[A-Z0-9 ]{20}([A-Z][A-Z ]{11})")
BLDN_TRIGGERS = {"PCOTUNDRTEMP": "precooler outlet under-temperature", "DUCTPRESSPLT": "duct pressure split",
                 "NORMCRS MODE": "routine cruise sample", "NORMDESCMODE": "routine descent sample"}


def translate_bldn(text):
    flat = re.sub(r"#\w\wB|[\r\n]", "", text)
    if not flat.startswith("BLDN"):
        return None
    head, rows = BLDN_HEAD.match(flat), BLDN_ROW.findall(flat)
    if not head and not rows:
        return None
    details = [glued_route(flat)]
    summary = "Bleed air report (BLDN)" + (f" ({plural(len(rows), 'sample')})" if rows else "")
    if head:
        details += [f"Aircraft N{head[1]}, flight {int(head[7])}",
                    f"Outside air {float(head[3]):.1f}°C (total {float(head[2]):.2f}°C)",
                    f"Gross weight {int(head[6]):,} lb"]
        summary += f", {feet(int(head[4]))}, Mach {float(head[5]):.3f}"
    triggers = collections.Counter(r[9].strip() for r in rows)
    if triggers:
        top = triggers.most_common(1)[0][0]
        summary = summary.replace("(BLDN)", f"(BLDN): {BLDN_TRIGGERS.get(top, top.lower())}")
    trig = column("Trigger", fmt=lambda t: BLDN_TRIGGERS.get(t.strip(), t.strip().lower()))
    grid = table([column("Altitude", "ft", "{:,}"), ENGINE_COLUMNS["n1a"], ENGINE_COLUMNS["n1b"],
                  column("EPR #1", "", "{:.3f}"), column("EPR #2", "", "{:.3f}"),
                  column("Duct P #1", "psi", "{:.2f}"), column("Duct P #2", "psi", "{:.2f}"),
                  column("Precooler out T #1", "°F"), column("Precooler out T #2", "°F"), trig],
                 [[int(r[4]), float(r[0]), float(r[1]), float(r[5]), float(r[6]), float(r[2]), float(r[3]),
                   *(None if t.startswith("/") else int(t) for t in r[7:9]), r[9]] for r in rows])
    return result("data", summary, details, tables=[grid])


# Boeing 737 report A53A (software ESBSM22/23/25), from Southwest, United, American, WestJet
# and Copa: tail and DDMMHHMM, flight and route, two code lines, then a first row and up to
# three more, each ending in a temperature and the time HHMM:
#
#   N8841L 1411211234471501 / 17859KMCOKDENESBSM23-H200-0005 / 60A959 / 60A965
#   (the tail can run into the date, "N4734019111150"; the first valid DDMMHHMM ends it)
#    91.4 98.319.419.8  192112
#    91.4 97.6  593059  3720.517.9  6 40  50  72  202113
#    72.9 94.130553066  3717.118.5 77 69  83  82 -552324
#
# Read: the header, and each row's time and static air temperature. Checked on 71 reports
# (14-20 November): the last row is 1 minute before receipt at the median, and its
# temperature equals the standard atmosphere at the aircraft's ADS-B altitude to -0.2 C at
# the median (+-5 C, ordinary weather), and the header time is the first row's. The two
# columns near 3,000 psi are shown as the hydraulic system A and B pressures, likely: a
# 737's systems run at 3,000 psi and United's HYDN reports read 3,008-3,088 for the same
# fleet, but nothing in this report confirms it. The rest is not read: the pairs that
# would be engine speeds disagree as two engines at one thrust setting cannot, and the
# first two columns do not move together as N1 and N2 must.
A53A_HEAD = re.compile(r"A53A\r?\n *([A-Z]{1,2}-?[A-Z0-9]*?) *(0[1-9]|[12]\d|3[01])(0[1-9]|1[0-2])([01]\d|2[0-3])([0-5]\d).*?\n.*?(" + ICAO_AP + ")(" + ICAO_AP + r")ESBSM(\d\d)", re.S)
A53A_FIRST = re.compile(r"^[ \d]{3}\.\d[ \d]{3}\.\d[ \d]\d\.\d[ \d]\d\.\d([ \d-]{4})(\d\d)(\d\d)\s*$")
A53A_ROW = re.compile(r"^[ \d]{3}\.\d[ \d]{3}\.\d([ \d]{4})([ \d]{4})[ \d-]{4}[ \d]\d\.\d[ \d]\d\.\d[ \d-]{3}[ \d-]{3}[ \d-]{4}[ \d-]{4}([ \d-]{4})(\d\d)(\d\d)\s*$")


def translate_a53a(text):
    head = A53A_HEAD.match(text)
    if not head:
        return None
    rows = []
    for line in text.replace("\r", "").split("\n")[5:]:
        if r := A53A_FIRST.match(line):
            rows.append([f"{r[2]}:{r[3]}", int(r[1]), None, None])
        elif r := A53A_ROW.match(line):
            pressure = lambda v: int(v) if int(v) >= 1000 else None  # noqa: E731 - a few rows read 51-64, unexplained
            rows.append([f"{r[4]}:{r[5]}", int(r[3]), pressure(r[1]), pressure(r[2])])
    tail = head[1] if re.fullmatch(r"[A-Z]{1,2}-?[A-Z0-9]{3,5}", head[1]) and len(head[1]) > 2 else None
    # The pair is a route on most reports and the same airport twice on some, not read further.
    details = [f"Flight {head[6]} → {head[7]}" if head[6] != head[7] and airports.city(head[6]) and airports.city(head[7]) else None,
               f"Aircraft {tail}" if tail else None, f"First sample {head[4]}:{head[5]} UTC on {head[2]}/{head[3]}"]
    grid = table([column("Time", "UTC"), column("Outside air", "°C"),
                  column("Hyd A", "psi", "{:,}", likely=True), column("Hyd B", "psi", "{:,}", likely=True)], rows)
    return result("data", "Aircraft monitoring report A53A" + (f" ({plural(len(rows), 'sample')})" if rows else ""),
                  details, tables=[grid])


def glued_route(text):
    """'Flight KSFO → KEWR' from a route run into its neighbours ("...000KSFOKEWR1000", "36077KSJCKMDWES"),
    taking only a pair that are both airports we know."""
    for a, b in re.findall(r"(?<![A-Z])([KCPM][A-Z]{3})([KCPM][A-Z]{3})", text):
        if airports.city(a) and airports.city(b):
            return f"Flight {a} → {b}"
    return None


def translate_ups_eda(text):
    """UPS engine data report: EDA/E112UP08431N387UP  11/0704:05:03N40.51W106.61... - flight, tail,
    date, time and position (two decimals: 7 minutes and 85 km before the ADS-B fix, so it is
    the report's own moment, not the aircraft now)."""
    m = re.match(r"EDA/E\d{3}UP(\d{4})\d(N\d{3,5}[A-Z]{0,2})\s+(\d\d)/(\d\d)(\d\d):(\d\d):(\d\d)([NS])(\d+\.\d\d)([EW])(\d+\.\d\d)", text)
    if not m:
        return None
    lat = float(m[9]) * (-1 if m[8] == "S" else 1)
    lon = float(m[11]) * (-1 if m[10] == "W" else 1)
    return result("data", f"Engine data report (EDA), flight UP{m[1]}",
                  [f"Aircraft {m[2]}", f"Generated {m[5]}:{m[6]}:{m[7]} UTC on {m[4]}/{m[3]}", latlon(lat, lon)],
                  position={"lat": lat, "lon": lon, "src": "UPS EDA report"})


def translate_engine_headers(text):
    """Engine and airframe reports read for their header alone, plus the few numbers that are
    plainly what they say:

      *CRZ5100F 0911040645M240M51034077919708...   Delta cruise snapshot: DDMM HHMMSS, total and
        static air temperature in tenths, flight level, Mach (the *WOB layout without the position)
      /NQAASFX.086A91041110260412 4392993CLMBN179FE2914D12201KDENKMEM...   FedEx: report, date
        MMDDYY, HHMM, phase, tail, flight, route
      ACM966VTG-YMMU  BA21MLBAKDENEGLL121126 213CL / 001232SF 8086263-00GW490920 /
        39.895  39.8934-104.51236503 / 36503 7678254-104.5126 ...   BA 777 ACMS: report, tail,
        flight, route, date DDMMYY, phase; time, gross weight; position (four decimals), then
        altitude and ground speed (7,678 ft and 254 kt against ADS-B 7,592 and 250)
      ACMF230_CRUISE_20261109223457S.CSV / ACMF SNAPSHOT REPORT ... / A/C N604UX   SkyWest
      E23C12776L383PHNLKDEN  69195801109260750ER   United: report, fleet number, flight, route, phase
      <01>MMH219VER 104101126133034EGLLKDEN528040   BA: report, tail letters, flight, route, time"""
    m = re.match(r"\*CRZ\d{4}[A-Z] (?:\d{4}|-{4})(\d{6}|-{6})([MP])(\d{3})([MP])(\d{3})(\d{3})(\d{3})", text)
    if m:
        when = f" at {hhmmss(m[1])}" if m[1].isdigit() else ""
        return result("data", f"Cruise snapshot{when}: FL{int(m[6])}, Mach {int(m[7]) / 1000:.3f}",
                      [f"Outside air {_signed(m[4], m[5], True):.1f}°C (total {_signed(m[2], m[3], True):.1f}°C)"])
    m = re.match(r"/NQAASFX\.(\d{3}[A-Z]\d)\d{3}(\d{6})(\d{4}) *\d*(CLMB|DESC|CRZ|TKOF|TKO|CLB|DES|CRS)(N\d{3,5}[A-Z]{0,2})(\d{4})\w*?(" + ICAO_AP + ")(" + ICAO_AP + ")", text)
    if m and int(m[3][:2]) < 24:
        return result("data", f"Engine report {m[1]}, {PHASE_CODES.get(m[4], m[4].lower())}",
                      [f"Flight FX{m[6]} ({m[5]}), {m[7]} → {m[8]}", f"Generated {m[3][:2]}:{m[3][2:]} UTC"])
    m = re.match(r"ACM(\d{3})[A-Z]{3}(-[A-Z]{4})\s+(\w{2}\d+\w*?)[A-Z]{2}(" + ICAO_AP + ")(" + ICAO_AP + r")(\d{6}) *\d*([A-Z]{2})\s*(\d{6})SF.*?GW(\d+)", text, re.S)
    if m:
        details = [f"Flight {m[3]} (G{m[2]}), {m[4]} → {m[5]}", f"Generated {hhmmss(m[8])}", f"Gross weight {int(m[9]):,} lb"]
        position = None
        pos = re.search(r"(\d\d\.\d{4})(-?\d{2,3}\.\d{4})\d{4}\s+\d{5}\s+(\d{4,5})(\d{3})-", text)
        if pos:
            lat, lon = float(pos[1]), float(pos[2])
            details.insert(1, f"{latlon(lat, lon)}, {int(pos[3]):,} ft, {int(pos[4])} kt")
            position = {"lat": lat, "lon": lon, "src": "BA ACM report"}
        phase = PHASE_CODES.get(m[7])
        return result("data", f"Aircraft monitoring report {m[1]}" + (f", {phase}" if phase else ""), details, position=position)
    m = re.match(r"ACMF(\d+)_([A-Z]+)_(\d{8})(\d{2})(\d{2})(\d{2}).*?A/C (N\w+)", text, re.S)
    if m:
        return result("data", f"ACMF {m[2].lower()} snapshot report {m[1]}", [f"Aircraft {m[7]}", f"Generated {m[4]}:{m[5]}:{m[6]} UTC"])
    m = re.match(r"(E\d\dC)\d{5}L?(\d{1,4})(" + ICAO_AP + ")(" + ICAO_AP + r")\s+\d+(ER|CL|DC|CR|TO)\b", text)
    if m:
        return result("data", f"Engine report {m[1]}, {UNITED_PHASES.get(m[5], m[5])}", [f"Flight UA{m[2]}, {m[3]} → {m[4]}"])
    m = re.match(r"<(\d\d)>([A-Z]{3})(\d{3})VER \d{3}(\d{6})(\d{6})(" + ICAO_AP + ")(" + ICAO_AP + ")", text)
    if m:
        return result("data", f"Engine report <{m[1]}> (VER)", [f"Flight BA{m[3]} (G-Y{m[2]}), {m[6]} → {m[7]}", f"Generated {hhmmss(m[5])}"])
    return None


def translate_named_report(text):
    """Reports whose name is all that is readable, and the OK replies to company uplinks."""
    m = re.match(r"(?:#[A-Z0-9]{2}B)?/([A-Z0-9]{5})([A-Z]{2})\.OK\b\s*(.*)", text, re.S)
    if m:
        lines = [l.strip() for l in m[3].splitlines() if l.strip()]
        return result("data", "Aircraft answered a company uplink: OK", [f"“{' / '.join(lines)}”" if lines else None,
                                                                          f"Ground address {m[1]}{m[2]}"])
    m = re.search(r"RPT(\d\d) PG(\d) +([A-Z]-?[A-Z ]+?) REAL.*?\n B (N\w+) (\d\d[A-Z]{3}\d\d) (\d{4}) (\w+) +(" + ICAO_AP + ")/(" + ICAO_AP + ")", text, re.S)
    if m:
        return result("data", f"{m[3].strip().capitalize()} report (RPT{m[1]}, page {m[2]})",
                      [f"Flight {m[7]} ({m[4]}), {m[8]} → {m[9]}", f"Generated {m[6][:2]}:{m[6][2:]} UTC"])
    m = re.match(r"RPT(\d\d);PG(\d);(REAL|SNAP)", text)
    if m:
        return result("data", f"Aircraft system report RPT{m[1]} (page {m[2]})")
    m = re.match(r"R(\d\d)/(N\w{3,5})\d\d[A-Z]{3}\d{6}", text)
    if m:
        return result("data", f"Aircraft monitoring report R{m[1]}", [f"Aircraft {m[2]}"])
    if re.match(r"ELE(?:'+|C-)\w*\d", text):
        route = re.search(r"\d([A-Z]{3})([A-Z]{3})\d", text)
        return result("data", "Engine takeoff report (ELE)" if "TOFF" in text else "Engine report (ELE)",
                      [f"Flight {route[1]} → {route[2]}" if route and airports.city_iata(route[1]) else None])
    return None


# Delta's FD report: tail, date and time, flight (plus one digit), route and phase, then
# rows of an eight-character code and two times:
#
#   FD0A8115N873DN30090901 850155328341KLASKMSPCRS / 2700 / 34350X11081614070985090113
#
# The flight matches the message's own in all 677 reports. In 2,054 rows the first time
# precedes the second 96% of the time and the second is within 15 minutes of receipt in
# 77%, so each row is a code active over an interval. What the codes mean is not known:
# their leading digits (34, 20, 14, 16, 05) do not read as ATA chapters throughout.
FD_HEAD = re.compile(r"FD\w{6}(N\w+?)\d{8}.{6,9}?\d{5}(" + ICAO_AP + ")(" + ICAO_AP + r")(CRS|CLMB|DESC)?")
FD_ROW = re.compile(r"[\r\n](\d{4}[0-9A-Z]{4})(\d{6})\d{6}(\d{6})")


def translate_fd(text):
    head = FD_HEAD.match(text)
    if not head:
        return None
    rows = FD_ROW.findall(text)
    phase = {"CRS": "cruise", "CLMB": "climb", "DESC": "descent"}.get(head[4] or "")
    details = [f"Flight {head[2]} → {head[3]}", head[1]] + \
              [f"{code} {hhmmss(a).removesuffix(' UTC')}–{hhmmss(b)}" for code, a, b in rows]
    return result("data", "Maintenance data report (FD)" + (f", {phase}" if phase else "") +
                  (f", {plural(len(rows), 'code')}" if rows else ""), details)


# Delta's APM cruise performance report: comma-separated, most fields padded with empty
# ones, after a header of tail, flight (plus one digit), route and date/time:
#
#   APM    1N804DN          DA11299 KDENKMSP300926122910,,,.720,,438.4,277.4,,, -4.50,,,28981,...
#
# Read by position in the field list and checked over 319 reports. Against the aircraft's
# own ADS-B: ground speed matches to 0.5 kt (median absolute), track to 2 degrees, and the
# position sits 3.5 km away - about fifteen seconds of flight. Against the atmosphere:
# calibrated airspeed is what Mach and altitude give in the standard atmosphere to 0.14 kt,
# static temperature is what Mach and true airspeed give to 0.4 C, total temperature
# follows from both to 0.4 C, and every position is inside the receiver's radio horizon.
# Fuel flow (2,600-3,300 per engine) and weight (136,000-165,000) are pounds: in
# kilograms both would be twice a narrowbody's.
APM_HEAD = re.compile(r"APM +\d+(N\w+?) +DA(\d{4})\d? *(" + ICAO_AP + ")(" + ICAO_AP + r")\d{6}(\d{6}),")
APM_FIELDS = {"mach": 3, "tas": 5, "cas": 6, "tat": 9, "alt": 12, "weight": 15, "ff1": 18, "ff2": 19,
              "n1a": 22, "n1b": 23, "gs": 27, "lat": 44, "lon": 47, "track": 50, "sat": 127}


def translate_delta_apm(text):
    text = text.replace("\r", "").replace("\n", "")
    head = APM_HEAD.search(text)
    if not head:
        return None
    raw = [f.strip() for f in text[head.end() - 1:].split(",")]
    v = {k: float(raw[i]) if i < len(raw) and re.fullmatch(r"-?\d*\.?\d+", raw[i]) else None
         for k, i in APM_FIELDS.items()}
    details = [f"Flight {head[3]} → {head[4]}", f"Generated {hhmmss(head[5])}"]
    position = None
    if v["lat"] is not None and v["lon"] is not None:
        position = {"lat": v["lat"], "lon": v["lon"], "src": "Delta APM report"}
        details.append(latlon(v["lat"], v["lon"]))
    details += [f"True airspeed {v['tas']:.0f} kt, calibrated {v['cas']:.0f} kt" if v["tas"] and v["cas"] else None,
                f"Ground speed {v['gs']:.0f} kt, track {v['track'] % 360:.0f}°" if v["gs"] and v["track"] is not None else None,
                f"Outside air {v['sat']:.1f}°C (total {v['tat']:.1f}°C)" if v["sat"] is not None and v["tat"] is not None else None,
                f"N1 {v['n1a']:.1f}/{v['n1b']:.1f}%" if v["n1a"] and v["n1b"] else None,
                f"Fuel flow {v['ff1']:,.0f}/{v['ff2']:,.0f} lb/h" if v["ff1"] and v["ff2"] else None,
                f"Gross weight {v['weight']:,.0f} lb" if v["weight"] else None]
    summary = "Cruise performance report" + (f", {feet(int(v['alt']))}" if v["alt"] else "") + \
              (f", Mach {v['mach']:.3f}" if v["mach"] else "")
    engines = table([column("Engine"), column("N1", "%", "{:.1f}"), column("Fuel flow", "lb/h", "{:,.0f}")],
                    [[1, v["n1a"], v["ff1"]], [2, v["n1b"], v["ff2"]]]) if v["n1a"] or v["ff1"] else None
    return result("data", summary, details, position=position, tables=[engines])


# Report 239, a cruise snapshot sent both as an Airbus ACMS report (".../REP239,...") and in
# Delta's Boeing layout, carries one fixed-width block of position, flight level, total and
# static air temperature and wind, in two layouts:
#
#   N38764W105 15340-14-43209 64A      38.764, -105.015, FL340, TAT -14, SAT -43, 209/64
#    4127-10561289 -3-31244 22A        41.27, -105.61 (two decimals), FL289, TAT -3, SAT -31, 244/22
#
# Checked over 5,110 reports. Position is 1.3 km from ADS-B at the median in the first
# layout and 2.6 km in the coarser second, flight level within about 100 ft. The wind is
# right: through the wind triangle it shrinks the spread of cruise ground speeds from 38 kt
# to a true-airspeed spread of 7 kt. And the temperatures are total and static: the Mach
# they imply equals the Mach that true airspeed implies, to 0.000 at the median (+-0.009).
REP239_LONG = re.compile(r"239N\w+?\d{15}([NS])([\d ]{5})([EW])([\d ]{6})([ \d]{3})([- \d]{3})([- \d]{3})([ \d]{3})([ \d]{3})A")
REP239_SHORT = re.compile(r" (\d{4})(-1\d{4})([ \d]{3})([- \d]{3})([- \d]{3})([ \d]{3})([ \d]{3})A")


def report239_values(text):
    """The snapshot block's numbers - lat, lon, flight level, total and static air temperature,
    wind - or None. Shared by the translation and the wind map."""
    at = text.find("239N")
    if at < 0:
        return None
    pad = lambda s: int(s.replace(" ", "0"))  # noqa: E731 - fixed-width fields pad with spaces
    m = REP239_LONG.search(text, at)
    if m:
        lat = pad(m[2]) / 1000 * (-1 if m[1] == "S" else 1)
        lon = pad(m[4]) / 1000 * (-1 if m[3] == "W" else 1)
        rest = m.groups()[4:]
    elif m := REP239_SHORT.search(text, at):
        lat, lon, rest = int(m[1]) / 100, int(m[2]) / 100, m.groups()[2:]
    else:
        return None
    level, tat, sat, wind_dir, wind_kt = rest
    if not (tat.strip(" -") and sat.strip(" -") and level.strip()):
        return None
    return {"lat": lat, "lon": lon, "level": pad(level), "tat": int(tat), "sat": int(sat),
            "wdir": pad(wind_dir), "wspd": pad(wind_kt)}


def report239(text):
    """(position, details) from a report 239's snapshot block, or None."""
    v = report239_values(text)
    if not v:
        return None
    details = [latlon(v["lat"], v["lon"]), f"FL{v['level']}",
               f"Outside air {v['sat']}\u00b0C (total {v['tat']}\u00b0C)",
               f"Wind {v['wdir']}\u00b0 at {v['wspd']} kt"]
    return {"lat": v["lat"], "lon": v["lon"], "src": "Report 239"}, details


def translate_monitoring(msg):
    report = _translate_monitoring(msg)
    flat = re.sub(r"[\r\n]", "", msg["text"])
    snapshot = report239(flat)
    if snapshot and not report:
        # Northwest's copy ("R39/A33039,1,1") has a header none of the patterns know, but the
        # snapshot block is the same and reads the same.
        glued = re.findall(r"([KCPM][A-Z]{3})([KCPM][A-Z]{3})(?![A-Z])", flat)
        known = [g for g in glued if airports.city(g[0]) and airports.city(g[1])]
        report = result("data", "Aircraft monitoring report 239",
                        [f"Flight {known[-1][0]} \u2192 {known[-1][1]}" if known else None])
    if snapshot and report:
        report["position"], extra = snapshot
        report["details"] = [d for d in report["details"] if d] + extra
    return report


def _translate_monitoring(msg):
    # H1 reports can carry their sublabel inline ("#DFB", "#CFB") when the decoder didn't
    # split it off, which kept every pattern below anchored on the report's own first
    # characters from matching.
    text = re.sub(r"^#[A-Z0-9]{2}B", "", msg["text"])
    tagged = translate_tagged_weather(text)
    if tagged:
        return tagged
    for reader in (translate_hydn, translate_a02, translate_a37, translate_bldn, translate_a53a, translate_pnm4, translate_delta_apm, translate_a86, translate_takeoff, translate_fd, translate_crzn,
                   translate_crz, translate_united_engine, translate_ups_eda, translate_engine_headers, translate_named_report):
        report = reader(text)
        if report:
            return report
    trip = translate_trip_report(text)
    if trip:
        return trip
    # American / US Airways trip report with the route in its header and up to five snapshots,
    # oldest first: C1TRP,151454,KORD,KDEN,08,8,50438/C2409113,-1004984,299,01283,421,0299,1/...
    # Each snapshot is lat, lon (four decimals), flight level, an unread count, ground speed and
    # static pressure in hPa. The last snapshot is the aircraft at the time of the report (the
    # first sits well behind it), checked against ADS-B over 4,800 reports.
    m = re.search(r"(A\d\d)/A\d{5},\d,\d/C1TRP,(\d{6}),(" + ICAO_AP + "),(" + ICAO_AP + "),", text)
    if m:
        rows = re.findall(r"/C\d(-?\d{5,6}),(-?\d{6,7}),(\d{3}),\d{5},(\d{3}),(\d{4}),\d(?=/)", text)
        details = [f"Flight {m.group(3)} → {m.group(4)}", f"Report {m.group(1)}"]
        if not rows:
            return result("data", f"Automated trip report at {hhmmss(m.group(2))}", details)
        la, lo, level, speed, _ = rows[-1]
        lat, lon = int(la) / 10000, int(lo) / 10000
        grid = table([POSITION_COLUMN, column("Flight level", "", "FL{}"), column("Ground speed", "kt"),
                      column("Static pressure", "hPa")],
                     [[(int(a) / 10000, int(b) / 10000), int(c), int(d), int(e)] for a, b, c, d, e in rows]) if len(rows) > 1 else None
        details.insert(1, f"Latest position {latlon(lat, lon)}")
        return result("data", f"Automated trip report ({plural(len(rows), 'sample')}, latest FL{int(level)} "
                              f"at {hhmmss(m.group(2))}, {int(speed)} kt)", details,
                      position={"lat": lat, "lon": lon, "src": "Trip report"}, tables=[grid])
    # ACMS trip report samples: A38/A31938,1,1/C1TRP,155614,385774,-1026323,315,...
    m = re.search(r"(A\d\d)/A\d{5},\d,\d/C1TRP,(\d{6}),(-?\d{5,7}),(-?\d{6,8}),(\d{3})", text)
    if m:
        lat, lon = int(m.group(3)) / 10000, int(m.group(4)) / 10000
        return result("data", f"Automated trip report (FL{int(m.group(5))} at {hhmmss(m.group(2))})",
                      [f"Position {latlon(lat, lon)}", f"Report {m.group(1)}"])
    perf = translate_performance_table(text)
    if perf:
        return perf
    route = route_in(text)
    route_detail = f"Flight {route[0]} → {route[1]}" if route else None
    phase = re.search(r"[A-Z]{8}(DESC|CLMB|CRZ|TKOF|TKO|CLB)(?![A-Z])|/(CRZ|TKO|CLB|DES)\d", text)
    phase_name = PHASE_CODES.get(phase.group(1) or phase.group(2)) if phase else None

    # Airbus ACMS: A320,145387,1,1,TB000000/REP997,00,00,4/<body>
    m = re.match(r"A[23]\d\d,\d{6},\d,\d,TB\d+/REP(\d{3}),[^/]*/\s*(.*)", text, re.S)
    if m:
        body = m.group(2)
        inner = re.match(r"-?\s*(A\d\d)/A\d{5}", body) or re.match(r"(?!CC)([A-Z]{3,5})\d", body)
        name = f"Airbus aircraft monitoring report {int(m.group(1))}"
        if inner:
            name += f" ({inner.group(1)})"
        header = acms_header(body)
        details = [f"Flight {header[1]} → {header[2]}", f"Generated {hhmmss(header[0])}"] if header else [route_detail]
        return result("data", name + (f", {phase_name}" if phase_name else ""), details)
    if re.match(r"A[23]\d\d,\d{6},\d,\d,TB\d+/", text):
        return result("data", "Airbus aircraft monitoring report", [route_detail])
    # Report number, then the tail (N775DE, or Delta's all-digit N37532); "072A8115.N37533" is the
    # same with a configuration code between.
    m = re.match(r"(\d{3})(?:A\d{4}\.?|[A-Z0-9]{0,6}?)N(?:\d{1,5}[A-Z]{0,2}|DEFLT)(?=\d|\s)", text)
    if m:
        return result("data", f"Aircraft monitoring report {int(m.group(1))}",
                      [f"Flight {route[0]} → {route[1]}" if route else glued_route(text)])
    # ACMS report with header A02/A32002,1,1/CC<tail>,SEP14,150905,KDTW,KDEN
    m = re.match(r"(A\d\d)/A\d{5},\d,\d/C(?:C|1N)\w+,[A-Z]{3}\d\d,(\d{6}),(" + ICAO_AP + "),(" + ICAO_AP + ")", text)
    if m:
        return result("data", f"Aircraft monitoring report {m.group(1)}",
                      [f"Flight {m.group(3)} → {m.group(4)}", f"Generated {hhmmss(m.group(2))}"])
    # Boeing-style header: B07C / 6N37449  4812412KBWIKDENDC140926154743
    m = re.match(r"([AB]\d\d)\w*\s*.{0,40}?(" + ICAO_AP + ")(" + ICAO_AP + r")(DC|CL|CR|TO|ER|IC)(?:\d{4,6}|\s)",
                 text.replace("\r", "").replace("\n", " "))
    if m:
        return result("data", f"Aircraft monitoring report {m.group(1)}, {PHASE_CODES[m.group(4)]}",
                      [f"Flight {m.group(2)} → {m.group(3)}"])
    # Named report codes at the start of the text
    for code, name in (("APM", "Aircraft performance monitoring (APM) report"),
                       ("PNM", "Performance monitoring (PNM) report"),
                       ("HYDN", "Aircraft monitoring report (HYDN)"),
                       ("CAB", "Aircraft monitoring report (CAB)")):
        if re.match(rf"(?:#DFB)?\s*(?:\w{{4}}\s+)?{code}\b|(?:#DFB)?\s*{code}[\dN]", text):
            # No header fields here, so a phase word (CLMB) can pass for a Canadian airport
            # code: name the route only when both ends are airports.
            known = route and all(airports.city(c) for c in route)
            return result("data", name + (f", {phase_name}" if phase_name else ""), [route_detail if known else None])
    # Any other ACMS report with the A-number header (after the readers that know more of it): A32/A31932,1,1/HYDRAULIC,REPORT,/C1.N822UA,OCT,22,140241,...
    # or A36/A31936,1,1/C13014,0001,03,22,135754,0,/ - the report number and, when it has
    # one, a name and a generation time are all that is readable.
    m = re.match(r"(A\d\d)/A\d{5},\d,\d/(?:([A-Z]+),REPORT,)?", text)
    if m:
        when = re.search(r"(?<![\d.])(\d{6})(?![\d.])", text[m.end():])
        name = f"{m.group(2).capitalize()} report" if m.group(2) else f"Aircraft monitoring report {m.group(1)}"
        return result("data", name + (f" at {hhmmss(when[1])}" if when and int(when[1][:2]) < 24 and int(when[1][2:4]) < 60 else ""),
                      [f"Report {m.group(1)}" if m.group(2) else None])
    return None


# ------------------------------------------------- ARINC 702 flight-computer messages
# IMI/IEIdata/IEIdata…checksum, e.g. PRG/DTKMCI,09O,105,164741/…3D39  (layout from acars-decoder-typescript)

A702_TYPES = {"FPN": "flight plan", "FTX": "free text", "INI": "initialization report", "INR": "in-range report",
              "LDI": "load distribution", "PER": "performance data", "POS": "position report",
              "PRG": "progress report", "PWI": "predicted winds", "WXR": "weather", "SUM": "flight summary",
              "REQ": "request"}


def parse_arinc702(text):
    body = re.sub(r"^(?:- ?#M\dB|#M\dB|/[A-Z0-9]{7}\.)", "", text.strip())
    m = re.match(r"(FPN|FTX|INI|INR|LDI|PER|POS|PRG|PWI|WXR|SUM|REQ|RES|REJ)(FPN|FTX|INI|INR|LDI|PER|POS|PRG|PWI|WXR|SUM|REQ)?"
                 r"(?=[/,]|[0-9A-F]{4}$|$)", body)
    if not m:
        return None
    parts = body.split("/")[1:]
    if parts:
        parts[-1] = re.sub(r"[0-9A-F]{4}$", "", parts[-1])  # trailing CRC
    fields = {}
    for part in parts:
        if len(part) >= 2:
            fields.setdefault(part[:2], part[2:])
    return m.group(1), m.group(2), fields


def translate_arinc702(text):
    parsed = parse_arinc702(text)
    if not parsed:
        return None
    imi, sub, fields = parsed
    details = []
    if "AF" in fields and "," in fields["AF"]:
        dep, arr = fields["AF"].split(",")[:2]
        details.append(f"Flight {dep} → {arr}")
    dest_part = None
    if "DT" in fields:
        dt = fields["DT"].split(",")
        if len(dt) >= 4 and re.fullmatch(ICAO_AP, dt[0]):
            dest_part = f"destination {dt[0]}" + (f" runway {dt[1]}" if dt[1] else "") + \
                        (f", ETA {hhmmss(dt[3][:6])}" if re.fullmatch(r"\d{4,6}", dt[3]) else "")
            if dt[2].isdigit():
                details.append(f"Fuel on board {int(dt[2]):,} (airline units)")
    if "ET" in fields and re.fullmatch(r"\d{5,6}", fields["ET"]):
        details.append(f"ETA {hhmmss(fields['ET'][-4:])}")
    if "FB" in fields and fields["FB"].isdigit():
        details.append(f"Fuel on board {int(fields['FB']):,} (airline units)")
    if "DQ" in fields and fields["DQ"].isdigit():
        details.append(f"Requested FL{int(fields['DQ'])}")
    if "PR" in fields:
        pr = fields["PR"].split(",")
        if len(pr) > 2 and pr[2].isdigit() and int(pr[2]):
            details.append(f"Altitude FL{int(pr[2])}")

    if imi in ("RES", "REJ") and sub:
        verb = "accepted" if imi == "RES" else "rejected"
        return result("flight", f"Flight computer {verb} the {A702_TYPES.get(sub, sub)} sent from the ground", details)
    if imi == "REQ" and sub:
        airports = ", ".join(a for a in fields.get("WQ", "").split(":") if re.fullmatch(ICAO_AP, a))
        what = A702_TYPES.get(sub, sub) + (f" for {airports}" if airports else "")
        return result("request", f"Flight computer requested {what} from the ground", details)
    if imi == "FTX" and "FX" in fields:
        return result("crew", f"Crew free text: “{fields['FX'].strip()}”", details)
    if imi == "WXR":
        airports = ", ".join(a for a in fields.get("WQ", "").split(":") if re.fullmatch(ICAO_AP, a))
        return result("request", f"Crew requested weather{f' for {airports}' if airports else ''}", details)
    name = A702_TYPES[imi].capitalize() + (f" ({A702_TYPES.get(sub, sub)})" if sub else "")
    summary = f"{name}" + (f": {dest_part}" if dest_part else "")
    category = "request" if imi == "REQ" else "position" if imi == "POS" else "flight"
    return result(category, f"Flight computer {summary[0].lower()}{summary[1:]}", details)


# ------------------------------------------------- label 44, 80 and 4A formats (after acars-decoder-typescript)

def translate_label44(msg):
    parts = [p.strip() for p in msg["text"].split(",")]
    # TWX and MSG turned up once the ciphered half of this traffic became readable: a TWX
    # carries a route and little else, a MSG is free text to or from dispatch.
    m = re.match(r"0*(ETA|POS|OUT|OFF|ON|IN|TWX|MSG|TST|SPN|AMI)0\d$", parts[0]) if parts else None
    if not m or len(parts) < 5:
        return None
    event = m.group(1)
    pos = pos_detail(msg)
    if event in ("ETA", "POS") and len(parts) >= 8:
        # The clear form gives altitude in hundreds of feet, and fuel in the last field.
        level = "on the ground" if parts[2] in ("GRD", "***") else feet(int(parts[2]) * 100) if parts[2].isdigit() else None
        eta = parts[7][:4] if re.fullmatch(r"\d{4,6}", parts[7]) else None
        # A '?' marks a character the key still lacks, so the route is withheld rather than
        # shown with a hole in it. Clear-text messages never contain one.
        route = "" if any("?" in p for p in parts[3:5]) else f", {parts[3]} → {parts[4]}"
        summary = ("ETA report" if event == "ETA" else "Position report") + route
        fuel = parts[8] if len(parts) > 8 and re.fullmatch(r"[\d.]+", parts[8]) else None
        return result("flight" if event == "ETA" else "position", summary,
                      [level, f"ETA {hhmmss(eta)}" if eta else None,
                       f"Fuel on board {float(fuel) * 1000:,.0f} lb" if fuel else None, pos])
    if event in ("SPN", "TST", "AMI"):
        # SPN carries part numbers (CMF-2600-130507) after the route: the avionics software
        # loaded, sent once after takeoff. TST is a test message with a route and nothing else.
        level = feet(int(parts[2]) * 100) if parts[2].isdigit() else None
        route = f", {parts[3]} \u2192 {parts[4]}" if all(re.fullmatch(ICAO_AP, p) for p in parts[3:5]) else ""
        return result("flight" if event == "TST" else "data",
                      {"SPN": "Avionics software report", "AMI": "Avionics part-number report"}.get(event, "Test message") + route, [level, pos])
    if event in ("TWX", "MSG"):
        route = [p for p in parts[3:5] if re.fullmatch(ICAO_AP, p)]
        words = [p for p in parts[5:] if re.search(r"[A-Z]{3,}", p) and not re.fullmatch(r"[\d.]+", p)]
        return result("crew" if words else "flight",
                      ("Message to dispatch" if event == "MSG" else "Text message")
                      + (f", {route[0]} \u2192 {route[1]}" if len(route) == 2 else ""),
                      [f"\u201c{reflow(words)}\u201d" if words else None, pos])
    names = {"OUT": "Left the gate", "OFF": "Took off", "ON": "Landed", "IN": "Arrived at the gate"}
    time = next((p for p in parts[5:] if re.fullmatch(r"\d{4}", p)), None)
    where = "" if any("?" in p or "*" in p for p in parts[2:4]) else f": {parts[2]} \u2192 {parts[3]}"
    # After the date (MMDD) and the event time: OFF gives the ETA (90-120 min ahead) and fuel
    # in thousands of pounds, OUT gives fuel. ON's later fields are too few here to name.
    tail = {"OFF": ("eta", "fuel"), "OUT": ("fuel",)}.get(event, ())
    extra = dict(zip(tail, parts[6:])) if len(parts) == 6 + len(tail) else {}
    eta, fuel = extra.get("eta", ""), extra.get("fuel", "")
    return result("flight", f"{names[event]}{where}" + (f" at {hhmmss(time)}" if time else ""),
                  [f"ETA {hhmmss(eta)}" if re.fullmatch(r"\d{4}", eta) and int(eta[:2]) < 24 else None,
                   f"Fuel on board {float(fuel) * 1000:,.0f} lb" if re.fullmatch(r"\d+\.\d", fuel) else None, pos])


LABEL80_TYPES = {"POSRPT": "Position report", "INRANG": "In-range report", "DSPTCH": "Message to dispatch",
                 "ETARPT": "ETA report", "OUTRPT": "Left the gate", "OFFRPT": "Took off", "ONRPT": "Landed",
                 "INRPT": "Arrived at the gate", "DIVERT": "Diversion report"}


def bizjet_other(msg, group, sep, digits):
    """The events that aren't a position report: OFF, ETA, TWX and free-text MSG.

    With both halves of the key known there is no need to parse these by column - they
    decrypt to the same clear format translate_label44 already reads, so they are turned
    back into plaintext and handed to it. One of them says, in full: "MSG03,N39310W101130,
    450,KBJC,KPDK,2118,DISPATCH,N148B,DISPATCH,PDK ETA 2115".

    Where the two halves of a key disagree the digits win, having been checked against
    ADS-B to 0.43 km at the median; the letter fit only ever had a spare Z to place.
    """
    table = {c: str(i) for i, c in enumerate(digits)}
    for extra in (BIZJET_LETTERS.get(group), BIZJET_PUNCT.get(group)):
        if extra:
            table = {**dict(zip(*extra)), **table}
    plain = "".join(table.get(c, "," if c == sep else "?") for c in msg["text"][2:])
    head = re.match(r"([A-Z]{2,3}\d\d)(.*)", plain)  # ON03 and IN03 have two letters
    if not head:
        return None
    if head.group(1) == "POA01":
        return bizjet_poa(msg, plain)
    # An ETA runs its event straight into the position where the others put a comma.
    # Normalise it so the clear-text parser only ever sees one shape.
    if head.group(2)[:1] not in ("", ","):
        plain = f"{head.group(1)},{head.group(2)}"
    return translate_label44(dict(msg, text=plain))


# POA, the automatic position report ("AUTORP"), sent on label 17 rather than 44 and laid
# out by column rather than by comma; the character between its fields is unknown (shown ?):
#
#   POA01?ZD0321?03031726KELMKVNY?N39 06.5?W102 18.3?279? 56?430?- 59?AUTORP?10
#
# Flight ID, day twice, time, origin and destination run together, position in degrees and
# decimal minutes, wind direction and speed, flight level, temperature. Checked on the 15
# in the archive with an ADS-B fix: positions sit a median of 0.35 km from it (worst 1.05),
# the flight level matches it, and the wind is right - through the wind triangle it turns
# ground speeds spread over 413-523 kt into true airspeeds of 462-473 kt at cruise, Mach
# 0.81-0.83 at the reported temperature, which runs from -13 at FL196 to -61 at FL450.

def bizjet_poa(msg, plain):
    m = re.match(r"POA01.(\S{4,6}).\d\d(\d\d)(\d{4})([A-Z?]{4})([A-Z?]{4}).([NS])(\d\d) (\d\d\.\d).([EW])(\d{3}) (\d\d\.\d)"
                 r".(\d{3}). *(\d+).(\d{3}).([-+?]) *(\d+).AUTORP", plain)
    if not m:
        return None
    lat = (int(m[7]) + float(m[8]) / 60) * (-1 if m[6] == "S" else 1)
    lon = (int(m[10]) + float(m[11]) / 60) * (-1 if m[9] == "W" else 1)
    route = None if "?" in m[4] + m[5] else f"Flight {m[4]} \u2192 {m[5]}"
    temp = f"Outside air {'' if m[15] == '+' else '-'}{int(m[16])}\u00b0C" if m[15] in "+-" else None
    return result("position", f"Position report at {hhmmss(m[3])}, FL{int(m[14])}",
                  [route, latlon(lat, lon), f"Wind {int(m[12])}\u00b0 at {int(m[13])} kt", temp],
                  position={"lat": lat, "lon": lon, "src": "Business-aviation POA report"})


def translate_label80(msg):
    lines = [l for l in re.split(r"\r?\n", msg["text"].strip())]
    m = re.match(r"\w{4} (\w{3,8}) \w+/\d\d (\w{3,4})/(\w{3,4}) \.?(\S+)", lines[0]) if lines else None
    if not m:
        return None
    code, dep, arr = m.group(1), m.group(2), m.group(3)
    tags, text_lines = {}, []
    for line in lines[1:]:
        found = re.findall(r"/?([A-Z]{2,4}) ([^/]+)", line) if line.lstrip().startswith("/") else []
        if found:
            tags.update({k: v.strip() for k, v in found})
        elif line.strip():
            text_lines.append(line)
    details = [f"Flight {dep} → {arr}"]
    for tag, label in (("ALT", "Altitude"), ("FL", "Flight level"), ("MCH", "Mach"), ("SPD", "Speed"),
                       ("FOB", "Fuel on board"), ("SAT", "Outside air"), ("ETA", "ETA")):
        if tag in tags:
            value = hhmmss(tags[tag]) if tag == "ETA" else tags[tag]
            details.append(f"{label} {value}")
    name = LABEL80_TYPES.get(code, f"{code.capitalize()} report")
    if code == "DSPTCH" and text_lines:
        return result("crew", f"Crew message to dispatch: “{reflow(text_lines)}”", details)
    category = "position" if code == "POSRPT" else "flight"
    return result(category, name, details + ([pos_detail(msg)] if msg.get("position") else []))


def translate_label4a(msg):
    fields = msg["text"].split(",")
    if len(fields) == 11 and re.fullmatch(r"\d{6}", fields[0]):
        return result("flight", f"Flight report {fields[4]} → {fields[5]}",
                      [f"Sent {hhmmss(fields[0])}", f"Callsign {fields[3]}" if fields[3] else None])
    if len(fields) == 6 and fields[0][:1] in ("N", "S") and msg.get("position"):
        return result("position", "Position report", [pos_detail(msg)])
    return None


# Delta/Northwest label 17, in fixed columns: a waypoint padded into eight, then the
# time over it, altitude in hundreds of feet, ETA at the destination, outside air
# temperature and the wind. Altitude tracks temperature at r=-0.92 over the samples we
# have, which is what pins the layout down. The trailing seven digits aren't documented.
WAYPOINT_REPORT = re.compile(r"([A-Z][A-Z0-9]{1,6}) +(\d{4})(\d{3})(\d{4})(-?\d{2})(\d{3})( *\d{1,3})\d{7}")


def translate_waypoint_report(line, dep, arr):
    """Progress report over a named waypoint: no lat/lon, so nothing to put on the map."""
    m = WAYPOINT_REPORT.fullmatch(line)
    if not m:
        return None
    wpt, over, alt, eta, temp, wind_dir, wind_kt = m.groups()
    return result("position", f"Position report over {wpt} at {hhmmss(over)}, {feet(int(alt) * 100)}",
                  [f"Flight {dep} \u2192 {arr}", f"ETA {hhmmss(eta)}", f"Outside air {int(temp)}\u00b0C",
                   f"Wind {int(wind_dir)}\u00b0 at {int(wind_kt)} kt"])


# Delta/Northwest label 48, a form of six four-character slots and a Y/N flag:
#
#   301848 KLAS KDTW7 / /FN 0470 / 1274                    N
#   062048 KSFO KDTW6 / 0SLC0RDU                N
#
# Each filled slot is a flight number or an airport (ICAO, or IATA behind a 0), and nearly
# always only the first. Read as the crew asking about onward connections at the
# destination, on this evidence: of the requested numbers whose flight this receiver also
# heard, 9 of 10 depart the asking flight's destination, against 12% for a heard flight
# number picked at random. The Y/N flag is unidentified.

def translate_connection_request(text, orig, dest):
    m = re.search(r"^([0-9A-Z ]{24})([YN])\s*$", text.replace("\r", ""), re.M)
    if not m:
        return None
    asked = []
    for slot in re.findall(r"....", m.group(1)):
        if slot.isdigit():
            asked.append(f"flight {int(slot)}")
        elif re.fullmatch(r"K[A-Z]{3}", slot):
            asked.append(airports.city(slot) or slot)
        elif re.fullmatch(r"0[A-Z]{3}", slot):
            asked.append(airports.city_iata(slot[1:]) or slot[1:])
        elif slot.strip():
            return None
    summary = "Connection request" + (": " + ", ".join(asked) if asked else " (blank)")
    return result("request", summary, [f"Flight {orig} → {dest}"])


# Southwest label 37, a flight-data report obfuscated with a monoalphabetic substitution.
# The first two digits of the message pick one of nine cipher alphabets; the rest of the
# first line is a header. The body is 15 separator-delimited fields in fixed columns.
# Recovered by aligning the coordinate fields against positions decoded from the same
# aircraft's other messages: the longitude degrees agree 99% of the time, and the result
# checks out against physics - true airspeed tracks Mach x the speed of sound at the
# reported altitude with r=+0.999, and no consecutive pair of reports implies a ground
# speed above 1100 km/h.
SOUTHWEST_KEYS = {
    # group: (field separator, the ten characters standing for digits 0-9)
    "01": ('Z', '3NOP71-S,U'),
    "02": ('H', 'C3YJ:4D0R/'),
    "03": ('K', '5B4L 0CM7D'),
    "04": ('2', '3 8L4Z9M5:'),
    "05": ('A', 'CZD E(F)G,'),
    "06": ('O', 'KJIHGFEDCB'),
    "07": ('Z', ')G,H-I.J/K'),
    "08": ('G', 'R A:W9C4S5'),
    "09": ('K', 'HJI8N: 6LM'),
}
SOUTHWEST_SHAPE = (4, 4, 8, 8, 5, 3, 3, 4, 4, 4, 3, 3, 3, 3, 6)


def southwest_full(shape):
    """The full position record in any of its lengths: altitude in four characters below
    10,000 ft, weight in five under 100,000 lb, and sometimes a sixteenth field with the
    report time to the second. All 1,600 such reports in the archive had been read for their
    position alone because the shape was matched exactly."""
    core = (shape[:4], shape[5:14])
    return (core == (SOUTHWEST_SHAPE[:4], SOUTHWEST_SHAPE[5:14]) and shape[4] in (4, 5)
            and shape[14] in (5, 6) and (len(shape) == 15 or shape[15:] == (6,)))

# The letters, for fields 0 and 1 - origin and destination ICAO codes. Read off directly
# rather than attacked: Southwest's H1 position reports name the route in clear, so pairing
# each label 37 report with the same flight's H1 report within half an hour gives known
# plaintext for 1,917 reports. Every letter maps to one cipher character at every position,
# none collides with a digit or separator, and fitting on the first nine days reproduces the
# clear route exactly on 93% of the later ones (the misses are letters not yet seen; the
# full table gets 1,071 of 1,074). The rarest letters - V, Y, Q, and Z and J in a couple of
# groups - never occurred in a paired report and were each the one unused letter that turns
# the remaining codes into airports Southwest flies to. Checks with no clear text behind
# them: all 36,694 codes these decode across the archive are real airports, and on the
# 16,416 reports with no clear route to pair, the decoded route passes within 100 km of the
# aircraft's ADS-B fix 89% of the time over the same airport pairs where clear routes score
# 93%, against 52% shuffled. Fields 0 and 1 are digits rather than letters in a few dozen
# short variants, which decode to holes and are not shown.
SOUTHWEST_LETTERS = {
    '01': (' ()./045689:ABCDEFGHJKLQTW', 'VIKMRNPZSUYXACEHLOTWBGDQJF'),
    '02': (' (,-.1256789ABFKLMNOPSTUVW', 'HGKZLQYWRVTNJADMPBICUEOFSX'),
    '03': ('(),./12689:EFGHINOPQRSTUVW', 'GXEQUFTPRSJAWHLBMNVCYODIKZ'),
    '04': ('(),-./0167ABCDEFGOPQRSTUVW', 'BEHMPSUYDGJLOQTWZACFIKNRVX'),
    '05': ('-./0123456789IJKLMNOPQRSTU', 'BDFHJLNPRTVXZACEGIKMOQSUWY'),
    '06': (' (),-./0123456789:STUVWXYZ', 'AGFEDCBRQPONMLKJIHZYXWVUTS'),
    '07': ('0123456789:ABLMNOPQRSTUVWX', 'ACEGIKMOQSUWYBDFHJLNPRTVXZ'),
    '08': ('(),./123678HIJKLMNOPQTVXYZ', 'MDSJQOWZLNRAPEFTVIKYBHUCXG'),
    '09': ('(),-.01234ABCDEFOPQRSTUVWX', 'LQMSRUZYVXKPTACBNODGJEFIHW'),
}


# The four punctuation marks, which complete each alphabet: the decimal point (found live
# by the coordinate reader all along), the space between words of free text, the minus
# sign and the slash. Read off 38,000 reports on 15 November 2026 from where each sits:
# the point between digits and before a Mach number, the space between words and after
# the N and W of a coordinate, the minus before a temperature and in runs of dashes for
# an unset field, the slash between wind direction and speed. With these every message
# on the label reads in full, and the "residue" turned out to be crew text, turbulence
# reports, maintenance write-ups and holding reports under the same substitution.
SOUTHWEST_MARKS = {  # group: the characters standing for ". -/" in that order
    "01": "MI2Y", "02": ")GZQ", "03": "JXA-", "04": "YHJK", "05": "BVXY",
    "06": "MRNL", "07": "(CEF", "08": "0FB-", "09": "Y/9Z",
}
SOUTHWEST_TYPES = {
    # header type: (category, name); the header reads e.g. FTD02 behind the two-digit key
    "POS": ("position", "Position report"), "ETA": ("flight", "ETA report"), "CLB": ("flight", "Climb report"),
    "INR": ("flight", "In-range report"), "OUT": ("flight", "Out report (left the gate)"),
    "HLD": ("flight", "Holding report"), "FTD": ("crew", "Crew message to dispatch"),
    "TRB": ("crew", "Turbulence report"), "ADV": ("crew", "Ride advisory"), "MXR": ("maintenance", "Maintenance write-up"),
}


def southwest_plain(group, text):
    """The whole message in clear: letters, digits, separator and marks. A character the
    alphabet lacks (a bit error, or the two or three never seen) comes out as '?'."""
    key, letters, marks = SOUTHWEST_KEYS.get(group), SOUTHWEST_LETTERS.get(group), SOUTHWEST_MARKS.get(group, "")
    if not key or not letters:
        return None
    table = {c: str(i) for i, c in enumerate(key[1])}
    table.update(zip(*letters))
    table.update(zip(marks, ". -/"))
    table[key[0]] = " "
    table.update({">": "+", "*": "*"})  # the same in every group, so not enciphered: "+/-10KTS"
    return "".join(c if c in "\r\n" else table.get(c, "?") for c in text)


def southwest_text(group, head, body):
    """Everything on the label that is not a position report with coordinates: free text,
    turbulence reports, maintenance write-ups, holding and gate reports, each with its route
    or airport line first and the message type in the header (FTD02, TRB02, MXR03...)."""
    kind = southwest_plain(group, head[2:5])
    plain = southwest_plain(group, body)
    if not kind or plain is None:
        return None
    lines = [l.strip() for l in plain.replace("\r", "").split("\n") if l.strip()]
    if not lines:
        return None
    category, name = SOUTHWEST_TYPES.get(kind, ("data", f"Southwest {kind} report"))
    first, rest = lines[0], lines[1:]
    route = re.match(r"(" + ICAO_AP + ") (" + ICAO_AP + r")\b", first)
    route_detail = f"Flight {route[1]} → {route[2]}" if route else None
    said = ", ".join(rest).strip()
    if kind == "FTD":
        return result("crew", f"{name}: “{said}”" if said else name, [route_detail])
    if kind == "TRB":
        m = re.match(r"(?:" + ICAO_AP + " " + ICAO_AP + r" )?(\d{4,5}) (\d{3})[/ -](\d{3}) (\d) (\d)", first)
        where = f" at {int(m[1]):,} ft" if m else ""
        return result("crew", f"{name}{where}: “{said}”" if said else f"{name}{where}",
                      [route_detail, f"Wind {int(m[2])}° at {int(m[3])} kt" if m else None,
                       f"Report codes {m[4]} {m[5]}" if m else None])
    if kind == "ADV":
        m = re.match(r"(\d{4,5}) (\d{3})[/ -](\d{3}) (\d{3}) +(\d+\.\d) (\d{4})", first)
        return result("crew", f"{name}{f' at {int(m[1]):,} ft' if m else ''}: “{said}”" if said else name,
                      [f"Wind {int(m[2])}° at {int(m[3])} kt" if m else None,
                       f"Reported {m[6][:2]}:{m[6][2:]} UTC" if m else None])
    if kind == "MXR":
        m = re.match(r"(" + ICAO_AP + r") (\d{4}) (\d)", first)
        return result("maintenance", f"{name}: “{said}”" if said else f"{name} (nothing to report)",
                      [f"At {m[1]}, {m[2][:2]}:{m[2][2:]} UTC" if m else None])
    if kind == "HLD":
        m = re.match(r"(\d+\.\d) (\d{4}) (\d{4,5})", said)
        return result("flight", f"Holding at {first}" + (f", {int(m[3]):,} ft" if m else ""),
                      [f"Fuel on board {float(m[1]) * 1000:,.0f} lb, at {m[2][:2]}:{m[2][2:]} UTC" if m else None])
    if kind == "OUT":
        m = re.match(r"(" + ICAO_AP + ") (" + ICAO_AP + r") (\d{4}) (\d+\.\d) ", first)
        return result("flight", f"Left the gate at {m[3][:2]}:{m[3][2:]} UTC" if m else name,
                      [route_detail, f"Fuel on board {float(m[4]) * 1000:,.0f} lb" if m else None])
    return result(category, f"{name}: {' / '.join(lines)}", [route_detail] if route else None)


def southwest_route(group, fields):
    """Origin and destination, when both decode to an airport we know."""
    key = SOUTHWEST_LETTERS.get(group)
    if not key or len(fields) < 2:
        return None
    letters = dict(zip(*key))
    ends = ["".join(letters.get(c, "?") for c in f) for f in fields[:2]]
    if any(len(e) != 4 or "?" in e or not airports.city(e) for e in ends):
        return None
    return f"Flight {ends[0]} → {ends[1]}"


def translate_southwest(msg):
    """Position, altitude, speed, fuel and weight out of a Southwest label 37 report.

    Only part of the traffic uses the full 15-field record; the rest sends shorter
    variants of the same data under the same cipher. Rather than matching a shape, the
    coordinates are found by their signature - eight characters, degrees, a point that
    is not a digit, then thousandths - which reads every variant."""
    head, _, body = msg["text"].partition("\r\n")
    key = SOUTHWEST_KEYS.get(head[:2])
    if not key or not body:
        return None
    sep, digits = key
    table = {c: str(i) for i, c in enumerate(digits)}
    fields = body.replace("\r", "").replace("\n", "").split(sep)

    def num(field, *positions):
        out = "".join(table.get(field[p], " ") for p in positions)
        return None if " " in out else out

    def coordinate(window, lead):
        """dd.ddd after `lead` non-digit characters, the point being a non-digit too."""
        if len(window) != 8 or window[4] in table:
            return None
        if any(c in table for c in window[:lead]):
            return None
        return num(window, *range(lead, 4), 5, 6, 7)

    lat = lon = point = None
    for f in fields:
        for i in range(len(f) - 7):
            w = f[i:i + 8]
            if lat is None and coordinate(w, 2):
                lat, point = coordinate(w, 2), w[4]
            elif lat is not None and w[4] == point and (coordinate(w, 1) or coordinate(w, 2)):
                lon = coordinate(w, 1) or coordinate(w, 2)  # "W 99.991": east of 100W the degrees are space-padded
                break
        if lon:
            break
    if not (lat and lon):
        return southwest_text(head[:2], head, body)
    lat, lon = int(lat) / 1000, -int(lon) / 1000
    details = [southwest_route(head[:2], fields), latlon(lat, lon)]
    kind = southwest_plain(head[:2], head[2:5])
    summary = SOUTHWEST_TYPES.get(kind, (None, "Position report"))[1] if kind != "GAM" else "Southwest GAM report"
    if southwest_full(tuple(len(f) for f in fields)):
        # Read through the whole alphabet, marks included, so a space-padded value (" 6.2"
        # tonnes of fuel, "  7" degrees) reads as a number rather than as a hole.
        plain = [southwest_plain(head[:2], f) for f in fields]

        def val(i, pattern=r"-?\d+(\.\d+)?"):
            v = plain[i].replace(" ", "")
            return v if re.fullmatch(pattern, v) else None

        alt, cas, tas, mach, fob, eta = val(4, r"\d+"), val(5, r"\d+"), val(6, r"\d+"), val(7, r"\.\d{3}"), val(8), val(9, r"\d{4}")
        weight, at = val(14, r"\d+"), val(15, r"\d{6}") if len(plain) > 15 else None
        # Track, wind and temperature, all confirmed against ADS-B once the archive could
        # pair the two: the track sits 8 degrees off the ADS-B heading at the median, and
        # feeding this wind into the wind triangle predicts ADS-B ground speed to 2.4 kt
        # (r=0.991) where airspeed alone is 19.5 kt out. Temperature tracks altitude at -0.976.
        # Above freezing it is unsigned ("  7"): Mach and true airspeed give the same +7.
        track, wind_dir, wind_kt = val(10, r"\d+"), val(11, r"\d+"), val(12, r"\d+")
        sat = val(13, r"-?\d+")
        # Field 5 is calibrated airspeed: a median 0.33 kt from the CAS that the report's own
        # Mach and altitude give (r=0.9998 over 28,751 reports; 14.5 kt shuffled). The
        # sixteenth field, when present, is the report time to the second (within seconds
        # of receipt on all 969).
        summary = "Position report" + (f", {feet(int(alt))}" if alt else "") + (f", Mach {float(mach):.3f}" if mach else "")
        details += [f"Reported {hhmmss(at)}" if at and int(at[:2]) < 24 else None,
                    f"Calibrated airspeed {int(cas)} kt" if cas else None,
                    f"True airspeed {int(tas)} kt" if tas else None,
                    f"Track {int(track)}\u00b0" if track else None,
                    f"Wind {int(wind_dir)}\u00b0 at {int(wind_kt)} kt" if wind_dir and wind_kt else None,
                    f"Outside air {int(sat)}\u00b0C" if sat else None,
                    f"Fuel on board {float(fob) * 1000:,.0f} lb" if fob else None,
                    f"ETA {hhmmss(eta)}" if eta and int(eta[:2]) < 24 else None,
                    f"Gross weight {int(weight):,} lb" if weight else None]
    else:
        # The short variants carry clock times, and sometimes fuel, in 4-character fields.
        # A lone time is the ETA: 45-175 minutes after receipt on ETA, climb and GAM reports.
        # The in-range report has two, the ETA (about 10 min ahead) and the time it was sent
        # (about 1 min before receipt).
        times = [t for f in fields if len(f) == 4 and (t := num(f, 0, 1, 2, 3)) and int(t[:2]) < 24]
        fuel = [v for f in fields if len(f) == 4 and f[2] == point and (v := num(f, 0, 1, 3))]
        if kind == "INR" and len(times) == 2:
            details += [f"ETA {hhmmss(times[0])}", f"Reported {hhmmss(times[1])}"]
        elif len(times) == 1:
            details.append(f"ETA {hhmmss(times[0])}" if kind in ("ETA", "CLB", "GAM") else f"Reported {hhmmss(times[0])}")
        details.append(f"Fuel on board {int(fuel[0]) * 100:,} lb" if len(fuel) == 1 else None)
    return result("position", summary, details,
                  position={"lat": lat, "lon": lon, "src": "Southwest label 37"})


def translate_autpos(msg):
    """FedEx label 16: an automatic position report in plain text, unset fields as '*'."""
    text = msg["text"]
    if "/AUTPOS/" not in text:
        return None
    fields = dict(re.findall(r"/([A-Z]{3})\s+([^\s/\r\n]+)", text))
    alt = fields.get("ALT", "").lstrip("0")
    fob = fields.get("FOB", "").lstrip("0")
    wind = re.fullmatch(r"(\d{3})(\d{3})", fields.get("WND", ""))
    return result("position", "Automatic position report" + (f", {feet(alt)}" if alt.isdigit() else ""),
                  [pos_detail(msg),
                   f"Fuel on board {int(fob):,} lb" if fob.isdigit() else None,
                   f"Wind {int(wind.group(1))}° at {int(wind.group(2))} kt" if wind else None,
                   f"Outside air {int(fields['SAT'])}°C" if fields.get("SAT", "").lstrip("-").isdigit() else None])


# Business-aviation label 44 (the XA/GS/ZD datalink prefixes), obfuscated the same way as
# Southwest's label 37: the first two digits pick one of eight cipher alphabets and the
# body is nine separator-delimited fields in fixed columns. No aligned positions were
# available for these aircraft, so the alphabets came from the format's own constraints -
# the columns holding a minutes-tens digit take exactly six values, which splits the ten
# digits into 0-5 and 6-9, and field 1 ends in a constant "10" for the longitude - leaving
# 576 candidates per group. Scoring those on whether field 6 reads as a clock time near
# when the message arrived picked one: it lands within two minutes for every message in
# every group, field 7 is always ahead of it (an ETA), and the resulting positions sit a
# median of 152 km from the receiver. Cross-checks: altitudes run 11,700-45,000 ft with a
# median of 41,000, no pair of consecutive reports implies a ground speed over 1100 km/h,
# and the characters used as digits never appear in the airport-code fields, which a
# substitution cipher forbids. Those two fields hold ICAO codes but the letter alphabet
# is not solved, so they are left alone.
BIZJET_KEYS = {
    # group: (field separator, the ten characters standing for digits 0-9)
    "01": ('b', "lA~S'ELq(?"),
    "02": ('I', ',3-0mQ9]A)'),
    "03": ('q', 'xt(J-DeP9V'),
    "04": ('V', "'\\!mHFXa:+"),
    "05": (')', 'jx9duCo`eB'),
    "06": ('7', 'g. C9)f(:`'),
    "07": (')', '.;40m<UMDk'),
    "08": ('Z', 'LYe}`vaKct'),
    "09": ('c', '48h6NB,s1Z'),
}
BIZJET_SHAPE = (5, 13, 3, 4, 4, 4, 4, 4, 5)

# The letters, for fields 3 and 4 - the origin and destination ICAO codes. Recovered by
# tools/crack_routes.py, which hill-climbs each alphabet against the airport table and the
# aircraft's own position, cribbed from the event names in field 0: the commonest is POS,
# the one sharing its middle letter is TOC, and the one whose middle letter starts TOC is
# ETA, which between them pin nine letters before the search begins.
#
# What justifies putting these on screen, after a long spell of not doing so: across the
# 1,492 reports in a 20-day archive they decode 2,902 airport codes and every single one is
# a real airport, over 299 distinct fields that are recognisably the business-jet network -
# Teterboro 264 times, then Van Nuys, San Jose, Oakland, Aspen, White Plains, Eagle - with
# reciprocal pairs at matching volumes. And the nine alphabets were derived independently of
# one another, yet where two of them decode the same aircraft's flight within the same hour
# they name the same pair 95% of the time, which uses no geometry and no dictionary at all.
# A wrong alphabet does not do that; the earlier broken ones emitted KJLG and KSVD.
BIZJET_LETTERS = {
    '01': ('#$*124569@CDFGHIMT\\_`cdny', 'CQOPGSHEJMFVRITDUXLNYBKWA'),
    '02': ('*/14:;<ENOXY`ehiklopqrstv|', 'FWRUBOZSPGEJXTHQIVKYCNMDLA'),
    '03': ('!&)+.0128>@HILOSTXdfmovw', 'LDYEKOFJMSHCBNIVTURWPGXA'),
    '04': ('%(-/7=@DGKLNZ^`iknpqrvwz', 'WEKABOCTSIXNHJVRMUPLDYGF'),
    '05': ('"#$&\'/2346FIJLOQSTX]^_gh}', 'FYVWZMHASKCTPRODXIENJBUGL'),
    '06': ('"13456<>?DEILMOS[_acdiosx', 'TDKRSMHQGWOJENXFVCLPYUBIA'),
    '07': (' $(*-3567?EOTXY\\]_lnrsxy{}', 'LARPMQCFXONUWSIJEYKZDVBTGH'),
    '08': (' ,07:=?JPRW\\dfijmqsuxyz|~', 'JPBDAEUYLVCFRHQXTNOSMGKIW'),
    '09': (' !%(+-.0;GHLOPQTW\\dejor|}', 'JRHKNLMDQETSCBXYFOUGAWIPV'),
}


# Space, point and minus, which the letter fit never placed. They come from the fixed
# punctuation of two event types that only became readable with the full key: POA
# position reports ("N39 06.5 W102 18.3", temperature "- 59") and SPN part-number reports
# ("CMF-2600-130507,CMF-ATN-HGI-029,69003236-502   "), whose layout the one clear-text
# copy on key 00 confirms ("69003082-502   "). The minus is the temperature sign at every
# cruise report and a different character on the one report from 10,000 ft, where it reads
# +6. The space settled an error: in groups 03 and 05 the letter fit had parked Q on it,
# so free text read "TOWNEPLACEQSUITES". Neither of those Qs ever decoded a real airport.
# Only characters seen at least twice in their role are listed.
BIZJET_PUNCT = {
    '01': ('0Os', ' .-'),
    '02': ('$T7', ' .-'),
    '03': ('W$,', ' .-'),
    '04': (']#3', ' .-'),
    '05': ('?7N', ' .-'),
    '06': (';,', ' .'),
    '07': ('%+i', ' .-'),
    '08': ('*', '-'),
    '09': ('g5', ' .'),
}


def translate_bizjet(msg):
    """Position, altitude and ETA out of a business-aviation label 44 report."""
    text = msg["text"]
    key = BIZJET_KEYS.get(text[:2])
    if not key:
        return None
    sep, digits = key
    fields = text[2:].split(sep)
    if tuple(len(f) for f in fields) != BIZJET_SHAPE:
        return bizjet_other(msg, text[:2], sep, digits)
    table = {c: str(i) for i, c in enumerate(digits)}

    def num(field, *positions):
        out = "".join(table.get(field[p], " ") for p in positions)
        return None if " " in out else out

    where = fields[1]
    # Degrees then decimal minutes, with the longitude's leading "10" written out in full.
    if num(where, 7, 8) != "10":
        return None
    lat, lon = num(where, 1, 2, 3, 4, 5), num(where, 9, 10, 11, 12)
    if not (lat and lon):
        return None
    lat = int(lat[:2]) + float(f"{lat[2:4]}.{lat[4]}") / 60
    lon = -(100 + int(lon[0]) + float(f"{lon[1:3]}.{lon[3]}") / 60)
    alt, over, eta = num(fields[2], 0, 1, 2), num(fields[6], 0, 1, 2, 3), num(fields[7], 0, 1, 2, 3)
    if over and int(over[:2]) > 23:
        return None
    # Field 5 is the UTC date as MMDD (the receive date on 2,846 of 2,867), not shown. Field 8
    # is fuel on board in thousands of pounds, as in the clear form: it falls between
    # consecutive reports of a flight in 620 of 636 pairs, at a median 2,800 lb/h.
    fuel = num(fields[8], 0, 1, 2, 4)
    letters = dict(zip(*BIZJET_LETTERS.get(msg["text"][:2], ("", ""))))
    event = "".join(letters.get(c, "?") for c in fields[0][:3])
    name = "Top-of-climb report" if event == "TOC" else "Position report"
    summary = name + (f", {feet(int(alt) * 100)}" if alt else "")
    return result("position", summary,
                  [bizjet_route(msg["text"][:2], fields),
                   latlon(lat, lon),
                   f"Reported {hhmmss(over)}" if over else None,
                   f"ETA {hhmmss(eta)}" if eta and int(eta[:2]) < 24 else None,
                   f"Fuel on board {int(fuel) * 100:,} lb" if fuel else None],
                  position={"lat": lat, "lon": lon, "src": "Business-aviation label 44"})


def bizjet_route(group, fields):
    """Origin and destination, when both decode to an airport we know.

    A rare cipher character - a bit error rather than alphabet - leaves a hole, and a hole
    means the code is incomplete rather than wrong, so nothing is shown for it. 97% of
    reports decode both ends cleanly."""
    key = BIZJET_LETTERS.get(group)
    if not key:
        return None
    letters = dict(zip(*key))
    ends = ["".join(letters.get(c, "?") for c in fields[i]) for i in (3, 4)]
    if any("?" in e or not airports.city(e) for e in ends):
        return None
    return f"Flight {ends[0]} \u2192 {ends[1]}"


# ------------------------------------------------- label 15 position reports
# Label 15 is the general-aviation position report. Two shapes seen here, both with coordinates in
# decimal degrees (the documented layout; a degrees-and-minutes reading is ruled out by reports whose
# "minutes" would exceed 59).
#
#   (2N41387W104423245 48390-55(Z      lat 41.387 lon -104.423, then 245, 48, 390, -55
#   (2N38251W122421OFF0812190755E1919------- (Z   an OFF event: date, time (the letter-and-digits after it unknown)
#
# In the first shape the 3-digit field before the temperature is ground speed: three consecutive
# reports from one aircraft ten minutes apart were 141 km apart, 457 kt, against fields of 390-409,
# and a documented example with +26°C reads 23. The field after the longitude (245) and the two
# digits before the speed (48) are unidentified and not shown.
#
#   FST01KPHXEGLLN391833W1022224390 510 107 M51C074061058058567  13220530
#
# British Airways' long-haul reports: route, position to four decimals (0.5 km from ADS-B), flight
# level, two fuel figures in hundreds (on board, then used - 510/107 leaving Phoenix for London and
# 129/577 arriving at Denver from London), temperature, wind, heading, track and ground speed (567
# against 567 from ADS-B), then ETA and the time sent.

def translate_label15(msg):
    text = msg["text"].strip()
    m = re.match(r"\(2([NS])(\d{2})(\d{3})([EW]) ?(\d{2,3})(\d{3})(.{3}) (..)(.{3})(.{3})\(Z", text)
    if m:
        lat = (int(m[2]) + int(m[3]) / 1000) * (-1 if m[1] == "S" else 1)
        lon = (int(m[5]) + int(m[6]) / 1000) * (-1 if m[4] == "W" else 1)
        speed, temp = m[9].strip(), m[10].replace(" ", "")
        summary = f"Position report at {latlon(lat, lon)}" + \
                  ((f", {int(speed)} kt" if int(speed) else ", stationary") if speed.isdigit() else "")
        details = [f"Outside air {int(temp)}°C" if re.fullmatch(r"[-+]?\d+", temp) else None]
        return result("position", summary, details, position={"lat": lat, "lon": lon, "src": "Label 15"})
    m = re.match(r"\(2([NS])(\d{2})(\d{3})([EW]) ?(\d{2,3})(\d{3})(OFF|ON|IN|OUT)(\d{6})(\d{4})", text)
    if m:
        lat = (int(m[2]) + int(m[3]) / 1000) * (-1 if m[1] == "S" else 1)
        lon = (int(m[5]) + int(m[6]) / 1000) * (-1 if m[4] == "W" else 1)
        event = {"OFF": "Took off", "ON": "Landed", "IN": "Arrived at the gate", "OUT": "Left the gate"}[m[7]]
        return result("flight", f"{event} at {hhmmss(m[9])}", [latlon(lat, lon)], position={"lat": lat, "lon": lon, "src": "Label 15"})
    m = re.match(r"FST01(" + ICAO_AP + ")(" + ICAO_AP + r")([NS])(\d{2})(\d{4})([EW])(\d{3})(\d{4})(\d{3}) *(\d+) +(\d+) *(M| )? ?(\d+)C(.*)", text)
    if m:
        orig, dest = m[1], m[2]
        lat = (int(m[4]) + int(m[5]) / 10000) * (-1 if m[3] == "S" else 1)
        lon = (int(m[7]) + int(m[8]) / 10000) * (-1 if m[6] == "W" else 1)
        level, fob, used, temp, tail = int(m[9]), int(m[10]), int(m[11]), int(m[13]) * (-1 if m[12] == "M" else 1), m[14]
        t = re.match(r"(\d{3})(\d{3})(\d{3})(\d{3})(\d{3})\s+(\d{4})(\d{4})$", tail.strip()) or \
            re.match(r"\d\d(\d{3})(\d{3})(\d{3})()(\d{3})\d{5}(\d{4})(\d{4})$", tail.strip())
        details = [f"Flight {orig} → {dest}", latlon(lat, lon), f"Outside air {temp}°C",
                   f"Fuel on board {fob * 100:,}, used {used * 100:,} (units as sent)"]
        summary = f"Position report, FL{level}"
        if t:
            wdir, wspd, hdg, _trk, gs, eta, sent = t.groups()
            summary += f", {int(gs)} kt at {hhmmss(sent)}"
            details += [f"Wind {wdir}° at {int(wspd)} kt, heading {hdg}°", f"ETA {dest} {hhmmss(eta)}"]
        return result("position", summary, details, position={"lat": lat, "lon": lon, "src": "Label 15"})
    return None


# ------------------------------------------------- UPS *POS reports (label H1)
#   *POS
#   09300432N4031W10028390260067790M5120185
#   MMDDHHMM, lat DDMM, lon DDDMM, flight level, wind direction, wind speed, Mach (thousandths),
#   temperature (sign, tenths), fuel in hundreds of pounds.
# Checked against ADS-B: Mach .790 at -51.2°C is 459 kt true, plus a 67 kt wind from 260° on a track
# of 078° gives 526 kt over the ground, and ADS-B read 526.0. Fuel fell 800 lb per nine minutes on a
# 757 in cruise, twice, which is that aircraft's burn.

def translate_ups_pos(msg):
    body = msg["text"].strip()
    tail = r"(\d{3})(\d{3})(\d{3})(\d{3})([MP])(\d{3})(\d{4})(?:TOD([A-Z]{3})([A-Z]{3}) ?(\d{3,4}))?.*"
    # Some aircraft give minutes to a tenth (N40571W105448); the body is fixed-width, so try that form first
    m = re.fullmatch(r"\*POS\s+(\d\d)(\d\d)(\d\d)(\d\d)([NS])(\d\d)(\d\d\.?\d)([EW])(\d{3})(\d\d\.?\d)" + tail, body) or \
        re.fullmatch(r"\*POS\s+(\d\d)(\d\d)(\d\d)(\d\d)([NS])(\d\d)(\d\d)([EW])(\d{3})(\d\d)" + tail, body, re.S)
    if not m:
        return None
    minutes = lambda v: int(v) / (10 if len(v) == 3 else 1)
    lat = (int(m[6]) + minutes(m[7]) / 60) * (-1 if m[5] == "S" else 1)
    lon = (int(m[9]) + minutes(m[10]) / 60) * (-1 if m[8] == "W" else 1)
    temp = int(m[16]) / 10 * (-1 if m[15] == "M" else 1)
    return result("position", f"Position report at {m[3]}:{m[4]} UTC, FL{int(m[11])}, Mach {int(m[14]) / 1000:.3f}",
                  [latlon(lat, lon), f"Outside air {temp:.1f}°C", f"Wind {m[12]}° at {int(m[13])} kt",
                   f"Fuel {int(m[17]) * 100:,} lb",
                   (f"Top of descent" + (f" at {hhmmss(m[20].zfill(4))}" if m[20] else "") + f", {m[18]} → {m[19]}") if m[18] else None],
                  position={"lat": lat, "lon": lon, "src": "UPS position report"})


# ------------------------------------------------- FedEx PO6 position reports (label H1)
#   PO6N244FE2370 136KMEMKPDX300909533569 -192 -465 360170775281600141
#   51CRS 37767 707724707725 26N 40452W10234521340 695     0
# Tail, route, DDMM HHMM, then total and static air temperature in tenths, flight level and Mach
# (thousandths); the second line has the flight phase and position in degrees and minutes (2 km
# from ADS-B at the median). The three digits after the Mach looked like a heading but agree with
# the ADS-B track only a third of the time, so they and the other numbers are not shown.

def translate_fedex_pos(msg):
    m = re.match(r"PO\d(N\w+FE).{4} .{3}(" + ICAO_AP + ")(" + ICAO_AP + r")(\d\d)(\d\d)(\d\d)(\d\d)[\d ]{4} *(-?\d+) +(-?\d+) (\d{3})\d{3}(\d{3})(\d{3})\d+\s+\d\d(CRS|CLMB|DESC|TKOF|SCR\d|CR(?= ))", msg["text"])
    if not m:
        return None
    # Degrees then minutes in tenths, each right-aligned in three characters: "N 40452W105 49" is 40°45.2' 105°04.9'
    pos = re.search(r"N([ \d]\d\d)([ \d]\d\d)W([ \d]\d\d)([ \d]\d\d)", msg["text"])
    lat = lon = None
    if pos:
        lat = int(pos[1]) + int(pos[2]) / 600
        lon = -(int(pos[3]) + int(pos[4]) / 600)
    phase = {"CRS": "cruise", "CR": "cruise", "CLMB": "climb", "DESC": "descent", "TKOF": "takeoff"}.get(m[13], f"phase {m[13]}")
    return result("position", f"Position report at {m[6]}:{m[7]} UTC, FL{int(m[10])}, Mach {int(m[11]) / 1000:.3f}, {phase}",
                  [f"Flight {m[2]} → {m[3]}", latlon(lat, lon) if lat else None,
                   f"Static air {int(m[9]) / 10:.1f}°C, total air {int(m[8]) / 10:.1f}°C"],
                  position={"lat": lat, "lon": lon, "src": "FedEx position report"} if lat else None)


# ------------------------------------------------- JetBlue / Air Canada T8 reports (label H1)
#   R721V0201,180302,, N3149J,5318410-07,736205,736509,00012,KONT,KJFK,07:24:37,2026:09:30,JBU454 ,...
#   ...,39.6328,39.6320,-102.0671,-102.0675,533.0,533.0,60.69,60.69,...
# Report name, tail, route, time and date, then paired values; the first paired lat/lon/ground speed
# match ADS-B exactly. The engine values that follow are not identified.

def translate_t8_report(msg):
    m = re.match(r"R(\d{3})V(\d{4}),\d+,, ?(\S+),.*?,(" + ICAO_AP + "),(" + ICAO_AP + r"),(\d\d:\d\d:\d\d),(\d{4}):(\d\d):(\d\d),", msg["text"])
    if not m:
        return None
    pos = re.search(r",(-?\d{1,2}\.\d{4}),-?\d{1,2}\.\d{4},(-?\d{1,3}\.\d{4}),-?\d{1,3}\.\d{4},(\d{1,3}\.\d),\d{1,3}\.\d,", msg["text"])
    details = [f"Flight {m[4]} → {m[5]}", f"Generated {m[6]} UTC"]
    position = None
    if pos:
        lat, lon = float(pos[1]), float(pos[2])
        details.append(f"At {latlon(lat, lon)}, {float(pos[3]):.0f} kt")
        position = {"lat": lat, "lon": lon, "src": "T8 report"}
    return result("data", f"Aircraft monitoring report R{m[1]}", details, position=position)


# ----------------------------------------------------------------- dispatcher

def translate(msg, raw=None):
    kind, label, sub = msg.get("kind"), msg.get("label") or "", msg.get("sublabel") or ""
    text = (msg.get("text") or "").strip()
    flight = msg.get("flight") or ""
    airline = flight[:2]
    # A decoder that joins the blocks of an H1 downlink itself leaves each later block's
    # "#<sublabel>B" header (ARINC 620 5.4.2) in the middle of the text; take those out,
    # keeping the leading one the readers below expect.
    header = re.match(r"#[A-Z0-9]{2}B", text) if label == "H1" else None
    if header and header[0] in text[4:]:
        text = text[:4] + text[4:].replace(header[0], "")
        msg = dict(msg, text=text)

    if kind == "xid":
        p = msg.get("position")
        return result("link", f"VDL2 {msg.get('text') or 'link management'}",
                      [f"Aircraft at {latlon(p['lat'], p['lon'])}" + (f", {feet(p.get('alt'))}" if p.get("alt") else "")
                       if p else None])
    if kind == "partial":
        return result("link", "Part of a multi-block message (waiting for the rest)")
    if kind == "link":
        return result("link", {"_d": "Acknowledgement / keep-alive (no text)", "Q0": "Link test (no text)"}
                      .get(label, f"Link-layer frame ({msg.get('text') or 'no text'})"))
    if kind == "atn":
        return result("link", "ATN network frame")

    cpdlc = translate_cpdlc(raw) if kind == "cpdlc" or (raw and "arinc622" in str(raw)[:4000]) else None
    if cpdlc is None and raw is None:
        cpdlc = translate_decoded(msg)
    if cpdlc:
        return cpdlc
    if (msg.get("decoded") or "").startswith("Boeing OHMA") or text.startswith("OHMA") or (label == "H1" and sub == "T1"):
        return result("data", "Boeing OHMA aircraft health report", ["Onboard health-management data"])

    if label == "SQ":
        s = parse_squitter(text)
        if s:
            r = result("link", f"ground station {s['id']} broadcasting its position",
                       [f"At {s['icao']}, {latlon(s['lat'], s['lon'])}",
                        f"VDL2 on {s['vdl_freq']:.3f} MHz" if s["vdl_freq"] else None])
            # Added after the airport naming: SITA is also an ICAO code (Taiobeiras, Brazil).
            r["summary"] = f"{s['network']} {r['summary']}"
            return r
        return result("link", "Ground station broadcast (squitter)")
    if label == "SA":
        link = find_key(raw, "current_link") if raw else None
        if isinstance(link, dict) and link.get("descr"):
            state = "now connected via" if link.get("established") else "lost connection via"
            return result("link", f"Datalink status: {state} {link['descr']}")
        return result("link", "Datalink status advisory")
    if not text:
        return result("link", f"Message with no text (label {label})")
    if re.fullmatch(r"[\s,:/.]+", text):
        # The last block of a long report often carries nothing but the terminator. Still
        # generic, so the block assembler files it under the report it closes.
        return result("link", "End of a multi-block report (terminator only)", generic=True)

    if label == "2F":
        # Air France: HHMM +lat -lon /altitude, then route / selected alt / TAT / SAT / Mach / ... / last
        # waypoint / next waypoint. 40.44N 103.42W at 36,209 ft against ADS-B 40.42N 103.47W at 35,988.
        m = re.match(r"(\d{4})([+-]\d{2})(\d{2})([+-]\d{3})(\d{2})/(\d{3,5})\s*(?:(" + ICAO_AP + ")/(" + ICAO_AP + r")/(\d{3,5})/ *(-?\d+)/ *(-?\d+)/(\d\.\d\d)/[^/]*/[^/]*/[^/]*/ *(\w+) */ *(\w+) */)?", text)
        if m and int(m[1][:2]) < 24 and int(m[1][2:]) < 60:
            lat, lon = float(f"{m[2]}.{m[3]}"), float(f"{m[4]}.{m[5]}")
            details = [f"Flight {m[7]} → {m[8]}" if m[7] else None]
            if m[12]:
                details += [f"Mach {m[12]}, outside air {int(m[11])}°C (total {int(m[10]) / 10:.1f}°C)",
                            f"Passed {m[13]}, next {m[14]}"]
            return result("position", f"Position report: over {latlon(lat, lon)} at {m[1][:2]}:{m[1][2:]} UTC, {int(m[6]):,} ft",
                          details, position={"lat": lat, "lon": lon, "alt": int(m[6]), "src": "Label 2F"})
    if label == "4s" and text.startswith("CFWTL/"):
        # Jazz (Air Canada Express): CFWTL/510/LAS/26L/L/... one request per candidate runway
        m = re.match(r"CFWTL/(\d+)/([A-Z]{3})/(\d\d[LRC]?)/([LT])/", text)
        if m:
            what = "Landing" if m[4] == "L" else "Takeoff"
            return result("request", f"{what} performance data requested for runway {m[3]} at {m[2]}")
    if label == ":;":  # ARINC 620 frequency change: the new ACARS channel in kHz
        m = re.fullmatch(r"(\d{3})(\d{3})", text.strip())
        if m:
            return result("link", f"Ground station moved the aircraft to {m[1]}.{m[2]} MHz")
    afn = translate_afn(text) if ".AFN/" in text[:40] else None
    if afn:
        return afn

    # Flight computer reports (H1 M1/M2, and United's HDQ-addressed copies)
    if label == "H1" or label.startswith("BA"):
        # The sublabel can sit inline ("#M1B/HDQDLUA.RESREQ", "#M1B/.POS"), which hid these from
        # every pattern below.
        text = re.sub(r"^(?:- ?)?#M\dB/?(?=[A-Z0-9]{7}\.|\.)\.?", "", text)
        text = re.sub(r"^/\.", "", text)  # "/.POS/TS..." and "/.RESREQ/..." carry no header at all
        # "POS/TS065719,300926N41040W105051,,065719,410,CYS,..." is the POSN report behind a
        # timestamp: the same fields in the same order.
        stamped = re.match(r"POS/TS\d{6},\d{6}([NS]\d{5}[EW]\d{6},.*)", text)
        posn = translate_posn("POSN" + stamped[1] if stamped else text)
        if posn:
            return posn
        body = re.sub(r"^/?[A-Z0-9]{7}\.", "", text)
        fmc = translate_fmc_exchange(body)
        if fmc:
            return fmc
        code = re.match(r"([A-Z]{3,6})[/,]", body)
        if code and code.group(1) in FMC_CODES:
            return result("flight", FMC_CODES[code.group(1)])
        a702 = translate_arinc702(text)
        if a702:
            return a702
        if sub in ("M1", "M2", "M3"):
            if re.match(r"[A-Z0-9.]*\.\.[A-Z0-9]+:[A-Z]:", body) or re.search(r":[AF]:[A-Z0-9]", body):
                return result("flight", "Flight plan route data (continued)")
            points = re.findall(r"[NS]\d{5}[EW]\d{6}", body)
            if len(points) >= 2:
                return result("flight", f"Flight computer route prediction ({plural(len(points), 'waypoint')} with predicted times)")
            if body.startswith("/") and ".OK" in body[:14] or "DFDAU" in body:
                return result("data", "Avionics data-loader status message")
            return result("flight", "Flight management computer report" +
                          (f" ({code.group(1)})" if code else ""), generic=True)

    if airline == "UA" and text.startswith("/") and re.match(r"/\w\w (?:[A-Z]{6}(?![A-Z])|.{2,18}?\s*/)", text):
        r = translate_united_slash(msg)
        if r:
            return r
    if airline in ("AA", "US", "MQ") and label == "5Z":
        m = re.match(r"OS (" + ICAO_AP + r")\s*(.*)", text, re.S)
        if m:
            rest = m.group(2)
            if rest.startswith("/IR "):
                return result("flight", f"In range of {m.group(1)}" + (f", arriving {w[1][:2]}:{w[1][2:]} UTC" if (w := re.match(r"/IR \w{4}(\d{4})", rest)) else ""))
            if rest.startswith("/FTM"):
                words = [l for l in re.split(r"[\r\n]+", rest[4:]) if re.search(r"[A-Z]{2,}", l)]
                return result("crew", f"Message to dispatch at {m.group(1)}: \u201c{reflow(words)}\u201d" if words else "Message to dispatch")
            if re.match(r"/ACK\d+", rest):
                return result("link", f"Crew acknowledged dispatch message {rest[4:].strip()}")
            parts = [f"departure runway {d}" for d in re.findall(r"/DPR(\d\d[LRC]?)", rest)] + \
                    [f"arrival runway {a}" for a in re.findall(r"/ARR(\d\d[LRC]?)", rest)]
            words = [l for l in re.split(r"[\r\n]+", rest)[1:] if re.search(r"[A-Z]{2,}", l)]
            if words:
                return result("crew", f"Crew message about {m.group(1)}: “{reflow(words)}”")
            return result("flight", f"Operations message for {m.group(1)}" + (f": {', '.join(parts)}" if parts else ""))
    if airline == "UA" and label == "33":  # continuation blocks of the system configuration report
        return result("data", "Avionics system configuration report")
    if airline == "UA" and label == "5Z":
        lines = free_text_lines(text)
        if lines:
            return result("maintenance" if re.search(r"RESET|FAULT|FAIL|INOP|MEL", text) else "crew",
                          f"Message to airline operations: “{reflow(lines)}”")

    if label == "15":
        r = translate_label15(msg)
        if r:
            return r
    if label == "16" or "/AUTPOS/" in text:
        report = translate_autpos(msg)
        if report:
            return report
    if label == "B9":
        m = re.search(r"TI2/\d{3}(" + ICAO_AP + ")", text)
        return result("request", f"Crew requested the digital ATIS for {m.group(1)}" if m else "Crew requested a digital ATIS")
    if label in ("5U",) or re.match(r"\w\w,WX,", text):
        stations = list(dict.fromkeys(re.findall(r"(?<![A-Z])(" + ICAO_AP + r")(?![A-Z])", text)))
        return result("request", f"Crew requested weather for {', '.join(stations)}" if stations else "Crew requested weather")
    if label in ("QQ",):
        m = re.match(r"(" + ICAO_AP + ")(" + ICAO_AP + r")(\d{4})", text)
        if m:
            return result("flight", f"Took off from {m.group(1)} at {hhmmss(m.group(3))}, bound for {m.group(2)}")
    oooi = {"QP": "Left the gate (OUT)", "QQ": "Took off (OFF)", "QR": "Landed (ON)", "QS": "Arrived at the gate (IN)"}
    if label in oooi:
        return result("flight", oooi[label])
    # Fixed-column formats: keep leading blanks, and read NULs - which ARINC 620 allows for
    # fields with no data - as the spaces they stand for.
    spec = translate_arinc620(label, (msg.get("text") or "").replace("\x00", " ").rstrip())
    if spec:
        return spec

    if airline == "WN" and label == "37":
        return translate_southwest(msg) or result("encoded", "Southwest airline data message (encoded)")
    if airline == "OO" and text.startswith("P,"):
        r = translate_skywest(msg)
        if r:
            return r
    if airline == "F9" and label in ("21", "22"):
        r = translate_frontier(msg)
        if r:
            return r
    if airline == "WN" and label == "22":
        # The OUT/OFF/ON/IN events in clear, the same layout as label 37's enciphered OUT:
        # OFF02 / KDEN,KPHL,0210,28.6 - route, time, fuel in thousands of pounds.
        m = re.match(r"(OUT|OFF|ON|IN)\d\d\s+(" + ICAO_AP + "),(" + ICAO_AP + r"),(\d{4}),(\d+\.\d)", text)
        if m and int(m[4][:2]) < 24:
            names = {"OUT": "Left the gate", "OFF": "Took off", "ON": "Landed", "IN": "Arrived at the gate"}
            return result("flight", f"{names[m[1]]} at {m[4][:2]}:{m[4][2:]} UTC",
                          [f"Flight {m[2]} \u2192 {m[3]}", f"Fuel on board {float(m[5]) * 1000:,.0f} lb"])
    if airline == "F9" and label == "4C":
        # .N337FR,FFT4186,KDEN,KDTW,RT1138,LT0156,0156,0143, - the flight, its route and four
        # times whose names (RT, LT) Frontier does not spell out; shown as sent.
        m = re.match(r"\.(N\w+),(FFT\d+),(" + ICAO_AP + "),(" + ICAO_AP + r"),RT(\d{4})?,LT(\d{4})?,(\d{4})?,(\d{4})?,", text)
        if m:
            times = [f"{k} {v[:2]}:{v[2:]}" for k, v in (("RT", m[5]), ("LT", m[6]), ("", m[7]), ("", m[8])) if v]
            return result("flight", f"Departure times for {m[2]}, {m[3]} \u2192 {m[4]}", [" \u00b7 ".join(times).replace("  ", " "), f"Aircraft {m[1]}"])
    if airline == "BA" and label == "10" and text.startswith("INI"):
        # INI0302KDENEGLL0821BENDM      CROYY  WHIRZ  --- flight plan initialisation: route, time, first fixes
        m = re.match(r"INI\d{4}(" + ICAO_AP + ")(" + ICAO_AP + r")(\d{4})((?: *[A-Z0-9]{3,5})+)", text)
        if m:
            fixes = m[4].split()
            return result("flight", f"Flight plan loaded: {m[1]} \u2192 {m[2]}" + (f" via {', '.join(fixes)}" if fixes else ""),
                          [f"Departure {m[3][:2]}:{m[3][2:]} UTC"])
    if airline == "AS" and label == "80":
        m = re.match(r"3V01 ACK +(\d{4})/\d\d (" + ICAO_AP + ")/(" + ICAO_AP + r") \.(N\w+)\s+(\d+)", text)
        if m:
            return result("link", f"Crew acknowledged dispatch message {m[5]}", [f"Flight {m[2]} \u2192 {m[3]}"])
    if airline == "KL" and label == "20":
        m = re.match(r"RST(\d\d)[A-Z](\d\d)(\d\d)(\d\d)\d\d(KLM\d+) +(" + ICAO_AP + ")(" + ICAO_AP + ")", text)
        if m:
            return result("data", f"KLM RST report {m[1]} for {m[5]}, {m[6]} \u2192 {m[7]}", [f"At {m[3]}:{m[4]} UTC on the {int(m[2])}th"])
    if label == "14" and text.startswith("(2"):
        # Business aviation: (2AAAA N40563W102589 <free text to the handling agent> (Z
        m = re.match(r"\(2[A-Z/]{3,4}N(\d{5})W(\d{6})(.*?)\(Z", text, re.S)
        if m:
            lat, lon = int(m[1]) / 1000, -int(m[2]) / 1000
            words = re.sub(r"\s+", " ", m[3]).strip()
            return result("crew", f"Message to ground handling: \u201c{words}\u201d" if words else "Message to ground handling",
                          [latlon(lat, lon)], position={"lat": lat, "lon": lon, "src": "Label 14"})
        if re.fullmatch(r"\(2/[A-Z]{3}", text.strip()):
            return result("link", f"Datalink service check ({text.strip()[3:]})")
    if label == "83":
        m = re.match(r"\d{3}PR\d\d(\d{6})[NS]\d{4}\.\d[EW]\d{5}\.\d(\d{5})", text)
        if m:
            return result("position", f"Position report at {hhmmss(m.group(1))}, {feet(m.group(2))}", [pos_detail(msg)])
    if label == "16":
        m = re.match(r"(\d{6}),(\d{4,5}),", text)
        if m and msg.get("position"):
            return result("position", f"Position report at {hhmmss(m.group(1))}, {feet(m.group(2))}", [pos_detail(msg)])
    if label == "33" and airline == "G4":
        m = re.search(r"(\d{6}),[NS] ?[\d.]+,[EW] ?[\d.]+,(\d+), *\d+,(" + ICAO_AP + "),(" + ICAO_AP + ")", text)
        if m:
            return result("position", f"Position report at {hhmmss(m.group(1))}, {feet(m.group(2))}",
                          [pos_detail(msg), f"Flight {m.group(3)} → {m.group(4)}"])
    bizjet = label == "44" or (airline in ("XA", "GS", "ZD", "OO") and label in ("17", "41", "42", "48", "88"))
    if bizjet:
        r = translate_label44(msg)
        if r:
            return r
    if label == "80":
        r = translate_label80(msg)
        if r:
            return r
    other = translate_position_formats(label, text, airline)
    if other:
        return other
    if text.startswith("AGFSR "):
        # Air Canada's position report. Fields are slash-separated and unset ones are dashes
        # or blanks ("---", "M3 ", "------"), so each is taken only when it is there.
        f = [x.strip() for x in text.split("/")]
        if len(f) > 6 and re.fullmatch(r"\w{6}", f[3]) and re.fullmatch(r"\d{4}Z", f[4]):
            level = f"FL{int(f[7])}" if len(f) > 7 and f[7].isdigit() else None
            temp = re.fullmatch(r"([MP])(\d{1,2})", f[11]) if len(f) > 11 else None
            wind = re.fullmatch(r"(\d{3})(\d{3})", f[12]) if len(f) > 12 else None
            # Position in degrees and decimal minutes: 1.2 km from ADS-B at the median over 170.
            p = re.fullmatch(r"(\d\d)(\d\d\.\d)([NS])(\d{3})(\d\d\.\d)([EW])", f[6])
            where = None
            if p:
                where = {"lat": (int(p[1]) + float(p[2]) / 60) * (-1 if p[3] == "S" else 1),
                         "lon": (int(p[4]) + float(p[5]) / 60) * (-1 if p[6] == "W" else 1), "src": "Air Canada AGFSR"}
            return result("position", f"Position report at {hhmmss(f[4][:4])}" + (f", {level}" if level else ""),
                          [f"Flight {f[3][:3]} \u2192 {f[3][3:]}", latlon(where["lat"], where["lon"]) if where else pos_detail(msg),
                           f"Outside air {int(temp[2]) * (-1 if temp[1] == 'M' else 1)}\u00b0C" if temp else None,
                           f"Wind {wind[1]}\u00b0 at {int(wind[2])} kt" if wind else None], position=where)
    if label == "4A":
        r = translate_label4a(msg)
        if r:
            return r
    # Delta free-text labels: "141530 KPDX KATL6" header, then the message
    m = re.match(r"(\d{6}) (" + ICAO_AP + ") (" + ICAO_AP + r")\d?\s*(.*)", text, re.S) if airline in ("DL", "NW") else None
    if m:
        body = [l for l in re.split(r"[\r\n]+", m.group(4))
                if l.strip() and not l.strip().startswith("/")]
        report = translate_waypoint_report(body[0].strip(), m.group(2), m.group(3)) if body else None
        if report:
            return report
        if label == "48":
            report = translate_connection_request(text, m.group(2), m.group(3))
            if report:
                return report
        # digit_ratio keeps numeric report lines - winds, positions - out of the crew bucket.
        words = [l for l in body
                 if re.search(r"[A-Z]{2,}", l) and not re.search(r"\[\s*\]", l) and len(l.strip()) > 1
                 and digit_ratio(l) < 0.5]
        if words:
            return result("crew", f"Crew message: “{reflow(words)}”", [f"Flight {m.group(2)} → {m.group(3)}"])
        # The six leading digits are the flight's day and hour plus the label, not a clock time.
        if msg.get("position"):
            return result("position", f"Position report, {m.group(2)} → {m.group(3)}", [pos_detail(msg)])
        return result("flight", f"Flight message {m.group(2)} → {m.group(3)}")
    m = re.match(r"WXR\d\d\s+((?:" + ICAO_AP + r",?)+)", text)
    if m:
        airports = ", ".join(re.findall(ICAO_AP, m.group(1)))
        return result("request", f"Crew requested weather for {airports}")
    m = re.match(r"(?:LDR\d\d,)?\d+,[A-Z],[\d ]{2},(" + ICAO_AP + "),(" + ICAO_AP + r"),(\d{1,2}[LRC]?)[/,]", text)
    # Also origin, destination, landing airport and runway further into the line, ICAO or
    # IATA ("...,KLAS,KMSP,KMSP,12R/" from Sun Country, "...,RFD,LAX,LAX,06R/").
    m = m or re.search(r"\d+,C,.*?,([A-Z]{3,4}),([A-Z]{3,4}),\2,(\d\d[LRC]?)/", text)
    # SkyWest: "Q,H,<time>,...,KBIL,KDEN,4976,KDEN,59965,4200,35L,6,35R,6" - route, then the
    # landing airport and its runways.
    m = m or re.match(r"Q,H,[^,]*,[^,]*,[^,]*,[^,]*,(" + ICAO_AP + "),(" + ICAO_AP + r"),[^,]*,\2,[^,]*,[^,]*,(\d\d[LRC]?)", text)
    if m:
        return result("flight", f"Runway data for {m.group(2)} runway {m.group(3)}", [f"Flight {m.group(1)} → {m.group(2)}"])
    if label == "10" and text.startswith("/N"):
        m = re.search(r"/(" + ICAO_AP + r")/(\d{4})/", text)
        return result("position", "Position and progress report" + (f", destination {m.group(1)} ETA {hhmmss(m.group(2))}" if m else ""),
                      [pos_detail(msg)])

    for parser in (translate_ups_pos, translate_fedex_pos, translate_t8_report):
        r = parser(msg)
        if r:
            return r
    wx = translate_weather(msg)
    if wx:
        return wx
    report = translate_monitoring(msg)
    if report:
        return report

    if sub == "CF" or re.match(r"(?:#CFB)?(?:WRN/|FLR/|FAULT)", text):
        # Airbus CFDS: FLR/FR 260930 1414 00 22 66 34 06 AFS:FAC1/RT ACTR 10CC  and
        #              WRN/WN 261101 0015 00 31 00 00 06 RECORDER SYS FAULT
        # date YYMMDD, time HHMM, then the ATA chapter, section and subject the fault is
        # filed under, and the fault or warning text up to the line's end.
        m = re.search(r"(FLR|WRN)/(?:FR|WN)(\d{6})(\d{4})\d\d(\d\d)(\d\d)(\d\d)\d\d([^\r\n]*)", text)
        if m and int(m[3][:2]) < 24 and int(m[3][2:]) < 60:
            what = re.sub(r"\s+", " ", m[7]).strip()
            ata = m[4] + (f"-{m[5]}" if m[5] != "00" else "") + (f"-{m[6]}" if m[6] != "00" else "")
            kind, when = ("Fault report", "logged") if m[1] == "FLR" else ("Cockpit warning", "at")
            return result("maintenance", f"{kind}: {what}" if what else kind,
                          [f"{when.capitalize()} {m[3][:2]}:{m[3][2:]} UTC", f"ATA chapter {ata}", "Central fault display system"])
        m = re.search(r"/([A-Z][A-Z0-9 ]{5,})$", text)
        if m:
            return result("maintenance", f"Maintenance alert: {m.group(1).strip()}", ["Central fault display system"])
        return result("maintenance", "Maintenance fault data", ["Central fault display system"])

    lines = free_text_lines(text)
    route = route_in(text)
    if lines and label not in ("H1",):
        return result("crew", f"Crew / dispatch message: “{reflow(lines)}”",
                      [f"Flight {route[0]} → {route[1]}" if route else None])

    if bizjet:
        report = translate_bizjet(msg)
        if report:
            return report
    if label != "H1" and looks_encoded(text):
        return result("encoded", "Airline data message (encoded)", [f"Label {label}"])

    if label == "H1" or sub in ("DF", "T1"):
        details = [f"Flight {route[0]} → {route[1]}" if route else None]
        if msg.get("position"):
            details.append(f"Includes position {pos_detail(msg)}")
        return result("data", "Engine/aircraft condition monitoring data (automated)", details, generic=True)

    if msg.get("position"):
        return result("position", "Position report", [pos_detail(msg)])
    if digit_ratio(text) > 0.5:
        return result("data", f"Airline data report (label {label})",
                      [f"Flight {route[0]} → {route[1]}" if route else None], generic=True)
    return result("other", f"Airline-defined message (label {label})",
                  [f"Flight {route[0]} → {route[1]}" if route else None], generic=True)


# ------------------------------------------------- structured data for the map

def _obs_time(hhmm, ref_ts):
    """Epoch seconds for an HHMM (UTC) sample time on the day of the message (handles midnight rollover)."""
    import datetime as dt
    ref = dt.datetime.fromtimestamp(ref_ts, dt.timezone.utc)
    t = ref.replace(hour=int(hhmm[:2]) % 24, minute=int(hhmm[2:4]) % 60, second=0, microsecond=0)
    delta = (t - ref).total_seconds()
    if delta > 43200:
        t -= dt.timedelta(days=1)
    elif delta < -43200:
        t += dt.timedelta(days=1)
    return t.timestamp()


def observations(msg):
    """Aircraft weather observations in a message: [{ts, lat, lon, alt, temp, wdir, wspd}] (may be empty)."""
    text, ts = msg.get("text") or "", msg.get("ts") or 0
    out = []
    found = weather_samples(text) if msg.get("kind") in ("acars", None) else None
    if found:
        for s in found[2]:
            if -90 <= s["lat"] <= 90 and -180 <= s["lon"] <= 180 and s["alt"] > 0:
                out.append({"ts": _obs_time(s["time"], ts) if s["time"] else ts, "lat": round(s["lat"], 4), "lon": round(s["lon"], 4),
                            "alt": s["alt"], "temp": s["temp"], "wdir": s["wdir"], "wspd": s["wspd"]})
        return out
    # Flight-computer position report: temperature and wind at the reported flight level
    m = re.search(r"POSN([NS]?)(\d{2})(\d{2})(\d)([EW])(\d{3})(\d{2})(\d),[^,]*,(\d{6}),(\d{2,3}),[^,]*,(?:\d{6})?,[^,]*,([MP]\d{1,2}),(\d{3})(\d{1,3})", text)
    if m:
        lat = (int(m[2]) + (int(m[3]) + int(m[4]) / 10) / 60) * (-1 if m[1] == "S" else 1)
        lon = (int(m[6]) + (int(m[7]) + int(m[8]) / 10) / 60) * (-1 if m[5] == "W" else 1)
        out.append({"ts": _obs_time(m[9][:4], ts), "lat": round(lat, 4), "lon": round(lon, 4), "alt": int(m[10]) * 100,
                    "temp": int(m[11][1:]) * (-1 if m[11][0] == "M" else 1), "wdir": int(m[12]), "wspd": int(m[13])})
        return out
    # Report 239's snapshot: position 1.3 km from ADS-B, and a wind that shrinks the spread of
    # cruise ground speeds from 38 kt to 7 (see report239). Taken at the time it was sent.
    v = report239_values(re.sub(r"[\r\n]", "", text)) if "239N" in text else None
    if v and v["level"] > 0:
        return [{"ts": ts, "lat": round(v["lat"], 4), "lon": round(v["lon"], 4), "alt": v["level"] * 100,
                 "temp": v["sat"], "wdir": v["wdir"], "wspd": v["wspd"]}]
    # Label 4T AGFSR: 4034.0N10232.1W/370/…/M48/243054
    m = re.search(r"AGFSR \w+/\d\d/\d\d/\w{6}/(\d{4})Z/\d+/(\d\d)(\d\d\.\d)([NS])(\d{3})(\d\d\.\d)([EW])/(\d{3})/[^/]*/\d*/\d*/([MP]\d\d)/(\d{3})(\d{3})", text)
    if m:
        lat = (int(m[2]) + float(m[3]) / 60) * (-1 if m[4] == "S" else 1)
        lon = (int(m[5]) + float(m[6]) / 60) * (-1 if m[7] == "W" else 1)
        out.append({"ts": _obs_time(m[1], ts), "lat": round(lat, 4), "lon": round(lon, 4), "alt": int(m[8]) * 100,
                    "temp": int(m[9][1:]) * (-1 if m[9][0] == "M" else 1), "wdir": int(m[10]), "wspd": int(m[11])})
    return out


def parse_squitter(text):
    """Ground station squitter (label SQ), e.g. 02XADENKDEN53951N10440WV136975/ARINC."""
    m = re.match(r"0(\d)X([AS])([A-Z]{3})([A-Z]{4})(\d)(\d{2})(\d{2})([NS])(\d{3})(\d{2})([EW])V?(\d{6})?", text or "")
    if not m:
        return None
    lat = (int(m[6]) + int(m[7]) / 60) * (-1 if m[8] == "S" else 1)
    lon = (int(m[9]) + int(m[10]) / 60) * (-1 if m[11] == "W" else 1)
    return {"id": f"{m[4]}{m[5]}", "network": {"A": "ARINC", "S": "SITA"}[m[2]], "iata": m[3], "icao": m[4],
            "lat": round(lat, 4), "lon": round(lon, 4), "vdl_freq": int(m[12]) / 1000 if m[12] else None}
