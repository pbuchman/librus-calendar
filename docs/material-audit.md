# Audyt interfejsu Material 3

Uruchom z katalogu głównego projektu po przygotowaniu [środowiska Pythona](development.md#środowisko-lokalne). Audyt używa Node.js 22 lub nowszego, Playwright 1.63.0, axe-core 4.10.3 i Google Chrome. Katalog dowodów umieść poza repozytorium. Instalacja narzędzi wymaga internetu. Skan działa offline, bez uruchamiania portu.

```sh
QA="$(mktemp -d "${TMPDIR:-/tmp}/librus-material.XXXXXX")"
npm install --ignore-scripts --no-audit --prefix "$QA/tools" playwright@1.63.0 axe-core@4.10.3
.venv/bin/python scripts/material_audit.py \
  --playwright-module "$QA/tools/node_modules/playwright" \
  --axe-module "$QA/tools/node_modules/axe-core" \
  --revision "$(git rev-parse HEAD)" --output "$QA/candidate"
```

Domyślnie Playwright wybiera kanał `chrome`. Do użycia przeglądarki z innej instalacji podaj `--browser-executable /ścieżka/do/pliku` i zapisz jej wersję. Przed porównaniem wersji uruchom skrypt z tej samej wersji narzędzia na kodzie wyjściowym z `--report-only` i osobnym `--output`. Jeśli audytujesz katalog bez Git, podaj rewizję eksportu przez `--revision`. Przy lokalnych zmianach użyj etykiety, która wskazuje na stan roboczy. Do diagnozy jednej ścieżki powtórz `--state` dla wybranych nazw, np. `--state agenda --state review-invalid`.

## Scenariusze

[Syntetyczne demo](../scripts/ui_fixture.py) tworzy tymczasowe bazy. `TestClient` renderuje rzeczywiste szablony. Playwright podstawia wyłącznie ich odpowiedzi i serwuje lokalne zasoby aplikacji. Żądania do innych adresów i zapisy z przeglądarki są blokowane. Przypadek błędu walidacji powstaje przez rzeczywisty formularz i odizolowaną bazę. Przypadki rzadkie korzystają z właściwych szablonów i [kontekstów offline](../scripts/render_demo.py).

[Manifest stanów](../scripts/material_audit.py) zawiera adres, wariant danych, ścieżkę powrotu, przygotowanie i warunek wykonania zrzutu. Obejmuje agendę, historię, szczegóły terminu, wiadomości, źródła, podgląd, decyzje z formularzami i ofertami, aktywność, ustawienia, integrację Google oraz ewaluację z widokiem godziny i oceną. Pokazuje również puste widoki, luki, synchronizację w toku, błąd walidacji i konflikty. Odpowiedź HTTP 404 jest odpowiedzią JSON i ma zrzut techniczny. Chrome sam wyświetla jej treść, dlatego bramki axe i przepełnienia obejmują odpowiedzi HTML aplikacji.

## Wyniki i kryteria

Każdy stan jest odtwarzany w motywie jasnym i ciemnym przy 1440 × 1080, 390 × 844 i 320 × 640. Przy 320 × 640 skrypt podwaja obliczoną czcionkę i liczbową wysokość wiersza tekstu w obszarze dokumentu. Szerokość CSS i rozmiary urządzenia nadal odpowiadają 320 × 640. Pomiar powiększa tekst, więc odtwarza inny warunek niż zoom całej strony lub gest szczypania.

- `report.json` zapisuje wersje, adres i kroki stanu, naruszenia i przypadki do ręcznej oceny axe oraz rozmiary czcionek i cele interakcji. Prostokąt celu dla przycisku radiowego i pola wyboru obejmuje jego etykietę. Liczniki poniżej 24 i 48 px służą do porównania, a ocena WCAG wymaga także sprawdzenia odstępów i wyjątków.
- `rows.entry` i `rows.proposal` zawierają łączną liczbę renderowanych rekordów, wymiary każdego rekordu i liczbę rekordów widocznych w całości od początku przewinięcia. Widoczność uwzględnia obszar przeglądarki i przewijane kontenery nadrzędne.
- Katalogi poszczególnych profili zawierają pełny PNG i migawkę ARIA Playwright dla każdego stanu. Porównuj te same nazwy stanów, motywy, rozmiary i wersję przeglądarki.
- Tryb sprawdzeń kończy się kodem 1, gdy przepełnienie poziome strony przekracza 1 px, kontrolka lub badana długa treść jest przycięta albo axe zgłasza naruszenie `serious` lub `critical`. Dla każdego przepełnienia w logu znajdziesz profil i nazwę przykładu, liczbę nadmiarowych pikseli strony oraz selektory i wymiary przyciętych elementów. Sprawdź również krój pisma dostępny w systemie, w którym wystąpił problem. `--report-only` zapisuje te same ustalenia i pomija te trzy warunki zakończenia. Błąd przygotowania lub utrwalenia stanu kończy oba tryby kodem różnym od zera.

Ręcznie przeglądaj kolejność fokusu, komunikaty i wyniki oznaczone przez axe jako niejednoznaczne. [Scenariusze interakcji Playwright](testing.md#playwright-i-zrzuty-ekranu) sprawdzają zapis, powrót i nawigację. Ekrany OAuth poza Librusem, natywne menu przeglądarki, fizyczne urządzenia i czytniki ekranu wymagają osobnego sprawdzenia.

## Material 3 Expressive w wersji 0.2.0

Na [ekranie startowym telefonu](assets/agenda-priority.png) widać jedną zmianę godziny, dwa przyciski i dwa pełne terminy. Licznik przy „Decyzjach” pokazuje trzy sprawy, a „Jeszcze 2” prowadzi do całej kolejki. Na komputerze [agenda przed zmianą](https://github.com/pbuchman/librus-calendar/blob/4cdf3b80a4fdcc8ad2be99d600ee93145a751d88/docs/assets/agenda.png) i [agenda po zmianie](assets/agenda.png) pokazują tę samą fikcyjną ofertę. Porównaj także [poprzedni formularz](https://github.com/pbuchman/librus-calendar/blob/4cdf3b80a4fdcc8ad2be99d600ee93145a751d88/docs/assets/extracurricular-review.png) z [formularzem w tym wydaniu](assets/extracurricular-review.png).

Pomiary wykonano w Chrome 159 na macOS, z Playwright 1.63.0 i axe-core 4.10.3. Baza to `4cdf3b8`. Oba przebiegi korzystają z tych samych nazw stanów, fikcyjnych danych i zegara. Wynik obejmuje widoczną część okna od początku strony, z wyłączeniem powierzchni zajętej przez dolną nawigację. Zrzut całej strony utrwala pasek w pierwszym położeniu. W działającej aplikacji zawartość pod nim można odsłonić przewijaniem.

| Miara | Przed | Po |
| --- | ---: | ---: |
| Pełne wpisy na 1440 × 1080, `default` / `audit` | 6 / 5 | 5 / 4 |
| Pełne wpisy na 390 × 844, `default` / `audit` | 3 / 2 | 2 / 2 |
| Pełne wpisy na 320 × 640 przy tekście 200% | 0 / 0 | 0 / 0 |
| Wysokość pierwszej karty odwołania w Decyzjach na 390 × 844 w px | 1154,5 | 1200,7 |
| Wybory potrzebne do zatwierdzenia zmiany bez edycji | 2 | 2 |
| Pełne wiersze archiwum lokalnego na 1440 × 900 | 5 | 5 |
| Poziome przepełnienie stron HTML lub przycięte kontrolki | 0 | 0 |
| Naruszenia poważne i krytyczne zgłoszone przez axe | 0 | 0 |

Wyróżniona sprawa zajmuje miejsce jednego pełnego wpisu w podstawowym scenariuszu na obu ekranach i w rozszerzonym na komputerze. Na telefonie przy trzech decyzjach liczba pełnych terminów pozostała taka sama. W scenariuszu `audit` na 390 × 844 px przycisk „Otwórz decyzję” zajmuje zakres od 470 do 514 px od góry, pierwszy termin kończy się na 641 px, a nawigacja zaczyna się na 770 px. Większy tekst wymaga przewijania. Gdy nie ma miejsca na stały pasek, nawigacja znajduje się pod nazwą aplikacji.

Po otwarciu propozycji rodzic czyta porównanie pól przed zatwierdzeniem. Pełny wpis z przypomnieniami można rozwinąć. W przykładzie zmiany godziny z 16:00 na 17:00 karta ma 1759 px wysokości. Test po pierwszym wyborze przewinął ją o 1252 px do przycisku „Tak, zaktualizuj”. Drugi wybór zachował zgodę i przekazał zmianę do kolejki. Sprawdzono też, że przycisk ukryty po ręcznym przewinięciu pod dolny pasek nie reaguje na Enter ani spację, a po odsłonięciu wysyła jedno żądanie.

Pełny audyt obejmuje 330 dokumentów HTML i sześć odpowiedzi JSON panelu oraz 184 stany [podglądu lokalnego](material-viewer.md). W dodatkowym pomiarze w Chrome przy 390 × 844 px w obu motywach przycisk „Otwórz decyzję” zmieniał wypełnienie po najechaniu. Naciśnięcie dodawało wewnętrzny obrys i zmniejszało zaokrąglenie. Przy ograniczonym ruchu obrys pojawiał się od razu, a kształt pozostawał taki sam. W obu trybach położenie i rozmiar przycisku były stałe przez cały pomiar.

Przy 320 px mieści się pięć kolumn oceny. Po powiększeniu tekstu klawiaturą można przewijać samą tabelę. Próby nawigacji uwzględniają zmianę orientacji i powiększenie obrazu do 2×. Dwie niezależne próby [instrukcji komponentów](material.md#przykład-bez-trasy) dały po obu etapach zgodny kod, obraz, drzewo dostępności i obsługę klawiaturą.

W Chrome na Ubuntu 24.04 z krojem DejaVu Sans przy 320 px i tekście 200% odnośnik „Decyzje do podjęcia” z licznikiem potrzebował 268 px w polu szerokim na 264 px. Dotyczyło to Agendy i wyboru kalendarza w obu motywach. Strona zachowywała szerokość 320 px nawet wtedy, gdy treść wychodziła poza obszar odnośnika. Po zarezerwowaniu miejsca na cyfrę ponowna próba wszystkich 48 wariantów panelu z zestawu CI przeszła bez przepełnień.

Wyniki axe do oceny ręcznej w panelu dotyczyły kontrastu znaków graficznych. Sprawdzono oznaczenia w jasnym i ciemnym motywie oraz towarzyszące im nazwy. Zewnętrzne okno Google, urządzenia fizyczne i czytniki ekranu pozostają poza tym pomiarem. Testy integracji używają atrap. Zrzuty przedstawiają wyłącznie fikcyjne dane.

## Pierwsza migracja do Material 3 przed wersją 0.2.0

Punktem odniesienia jest [agenda sprzed migracji](https://github.com/pbuchman/librus-calendar/blob/98faa90d87b6284222645795f7bd015cf0bda469/docs/assets/agenda.png). [Nowa agenda](https://github.com/pbuchman/librus-calendar/blob/4cdf3b80a4fdcc8ad2be99d600ee93145a751d88/docs/assets/agenda.png) i [formularz](https://github.com/pbuchman/librus-calendar/blob/4cdf3b80a4fdcc8ad2be99d600ee93145a751d88/docs/assets/extracurricular-review.png) używają tych samych fikcyjnych danych. Pomiar dotyczy pierwszego ekranu w Chrome 159 na macOS, bez przewijania. Ilustracje w dokumentacji są kadrowane na granicy wiersza.

| Miara | Przed | Po |
| --- | ---: | ---: |
| Pełne wpisy na 1440 × 1080, zestaw podstawowy / rozszerzony | 5 / 4 | 6 / 5 |
| Pełne wpisy na 390 × 844, te same zestawy | 3 / 2 | 3 / 2 |
| Pełne wpisy na 320 × 640 przy tekście 200% | 0 / 0 | 0 / 0 |
| Wysokość pierwszej karty decyzji na 390 × 844 w px | 1110,5 | 1154,5 |
| Akcje od agendy do zatwierdzenia jednej propozycji bez edycji | 2 | 2 |
| Próby z poziomym przepełnieniem lub obcięciem w HTML | 38 | 0 |
| Pełne wiersze archiwum lokalnego na komputerze | 3 | 5 |

Pilotaż objął agendę, szczegół i decyzję z edycją, walidacją, przywróceniem i powrotem. W osobnym podglądzie sprawdzono przejście od listy do szczegółu. Dopiero po poprawieniu zawijania statystyk rozszerzono migrację. Karta decyzji na telefonie wymaga przewijania w obu wersjach. Przy dużym tekście priorytetem jest dostęp do całej treści i czynności.

Porównanie obejmuje 330 prób HTML i sześć technicznych zrzutów JSON panelu oraz 184 próby lokalnej ewaluacji. W końcowym HTML obu interfejsów axe nie zgłosił naruszeń poważnych ani krytycznych. Pomiary nie obejmują zewnętrznego okna Google ani fizycznego urządzenia.
