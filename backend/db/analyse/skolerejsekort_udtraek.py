"""Udtræk til Kørselsteamets controlling af skolerejsekort 2026/27.

Sammenholder Midttrafiks udtræk over udstedte skolerejsekort med
Befordringssystemet og skriver ét regneark med én række pr. barn i
Midttrafiks rapport — også de børn, vi ikke kender. Netop de rækker er
pointen: et barn med et udstedt kort, som ikke findes hos os, er dét,
controllingen leder efter.

MODSAT skolerejsekort_match_rate.py SKRIVER DETTE SCRIPT EN FIL MED
PERSONOPLYSNINGER: navn, CPR og folkeregisteradresse. Filen er til internt
brug i Kørselsteamet. Læg den et sted, der er beregnet til det.

Matchet er det samme som i match_rate-proben — se dens dokumentation for
hvorfor der matches i tiers, og hvorfor fuldt CPR ikke er en mulighed.
Proben bør køres først: viser den mange rækker i tier 2/3 eller mange
flertydige, er navnedata for rodet til, at udtrækket kan bruges råt.

Afklaret med Kørselsteamet:

  * "Bevilget skolerejsekort" betyder PR. DAGS DATO — en kørselsrække af
    typen Skolerejsekort, hvis gyldighedsperiode dækker i dag.
  * Afstanden er Elev.skoleafstand for alle børn. Bevillingens egen
    gaaafstand_km bruges altså IKKE, heller ikke hvor den findes. Det er
    bevidst: den findes kun for børn med bevilling, og udtrækket skal
    sammenligne æbler med æbler på tværs af begge grupper.
  * Navne-/adressebeskyttelse markeres, men maskeres ikke. Internt brug.

De to afstandskriterie-felter ligger på BEVILLINGEN, så børn uden bevilling
har intet at vise. Kolonnerne står derfor to gange: de registrerede felter
som de står i systemet, og en beregning ud fra klassetrin og skoleafstand
efter samme regler, systemet selv bruger. Kørselsteamet har sagt, at tomme
felter er i orden, men beregningen koster os ingenting, og børn UDEN
bevilling er netop dem, controllingen handler om — så den er med som ekstra
kolonner, tydeligt mærket. Skal de ikke bruges, slettes de i regnearket.

Brug:
    export DBCONNECTIONSTRINGBEFORDRING='...'      # samme variabel som backend
    python backend/db/analyse/skolerejsekort_udtraek.py "<rapport.xlsx>" "<ud.xlsx>"

Kræver: openpyxl, pyodbc (begge i backend/.venv)
"""

import importlib.util
import os
import re
import sys
from datetime import date
from pathlib import Path

import openpyxl
import pyodbc

import skolerejsekort_match_rate as probe


# ---------------------------------------------------------------------------
# Afstandskriteriet
# ---------------------------------------------------------------------------
# Hentet fra backend/app/utils/afstandskriterie.py, ikke skrevet af igen.
# Båndene og 30.-juni-reglen findes allerede ét sted og må ikke få en
# tredje udgave her — et udtræk, der regner efter andre regler end
# systemet selv, er værre end ingen kolonne.
#
# Indlæst direkte fra filen frem for som pakke, så app/__init__.py og
# resten af backendens afhængigheder ikke trækkes med ind i et
# analysescript.
def _indlaes_afstandskriterie():
    sti = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "utils"
        / "afstandskriterie.py"
    )

    spec = importlib.util.spec_from_file_location("afstandskriterie", sti)

    if spec is None or spec.loader is None:
        sys.exit(f"Kunne ikke indlæse {sti}")

    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)

    return modul


afstandskriterie = _indlaes_afstandskriterie()


