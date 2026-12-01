/**
 * Link til barnets dokumentmappe i SharePoint.
 *
 * MIDLERTIDIG. GetOrganized udskiftes med SBSYS, og i overgangen er GO lukket.
 * Der oprettes ingen sager i perioden, så en bevilling har hverken esdh_noegle
 * eller esdh_url — og Sags-ID-feltet på elevsiden står tomt. I stedet lægger
 * rpa-befordring-kontrol ansøgningernes bilag og rpa-afgoerelsesbreve de
 * dannede breve i barnets egen mappe på Befordrings teamsite:
 *
 *     Delte dokumenter/Periode fra GO til SBSYS/<navn> <cpr>/
 *
 * Det her er linket til den mappe.
 *
 * MAPPENAVNET ER EN AFTALE MELLEM TRE STEDER, og den eneste grund til at
 * linket rammer den mappe, robotterne faktisk lagde dokumenterne i:
 *
 *     befordringssystemet (her)   linket sagsbehandleren klikker på
 *     rpa-befordring-kontrol      ansøgningernes bilag
 *     rpa-afgoerelsesbreve        afgørelsesbrevene
 *
 * Alle tre bygger strengen "<adresseringsnavn> <ddmmåå-xxxx>" ud fra DE
 * SAMME to felter: Elev.adresseringsnavn og barnets CPR. Begge robotter
 * henter navnet fra netop det felt — kontrol slår det op i stamdata frem for
 * at bruge borgerens egen stavemåde fra ansøgningen. Ændres formen ét sted,
 * skal den ændres alle tre.
 *
 * HVORFOR DET IKKE ER EN KOLONNE:
 * Stien er en ren funktion af CPR, så der er ingenting at gemme. Mappen hører
 * desuden til BARNET og ikke til den enkelte bevilling — en kolonne på
 * Bevilling ville gentage den samme værdi på hver eneste række. Og den skulle
 * tilføjes og fjernes igen med hver sin migration for en måneds brug.
 *
 * NÅR PERIODEN ER SLUT: slet denne fil og dens brug i routes/sag/[cpr]. Så er
 * der ingenting tilbage — hverken i skemaet eller i API'et.
 *
 * Mappenavnet staves præcis som i de to robotter (helpers/config.py begge
 * steder). Ændres det ét sted, skal det ændres alle tre.
 */

const SITE_URL = "https://aarhuskommune.sharepoint.com";
const SITE_NAME = "BudgetogRegnskab-Samarbejdsprojekter-Befordring";
const DOCUMENT_LIBRARY = "Delte dokumenter";
const PERIODE_FOLDER = "Periode fra GO til SBSYS";

/**
 * Om perioden er i gang.
 *
 * Samme kontakt som JOURNALISER_TIL_SHAREPOINT i de to robotter, og den
 * eneste grund til at det er en konstant frem for en indstilling: linket skal
 * væk igen om en måned, og en indstilling ville overleve oprydningen.
 */
export const SHAREPOINT_PERIODE_AKTIV = true;

/**
 * Tegn SharePoint ikke tillader i et mappenavn.
 *
 * adresseringsnavn er fri tekst fra LOIS, så de renses — nøjagtigt som
 * robotterne gør det, ellers peger linket et andet sted hen end dokumenterne
 * ligger.
 */
const ULOVLIGE_TEGN = /[~"#%&*:<>?\\{|}]/g;

/**
 * URL'en til barnets mappe, eller null når der ikke er en at linke til.
 *
 * Navnet og CPR'et skrives præcis som robotterne navngiver mappen:
 * mellemrum slået sammen til ét, ulovlige tegn erstattet med bindestreg, og
 * CPR som ddmmåå-xxxx.
 *
 * Mangler navnet, eller er der ikke ti cifre i CPR'et, vises der intet link.
 * Det er bedre end at sende sagsbehandleren hen til en mappe, der ikke
 * findes.
 *
 * Bemærk: mappen findes først, når barnet har fået sit første dokument i
 * perioden. Det er det samme vilkår som Sags-ID-linket til GO, hvor sagen
 * heller ikke findes, før den er oprettet.
 */
export function sharepointMappeUrl(
  navn: string | null | undefined,
  cpr: string | null | undefined
): string | null {
  if (!SHAREPOINT_PERIODE_AKTIV) {
    return null;
  }

  const cifre = String(cpr ?? "").replace(/\D/g, "");

  if (cifre.length !== 10) {
    return null;
  }

  const rentNavn = String(navn ?? "")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ")
    .replace(ULOVLIGE_TEGN, "-");

  if (!rentNavn) {
    return null;
  }

  const mappe = `${rentNavn} ${cifre.slice(0, 6)}-${cifre.slice(6)}`;

  // Hvert led kodes for sig: biblioteket, periodemappen og barnets navn har
  // alle mellemrum, og en URL med rå mellemrum er ikke en URL. Skråstregerne
  // skal derimod stå, så de sættes ind bagefter.
  const sti = [DOCUMENT_LIBRARY, PERIODE_FOLDER, mappe]
    .map((led) => encodeURIComponent(led))
    .join("/");

  return `${SITE_URL}/teams/${SITE_NAME}/${sti}`;
}
