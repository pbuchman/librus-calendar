# Testy i demo offline

[Dokumentacja](README.md)

Do sprawdzenia logiki aplikacji użyj testów `unittest` z fikcyjnymi danymi. Do sprawdzenia zachowania w przeglądarce uruchom demo na tymczasowej bazie i przejdź odpowiedni scenariusz ręcznie lub w Playwright. Oczekiwane zachowanie agendy i reguły decyzji opisuje [produkt](product.md).

## Testy jednostkowe i integracyjne

Uruchamiaj polecenia z katalogu głównego repozytorium po przygotowaniu środowiska Python 3.12 z `requirements.lock`. Na macOS zastosuj ustawienia katalogu tymczasowego i GNU Coreutils opisane w [środowisku deweloperskim](development.md).

```sh
.venv/bin/python scripts/run_tests.py
```

Tego polecenia używa CI na Linuksie. [Skrypt](../scripts/run_tests.py) uruchamia dwie grupy testów w osobnych procesach. Każda grupa przed wykryciem testów dostaje własny tymczasowy katalog `HOME` i środowisko bez odziedziczonych zmiennych `LIBRUS_*`. Dotyczy to też pojedynczej grupy wybranej przez `--group 0` lub `--group 1`.

Przy diagnozowaniu błędu można uruchomić cały zestaw kolejno w jednym procesie.

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Bezpośredni `unittest` omija skrypt. Do testu CLI, który korzysta z domyślnej lokalizacji konfiguracji, dodaj dekorator `@isolated_test_environment()` z `scripts.run_tests`. Jest to ważne także przy celowo wywołanym błędzie startu, bo `sync` wczytuje ustawienia raportowania przed sprawdzeniem profilu Google. W [testach SentryBox](../tests/test_sentrybox.py) używaj jawnie wskazanego katalogu z fikcyjną konfiguracją i atrapy transportu HTTP.

Do testów celowanych podaj wzorzec z tabeli jako argument `-p`. Cudzysłowy pozostawiają rozwinięcie wzorca programowi `unittest`.

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_agenda*.py' -v
```

| Obszar | Wzorce plików do osobnych uruchomień |
| --- | --- |
| Pobieranie i prezentacja źródeł, ponowienia odczytu i luki w pobieraniu | `test_source_collectors.py`, `test_librus_read_retry.py`, `test_sources_web.py`, `test_collection_gap_history.py` |
| Walidacja i materializacja agendy, wersje źródeł, ponowne użycie planu i podgląd | `test_agenda*.py`, `test_responses_planner.py` |
| Bezpośrednia synchronizacja, tożsamość kalendarza i rozliczanie niepewnych zapisów | `test_direct_worker.py`, `test_google_calendar.py`, `test_google_binding.py`, `test_google_oauth.py` |
| Decyzje rodzica, oferty i formularze, w tym wybór kalendarza z atrapą Google | `test_human_event_decisions.py`, `test_offer*.py`, `test_review_form*.py`, `test_google_picker_web.py` |
| Logowanie, ponowienie pierwszego GET i grupowanie błędów | `test_login_retry.py`, `test_source_incidents.py`, `test_sentry*.py` |
| Stan aplikacji, historia prób i monitoring | `test_health_state.py`, `test_activity*.py`, `test_sync_incidents.py`, `test_monitoring.py` |
| Izolacja i powtarzalność demo, widoki agendy, panel porównań | `test_demo.py`, `test_agenda_web.py`, `test_evaluation_panel.py` |
| Kontrola historii Git, w tym adres projektu w polu e-mail autora tagu i wykrywanie adresów w treści adnotacji | `test_public_tree.py` |
| Zabezpieczenia instalatorów i wdrożeń w sztucznym środowisku | `test_installers.py`, `test_deployment.py`, `test_release_dev.py` |

Na fikcyjnym transporcie sprawdź, czy po timeoutcie pierwszego GET i poprawnej odpowiedzi klient wysyła dane logowania tylko raz. Przy dwóch awariach odróżnij przyczynę pierwszej próby od końcowego incydentu. Timeout przy wysyłaniu danych logowania ma zakończyć próbę bez ponowienia POST. W raportach SentryBox porównaj klucze grupowania dla różnych kroków logowania i dla obu faz timeoutu. Wartości poświadczeń, adresy żądań i tekst wyjątków muszą pozostać poza raportem.

Część starszych testów, m.in. `test_codex_diagnostics.py` i `test_runtime.py`, korzysta z implementacji `tests/legacy_codex_runtime.py` przechowywanej na potrzeby regresji. Nazwa metody zaczynająca się od `test_legacy` może również oznaczać przypadek zgodności ze starszymi danymi w aktualnej ścieżce. Bezpośredni przepływ z Librusa przez Responses API do Google Calendar sprawdzają m.in. `test_direct_worker.py`, `test_responses_planner.py` i `test_google_calendar.py`. Testy podmieniają transport lub klientów.

Przy [ponowieniu odczytu ogłoszeń](contracts.md#źródła-i-checkpoint) sprawdź na fikcyjnych odpowiedziach trzy sytuacje. Po resecie i poprawnej odpowiedzi lista ma być kompletna. Po dwóch awariach ma pozostać jedna blokująca luka listy z diagnostyką obu prób. Gdy serwer odrzuci żądanie, klient ma zakończyć odczyt po pierwszej próbie, także przy przerwanym pobieraniu treści błędu.

W [testach ponowienia odczytu](../tests/test_librus_read_retry.py) zasymuluj zerwanie połączenia podczas pierwszego `GET /terminarz`. Po dwóch sekundach ma nastąpić dokładnie jedna dodatkowa próba. Poprawna odpowiedź pozwala zebrać obie listy w tym samym przebiegu. Gdy po przekroczeniu czasu odczytu druga próba kończy się resetem połączenia, sprawdź dwie blokujące luki i oddzielne przyczyny obu prób. Odrzucenie żądania przez serwer ma zakończyć odczyt od razu. Sprawdź też liczbę wywołań podczas przywracania widoku, które korzysta z tego samego adresu.

## Odtwarzanie błędu terminarza

Zacznij od poprawnej fikcyjnej strony i zmień jedną rzecz zgodnie z obrysem z diagnostyki. Dodatkowy formularz lub kontrolkę wstaw w odpowiednim miejscu strony. Do `calendar_page(events={16: fragment})` przekaż mapę numerów dni na fragmenty HTML. Dla 16 maja fragmentem może być jeden lub kilka wierszy `<tr>…</tr>` albo `<tbody>` z wierszami. Funkcja sama dodaje tabelę dla każdego dnia. Zakres podany parserowi musi obejmować zmienioną komórkę.

```sh
PYTHONPATH=tests .venv/bin/python - <<'PY'
from datetime import date