# ---------------------------------------------------------------------------
# Befordringssystemet
# ---------------------------------------------------------------------------
# Ét opslag pr. barn, ikke pr. række i rapporten: Elev venstre-joinet til
# adresse, og de to bevillingsspørgsmål besvaret med hver sin EXISTS.
#
# EXISTS frem for JOIN med vilje. Et barn kan have flere bevillinger og
# flere kørselsrækker, og et join ville gange rækkerne op, så ét barn kom
# til at fylde flere linjer i et regneark, der skal have præcis én pr.
# barn i Midttrafiks rapport.
#
# Afstandskriterie-felterne tages fra den SENESTE aktive bevilling. Har
# barnet flere, er den nyeste den, der gælder nu.
ELEV_QUERY = """
    SELECT
        e.cpr,
        e.adresseringsnavn,
        e.navne_adresse_beskyttelse,
        a.adresse_tekst,
        e.institution,
        e.bopaelsdistrikt,
        e.elevklassetrin,
        e.klassebetegnelse,
        e.skoleafstand,
        bev.afstandskriterie_klassetrin,
        bev.afstandskriterie_dato,
        bev.status_tekst,
        CASE WHEN bev.cpr_elev IS NOT NULL THEN 1 ELSE 0 END AS har_bevilling,
        CASE WHEN EXISTS (
            SELECT 1
            FROM [befordring].[Bevilling] AS b2
            JOIN [befordring].[Koersel] AS k
                ON k.bevilling_id = b2.bevilling_id
            JOIN [befordring].[Befordringstype] AS bt
                ON bt.befordringstype_id = k.befordringstype_id
            WHERE b2.cpr_elev = e.cpr
              AND b2.aktiv = 1
              AND k.aktiv = 1
              AND bt.befordringstype_tekst = N'Skolerejsekort'
              AND CAST(GETDATE() AS date) BETWEEN k.gyldig_fra AND k.gyldig_til
        ) THEN 1 ELSE 0 END AS har_skolerejsekort
    FROM [befordring].[Elev] AS e
    LEFT JOIN [befordring].[Adresse] AS a
        ON a.adresse_id = e.adresse_id
    OUTER APPLY (
        SELECT TOP 1
            b.cpr_elev,
            b.afstandskriterie_klassetrin,
            b.afstandskriterie_dato,
            s.status_tekst
        FROM [befordring].[Bevilling] AS b
        JOIN [befordring].[Status] AS s
            ON s.status_id = b.status_id
        WHERE b.cpr_elev = e.cpr
          AND b.aktiv = 1
        ORDER BY b.created_at DESC, b.bevilling_id DESC
    ) AS bev
"""


def hent_elever() -> list[dict]:
    conn_string = os.getenv("DBCONNECTIONSTRINGBEFORDRING")

    if not conn_string:
        sys.exit("DBCONNECTIONSTRINGBEFORDRING er ikke sat")

    with pyodbc.connect(conn_string, timeout=120) as conn:
        cursor = conn.cursor()
        cursor.execute(ELEV_QUERY)
        kolonner = [kolonne[0] for kolonne in cursor.description]
        raekker = [dict(zip(kolonner, raekke, strict=True)) for raekke in cursor.fetchall()]

    elever = {}

    for raekke in raekker:
        cpr = re.sub(r"\D", "", str(raekke["cpr"] or ""))

        if len(cpr) != 10:
            continue

        elever[cpr] = {
            "cpr": cpr,
            "navn": probe.norm_name(raekke["adresseringsnavn"]),
            "adresse": probe.norm_loose(raekke["adresse_tekst"]),
            "skoler": {
                probe.norm_loose(raekke["institution"]),
                probe.norm_loose(raekke["bopaelsdistrikt"]),
            }
            - {""},
            "klasse": probe.norm_loose(raekke["klassebetegnelse"]),
            "raa": raekke,
        }

    return elever


# ---------------------------------------------------------------------------
# Regnearket
# ---------------------------------------------------------------------------
KOLONNER = [
    # Midttrafiks side, så rækken kan findes igen i deres rapport
    "MT skole",
    "MT klasse",
    "MT fødselsdato",
    "MT navn",
    # Hvor sikkert barnet er fundet hos os
    "Match",
    # Befordringssystemets side
    "Navn",
    "CPR",
    "Folkeregisteradresse",
    "Skole",
    "Distriktsskole",
    "Personligt klassetrin",
    "Klassebetegnelse",
    "Afstand (km)",
    "Afstandskriterie klassetrin",
    "Afstandskriterie dato",
    "Beregnet afstandskriterie klassetrin",
    "Beregnet afstandskriterie dato",
    "Har aktiv bevilling",
    "Bevilget skolerejsekort (dags dato)",
    "Bevillingsstatus",
    "Navne-/adressebeskyttelse",
]

MATCH_TEKST = {
    "exact": "Fundet (CPR)",
    "navn": "Fundet (fødselsdato + navn)",
    "adresse": "Fundet (adresse — navn afviger, kontrollér)",
    "skoleklasse": "Fundet (skole+klasse — navn og adresse afviger, kontrollér)",
}


def ja_nej(vaerdi) -> str:
    return "Ja" if vaerdi else "Nej"


