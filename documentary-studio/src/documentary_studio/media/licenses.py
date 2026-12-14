"""License normalisation and risk classification (spec §8, §19).

Risk levels:
* green — reuse allowed for commercial video (e.g. monetised YouTube) with editing; attribution may still be required.
* amber — usable, but with conditions the user must read and acknowledge (share-alike, NASA usage guidelines,
  identifiable people/trademarks, attribution wording).
* red — must not be approved: non-commercial or no-derivatives terms, or the license could not be determined.

Rule: an asset whose license is unknown is RED. Freely viewable does not mean free to reuse.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

Risk = Literal["green", "amber", "red"]


class LicenseInfo(BaseModel):
    code: str
    name: str
    url: str | None = None
    commercial_ok: bool | None = None
    modifications_ok: bool | None = None
    attribution_required: bool = True
    share_alike: bool = False
    risk: Risk = "red"
    notes: str = ""


_KNOWN: dict[str, LicenseInfo] = {
    "pexels": LicenseInfo(
        code="pexels",
        name="Pexels License",
        url="https://www.pexels.com/license/",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=False,
        risk="green",
        notes="Free to use and modify. Not allowed: selling unaltered copies, implying endorsement by people "
        "shown, or using identifiable people/brands in an offensive or misleading way.",
    ),
    "pixabay": LicenseInfo(
        code="pixabay",
        name="Pixabay Content License",
        url="https://pixabay.com/service/license-summary/",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=False,
        risk="green",
        notes="Free to use and modify. Not allowed: selling unaltered copies, misleading use of identifiable "
        "people, trademarks or brands.",
    ),
    "cc0": LicenseInfo(
        code="cc0",
        name="CC0 1.0 (Public Domain Dedication)",
        url="https://creativecommons.org/publicdomain/zero/1.0/",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=False,
        risk="green",
    ),
    "pdm": LicenseInfo(
        code="pdm",
        name="Public Domain Mark",
        url="https://creativecommons.org/publicdomain/mark/1.0/",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=False,
        risk="green",
        notes="Marked as public domain. Public-domain status can differ by country.",
    ),
    "pd": LicenseInfo(
        code="pd",
        name="Public domain",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=False,
        risk="green",
        notes="Stated to be in the public domain by the source. Status can differ by country.",
    ),
    "pd-usgov": LicenseInfo(
        code="pd-usgov",
        name="Public domain (US Government work)",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=False,
        risk="green",
        notes="Works of the US federal government are not copyrighted in the US.",
    ),
    "nasa": LicenseInfo(
        code="nasa",
        name="NASA Media Usage Guidelines",
        url="https://www.nasa.gov/nasa-brand-center/images-and-media/",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=True,
        risk="amber",
        notes="NASA material is generally not copyrighted, but: credit NASA; do not use the NASA logo/insignia or "
        "imply NASA endorsement; some items contain third-party copyrighted content or identifiable "
        "people (check the description).",
    ),
    "own": LicenseInfo(
        code="own",
        name="Own work / rights held by user",
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=False,
        risk="green",
        notes="Declared by you: you created this material or hold the rights to use it.",
    ),
    "unknown": LicenseInfo(
        code="unknown",
        name="Unknown license",
        risk="red",
        notes="No usable license information. Do not use unless you verify the rights yourself.",
    ),
}

_CC_VERSION = re.compile(r"(\d(?:\.\d)?)")


def known(code: str) -> LicenseInfo:
    return _KNOWN.get(code, _KNOWN["unknown"]).model_copy()


def from_creative_commons(text: str | None, url: str | None = None) -> LicenseInfo:
    """Normalise CC names/URLs such as 'CC BY-SA 4.0', 'cc-by-4.0', https://creativecommons.org/licenses/by/3.0/."""
    raw = f"{text or ''} {url or ''}".lower()
    if not raw.strip():
        return known("unknown")
    if "publicdomain/zero" in raw or re.search(r"\bcc0\b|cc-zero", raw):
        return known("cc0")
    if "publicdomain/mark" in raw or "public domain mark" in raw or re.search(r"\bpdm\b", raw):
        return known("pdm")
    if re.search(r"\bpd-usgov|us government|united states government|pd-nasa|pd-usgov-nasa", raw):
        return known("pd-usgov")
    if re.fullmatch(r"\s*(pd|public domain)\s*(\S*)?", raw) or raw.strip().startswith("public domain"):
        return known("pd")
    m = re.search(r"(?:cc[\s-]*|creativecommons\.org/licenses/)(by(?:[-/ ](?:nc|nd|sa))*)", raw)
    if not m:
        return known("unknown")
    parts = set(re.split(r"[-/ ]", m.group(1)))
    vm = _CC_VERSION.search(raw[m.end() : m.end() + 12])
    version = vm.group(1) if vm else ""
    label = (
        "CC " + "-".join(p.upper() for p in ["by", "nc", "nd", "sa"] if p in parts) + (f" {version}" if version else "")
    )
    code = "cc-" + "-".join(p for p in ["by", "nc", "nd", "sa"] if p in parts) + (f"-{version}" if version else "")
    lic_url = url if url and "creativecommons.org" in url else None
    if "nc" in parts or "nd" in parts:
        reason = []
        if "nc" in parts:
            reason.append("non-commercial only (not usable on a monetised channel)")
        if "nd" in parts:
            reason.append("no modifications allowed (cutting/cropping/grading counts as modifying)")
        return LicenseInfo(
            code=code,
            name=label,
            url=lic_url,
            commercial_ok="nc" not in parts,
            modifications_ok="nd" not in parts,
            attribution_required=True,
            share_alike="sa" in parts,
            risk="red",
            notes="; ".join(reason).capitalize() + ".",
        )
    if "sa" in parts:
        return LicenseInfo(
            code=code,
            name=label,
            url=lic_url,
            commercial_ok=True,
            modifications_ok=True,
            attribution_required=True,
            share_alike=True,
            risk="amber",
            notes="Attribution required. Share-alike: adaptations must be released under the same "
            "license — check whether this applies to your whole video before using.",
        )
    return LicenseInfo(
        code=code,
        name=label,
        url=lic_url,
        commercial_ok=True,
        modifications_ok=True,
        attribution_required=True,
        risk="green",
        notes="Attribution required: credit the creator, link the license and indicate changes.",
    )


def attribution_text(
    title: str, creator: str | None, provider_name: str, lic: LicenseInfo, page_url: str | None
) -> str:
    """Credit line for the video description/end credits (TASL: title, author, source, license)."""
    who = creator or "Unknown author"
    if lic.code == "nasa":
        return f"“{title}” — {who if creator else 'NASA'} / NASA. Source: {page_url or provider_name}"
    if not lic.attribution_required:
        return f"“{title}” by {who} via {provider_name}" + (f" ({page_url})" if page_url else "")
    lic_part = lic.name + (f" ({lic.url})" if lic.url else "")
    return f"“{title}” by {who}, {provider_name}" + (f" ({page_url})" if page_url else "") + f", {lic_part}"
