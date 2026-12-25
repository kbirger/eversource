"""Parse the public electric delivery rates page. No network access."""

import re
from datetime import date, datetime
from decimal import Decimal

from bs4 import BeautifulSoup, Tag

from .exceptions import ParseError
from .models import DeliveryComponent, DeliverySchedule

_DATES = re.compile(r"effective (\w+ \d{1,2}, \d{4})\s*[-–]\s*(\w+ \d{1,2}, \d{4})")
_RATE = re.compile(r"([-–−])?\s*\$\s*(\d+(?:\.\d+)?)\s*per\s*(month|kWh)")
_PARENTHETICAL = re.compile(r"\(([^)]*)\)")


def _text(element: Tag) -> str:
    """Element text with all space runs, also non-breaking ones, collapsed."""
    return " ".join(element.get_text(" ").split())


def _date(text: str) -> date:
    try:
        return datetime.strptime(text, "%B %d, %Y").date()
    except ValueError:
        raise ParseError(f"unreadable effective date {text!r}") from None


def _component(name_cell: str, rate_cell: str) -> DeliveryComponent:
    label = " ".join(name_cell.replace("*", "").split())
    name = label.split("(")[0].strip()
    season = area = None
    for note in _PARENTHETICAL.findall(label):
        note = note.strip()
        if note.startswith("Summer"):
            season = "summer"
        elif note.startswith("Winter"):
            season = "winter"
        elif note.endswith(" only"):
            area = note.removesuffix(" only").strip()
        else:
            # A guess here could leave a charge out of the total.
            raise ParseError(f"unknown note {note!r} on component {name!r}")
    match = _RATE.fullmatch(rate_cell)
    if not match:
        raise ParseError(f"unreadable rate for component {name!r}")
    sign, number, unit = match.groups()
    rate = -Decimal(number) if sign else Decimal(number)
    return DeliveryComponent(name, rate, unit, season, area)


def _schedule(table: Tag) -> DeliverySchedule:
    heading = table.find_previous("h3")
    if heading is None:
        raise ParseError("a delivery rate table has no heading")
    rate_classes: tuple[str, ...] = ()
    effective_from = effective_to = None
    for element in heading.find_all_next(["p", "table"]):
        if element is table:
            break
        text = _text(element)
        if text.startswith("Rates:"):
            listed = "".join(text.removeprefix("Rates:").replace("*", "").split())
            rate_classes = tuple(c for c in listed.split(",") if c)
        if match := _DATES.search(text):
            effective_from, effective_to = _date(match[1]), _date(match[2])
    components = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if not cells:
            continue
        if len(cells) < 2:
            raise ParseError(f"unreadable rate row {_text(row)!r}")
        components.append(_component(_text(cells[0]), _text(cells[1])))
    return DeliverySchedule(
        _text(heading), rate_classes, effective_from, effective_to, tuple(components)
    )


def parse_delivery_schedules(html: str) -> list[DeliverySchedule]:
    """Return one schedule for each rate table on the page."""
    soup = BeautifulSoup(html, "html.parser")
    tables = [
        table
        for table in soup.find_all("table")
        if any("Delivery Component" in _text(th) for th in table.find_all("th"))
    ]
    if not tables:
        raise ParseError("no delivery rate tables found. Make sure that a town is selected")
    return [_schedule(table) for table in tables]