def byg_raekke(rapportraekke: dict, elev: dict | None, match: str | None) -> list:
    if elev is None:
        return [
            rapportraekke["skole_raw"],
            rapportraekke["klasse_raw"],
            rapportraekke["foedselsdato"],
            rapportraekke["navn_raw"],
            "IKKE FUNDET i Befordringssystemet",
            *[""] * (len(KOLONNER) - 5),
        ]

    raa = elev["raa"]

    # Begge beregnes for ALLE børn, også dem med bevilling, så kolonnerne
    # betyder det samme hele vejen ned. Afviger de registrerede felter fra
    # beregningen, er det typisk en sagsbehandler, der har overstyret
    # forslaget — og så er det værd at kunne se begge dele.
    beregnet_klassetrin = afstandskriterie.beregn_afstandskriterie_klassetrin(
        raa["elevklassetrin"], raa["skoleafstand"]
    )
    beregnet_dato = afstandskriterie.beregn_afstandskriterie_dato(
        raa["elevklassetrin"], raa["skoleafstand"]
    )

    return [
        rapportraekke["skole_raw"],
        rapportraekke["klasse_raw"],
        rapportraekke["foedselsdato"],
        rapportraekke["navn_raw"],
        MATCH_TEKST.get(match, match or ""),
        raa["adresseringsnavn"] or "",
        raa["cpr"] or "",
        raa["adresse_tekst"] or "",
        raa["institution"] or "",
        raa["bopaelsdistrikt"] or "",
        raa["elevklassetrin"] or "",
        raa["klassebetegnelse"] or "",
        raa["skoleafstand"] if raa["skoleafstand"] is not None else "",
        raa["afstandskriterie_klassetrin"]
        if raa["afstandskriterie_klassetrin"] is not None
        else "",
        raa["afstandskriterie_dato"] or "",
        beregnet_klassetrin if beregnet_klassetrin is not None else "",
        beregnet_dato or "",
        ja_nej(raa["har_bevilling"]),
        ja_nej(raa["har_skolerejsekort"]),
        raa["status_tekst"] or "",
        ja_nej(raa["navne_adresse_beskyttelse"]),
    ]


def main() -> None:
    argumenter = [arg for arg in sys.argv[1:] if not arg.startswith("--")]

    if len(argumenter) < 2:
        sys.exit(
            f"Brug: python {os.path.basename(__file__)} "
            "<rapport.xlsx> <ud.xlsx>"
        )

    rapport_sti, ud_sti = argumenter[0], argumenter[1]

    if Path(ud_sti).exists():
        sys.exit(f"{ud_sti} findes allerede — vælg et andet navn.")

    raekker, sprunget_over = probe.read_report(rapport_sti)

    if not raekker:
        sys.exit("Ingen datarækker fundet — tjek at kolonnenavnene passer.")

    elever = hent_elever()
    index = probe.build_indexes(list(elever.values()))

    workbook = openpyxl.Workbook()
    ark = workbook.active
    ark.title = f"Skolerejsekort {date.today():%d-%m-%Y}"
    ark.append(KOLONNER)

    talt = {"fundet": 0, "ikke_fundet": 0, "flertydig": 0}

    for raekke in raekker:
        elev = None
        match = None

        for _, noegle in probe.TIERS:
            traef = probe.lookup(raekke, index, noegle)

            if len(traef) == 1:
                elev = elever[next(iter(traef))]
                match = noegle
                break

            if len(traef) > 1:
                # Gætter ikke. Rækken kommer med som ufundet, så et menneske
                # kan afgøre den — et forkert match ville hæfte et andet
                # barns CPR og adresse på rækken.
                talt["flertydig"] += 1
                break

        if elev is None:
            talt["ikke_fundet"] += 1
        else:
            talt["fundet"] += 1

        ark.append(byg_raekke(raekke, elev, match))

    # Datoerne kommer ind som date-objekter og vises ellers med et
    # klokkeslæt, der ikke betyder noget ("30-06-2035 00:00:00").
    # Kolonnerne slås op på navn frem for på nummer, så rækkefølgen i
    # KOLONNER kan ændres uden at formateringen rammer ved siden af.
    for overskrift in ("Afstandskriterie dato", "Beregnet afstandskriterie dato"):
        bogstav = openpyxl.utils.get_column_letter(KOLONNER.index(overskrift) + 1)

        for celle in ark[bogstav][1:]:
            celle.number_format = "DD-MM-YYYY"

    for nummer, overskrift in enumerate(KOLONNER, start=1):
        bredde = max(len(overskrift) + 2, 12)
        ark.column_dimensions[openpyxl.utils.get_column_letter(nummer)].width = min(bredde, 38)

    ark.freeze_panes = "A2"
    workbook.save(ud_sti)

    print(f"Rapportrækker:        {len(raekker)}")
    print(f"Sprunget over:        {sprunget_over}  (ulæselig CPR)")
    print(f"Fundet:               {talt['fundet']}")
    print(f"Ikke fundet:          {talt['ikke_fundet']}")
    print(f"Heraf flertydige:     {talt['flertydig']}")
    print()
    print(f"Skrevet: {ud_sti}")
    print("NB: filen indeholder navne, CPR og adresser.")


if __name__ == "__main__":
    main()