from app.source_collectors import SourceCollectionError, parse_calendar_month
from test_source_collectors import calendar_cell, calendar_page

period = dict(start=date(2028, 5, 1), end=date(2028, 5, 31))
valid = calendar_page(events={16: calendar_cell()})
_, entries = parse_calendar_month(valid, **period)
assert len(entries) == 1

for expected, html in (
    ("calendar_form_count", valid.replace("</body>", "<form></form></body>")),
    ("calendar_identity_unverified", calendar_page(events={16: calendar_cell(route=None)})),
):
    try:
        parse_calendar_month(html, **period)
    except SourceCollectionError as error:
        assert error.diagnostic_code == expected, error.diagnostic_code
        print(error.diagnostic_code)
    else:
        raise AssertionError(f"Oczekiwano {expected}")
PY
```

Kod `calendar_form_*` oznacza, że walidacja zatrzymała się przed odczytem komórek. W obrysie porównaj liczbę formularzy i przypisanie kontrolek. Przy `calendar_identity_unverified` lub `calendar_detail_route_invalid` porównaj ścieżkę znaczników, liczbę komórek w wierszu i kategorie atrybutów. Nieznana kategoria sama nie rozstrzyga przyczyny.

W [testach parsera](../tests/test_source_collectors.py) sprawdź akceptowane wiersze i odrzucenie podobnych struktur, w tym formularz nachodzący na tabelę. Dwa testy kolektora potwierdzają obsługę rozpoznanego pola języka i pominięcie formularza ocen przy zmianie miesiąca. [Testy diagnostyki](../tests/test_failure_diagnostics.py) pokazują, które kody i elementy obrysu pozostają widoczne bez treści i wartości.

```sh
PYTHONPATH=tests .venv/bin/python -m unittest -v \
  test_source_collectors.CalendarParserTests \
  test_source_collectors.SourceCollectionTests.test_recognized_external_language_select_is_not_a_class_selector \
  test_source_collectors.SourceCollectionTests.test_calendar_collects_and_restores_with_an_unrelated_grade_form \
  test_failure_diagnostics.FormDiagnosticsTests
