"""Match-rate probe: Midttrafik skolerejsekort-rapport mod Befordringssystemet.

Kørselsteamet overtager controlling af skolerejsekort fra skolerne og skal
sammenholde Midttrafiks udtræk over udstedte kort for skoleåret 2026/27 med
Befordringssystemet. Midttrafiks rapport indeholder kun fødselsdatoen —
"010116-xxxx" — ikke de sidste fire cifre, så sammenstillingen kan ikke slå op
på CPR. Den må matche, og et match kan ramme forkert.

Derfor det her FØRST: hvor godt matcher de to kilder overhovedet, før nogen
bygger selve udtrækket. Matcher navnene dårligt, falder børn ud som "ikke
fundet", selv om de står i systemet — og netop den liste er hele pointen med
controllingen, så den må ikke forurenes.

Matchet går i tiers, faldende sikkerhed, første der rammer vinder:

    0. fuldt CPR                  (kolonnen hedder "CPR nr./fødselsdato" og
                                   kan rumme begge dele)
    1. fødselsdato + navn         reelt entydigt: to børn skulle dele både
                                   navn og fødselsdag
    2. fødselsdato + adresse      navnet afviger (mellemnavn, bindestreg)
    3. fødselsdato + skole+klasse navn OG adresse afviger

Rammer et tier flere børn, tælles rækken som FLERTYDIG frem for at gætte.

Skriver som udgangspunkt KUN tal. Ingen navne, adresser eller CPR-numre —
hverken til skærmen eller til disk. Intet skrives nogensinde til disk, og
rapportfilen åbnes skrivebeskyttet.

Med --vis-ikke-fundet listes de få rækker, der ikke kunne matches, med
fødselsdato, skole og klasse — nok til at finde rækken i regnearket og slå
barnet op i hånden. Stadig aldrig navn eller adresse.

Brug:
    export DBCONNECTIONSTRINGBEFORDRING='...'      # samme variabel som backend
    python backend/db/analyse/skolerejsekort_match_rate.py "<rapport.xlsx>"
    python backend/db/analyse/skolerejsekort_match_rate.py "<rapport.xlsx>" --vis-ikke-fundet

Kræver: openpyxl, pyodbc (begge i backend/.venv)
"""

import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime

import openpyxl
import pyodbc


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------
# Both sides ultimately derive from the CPR register, so the spellings should
# agree. They will not always: middle names get dropped, hyphens come and go,
# and case is anyone's guess. Normalising costs nothing and removes the easy
# mismatches. Danish letters are KEPT — both sources are Danish, and folding
# ae/oe/aa would merge genuinely different names.
_WS = re.compile(r"\s+")
_NOT_NAME = re.compile(r"[^a-zæøå ]")


def norm_name(value) -> str:
    if value is None:
        return ""

    text = unicodedata.normalize("NFC", str(value)).casefold()
    text = text.replace("-", " ")
    text = _NOT_NAME.sub("", text)

    return _WS.sub(" ", text).strip()


def norm_loose(value) -> str:
    """For address / school / klasse: digits and letters only, no separators.

    These are free-text on both sides and formatted differently everywhere
    ("1A" vs "1.A", "SFO - Bakkegårdsskolen" vs "Bakkegårdsskolen"), so the
    separators carry no information worth keeping.
    """

    if value is None:
        return ""

    text = unicodedata.normalize("NFC", str(value)).casefold()

    return re.sub(r"[^0-9a-zæøå]", "", text)


def cpr_digits(value) -> str:
    """The digits of a CPR cell: 6 (birthdate only) or 10 (full), else "".

    The column is called "CPR nr./fødselsdato", so it may hold either. Excel
    also likes to read a bare birthdate as a date cell, which is why datetime
    is handled before the string path.
    """

    if value is None:
        return ""

    if isinstance(value, (datetime, date)):
        return value.strftime("%d%m%y")

    digits = re.sub(r"\D", "", str(value))

    return digits if len(digits) in (6, 10) else ""


# ---------------------------------------------------------------------------
# Reading the report
# ---------------------------------------------------------------------------
# The file is a report, not a table: a title row, blank rows, and a repeated
# per-school block of [skolenavn, header row, data rows]. Rather than counting
# rows or trying to spot where a section begins, every row is tested on its
# own: a header row re-maps the columns, and anything whose CPR cell holds 6
# or 10 digits is a data row. Titles and blanks match neither and fall away.
WANTED = {
    "cpr": ("cpr nr./fødselsdato", "cpr nr", "cpr"),
    "navn": ("navn",),
    "adresse": ("adresse",),
    "klasse": ("klasse",),
    "skole": ("skole",),
}


