/*  Hvor mange bevillinger ville afstandskontrollen gribe — før den kører live?

    Bemærk hvilken afstand der bedømmes: BEVILLINGENS egen (gaaafstand_km),
    og kun elevens hvor bevillingen ikke har en, og skole og adresse er de
    samme på begge sider. De to kolonner står ved siden af hinanden i den
    sidste forespørgsel, så forskellen kan ses, når der er en.

    usp_recalculate_bevilling_status med @dry_run = 1 skriver ingenting; den
    svarer med én række pr. bevilling og hvad den VILLE have gjort. Men et
    procedurekald kan man ikke sætte et WHERE på, så resultatet fanges her i
    en temp-tabel først og forespørges bagefter.

    Kolonnerne skal matche procedurens udskrift i RÆKKEFØLGE — navnene her
    betyder intet for INSERT ... EXEC, kun positionen. Ændres udskriften i
    proceduren, skal tabellen nedenfor rettes med.

    Skrivebeskyttet. @dry_run = 1 er dét, der gør den det, så lad være med at
    sætte den til 0 for at "se mere".
*/

SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#toerkoersel') IS NOT NULL
    DROP TABLE #toerkoersel;

CREATE TABLE #toerkoersel
(
    bevilling_id              int,
    current_status_id         int,
    current_status_text       varchar(max),
    calculated_status_id      int,
    calculated_status_text    nvarchar(100),
    needs_revurdering         int,
    needs_genbehandling       int,
    skolekode_mismatch        int,
    adresse_mismatch          int,
    stamdata_mangler          int,
    mangler_skolekode         int,
    mangler_adresse           int,
    afstandskriterie_svigter  int,
    vurderet_afstand_km       float,
    afstandsgraense_km        decimal(4, 1),
    status_will_change        int,
    status_reason             nvarchar(500),
    genbehandling_bemaerkning nvarchar(500),
    dry_run                   bit
);

INSERT INTO #toerkoersel
EXEC [befordring].[usp_recalculate_bevilling_status] @dry_run = 1;


/* 1. Det korte svar: hvor mange, og hvor mange af dem er NYE på listen.

      En bevilling kan allerede stå på genbehandling af en anden grund —
      forkert skolekode fx — og så er den ikke ekstra arbejde. Det er tallet
      i "kun_pga_afstand", der siger, hvor meget listen vokser. */
SELECT
    SUM(CASE WHEN t.afstandskriterie_svigter = 1 THEN 1 ELSE 0 END)  AS svigter_i_alt,
    SUM(CASE WHEN t.afstandskriterie_svigter = 1
                  AND t.needs_genbehandling = 1                      THEN 1 ELSE 0 END) AS sendes_til_genbehandling,
    SUM(CASE WHEN t.afstandskriterie_svigter = 1
                  AND t.needs_genbehandling = 1
                  AND t.skolekode_mismatch = 0
                  AND t.adresse_mismatch = 0
                  AND t.stamdata_mangler = 0                         THEN 1 ELSE 0 END) AS kun_pga_afstand,
    COUNT(*)                                                         AS bevillinger_gennemgaaet
FROM #toerkoersel t;


/* 2. Hvor langt under grænsen ligger de?

      Fordelingen afgør, om tålegrænsen på 0,5 km er sat rigtigt. Ligger de
      fleste lige under, er det måleusikkerhed; ligger de kilometer under, er
      det de datafejl, Befordring er ude efter. */
SELECT
    t.afstandsgraense_km,
    CASE
        WHEN t.afstandsgraense_km - t.vurderet_afstand_km <  1.0 THEN N'0,5-1 km under'
        WHEN t.afstandsgraense_km - t.vurderet_afstand_km <  2.0 THEN N'1-2 km under'
        WHEN t.afstandsgraense_km - t.vurderet_afstand_km <  4.0 THEN N'2-4 km under'
        ELSE                                                        N'over 4 km under'
    END                                   AS afvigelse,
    COUNT(*)                              AS antal
FROM #toerkoersel t
WHERE t.afstandskriterie_svigter = 1
GROUP BY
    t.afstandsgraense_km,
    CASE
        WHEN t.afstandsgraense_km - t.vurderet_afstand_km <  1.0 THEN N'0,5-1 km under'
        WHEN t.afstandsgraense_km - t.vurderet_afstand_km <  2.0 THEN N'1-2 km under'
        WHEN t.afstandsgraense_km - t.vurderet_afstand_km <  4.0 THEN N'2-4 km under'
        ELSE                                                        N'over 4 km under'
    END
ORDER BY
    t.afstandsgraense_km,
    afvigelse;


/* 3. Sagerne selv, værst først.

      CPR og navn med, så en sagsbehandler kan slå et par stykker op og se,
      om det er den forkerte skole, der er indhentet — altså den fejl, hele
      kontrollen er bygget til at finde. */
SELECT
    t.bevilling_id,
    b.cpr_elev,
    e.adresseringsnavn,
    e.elevklassetrin,
    t.vurderet_afstand_km                              AS afstand_km,
    t.afstandsgraense_km                             AS graense_km,
    CAST(t.afstandsgraense_km - t.vurderet_afstand_km AS decimal(5, 2)) AS km_under_graensen,
    e.skolekode                                      AS elevens_skolekode,
    sm.skolekode                                     AS bevillingens_skolekode,
    sm.matrikel_navn                                 AS bevillingens_skole,
    b.gaaafstand_km                                  AS bevillingens_egen_afstand,
    e.skoleafstand                                   AS elevens_afstand,
    t.current_status_text                            AS status,
    t.needs_genbehandling,
    -- De tre andre grunde, så det kan ses, om sagen står på listen i forvejen.
    t.skolekode_mismatch,
    t.adresse_mismatch,
    t.stamdata_mangler
FROM       #toerkoersel t
INNER JOIN [befordring].[Bevilling]     b  ON b.bevilling_id = t.bevilling_id
LEFT  JOIN [befordring].[Elev]          e  ON e.cpr          = b.cpr_elev
LEFT  JOIN [befordring].[Skolematrikel] sm ON sm.matrikel_id = b.matrikel_id
WHERE
    t.afstandskriterie_svigter = 1
ORDER BY
    km_under_graensen DESC;

DROP TABLE #toerkoersel;