```

## Demo i szybkie sprawdzenie interfejsu

```sh
.venv/bin/python scripts/ui_fixture.py --scenario default
```

Otwórz [lokalne demo](http://127.0.0.1:8795). Serwer nasłuchuje na `127.0.0.1` i tworzy tymczasową bazę SQLite od nowa przy każdym uruchomieniu. Korzysta z jawnej konfiguracji i ustalonego zegara. Wariant domyślny zaczyna się 6 marca 2030 r. o 10:15 czasu warszawskiego. Nauczyciele, źródła, wyniki analizy i historia synchronizacji są fikcyjne. Zakończ własny proces przez Ctrl+C, aby usunąć stan demo. Gdy port jest zajęty lub chcesz zmienić wariant, uruchom np. `.venv/bin/python scripts/ui_fixture.py --port 8796 --scenario audit` i użyj [portu 8796](http://127.0.0.1:8796).

Sprawdź odpowiedzi HTTP wariantu `default` w drugim terminalu.

```sh
(
  set -e
  DEMO_URL=http://127.0.0.1:8795
  for page in / /review /sources /messages /messages/demo-trip /activity /preview; do
    curl --noproxy 127.0.0.1 --fail --silent --show-error \
      --output /dev/null --write-out '%{http_code} %{url_effective}\n' "$DEMO_URL$page"
  done
)
```

Oczekuj odpowiedzi 200 dla każdej strony. Ten przebieg sprawdza dostępność tras. Zachowanie po kliknięciu i skutki decyzji sprawdzaj w przeglądarce.

1. Na **Agendzie** przejdź z wyróżnionej decyzji do jej karty. Sprawdź, czy licznik w menu obejmuje wszystkie decyzje, a **Jeszcze** podaje liczbę pozostałych i otwiera pełną listę. Sprawdź też odnośnik, gdy karta znajduje się na drugiej stronie `/review`. Najbliższe terminy w agendzie prowadzą do szczegółów sprawy i źródła. Po powrocie sprawdź pozycję i fokus. W stanie `audit` jest kilka kart i pozycja bez daty. Wypróbuj też edycję i odświeżenie statusu w trakcie pracy nad formularzem.
2. Na `/sources` przefiltruj wiadomości, ogłoszenia i terminarz. Otwórz sprawę wyjścia do planetarium z `/preview` w wariancie `default`. Zobaczysz jedno działanie powiązane z trzema źródłami. Osobna karta klubu szachowego pokazuje wcześniejsze odrzucenie udziału. Podgląd pokazuje czas zebrania źródeł i przygotowany plan bez formularza zatwierdzenia. Załączniki są oznaczane jako nieodczytane.
3. Na `/review` w wariancie `default` otwórz ofertę pierwszej pomocy. Demo pokazuje zachowaną grupę alternatywnych terminów. Nowa oferta jednego z kilku terminów daje jedno przypomnienie z listą w opisie, zgodnie z [regułą produktu](product.md#co-pojawia-się-w-kalendarzu). W formularzu demo można wybrać 9 lub 12 marca. Oba terminy są początkowo niezaznaczone, a miniony 5 marca pozostaje w historii grupy. Wybierz przyszły termin. Powinna zostać zakolejkowana tylko wybrana opcja, oferta powinna zniknąć z kolejki, a decyzja pozostać widoczna po odświeżeniu na `/messages/demo-training-choice`. W świeżej sesji sprawdź **Odrzuć całą ofertę** bez zaznaczania daty. Dwa spotkania cyklu na `/messages/demo-training-series` mają osobne decyzje.
4. W wariancie `failure` otwórz „Wycieczkę klasy”. Sprawdź, czy historia pokazuje wcześniejsze odrzucenie, a bieżąca karta wyjaśnia potwierdzenie wyjazdu w nowym terminie. Przed akceptacją wycieczka pozostaje do decyzji.
5. W tym samym wariancie wybierz termin oferty „Pracownia A” i sprawdź zachowanie po konflikcie zapisu. Ponownej decyzji w grupie wymaga tylko wybrany termin. Na `/activity` sprawdź awarię, odzyskanie oraz niepewny wynik zapisu. Powtórz na wąskim ekranie, przechodząc między kontrolkami klawiaturą.

### Granica czasu wyróżnionej decyzji

Użyj fikcyjnej otwartej oferty z terminem dziś o 12:00 i drugim jutro oraz osobnej propozycji z terminem dziś o 13:20. Wszystkie godziny są warszawskie.

| Chwila kolejnego odczytu | Wyróżnienie i liczniki |
| --- | --- |
| 11:59 | Oferta jest pierwsza. Licznik w menu pokazuje 2, a na Agendzie widać **Jeszcze 1**. Terminy oferty czekają na wybór. |
| 12:00 | Osobna decyzja ma pierwszeństwo. Oferta zostaje w kolejce z jutrzejszą opcją, więc oba liczniki zachowują wartości. |
| 13:20 | Oferta znów jest pierwsza. Licznik w menu pokazuje 1, a odnośnik **Jeszcze** znika. |

Sprawdź, że odczyty zachowują kolejność i kotwice nadal dostępnych kart na `/review` oraz stan decyzji w bazie. W wariancie `empty` sprawdź brak wyróżnienia i licznika. Luki w pobieraniu i sprawy bez aktualnej propozycji nadal mogą dawać komunikaty. [Testy czasu](../tests/test_decision_expiry.py) · [Testy widoku](../tests/test_agenda_view.py) · [Testy panelu](../tests/test_agenda_web.py).

W Decyzjach sprawdź różnice pól i skutek działania bez otwierania szczegółów. Gdy widać różnice i poprzedni wpis, rozwiń **Pełny wpis** klawiszem Enter. Sprawdź wartości, przypomnienia oraz datę odczytu. Zwiń blok spacją. Na stronie szczegółów wpis jest widoczny od razu.

Porównaj aktualizację „Turniej szkolny” o 16:00 na „Turniej międzyszkolny” o 17:00. Karta i wiersz Agendy pokazują oba tytuły i obie godziny. Po dodaniu pilniejszej decyzji wiersz nadal pokazuje pełną zmianę. Przy samej zmianie godziny wpisu z prefiksem `[Librus] 📅` porównanie pokazuje tylko obie godziny. Przy aktualizacji bez danych o dotychczasowym wpisie karta pokazuje „Zmiana do sprawdzenia” oraz „Brak danych” po stronie obecnej wartości. [Testy priorytetu Agendy](../tests/test_agenda_priority.py).

### Nawigacja i dostępność

Na komputerze przejdź przez menu po lewej. Na telefonie sprawdź pasek u dołu oraz dostęp do ostatniego elementu każdej strony. W wariancie `audit` na widoku 390 × 844 px z domyślnym rozmiarem tekstu sprawdź bez przewijania **Spotkanie z autorem** ze zmianą 16:00 → 17:00, **Jeszcze 2** i co najmniej jeden pełny wpis agendy z jego odnośnikiem. Przy szerokości 320 px, tekście powiększonym do 200% lub niskim oknie sprawdź, czy można przewinąć całą treść, menu i formularze, a przyciski pozostają czytelne i dostępne. Z klawiatury sprawdź widoczny fokus, przejście do właściwej sekcji i jej oznaczenie. Ustawienie ograniczenia ruchu powinno wygasić ruch dekoracyjny.

Wejdź w **Źródła → Wiadomości** i wróć z treści wiadomości. W **Stanie** sprawdź zakładki **Aktywność**, **Podgląd** i **Diagnostyka**, która otwiera szczegóły w rozwinięciu **Sterowanie**. Wypróbuj **Kalendarz Google**, gdy jest dostępny. W wariancie ewaluacji sprawdź przejścia między listą, przebiegiem i sprawą. Na instancji PROD sprawdź brak zakładki **Ewaluacja** oraz niedostępność jej tras zgodnie z [procedurą weryfikacji instancji](operations.md#rutynowe-wydanie-dev-i-prod). Szczegóły widoków obejmuje [audyt dostępności](material-audit.md).

### Warianty demo

| Wariant | Dane i przebieg |
| --- | --- |
| `default` | Osiem fikcyjnych wiadomości, zapisany podgląd, zachowana grupa terminów pierwszej pomocy i osobna decyzja o robotyce. Przycisk **Sprawdź teraz** przyjmuje żądanie bez uruchamiania synchronizacji. |
| `audit` | 52 materiały, sześć zapisanych wpisów, karty decyzji o terminie i odwołaniu, oferta z wyborem oraz sprawa bez daty. |
| `empty` | Pusta agenda, brak podglądu i 24 udane próby bez zmian. |
| `failure` | Awaria i odzyskanie, niepewny wynik zapisu oraz konflikt po wyborze terminu oferty. |
| `history` | Druga strona decyzji, różne okresy historii, zmiana czasu i ręczna próba po opuszczonym uruchomieniu planowym. |
| `evaluation`, `evaluation-empty` | Fikcyjny panel porównań z przykładowymi wynikami lub pustą listą. |

W wariantach innych niż `default` **Sprawdź teraz** przesuwa zegar o sekundę i zapisuje lokalną próbę na danych fikcyjnych. Wstrzymanie zapisów pozwala sprawdzić, które skutki czekają na wznowienie. Osobny test izolacji demo sprawdza brak odczytów prywatnej konfiguracji i inicjalizacji rzeczywistych klientów, a także powtarzalność wiadomości, decyzji, zegara i wpisów.

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_demo.py' -v
```

