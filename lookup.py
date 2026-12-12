"""Phone number lookup: offline details (phonenumbers) + online spam reports."""

import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import phonenumbers
from phonenumbers import carrier, geocoder, timezone, PhoneNumberType

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
TIMEOUT = 10

LINE_TYPES = {
    PhoneNumberType.FIXED_LINE: "Landline",
    PhoneNumberType.MOBILE: "Mobile",
    PhoneNumberType.FIXED_LINE_OR_MOBILE: "Landline or mobile",
    PhoneNumberType.TOLL_FREE: "Toll-free",
    PhoneNumberType.PREMIUM_RATE: "Premium rate (expensive!)",
    PhoneNumberType.SHARED_COST: "Shared cost",
    PhoneNumberType.VOIP: "VoIP (internet phone)",
    PhoneNumberType.PERSONAL_NUMBER: "Personal number",
    PhoneNumberType.PAGER: "Pager",
    PhoneNumberType.UAN: "Company number (UAN)",
    PhoneNumberType.VOICEMAIL: "Voicemail",
    PhoneNumberType.UNKNOWN: "Unknown",
}


def default_region():
    """Guess the home country from the Mac's region setting (e.g. en_US@rg=plzzzz -> PL)."""
    env = os.environ.get("CALLER_REGION")
    if env:
        return env.upper()
    try:
        loc = subprocess.run(
            ["defaults", "read", "-g", "AppleLocale"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except Exception:
        loc = ""
    m = re.search(r"rg=([a-z]{2})", loc, re.I)
    if m:
        return m.group(1).upper()
    m = re.search(r"_([A-Z]{2})", loc)
    return m.group(1) if m else "US"


def is_hidden(raw):
    """True when the caller withheld their number (no digits to look up)."""
    if not raw:
        return True
    return not re.search(r"\d{3,}", raw)


def offline_info(raw, region):
    """Everything we can tell from the number itself, no internet needed."""
    try:
        num = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException as e:
        return {"input": raw, "error": f"Not a phone number ({e})"}

    region_code = phonenumbers.region_code_for_number(num) or phonenumbers.region_code_for_country_code(num.country_code)
    country = geocoder.country_name_for_number(num, "en") or (
        geocoder._region_display_name(region_code, "en") if region_code else "")
    place = geocoder.description_for_number(num, "en")
    info = {
        "input": raw,
        "e164": phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164),
        "international": phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.INTERNATIONAL),
        "national": phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.NATIONAL),
        "valid": phonenumbers.is_valid_number(num),
        "country": country or region_code or "Unknown",
        "country_code": region_code,
        # description_for_number returns the country name when it has no city
        "city_or_region": place if place and place != country else None,
        "carrier": carrier.name_for_number(num, "en") or None,
        "line_type": LINE_TYPES.get(phonenumbers.number_type(num), "Unknown"),
        "timezones": [t for t in timezone.time_zones_for_number(num) if t != "Etc/Unknown"],
        "foreign": region_code is not None and region_code != region,
    }
    return info


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", errors="replace")


def tellows(e164):
    """Tellows community score: 1-3 trustworthy, 4-6 neutral, 7-9 suspicious/dangerous."""
    digits = "00" + e164.lstrip("+")
    url = f"https://www.tellows.pl/num/{digits}"
    out = {"source": "tellows", "url": url}
    try:
        html = _get(url)
    except Exception as e:
        out["error"] = f"couldn't check ({e.__class__.__name__})"
        return out
    m = re.search(r"/images/score/s(\d)\.jpg", html)
    if not m:
        out["error"] = "page layout changed, open the link"
        return out
    score = int(m.group(1))
    out["score"] = score
    out["verdict"] = (
        "Trustworthy" if score <= 3 else
        "Neutral / not enough info" if score <= 6 else
        "Suspicious" if score == 7 else
        "Dangerous / likely spam or scam"
    )
    m = re.search(r"#complaint_list\">[^<]*<span>(\d+)</span>", html)
    out["ratings"] = int(m.group(1)) if m else 0
    return out


def shouldianswer(info):
    """ShouldIAnswer community reviews (US/Canada numbers only)."""
    if not info["e164"].startswith("+1"):
        return None
    national = info["e164"][2:]
    url = f"https://www.shouldianswer.com/phone-number/{national}"
    out = {"source": "shouldianswer", "url": url}
    try:
        html = _get(url)
    except Exception as e:
        out["error"] = f"couldn't check ({e.__class__.__name__})"
        return out
    m = re.search(r'name="description" content="([^"]*)', html)
    desc = m.group(1) if m else ""
    m = re.search(r"more than (\d+) user reviews", desc)
    out["reviews"] = int(m.group(1)) if m else 0
    m = re.search(r"mostly rated as ([^.]+)", desc)
    out["verdict"] = m.group(1).strip() if m else "no ratings yet"
    return out


def ipqualityscore(e164):
    """Optional fraud check. Set IPQS_KEY to a free ipqualityscore.com API key."""
    key = os.environ.get("IPQS_KEY")
    if not key:
        return None
    url = f"https://ipqualityscore.com/api/json/phone/{key}/{urllib.parse.quote(e164)}"
    out = {"source": "ipqualityscore"}
    try:
        data = json.loads(_get(url))
    except Exception as e:
        out["error"] = f"couldn't check ({e.__class__.__name__})"
        return out
    if not data.get("success"):
        out["error"] = data.get("message", "request failed")
        return out
    out.update({
        "fraud_score": data.get("fraud_score"),
        "recent_abuse": data.get("recent_abuse"),
        "spammer": data.get("spammer"),
        "voip": data.get("VOIP"),
        "prepaid": data.get("prepaid"),
        "active": data.get("active"),
        "carrier": data.get("carrier"),
        "line_type": data.get("line_type"),
    })
    return out


def search_links(info):
    q = urllib.parse.quote(f'"{info["e164"]}" OR "{info["national"]}"')
    return {
        "Google": f"https://www.google.com/search?q={q}",
        "Tellows": f"https://www.tellows.pl/num/00{info['e164'].lstrip('+')}",
    }


def lookup(raw, region=None, online=True):
    region = region or default_region()
    info = offline_info(raw, region)
    if "error" in info or not online:
        return info
    checks = [lambda: tellows(info["e164"]), lambda: shouldianswer(info), lambda: ipqualityscore(info["e164"])]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda f: f(), checks))
    info["reports"] = [r for r in results if r]
    info["links"] = search_links(info)
    return info


def risk_summary(info):
    """One short line for the popup, e.g. 'Tellows 8/9: Dangerous (12 ratings)'."""
    parts = []
    for r in info.get("reports", []):
        if "error" in r:
            continue
        if r["source"] == "tellows" and r["ratings"]:
            parts.append(f"Tellows {r['score']}/9: {r['verdict']} ({r['ratings']} ratings)")
        elif r["source"] == "shouldianswer" and r["reviews"]:
            parts.append(f"{r['reviews']} reviews: {r['verdict']}")
        elif r["source"] == "ipqualityscore" and r.get("fraud_score") is not None:
            parts.append(f"Fraud score {r['fraud_score']}/100")
    return " · ".join(parts) or "No online reports found"