def column_map(row) -> dict | None:
    """Column indexes from a header row, or None if this is not one."""

    headers = [norm_loose(cell) for cell in row]

    if "klasse" not in headers or not any(h.startswith("cpr") for h in headers):
        return None

    mapping = {}

    for field, candidates in WANTED.items():
        for candidate in candidates:
            target = norm_loose(candidate)

            if target in headers:
                # First match wins: "Udstedelsesform" appears twice in this
                # report, so a later duplicate must not overwrite an earlier
                # column we already resolved.
                mapping.setdefault(field, headers.index(target))
                break

    return mapping


def read_report(path: str) -> list[dict]:
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = []
    mapping = None
    skipped_no_cpr = 0

    for sheet in workbook.worksheets:
        for raw in sheet.iter_rows(values_only=True):
            header = column_map(raw)

            if header:
                mapping = header
                continue

            if not mapping:
                continue

            def cell(field):
                index = mapping.get(field)
                return raw[index] if index is not None and index < len(raw) else None

            digits = cpr_digits(cell("cpr"))

            if not digits:
                # The point of this counter is the one case that matters: a
                # real data row whose CPR cell we could not read. It must not
                # vanish silently into the same bucket as the furniture.
                #
                # So the furniture is excluded by SHAPE, not by matching its
                # text. "Hovedrapport …" and each per-school title occupy a
                # single cell; a data row fills many. Counting every non-empty
                # row instead would report one skip per school — around forty
                # here — and a genuinely unreadable row would be invisible
                # among them.
                filled = sum(1 for value in raw if value not in (None, ""))

                if filled > 1:
                    skipped_no_cpr += 1
                continue

            rows.append(
                {
                    "cpr": digits,
                    "foedselsdato": digits[:6],
                    "navn": norm_name(cell("navn")),
                    "adresse": norm_loose(cell("adresse")),
                    "klasse": norm_loose(cell("klasse")),
                    "skole": norm_loose(cell("skole")),
                    # Unnormalised, for whoever reads the rows rather than
                    # counts them. Skole og klasse bruges af
                    # --vis-ikke-fundet; navn KUN af skolerejsekort_udtraek,
                    # som skriver et regneark til Kørselsteamet. Dette
                    # script printer aldrig navnet — se modulets docstring.
                    "klasse_raw": str(cell("klasse") or "").strip(),
                    "skole_raw": str(cell("skole") or "").strip(),
                    "navn_raw": str(cell("navn") or "").strip(),
                }
            )

    workbook.close()

    return rows, skipped_no_cpr


# ---------------------------------------------------------------------------
# Reading Befordringssystemet
# ---------------------------------------------------------------------------
ELEV_QUERY = """
    SELECT
        e.cpr,
        e.adresseringsnavn,
        a.adresse_tekst,
        e.institution,
        e.bopaelsdistrikt,
        e.klassebetegnelse
    FROM [befordring].[Elev] AS e
    LEFT JOIN [befordring].[Adresse] AS a
        ON a.adresse_id = e.adresse_id
"""