## Spójność widoków

Zacznij od [przewodnika Material 3 Expressive](material.md), [audytu Chrome i axe](material-audit.md) oraz [testów lokalnego podglądu](material-viewer.md). Testy struktury i negatywne przykłady wykonuje również zwykły zestaw offline. Do ruchu klawiaturą, zmiany pozycji i operacji formularzy używaj scenariuszy demo.

## Playwright i zrzuty ekranu

Node.js i Playwright służą do testów przeglądarkowych lokalnie i w CI. CI sprawdza osiem stanów panelu w sześciu profilach i cały lokalny podgląd w czterech profilach przy budowie nowego wheel. Poniższy skrypt w Bash lub Zsh używa sprawdzonej wersji Playwright i zainstalowanego Google Chrome na Macu. Gdy plik Chrome jest niedostępny, pobiera Chromium do katalogu próby. Instalację narzędzi i wyniki wszystkich wariantów trzyma poza repozytorium. Jednorazowe pobranie zależności wymaga internetu. Renderer uruchamia własny serwer demo, więc port 8796 musi być wolny.

```sh
(
  set -e
  QA="$(mktemp -d "${TMPDIR:-/tmp}/librus-qa.XXXXXX")"
  printf 'Wyniki w %s\n' "$QA"
  npm install --ignore-scripts --no-audit --prefix "$QA/tools" playwright@1.63.0
  browser="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
  if [ ! -x "$browser" ]; then
    printf 'Brak Chrome pod wskazaną ścieżką. Używam Chromium z Playwright.\n'
    export PLAYWRIGHT_BROWSERS_PATH="$QA/browsers"
    "$QA/tools/node_modules/.bin/playwright" install chromium
    browser=""
  fi
  result=0
  for variant in default audit empty failure history evaluation evaluation-empty; do
    .venv/bin/python scripts/render_demo.py --port 8796 --scenario "$variant" \
      --playwright-module "$QA/tools/node_modules/playwright" --browser-executable "$browser" \
      --output "$QA/$variant/images" --qa-output "$QA/$variant/proof" || result=1
  done
  exit "$result"
)
```

