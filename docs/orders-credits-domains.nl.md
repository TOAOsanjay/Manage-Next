# Orders, tegoeden en domeinprocessen: afstemmingsregistratie van de functiegroep

[English](orders-credits-domains.md)

Dit is bewijs van één afstemming van de [functiegroep-issue](https://github.com/TOAOsanjay/Manage-Next/issues/16) tegen de afgestemde privéwerkinventaris van de [inventarisatie-issue](https://github.com/TOAOsanjay/Manage-Next/issues/11) en de huidige repository. Het is geen tweede tracker: de [roadmap](https://github.com/TOAOsanjay/Manage-Next/issues/36) volgt de oplevering en details per handeling blijven privé onder de inventarisatie-issue.

## Scope op 8 december 2026

- De privé-inventaris legt 33 handelingen in deze functiegroep vast. Elke handeling draagt een geclassificeerde bestemming; geen enkele is vervallen.
- Elke handeling is gekoppeld aan minstens één van de zes capaciteitsissues van de groep: [#49](https://github.com/TOAOsanjay/Manage-Next/issues/49), [#85](https://github.com/TOAOsanjay/Manage-Next/issues/85) en [#120](https://github.com/TOAOsanjay/Manage-Next/issues/120) (gesloten), [#59](https://github.com/TOAOsanjay/Manage-Next/issues/59), [#87](https://github.com/TOAOsanjay/Manage-Next/issues/87) en [#90](https://github.com/TOAOsanjay/Manage-Next/issues/90) (open). Geen enkele handeling is alleen aan de groepsissue zelf gekoppeld.
- Zes handelingen dragen een tweede koppeling: vier naar andere functiegroepen ([#55](https://github.com/TOAOsanjay/Manage-Next/issues/55) tweemaal, [#143](https://github.com/TOAOsanjay/Manage-Next/issues/143), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)) en twee binnen deze groep.
- Negen handelingen zijn als synthetische mogelijkheden opgeleverd onder de gesloten issues. De overige 24 blijven open: 23 onder de gekoppelde issues hieronder en één (validatie van inschrijvingsaanbiedingen) onder [#143](https://github.com/TOAOsanjay/Manage-Next/issues/143), zoals de afhandelingssectie vastlegt.

## Opgeleverde capaciteit

| Capaciteit | Issue | Implementatie | Documentatie | Lokale controles |
| --- | --- | --- | --- | --- |
| Uitnodigingenregister; geplande herinneringen pauzeren en hervatten | [#49](https://github.com/TOAOsanjay/Manage-Next/issues/49) | `invitation_register.py`, `reminder_receiver.py` | [invitation-register.nl.md](invitation-register.nl.md) | `tests/test_invitation_register.py` |
| Promotietegoeden: inzien, aanmaken, deactiveren; inwisselen tegen fictieve financiële transacties | [#85](https://github.com/TOAOsanjay/Manage-Next/issues/85) | `promotional_credits.py` | [promotional-credits.nl.md](promotional-credits.nl.md) | `tests/test_promotional_credits.py` |
| Plannen en limieten: catalogus inzien, effect previewen, wijziging goedkeuren | [#120](https://github.com/TOAOsanjay/Manage-Next/issues/120) | `plans.py` | [plans-and-limits.nl.md](plans-and-limits.nl.md) | `tests/test_plans.py` |

Een gesloten issue blijft een link naar een opgeleverde synthetische mogelijkheid, nooit aanvaarding of goedgekeurd live gedrag.

## Open werk, gesplitst in plaats van gebundeld

Elke open groep is zelfstandig opleverbaar en wordt gevolgd in een eigen gekoppeld issue; niets is in deze registratie gebundeld.

| Issue | Handelingen | Scope |
| --- | ---: | --- |
| [#59](https://github.com/TOAOsanjay/Manage-Next/issues/59) Betaal een transactie veilig terug | 2 (waarvan één gedeeld met #87) | Terugbetaling en herstel van terugbetalingen via een expliciete grens naar de betaaldienstverlener |
| [#87](https://github.com/TOAOsanjay/Manage-Next/issues/87) Beheer order- en afrekenlevenscyclus | 9 (inclusief 2 gedeeld met #85 en #59) | Orders inzien, afrekenen starten en status volgen, afwikkeling opnieuw controleren en melden, effecten herstellen, promotietegoed vrijgeven |
| [#90](https://github.com/TOAOsanjay/Manage-Next/issues/90) Beheer de domeinlevenscyclus | 13 (inclusief 2 gedeeld met #55 en 1 gedeeld met #165) | Domein aanvragen, verifiëren, goedkeuren, melden, afstemmen en verwijderen, plus certificaatbeoordeling, -uitgifte, -opruiming, accountbootstrap en installatie achter lokale testadapters |

## Afhandeling

- **Gedeeld over functiegroepen.** Het sluiten van één issue sluit nooit de andere helft van een gedeelde handeling. Twee certificaat-sleutelbewaringshandelingen blijven onder geheimenbeheer ([#55](https://github.com/TOAOsanjay/Manage-Next/issues/55)) vallen, ook wanneer #90 de domeinlevenscyclus oplevert; validatie van inschrijvingsaanbiedingen blijft onder [#143](https://github.com/TOAOsanjay/Manage-Next/issues/143) vallen hoewel het tegoedenregister (#85) gesloten is; het vrijgeven van een promotietegoed-reservering bij afrekenen blijft onder #87 vallen hoewel het tegoedenregister gesloten is; herstel van terugbetalingen valt onder #59 en #87 samen; het opnieuw proberen van een domein-instructiemelding valt onder #90 en [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165) samen.
- **Domeinspecifiek.** De domeinlevenscyclus- en certificaathandelingen zijn domeinspecifiek totdat #90 ze achter via de oplossing geconfigureerde lokale testadapters oplevert. Geen enkele live DNS- of certificaathandeling is toegestaan en geen enkele is uitgevoerd.
- **Vervallen.** Geen enkele handeling in deze functiegroep is vervallen. De twee bij besluit van de projecteigenaar vervallen handelingen horen bij toegangscontrole onder [#61](https://github.com/TOAOsanjay/Manage-Next/issues/61) en mogen nooit worden geïmplementeerd of geactiveerd.

## Representatieve transactie (acceptatiepad)

Domeinregels blijven buiten de platformkern: elke oplossingsconfiguratie bezit eigen valuta, in aanmerking komende categorieën, tegoedlimieten, rechten, plannencatalogus en gebruik. Op 8 december 2026 is één transactie end-to-end afgerond met de opgeleverde bouwstenen, in de twee onafhankelijke voorbeeldoplossingen en in beide bedieningstalen, uitsluitend met fictieve gegevens:

- **Library (Engels).** Een plangoedkeurder bekeek de overbelastingspreview (8 stoelen in gebruik, limiet 5, 3 erover) en keurde de wijziging naar Small goed. Een tegoedbeheerder maakte een tegoed van 300 kleine eenheden aan en wisselde het in tegen de fictieve lidmaatschapstransactie van 1.200 eenheden. Het ontvangstbewijs toont transactie, bedrag, valuta, actor en UTC-tijd, en hetzelfde journaal voedt de auditweergave.
- **Workshop (Nederlands).** Een beheerder maakte een tegoed van 400 kleine eenheden met twee inwisselingen, gebruikte het op twee fictieve verkoostransacties — gedeeltelijk verbruik, daarna uitgeput — en het register weigerde een derde inwisseling.
- **Live geoefende weigeringen:** dubbele indiening (409, één ontvangstbewijs vastgelegd), onvoldoende tegoed (een tegoed van 401 eenheden tegen een transactie van 400 eenheden, 400), transactie buiten de categorie en onbekende transactie (400), een Workshop-identiteit op het Library-register (403), een Workshop-tegoedcode in Library (404) en een uitgeput tegoed (409).
- **In de unittestreeks geoefende weigeringen:** gelijktijdige dubbele inwisselingen leggen één keer vast; mislukte schrijfacties veranderen journaal noch financiële bron; een vreemd journaal sluit afgesloten af; een configuratie in productiemodus weigert te starten.

Herhalen: kopieer `examples/library` en `examples/workshop` naar een scratchmap met de gedeelde `examples/plan-catalog.json` één niveau hoger, volg de lokale probeersecties van de drie capaciteitsdocumenten en voer `PYTHONPATH=tests:. python3 -m unittest -v test_promotional_credits test_plans test_invitation_register test_finance test_ledger test_auditlog` uit (48 tests geslaagd op de vastgelegde commit).

## Grenzen

Uitsluitend lokaal synthetisch bewijs: geen echte orders, geen geldverplaatsing, geen productietoegang, geen uitgaven en geen live DNS- of certificaathandelingen. Goedkeuring van het financiële beleid blijft vereist voordat terugbetalingen of afrekenen tegen echt geld worden gebruikt (#59, #87). De vastgelegde onderzoekshiaten voor de handelingen van deze groep blijven open in de privé-inventaris, dus het aantal volledig onderzochte functiegroepen in de [inventarismomentopname](operation-inventory.nl.md) is onveranderd. Benoemde verantwoordelijkheid blijft open onder [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) en [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42). Deze registratie sluit noch de inventarisatie-issue, noch #16; de groepsissue blijft open totdat #59, #87 en #90 zijn opgeleverd.
