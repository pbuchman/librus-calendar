# Odbiór ewaluacji na DEV

[Specyfikacja](SPEC-EVALUATION.md) · 16 grudnia 2026

Każdy wiersz wymaga dowodu na ocenianej wersji. Zapisuj identyfikator testu, SHA, tryb, wejście lub jego prywatny skrót, wynik oczekiwany, obserwację, status i odsyłacz do dowodu. Testy z zapisami i awariami wykonuj na fikcyjnych danych. W Chrome sprawdź także wdrożony DEV na realnym przebiegu, bez podejmowania decyzji w imieniu właściciela. Prywatne dane i zrzuty pozostają poza Git. Statusy to PASS, FAIL, BLOCKED i PARTIAL. Ostatnie dwa nie liczą się jako zaliczone.

## Próby automatyczne i integracyjne

| ID | Próba | Oczekiwany wynik i dowód |
| --- | --- | --- |
| E01 | Uruchom dwa razy od nowa i raz wznów. Podstaw to samo miejsce zapisu co czynna baza. | Dwa różne puste stany i jeden wznowiony. Kolizja zatrzymana przed zapisem. Liczniki wywołań aktywnej kolejki, Google i powiadomień z ewaluacji równe zero. |
| E02 | Porównaj ostatnie 60 dni przy zegarze 16 grudnia 2026 z okresem od 17 października do 16 grudnia wyłącznie. Sprawdź zmianę czasu 25 października i wiosenny dzień 23 h. | Zgodne zakresy, 1441 godzin jesienią, brak zgubionej lub zdublowanej chwili. Zły zakres i wyjście poza rok pokazane wprost. |
| E03 | Zaimportuj 101 wiadomości na kilku stronach, w tym sprzed 31 i 59 dni, ogłoszenie, zastępstwo i terminarz. Przerwij na drugiej stronie, powtórz. | Komplet dostępnych wersji bez duplikatów. Luki i ryzykowne odczyty oznaczone. Brak odczytów załączników i zmian kursora zwykłego DEV. |
| E04 | Zmień treść, usuń i przywróć identyczną wersję. Dodaj termin bez daty publikacji. Przesuń zegar przez granicę roku. | Odtwarzalne przejścia, brak cofania nowej treści. Po wygaśnięciu brak tekstów także w wynikach i cache. Minimalna decyzja nadal dostępna. |
| E05 | Porównaj wejścia dwóch identycznych historii różniących się dopiero jutrzejszą zmianą, oceną lub faktem z PROD. | Identyczne wejścia do chwili zmiany. Ocena i PROD nigdy nie trafiają do modelu. Pełny dzień bez zmiany daje zero wywołań. |
| E06 | W jednej godzinie dodaj dwa źródła, potem zmianę daty, odwołanie, odrzucenie i powtórzenie starej wersji. | Jedno zadanie na zmieniony spójny stan, identyfikowalna historia operacji, brak duplikatu i nieuprawnionego przywrócenia. |
| E07 | Rozegraj granicę 15 grudnia w Warszawie, późniejsze zatwierdzenie, ręczną godzinę, decyzję bez dowodu wersji i aktywność starszą niż 90 dni. | Prognoza zapisana przed ujawnieniem decyzji. Zachowana godzina. Niepewna wersja wyłączona z ocen z powodem. Potwierdzone fakty DEV pozostają po rotacji. Zero importu do czynnego uczenia. |
| E08 | Dodaj 51 niezależnych przykładów, trzy alternatywy, dwa identyczne tytuły z różnych źródeł i konflikt. | Ostatnie 50 kwalifikowanych, najstarsza wiążąca decyzja nadal obowiązuje. Jedna oferta daje jeden wybór. Wymagane dwa niezależne zgodne źródła. Konflikt wymusza review. |
| E09 | Wykonaj A i B na tych samych fikcyjnych stanach, odwróć aliasy, sprawdź błędne odsyłacze i za duży kontekst. | Te same istotne fakty, pełne zmienione teksty, katalog i decyzje. Nieznany alias odrzucony. Przepełnienie widoczne przed wysyłką. Brak dodatkowego modelu. |
| E10 | Wypróbuj pusty limit, stary wyczerpany licznik i brak pól limitów w DEV, zły profil odbiorcy, nieobsługiwany model, błąd dostawcy i profil produkcyjny offline. | Zero lokalnych rezerwacji i blokad finansowych w zwykłym DEV i ewaluacji. Kontrole odbiorcy nadal działają. Błędy jawne. Produkcyjny wariant testowy zachowuje zasady. |
| E11 | Zasymuluj 1000 tokenów wejścia, w tym 200 cache, 100 wyjścia, w tym 30 rozumowania. Użyj fikcyjnych stawek 2, 1 i 10 USD za milion. Przerwij po wysłaniu i po zapisie odpowiedzi. | Koszt 0,0028 USD. Nieznane użycie jawne. Po restarcie brak powtórki potwierdzonego lub niepewnego płatnego wywołania. |
| E12 | Porównaj zgodny finał osiągnięty z opóźnieniem, pominięcie, duplikat, złą godzinę, zmianę źródła, odwołanie i wpis spoza zakresu. | Jednoznaczne powiązania jeden do jednego, osobne miary przebiegu i finału. Brakujące dane rozdzielone od błędów modelu. Mianownik zero daje brak podstaw. |
| E13 | Zmień ocenę fikcyjnej różnicy i wersję źródła, odśwież wynik wszystkich modeli. | Historia ocen, przeliczenie bez API. Nowa wersja wymaga ponownego rozstrzygnięcia. Brak zmiany preferencji i decyzji. |
| E14 | Uruchom przez skill obie frazy ze specyfikacji, zleć status i wznowienie. Spróbuj podać dwa zakresy naraz, profil spoza listy i uruchomić operację na profilu produkcyjnym offline. | Ten sam kontrakt CLI, jawne daty, koszt, identyfikator i ścieżka do panelu. Błędne zlecenia odrzucone przed skutkami. Status nie uruchamia zadania. |