Przy innej lokalizacji Chrome lub Chromium wpisz w `browser` właściwą ścieżkę do pliku wykonywalnego. `--node` wybiera inną instalację Node.js. Do pojedynczej próby ogranicz listę w pętli do wybranego wariantu.

Opcja `--probe` uruchamia wycinek scenariusza w tym samym Chrome i na tych samych fikcyjnych danych. Do diagnozy wybierz jedną parę argumentów i osobny katalog wynikowy. Po poprawce uruchom pełny wariant bez `--probe`.

| Argumenty | Co musi być widoczne w dowodach |
| --- | --- |
| `--scenario audit --probe priority` | [Pierwszy ekran Agendy](assets/agenda-priority.png), liczba pełnych terminów, dwie akcje zatwierdzenia, osobno przewinięcie i powrót po zmianie priorytetu. |
| `--scenario audit --probe mobile-focus` | Przy powiększeniu gestem do 2× Tab i Shift+Tab odsłaniają etykiety, natywne kontrolki i obrys fokusu. |
| `--scenario history --probe covered-decision` | Enter i spacja przy ręcznym przesunięciu przycisku pod pasek nie wysyłają formularza. Po odsłonięciu przycisku zatwierdzenie daje jedno żądanie. |

Sprawdzenia obejmują nawigację, fokus, kontrast, widoczność i dostępność kontrolek, zachowanie szkicu i ponowne wykonanie decyzji w izolowanej bazie. Renderer przerywa przy nieoczekiwanych żądaniach zewnętrznych lub błędach przeglądarki. Raport `checks.json` i zrzuty z kontroli znajdziesz w katalogu `proof` wariantu. W wariancie `audit` powiększenie gestem do 2× zmniejsza widoczny wycinek bez ponownego ułożenia tekstu. Gdy linia długiego odsyłacza do sprawy jest szersza od tego wycinka, test sprawdza początek, obrys fokusu oraz możliwość odczytania reszty po przesunięciu widoku bez utraty fokusu. Po błędzie sprawdź kod zakończenia i komunikat. Jeśli błąd wystąpił w kontroli agendy, `incomplete.json` i `last-state.png` pokazują ostatni zarejestrowany etap. Wybór kalendarza w wariancie `audit` korzysta z właściwego szablonu z podstawionymi danymi. Osobno `test_google_picker_web.py` sprawdza skutki formularzy z atrapą dostawcy.

