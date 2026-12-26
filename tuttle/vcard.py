"""Reading contacts from vCard files (.vcf), versions 2.1, 3.0 and 4.0."""

import codecs
import quopri
import re
from typing import Any, Dict, Iterator, List, NamedTuple

import vobject

_UNMARKED = 101  # after every vCard 4.0 preference, which runs from 1 to 100

# The parameters of a line, which say how its value is written.
_QUOTED_PRINTABLE = re.compile(rb";(ENCODING=)?QUOTED-PRINTABLE(?=;|$)", re.IGNORECASE)
_BINARY = re.compile(rb";(ENCODING=)?(B|BASE64)(?=;|$)", re.IGNORECASE)
_CHARSET = re.compile(rb';CHARSET="?([\w-]+)"?', re.IGNORECASE)

# A quoted-printable value goes on in the next line where a line ends with "=".
_SOFT_BREAK = re.compile(rb"^([^:\n]*QUOTED-PRINTABLE[^:\n]*:(?:[^\n]*=\n)+)", re.IGNORECASE | re.MULTILINE)


class VCardFile(NamedTuple):
    """What could be read from a vCard file."""

    contacts: List[Dict[str, Any]]  # shaped for contacts.save
    is_complete: bool  # False if a line was left out because it is damaged


def read_vcard(content: bytes) -> VCardFile:
    """Read the contacts in a vCard file."""
    lines = list(_lines(content))
    readable = [line for line in lines if _is_readable(line)]
    cards = vobject.readComponents("\n".join(readable))
    contacts = [_contact(card) for card in cards if card.name == "VCARD" and not _is_group(card)]
    return VCardFile(contacts, is_complete=len(readable) == len(lines))


def _lines(content: bytes) -> Iterator[str]:
    """Yield the lines of a file as text, except for pictures and other binary data."""
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        content = content.decode("utf-16", errors="replace").encode()
    content = re.sub(rb"\r\n?", b"\n", content.removeprefix(codecs.BOM_UTF8))
    content = _SOFT_BREAK.sub(lambda broken: broken[0].replace(b"=\n", b""), content)
    content = re.sub(rb"\n[ \t]", b"", content)  # a line that starts with a space continues the previous one
    for line in content.split(b"\n"):
        parameters, colon, value = line.partition(b":")
        if line.strip() and not _BINARY.search(parameters):
            yield _decode(parameters, colon + value)


def _decode(parameters: bytes, value: bytes) -> str:
    """Decode a line that is in the charset it declares, or else Unicode.

    vCard 2.1 lines may be neither; Windows-1252 is what most programs wrote then.
    """
    if _QUOTED_PRINTABLE.search(parameters):
        parameters = _QUOTED_PRINTABLE.sub(b"", parameters)
        value = re.sub(rb"\r\n?|\n", rb"\\n", quopri.decodestring(value))
    declared = _CHARSET.search(parameters)
    line = _CHARSET.sub(b"", parameters) + value
    for charset in ([declared[1].decode()] if declared else []) + ["utf-8"]:
        try:
            return line.decode(charset)
        except LookupError, UnicodeError:  # unknown, or not the one the line is in
            continue
    return line.decode("cp1252", errors="replace")


def _is_readable(line: str) -> bool:
    """Tell whether a line has the form that vCard asks for."""
    try:
        vobject.base.parseLine(line)
    except vobject.base.ParseError:
        return False
    return True


def _is_group(card) -> bool:
    """Tell whether a card is a list of contacts, which address books export along with them."""
    kinds = card.contents.get("kind", []) + card.contents.get("x-addressbookserver-kind", [])
    return any(kind.value.strip().lower() == "group" for kind in kinds)


def _contact(card) -> Dict[str, Any]:
    """Map one vCard to a contact."""
    companies = [_text(line.value[0]) for line in _by_preference(card, "org")]
    company = next(filter(None, companies), "")
    first_name = last_name = ""
    if "n" in card.contents:
        first_name = _text(card.n.value.given, separator=" ")
        last_name = _text(card.n.value.family, separator=" ")
    if not first_name and not last_name and "fn" in card.contents:
        # Where the first name ends is unknown. The card of a company repeats the company here.
        full_name = _text(card.fn.value)
        first_name = "" if full_name == company else full_name

    emails = [_text(line.value) for line in _by_preference(card, "email")]
    addresses = [_address(line.value) for line in _by_preference(card, "adr")]
    return {
        "first_name": first_name,
        "last_name": last_name,
        "company": company,
        "email": next(filter(None, emails), ""),
        "address": next((a for a in addresses if any(a.values())), _address(vobject.vcard.Address())),
    }


def _address(value) -> Dict[str, str]:
    """Map a vCard address, which has no separate house number but a state or region."""
    city_and_region = dict.fromkeys(map(_text, (value.city, value.region)))  # once if both are the same: Berlin
    return {
        "street": ", ".join(filter(None, map(_text, (value.street, value.extended, value.box)))),
        "number": "",
        "city": ", ".join(filter(None, city_and_region)),
        "postal_code": _text(value.code),
        "country": _text(value.country),
    }


def _by_preference(card, name: str) -> list:
    """Return the card's lines called *name*, the preferred ones first, else in file order."""
    return sorted(card.contents.get(name, []), key=_preference)


def _preference(line) -> int:
    """Rank a line by its preference mark: PREF=1 in vCard 4.0, the type "pref" before that."""
    rank = "".join(line.params.get("PREF", []))
    if rank.isdigit():
        return int(rank)
    types = [*line.params.get("TYPE", []), *line.singletonparams]
    return 1 if "pref" in map(str.lower, types) else _UNMARKED


def _text(value, separator: str = ", ") -> str:
    """Return a value as a single line, joining its parts and lines."""
    parts = value if isinstance(value, list) else [value]
    lines = [line.strip() for part in parts for line in part.splitlines()]
    return separator.join(filter(None, lines))