## Odbiór w Google Chrome na MacBooku

| ID | Czynność właściciela | Widoczny wynik i dowód |
| --- | --- | --- |
| E15 | Otwórz DEV i porównaj nawigację, typografię oraz formularze z działającą aplikacją. Wejdź w zakładkę Ewaluacja. | Zakładka spójna z panelem i jednoznacznie oznaczona jako symulacja. Brak startu eksperymentu w przeglądarce. Test profilu produkcyjnego offline pokazuje brak zakładki i niedostępną trasę również po bezpośrednim wejściu. |
| E16 | Otwórz rozpoczęty eksperyment, odśwież w trakcie, wróć po zakończeniu. W środowisku testowym wywołaj przerwę i brak historii. | Widoczne zakres, dzień, etap, wariant, postęp, luki, koszt z oznaczeniem szacunku, przyczyna zatrzymania i sposób wznowienia. Odświeżenie nie powiela pracy. |
| E17 | Z tabeli A/B/C wybierz różnicę, otwórz wiadomość, sprawdź chronologię, prognozę przed decyzją, rzeczywistą decyzję i efekt. Wróć. | Właściwa treść lub wyjaśnienie braku, porównanie z osobną referencją PROD, zachowane filtry i pozycja. Wpis można prześledzić do wersji źródła. |
| E18 | W fikcyjnej próbie zaakceptuj i zmień ocenę różnicy, odrzuć propozycję z powodem oraz bez niego. | Ocena zmienia liczniki po przeładowaniu, historia zachowana. Pusty powód nie dodaje kroku. Dwie operacje mają oddzielne skutki. |
| E19 | Sprawdź E15–E18 przy 320, 390, 768, 1280 i 1920 px, powiększeniu 200%, zmianie orientacji i klawiaturą. Powtórz ścieżkę termin → źródło → decyzja oraz licznik ofert. | Brak obciętych treści, zagubionego fokusu, zasłoniętych przycisków i odległego szczegółu. Daty chronologiczne. Licznik rozróżnia grupy i czynności. Prywatna tabela urządzeń, błędów i ponownych prób. |

## Odbiór wydania i eksperymentu

| ID | Próba | Warunek odbioru |
| --- | --- | --- |
| E20 | Zweryfikuj gałąź, draft PR, oba przebiegi CI, pełny diff, instalację i kolejną planową synchronizację DEV. | Zgodne SHA, paczka, proces, zasoby i Chrome. Zwykła synchronizacja na właściwy kalendarz testowy, brak efektów ubocznych ewaluacji. Zachowane dane i stan PROD. |
| E21 | Uzupełnij historię i zamroź 60 dni. Przed wysyłką sprawdź projekt, ograniczenia u dostawcy, zgody, ceny i szacunek. | Prywatny raport pokrycia według dnia i typu, decyzje powiązane lub wyjaśnione, ograniczenia wskazane. Jest rzeczywisty materiał do porównania. Bez publikowania danych źródłowych. |
| E22 | Wykonaj rzeczywiste A, B i C na tym samym zbiorze. Porównaj końcowy kalendarz oraz zmiany z dostępnym stanem PROD, oddzielnie z ocenami właściciela. | Trzy kompletne wyniki w panelu, konfiguracje, użycie, koszty, liczby i mianowniki, lista rozbieżności, jawny zakres braku dowodów. Brak uruchomienia C lub sam test syntetyczny nie wystarcza. |
| E23 | Oblicz 100 × (1 − suma wejścia B / suma wejścia A). Przykładowe 100 000 i 40 000 daje 60%. Porównaj każde zweryfikowane oczekiwanie, obciążenie i liczbę wywołań. | Minimum 60%, brak nowych regresji oraz naruszeń decyzji. Puste wejście A, brak przypadków do weryfikacji, błąd, nieporównywalny zakres lub pominięte kroki nie zaliczają celu. Raportuj osiągnięty wynik i przyczynę ograniczenia. |
| E24 | Po poprawkach powtórz kontrolę kodu, audyt UX, zależne próby i sprawdź dowody. | Brak otwartych istotnych wad. Wyniki przypisane do sprawdzonej wersji. Odtwarzalne parametry, stan zwykłego DEV, brak merge i wdrożenia PROD. |

Do raportu dołącz jawny podział na potwierdzone wyniki, różnice do oceny i luki. Nie ogłaszaj pełnej zgodności na podstawie samych danych fikcyjnych lub nieopisanej części historii.