Wariant `default` odtwarza [cztery zrzuty panelu i ilustrację tygodnia](#demo-na-ekranach). Aby je zaktualizować, uruchom tylko ten wariant z `--output docs/assets`. To domyślny katalog renderera, więc do sprawdzeń przekazuj jawny `--output` poza repozytorium. `--qa-output` określa katalog oddzielnych zrzutów i raportu. Bez tego argumentu renderer zapisuje je w `librus-demo-qa` w systemowym katalogu tymczasowym.

Przeglądarka ma okno 1440 × 1080 px na komputerze i 390 × 844 px w podstawowej próbie mobilnej. Do dokumentacji trafiają obrazy z komputera. Renderer pokazuje całą skrzynkę, a w agendzie, wiadomości i decyzjach dobiera wysokość kadru do treści. Po odświeżeniu obrazów sprawdź, czy widać oznaczenie danych fikcyjnych, pełne wiersze oraz przyciski decyzji. Wygląd może się różnić zależnie od czcionek i wersji przeglądarki.

## Typowe problemy

| Objaw | Co sprawdzić |
| --- | --- |
| Błąd bezpiecznej ścieżki lub pliku w testach na macOS | `/var` i `/tmp` prowadzą przez dowiązania do `/private`. Kod chroniący konfigurację i stan odrzuca ścieżki z dowiązaniami. Ustaw fizyczny `TMPDIR` zgodnie z [konfiguracją środowiska](development.md). Jeżeli odtwarzasz próbę z własnym izolowanym katalogiem domowym, użyj jego fizycznej ścieżki ustalonej przez `pwd -P` jako wartości `HOME` dla tego procesu. |
| `stat: illegal option` lub inny błąd testu skryptu linuksowego na macOS | Sprawdź przez `stat --version`, czy `PATH` daje pierwszeństwo GNU `stat`. Instalatory wywołują `stat -c`, więc potrzebują GNU `stat` pod nazwą `stat`. |
| `ModuleNotFoundError` przy uruchamianiu konkretnego modułu testów | Użyj `discover -s tests -p 'nazwa_pliku.py'` albo dodaj `PYTHONPATH=tests` przy podawaniu nazwy klasy lub metody. Sprawdź też interpreter i zależności z lockfile. |
| Sporadyczny błąd w `ProcessObservationTests.test_write_spawn_error_is_safe_but_postspawn_io_error_is_uncertain` | Starszy test czeka 100 ms na wpis fikcyjnego podprocesu. Opóźniony start pod obciążeniem może zmienić zaobserwowany wynik. Powtórz sam test poniższym poleceniem i zbadaj, która asercja zawiodła. Zachowaj pierwotny wynik i potraktuj powtarzalną porażkę jako usterkę do wyjaśnienia. |
| Port jest zajęty lub Playwright nie uruchamia przeglądarki | Zatrzymaj własny serwer albo użyj innego portu. Sprawdź ścieżkę modułu Playwright, instalację Chromium i ścieżkę pliku wykonywalnego, jeśli podajesz `--browser-executable`. |
| Playwright czeka na kontrolkę lub podaje inną liczbę kart niż oczekiwana | Otwórz ten sam wariant demo i odtwórz ostatni krok z raportu. Porównaj stan danych i nazwę dostępną kontrolki z asercją. Rozbieżność może wynikać ze zmienionego scenariusza albo ujawniać regresję interfejsu. |

```sh
PYTHONPATH=tests .venv/bin/python -m unittest -v \
  test_codex_diagnostics.ProcessObservationTests.test_write_spawn_error_is_safe_but_postspawn_io_error_is_uncertain
```

## Granice weryfikacji

- Testy repozytorium, demo i renderer sprawdzają kod oraz przygotowane przypadki bez prawdziwych kont, wiadomości i połączeń z usługami. Fikcyjny ekran wyboru kalendarza i wyniki planu potwierdzają zachowanie interfejsu z podstawionymi danymi. Urządzenie fizyczne, czytnik ekranu, inne silniki przeglądarek i działanie usług wymagają oddzielnego sprawdzenia.
- Na rzeczywistym profilu `agenda-preview` i `sync --dry-run` korzystają z dostępnych w SQLite źródeł zweryfikowanego ucznia, również z danych zapisanych podczas częściowego pobrania. Blokujący brak może wyłączyć z planowania starszy tekst, którego pobranie nie potwierdziło. Przy ocenie wyniku sprawdź czas pobrania i diagnostykę pokrycia. Podgląd odczytuje aktualny stan Google Calendar i może przekazać treść płatnemu modelowi. Do prób offline wybierz demo lub test z atrapami. Zgodność kont i działanie wdrożenia sprawdzaj według [instrukcji operacyjnej](operations.md).
- Porównania jakości planera na zamrożonym zbiorze oraz pomiary modeli mają odrębną procedurę i zakres danych. Opis zawiera [ewaluacja](evaluation.md).

## Demo na ekranach

Wariant `default` pokazuje stan z 6 marca 2030 r. Wszystkie dane są fikcyjne. [Uruchom demo lokalnie](#demo-i-szybkie-sprawdzenie-interfejsu), żeby samodzielnie przejść te kroki.

### Co już jest w kalendarzu?

Agenda wyróżnia wybór terminu szkolenia pierwszej pomocy i podaje datę i godzinę najbliższego wygaśnięcia opcji. **Jeszcze 3** prowadzi do pełnej listy. Licznik **Decyzji** pokazuje cztery, a przy wyjściu do planetarium widnieje **W kalendarzu**.

![Agenda z wyróżnioną ofertą szkolenia, licznikiem czterech decyzji i najbliższymi terminami](assets/agenda.png)

### Skąd pochodzi termin?

Wejdź w **Źródła → Wiadomości** i otwórz **Wyjście klasy do planetarium**. Na liście widać, które wiadomości wymagają sprawdzenia.

![Osiem wiadomości ze statusami, w tym rozpoznany termin wyjścia do planetarium](assets/inbox.png)

Porównaj godziny w tekście nauczycielki z wpisem w sekcji **Powiązane sprawy**. Wyjście 8 marca obejmuje cały czas od zbiórki o 08:30 do powrotu o 12:00.

![Treść wiadomości o wyjściu i powiązany wpis na 8 marca od 08:30 do 12:00](assets/message-detail.png)

### Jak wygląda tydzień?

**To lokalna ilustracja danych demo.** Powstała poza panelem i Google Calendar. Na 7 marca przypadają termin dostarczenia zgody do 18:00 i spotkanie rodziców o 17:30. Następnego dnia widać wyjście do planetarium. Sobota 9 marca jest pusta, bo szkolenie pierwszej pomocy i warsztaty robotyki wciąż czekają na decyzję.

![Tydzień od 4 do 10 marca z terminem zgody, spotkaniem rodziców i wyjściem do planetarium](assets/calendar-week.png)

### Kiedy potrzebna jest decyzja?

Pozostałe dwie decyzje dotyczą czwartej wiadomości na liście, **Cykl zajęć teatralnych — dwa spotkania**. W zakładce **Decyzje** spotkania 11 i 18 marca mają osobne karty. Na karcie drugiego spotkania rozwiń **Źródła i cytaty**, porównaj godziny i wybierz **Tak, dodaj** albo **Nie, pomiń**. Panel nie wysyła odpowiedzi do szkoły.

![Wiadomość o obu spotkaniach i formularz decyzji na 18 marca od 16:00 do 17:00](assets/extracurricular-review.png)
