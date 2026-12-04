"""Monthly customs statistics. Unit values in EUR/t are not spot assessments."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import product
from urllib.parse import quote
import csv
import io
import re


SOURCE = "eurostat_comext"
DATASET = "DS-045409"
API = "https://ec.europa.eu/eurostat/api/comext/dissemination/sdmx/2.1/data/"
REPORTERS = ("ES", "FR", "GR", "IT")
PARTNERS = ("WORLD", "LB")
FLOWS = ("1", "2")
INDICATORS = ("VALUE_IN_EUROS", "QUANTITY_IN_100KG")
PRODUCT = "27101245"
TERMS = "https://ec.europa.eu/eurostat/help/copyright-notice"
# Geography is customs reporter/partner, not port of loading or product origin.
URL = (API + DATASET + "/" + quote(".".join((
    "M", "+".join(REPORTERS), "+".join(PARTNERS), PRODUCT,
    "+".join(FLOWS), "+".join(INDICATORS))), safe=".+")
    + "?startPeriod=2023-01&format=SDMX-CSV")


def finite_nonnegative(raw):
    if raw in (None, ""):
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("Comext cell is not numeric") from exc
    if not value.is_finite() or value < 0:
        raise ValueError("Comext cell is negative or nonfinite")
    return value


def month_axis(start, end):
    year, month = map(int, start.split("-"))
    while (period := f"{year:04d}-{month:02d}") <= end:
        yield period
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def parse(raw, *, retrieved_at):
    """Pair value and net mass from the same response. Keep gaps and flags."""
    records = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    schema = {"DATAFLOW", "LAST UPDATE", "freq", "reporter", "partner",
              "product", "flow", "indicators", "TIME_PERIOD", "OBS_VALUE"}
    if not schema.issubset(records.fieldnames or ()) or len(set(records.fieldnames)) != len(records.fieldnames):
        raise ValueError("Unexpected Comext SDMX CSV schema")
    values = defaultdict(dict)
    updates = set()
    statuses = set(records.fieldnames) - schema
    # If Eurostat adds fields, retain them as attributes and flag for review.
    for row in records:
        period = row["TIME_PERIOD"]
        if not isinstance(period, str) or not re.fullmatch(r"\d{4}-\d{2}", period):
            raise ValueError("Expected a monthly Comext period")
        date.fromisoformat(period + "-01")
        reporter, partner, flow = row["reporter"], row["partner"], row["flow"]
        if (not row["DATAFLOW"].startswith("ESTAT:DS-045409(") or
                row["freq"] != "M" or row["product"] != PRODUCT or
                reporter not in REPORTERS or partner not in PARTNERS or
                flow not in FLOWS or row["indicators"] not in INDICATORS or
                period < "2023-01" or period >= retrieved_at[:7]):
            raise ValueError("Unexpected Comext series or unclosed month")
        key = reporter, partner, flow, period
        indicator = row["indicators"]
        cell = finite_nonnegative(row["OBS_VALUE"])
        flags = {name: row[name] for name in sorted(statuses) if row[name]}
        if indicator in values[key]:
            raise ValueError("Duplicate Comext cell within one response")
        values[key][indicator] = cell, flags
        if row["LAST UPDATE"]:
            updates.add(row["LAST UPDATE"])
    if not values:
        raise ValueError("No Comext rows returned")
    latest = max(k[3] for k in values)
    observations = []
    for reporter, partner, flow, period in product(REPORTERS, PARTNERS, FLOWS, month_axis("2023-01", latest)):
        group = values.get((reporter, partner, flow, period), {})
        (euros, value_flags), (mass, mass_flags) = [group.get(i, (None, {})) for i in INDICATORS]
        status = ("missing" if euros is None or mass is None else
                  "zero_value_or_mass" if not euros or not mass else
                  "provider_attribute_review" if value_flags or mass_flags else "ok")
        observations.append({
            "reporter": reporter, "partner": partner, "flow": flow, "period": period,
            "cn8": PRODUCT, "value_eur": str(euros) if euros is not None else None,
            "net_mass_100kg": str(mass) if mass is not None else None,
            "eur_per_tonne": str(10 * euros / mass) if status == "ok" else None,
            "status": status, "value_attributes": value_flags, "mass_attributes": mass_flags,
        })
    return observations, sorted(updates)


def coverage(rows):
    result = {}
    for reporter, partner, flow in product(REPORTERS, PARTNERS, FLOWS):
        group = [row for row in rows if (row["reporter"], row["partner"], row["flow"]) == (reporter, partner, flow)]
        good = [row for row in group if row["status"] == "ok"]
        result["/".join((reporter, partner, flow))] = {
            "first": good[0]["period"] if good else None,
            "last": good[-1]["period"] if good else None,
            "quality": dict(Counter(row["status"] for row in group))}
    return result
