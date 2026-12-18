# Demo offline i zrzuty ekranu

[English](demo.md) · [README](../README.pl.md)

Wykonaj [lokalną instalację](../README.pl.md#uruchom-lokalnie), a potem otwórz `http://127.0.0.1:8795`. Jeśli port jest zajęty, dodaj `--port 8796` do polecenia uruchamiającego `scripts/ui_fixture.py` i otwórz `http://127.0.0.1:8796`. Serwer nasłuchuje tylko lokalnie, tworzy nową tymczasową bazę SQLite i usuwa ją po zamknięciu. Korzysta z jawnej konfiguracji i ustalonego zegara, ignorując prywatną konfigurację, katalog domowy i nadpisania kont przez zmienne środowiskowe. Nie tworzy klientów Librusa, Google Calendar ani modelu, nie uruchamia procesu synchronizacji systemd ani nie zapisuje do zewnętrznego kalendarza.

Wszyscy nauczyciele, wiadomości i wyniki analizy są fikcyjni. Zegar wskazuje **6 marca 2030, 10:15 Europe/Warsaw**. Wyświetlany sukces, kopie wydarzeń, cytaty i pochodzenie analizy są danymi demo, a nie dowodem działania usług. Każdy zrzut zawiera widoczne **„Demo — dane fikcyjne / fictional data”**.

| Zrzut | Źródło |
| --- | --- |
| `assets/inbox.png` | Rzeczywista skrzynka aplikacji, siedem fikcyjnych wiadomości napisanych od podstaw |
| `assets/message-detail.png` | Rzeczywisty szczegół wiadomości i fikcyjne rozpoznanie wyjścia do planetarium |
| `assets/extracurricular-review.png` | Rzeczywista karta wyboru terminu jednej oferty szkolenia pierwszej pomocy, w tym miniony nieaktywny termin |
| `assets/calendar-week.png` | Osobna lokalna ilustracja HTML na podstawie tych samych danych; **nie jest funkcją kalendarza aplikacji ani zrzutem Google Calendar** |

Ilustracja kalendarza zawiera szkolne wyjście, spotkanie rodziców i całodniowy termin dostarczenia zgody. Robotyka pozostaje niezatwierdzona i nie pojawia się na niej. Zatwierdzenie propozycji zmienia wyłącznie tymczasową bazę; funkcja synchronizacji demo niczego nie wykonuje.

## Wypróbuj jedną ofertę z terminami do wyboru

Otwórz `/messages/demo-training-choice` w lokalnym demo. Termin 5 marca jest już nieaktywny. Do wyboru są 9 i 12 marca, bez domyślnego zaznaczenia. Wybierz jedną datę i naciśnij **Dodaj wybrany termin**. Karta oznaczy ją jako **Wybrany · Czeka na zapis** i zamknie pozostałe opcje. Aby sprawdzić odrzucenie oferty, uruchom demo ponownie i naciśnij **Odrzuć całą ofertę** bez zaznaczania daty.

Otwarta oferta liczy się w kolejce `/review` jako jedna pozycja. Po decyzji znajdziesz ją w wiadomości źródłowej. Odświeżenie zachowuje decyzję. Ponowne uruchomienie przywraca fikcyjne dane początkowe. Demo zapisuje wybór w tymczasowej bazie SQLite i ma wyłączone zapisy do kalendarza.

### Co się dzieje z podłączonym kalendarzem?

Rzeczywista synchronizacja przygotowuje odrębną trwałą operację dla zatwierdzonego wyboru. Gdy zapisy są włączone, proces synchronizacji może ją wysłać. Jeśli zapis mógł się udać, ale nie można go potwierdzić, dziennik zachowuje operację jako niepewną. Kolejna synchronizacja sprawdza kalendarz w trybie odczytu: pasujący wpis należący do aplikacji potwierdza zapis, a brak dopasowania nie pozwala wysłać ponownego żądania utworzenia. Jeśli wybrany termin wróci do sprawdzenia z powodu konfliktu, pozostałe pozostają zamknięte. Niejednoznaczne propozycje zastępcze po wcześniejszej decyzji można odrzucić, ale nie zatwierdzić. Zobacz [bezpieczeństwo zapisu](architecture.pl.md#decyzje-i-bezpieczeństwo-zapisu) i [test wznowienia na danych fikcyjnych](../tests/test_direct_worker.py#L237-L251).

Osobna wiadomość `/messages/demo-training-series` opisuje dwa spotkania cyklu teatralnego. Pozostają zwykłymi osobnymi propozycjami; cykl nie jest wyborem alternatywnych dat. Istniejąca robotyka nadal wymaga zwykłego potwierdzenia udziału. Rozszerzone demo zawiera osiem fikcyjnych wiadomości napisanych od podstaw, w tym zachowane odrzucenie klubu. Dotychczasowe zrzuty pochodzą z wcześniejszej wersji z siedmioma wiadomościami.

Odczyt `/api/proposals` zachowuje dotychczasowy limit. `/api/proposal-groups` zwraca komplet opcji oferty niezależnie od tego limitu. Decyzja korzysta z `POST /api/proposal-groups/{id}/decision`, pól `decision=select|reject`, `proposal_id` przy wyborze i `expected_revision`, nagłówka tego samego źródła oraz ciasteczka i pola CSRF. Decyzja o pojedynczej propozycji nie omija zasady jednego wyboru. Zmiana źródła, nieaktualna wersja, miniony termin i sprzeczna decyzja o zamkniętej ofercie są odrzucane przez bazę aplikacji.

## Odtwórz cztery obrazy

Zainstaluj Node.js i Playwright w osobnym katalogu zależności deweloperskich albo użyj istniejącej instalacji. Generator przyjmuje jawną ścieżkę modułu; nie dodaje zależności przeglądarki do produkcyjnych bibliotek Python.

```sh
mkdir -p /tmp/librus-demo-browser
npm install --prefix /tmp/librus-demo-browser playwright
/tmp/librus-demo-browser/node_modules/.bin/playwright install chromium
.venv/bin/python scripts/render_demo.py --playwright-module /tmp/librus-demo-browser/node_modules/playwright
```

Aby użyć istniejącego Chrome/Chromium, zamiast pobierania przeglądarki podaj `--browser-executable /absolute/path/to/browser`. `--node /absolute/path/to/node` wybiera środowisko Node. `--output DIRECTORY` zmienia katalog czterech obrazów, domyślnie `docs/assets`. `--qa-output DIRECTORY` określa osobny katalog zrzutu mobilnego i wyników JSON; domyślnie pozostają poza repozytorium, w katalogu tymczasowym.

Generator uruchamia izolowane demo, sprawdza tytuł, treść i oznaczenie strony, zapisuje widoki desktopowe 1440×1080, zatwierdza osobną propozycję robotyki, sprawdza komplet alternatywnych terminów bez domyślnego wyboru i z nieaktywną minioną datą, wybiera jeden przyszły termin i sprawdza zamknięty stan w szczególe wiadomości, wstrzymuje zapisy, żąda fikcyjnej synchronizacji i sprawdza nawigację do wiadomości przy 390×844. Blokuje nielokalne żądania przeglądarki i przerywa, jeśli którekolwiek zostanie podjęte lub wystąpi błąd przeglądarki. Następnie renderuje samodzielną ilustrację kalendarza. Piksele mogą nieznacznie zależeć od wersji przeglądarki i czcionek; dane i zegar są stałe.

Testy izolacji:

```sh
.venv/bin/python -m unittest discover -s tests -p test_demo.py -v
```

Sprawdzają brak odszukiwania konfiguracji/domowego katalogu oraz tworzenia rzeczywistych klientów, powtarzalność wiadomości, propozycji i wydarzeń, stały czas rozpoczęcia synchronizacji i brak niezatwierdzonej robotyki na ilustracji. Potwierdza to fikcyjne dane oraz przepływ interfejsu; zgodność rzeczywistych kont, modeli i kalendarza wymaga osobnych testów.

## Widoki źródeł i agendy

`/sources` filtruje fikcyjne wiadomości, ogłoszenia i terminarz oraz pokazuje jedno działanie ze wszystkimi źródłami. `/preview` zawiera jeden przygotowany plan agendy: nowe opcjonalne przypomnienie, jedną wycieczkę potwierdzoną trzema źródłami i zachowane odrzucenie. Pokazuje czas zebrania zapisanych źródeł i informuje, że bieżąca aktualność wymaga sprawdzenia przy synchronizacji. Nie ma formularza zatwierdzania/aktywacji ani wywołania modelu. Załączniki są oznaczane i nie są pobierane. Fixture sprawdza prezentację i lokalne decyzje; nie potwierdza działania dostawcy, zbierania źródeł ani produkcji.