def read_elever() -> list[dict]:
    conn_string = os.getenv("DBCONNECTIONSTRINGBEFORDRING")

    if not conn_string:
        sys.exit("DBCONNECTIONSTRINGBEFORDRING is not set")

    with pyodbc.connect(conn_string, timeout=60) as conn:
        cursor = conn.cursor()
        cursor.execute(ELEV_QUERY)
        rows = cursor.fetchall()

    return [
        {
            "cpr": re.sub(r"\D", "", str(row[0] or "")),
            "navn": norm_name(row[1]),
            "adresse": norm_loose(row[2]),
            # Our institution carries prefixes ("SFO - Bakkegårdsskolen"),
            # so both it and the district name are offered as a school match.
            "skoler": {norm_loose(row[3]), norm_loose(row[4])} - {""},
            "klasse": norm_loose(row[5]),
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------
TIERS = (
    ("0. fuldt CPR", "exact"),
    ("1. fødselsdato + navn", "navn"),
    ("2. fødselsdato + adresse", "adresse"),
    ("3. fødselsdato + skole + klasse", "skoleklasse"),
)


def build_indexes(elever: list[dict]) -> dict:
    index = {key: defaultdict(set) for _, key in TIERS}
    index["foedselsdag"] = defaultdict(set)

    for elev in elever:
        cpr = elev["cpr"]

        if len(cpr) != 10:
            continue

        birth = cpr[:6]
        index["exact"][cpr].add(cpr)

        # Not a match tier. It answers the one question that separates the two
        # reasons a row can fail: does ANY child in Befordringssystemet share
        # this birthdate? None at all means the child really is absent (or the
        # birthdate is wrong in Midttrafiks report). Several, yet no tier hit,
        # means navn, adresse, skole AND klasse all disagree — which would be
        # a match problem, not a finding.
        index["foedselsdag"][birth].add(cpr)

        if elev["navn"]:
            index["navn"][(birth, elev["navn"])].add(cpr)

        if elev["adresse"]:
            index["adresse"][(birth, elev["adresse"])].add(cpr)

        for skole in elev["skoler"]:
            if elev["klasse"]:
                index["skoleklasse"][(birth, skole, elev["klasse"])].add(cpr)

    return index


def lookup(row: dict, index: dict, key: str) -> set:
    birth = row["foedselsdato"]

    if key == "exact":
        return index["exact"].get(row["cpr"], set()) if len(row["cpr"]) == 10 else set()

    if key == "navn":
        return index["navn"].get((birth, row["navn"]), set()) if row["navn"] else set()

    if key == "adresse":
        return index["adresse"].get((birth, row["adresse"]), set()) if row["adresse"] else set()

    if row["skole"] and row["klasse"]:
        return index["skoleklasse"].get((birth, row["skole"], row["klasse"]), set())

    return set()


def main() -> None:
    argumenter = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    vis_ikke_fundet = "--vis-ikke-fundet" in sys.argv

    if not argumenter:
        sys.exit(
            f"Brug: python {os.path.basename(__file__)} "
            "<rapport.xlsx> [--vis-ikke-fundet]"
        )

    rows, skipped = read_report(argumenter[0])
    print(f"Rapportrækker læst:           {len(rows)}")
    print(f"Rækker sprunget over:         {skipped}  (titler, tomme, ulæselig CPR)")

    if not rows:
        sys.exit("Ingen datarækker fundet — tjek at kolonnenavnene passer.")

    fulde = sum(1 for row in rows if len(row["cpr"]) == 10)
    print(f"Heraf med fuldt CPR:          {fulde}")

    elever = read_elever()
    print(f"Elever i Befordringssystemet: {len(elever)}")
    print()

    index = build_indexes(elever)
    results = Counter()
    ikke_fundet = []

    for row in rows:
        for label, key in TIERS:
            hits = lookup(row, index, key)

            if len(hits) == 1:
                results[label] += 1
                break

            if len(hits) > 1:
                results[f"FLERTYDIG på {label}"] += 1
                break
        else:
            results["Ikke fundet"] += 1
            ikke_fundet.append(row)

    print("Match-fordeling")
    print("-" * 46)

    for label, _ in TIERS:
        print(f"  {label:<34}{results[label]:>6}")

    for label in sorted(k for k in results if k.startswith("FLERTYDIG")):
        print(f"  {label:<34}{results[label]:>6}")

    print(f"  {'Ikke fundet':<34}{results['Ikke fundet']:>6}")
    print("-" * 46)

    matched = sum(results[label] for label, _ in TIERS)
    print(f"  {'Matchet i alt':<34}{matched:>6}  ({matched / len(rows):.1%})")

    if not vis_ikke_fundet or not ikke_fundet:
        if ikke_fundet:
            print()
            print("Kør igen med --vis-ikke-fundet for at se de uafklarede rækker.")
        return

    # The ONLY place this script prints anything about an individual row, and
    # only for the handful that did not match. Fødselsdato, skole og klasse —
    # nok til at finde rækken igen i regnearket og slå barnet op i hånden.
    # Aldrig navn eller adresse.
    print()
    print(f"Ikke fundet ({len(ikke_fundet)}) — fødselsdato, skole, klasse")
    print("-" * 78)

    for row in sorted(ikke_fundet, key=lambda r: (r["skole_raw"], r["klasse_raw"])):
        delt = len(index["foedselsdag"].get(row["foedselsdato"], ()))

        # "0 elever" betyder, at barnet reelt ikke findes i systemet — eller at
        # fødselsdatoen er forkert hos Midttrafik. Er tallet > 0, findes der
        # børn med samme fødselsdag, som vi alligevel ikke kunne matche, og så
        # er det navnet, der skal ses efter.
        note = "ingen med den fødselsdag" if delt == 0 else f"{delt} med samme fødselsdag"

        print(
            f"  {row['foedselsdato']:<8} "
            f"{row['skole_raw'][:34]:<36}"
            f"{row['klasse_raw'][:8]:<10}"
            f"{note}"
        )

    print("-" * 78)


if __name__ == "__main__":
    main()
