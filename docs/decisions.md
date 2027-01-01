# Rejestr decyzji

[Mapa projektu](README.md) · [Historia i dawne specyfikacje](history.md)

Najnowsze jednoznaczne ustalenie właściciela określa wymaganie. Kod i test pokazują, co rzeczywiście działa. Zatwierdzona specyfikacja pomaga ustalić szczegóły. Dawne plany, propozycje, notatki oraz wyniki eksperymentów służą do wyjaśnienia kontekstu. Zgoda na wcześniejszy koszt, wdrożenie lub dostęp dotyczyła tamtego działania.

Przy zmianie istotnej decyzji dopisz datę, powód, konsekwencję, dowód i odsyłacz do obowiązującego opisu. Wskaż, co straciło moc. Propozycję oznacz jako otwartą. Jeżeli kod odbiega od decyzji, zapisz rozbieżność aż do jej sprawdzonego usunięcia. Poniższe daty wskazują uzgodnienie lub zmianę w repozytorium. Stan konkretnej instalacji wymaga osobnego sprawdzenia.

## Obowiązujące decyzje

### Jedna agenda i trwałe wersje źródeł · 19–23.10.2026

Ta sama sprawa może wracać w wiadomości, ogłoszeniu i terminarzu. Osobna interpretacja każdego źródła utrudniała zachowanie tożsamości sprawy. [Wspólna agenda](https://github.com/pbuchman/librus-calendar/pull/12) zastąpiła rozdzielone silniki. [Przetwarzanie przyrostowe](https://github.com/pbuchman/librus-calendar/pull/17) ograniczyło wielokrotne wysyłanie historii i pozwala dokładnie ustalić, jaka wersja została obsłużona. Pozostaje jedna baza z istniejącymi decyzjami i trwałym dziennikiem. Etap dowodu koncepcji i wymiany silnika jest zakończony. [Mechanizm i testy](contracts.md#źródła-i-checkpoint).

### Rozdzielenie modelu, zapisu i środowisk · 12.12.2026

[Responses API i Google Calendar REST](https://github.com/pbuchman/librus-calendar/pull/27) zastąpiły w aktywnej ścieżce narzędzia dawnego wykonawcy. Model proponuje plan, uprawnienie do zmiany i jej wykonanie pozostają w kodzie. Ułatwia to wykazanie, co wysłano i czy konkretny zapis nastąpił. Kod w testach regresji nadal obsługuje historyczne przypadki. [Wybór agenta do implementacji](https://github.com/pbuchman/librus-calendar/pull/31) jest niezależny od konfiguracji planera. DEV ma odrębne konto, kalendarz, bazę i usługi, aby próby nie zmieniały danych PROD. [Architektura](architecture.md) i [rozdzielenie instancji](operations.md#instancje-i-dostęp).

### Porównywalność wyników · 16–20.12.2026

Zmiana zbioru, czasu dostępności danych albo reguł oceny może wyglądać jak poprawa programu. Dlatego zwykłe porównanie korzysta z istniejącego B i jednego nowego przebiegu na wersję. Oddzielny pełny odbiór wymaga dwóch niezależnych kalendarzy z identycznym wejściem, w formacie B i bez odtwarzania kliknięć. Każdy musi obronić się osobno. Wynik PROD to materiał porównawczy. O poprawności rozstrzygają ówczesne źródła i potrzeby rodzica. Symulacja DEV ma osobny zbiór i budżet. Nie dostrajaj promptu do numeru sprawy, nazwiska lub jednej daty. [Metoda i kryteria](evaluation.md), [testy odtworzenia](../tests/test_calendar_first_replay.py).

### Kalendarz wystarcza rodzicowi · 20.12.2026

Właściciel przyjął, że rodzic może nigdy nie zajrzeć do panelu. Dlatego przy ryzyku pominięcia ważnego działania pierwszeństwo ma użyteczne przypomnienie z widoczną niepewnością. Odrębne obowiązki mogą dać kilka wpisów. Kolejna wiadomość o tym samym wydarzeniu aktualizuje istniejący wpis. Wpis o możliwości udziału nie stanowi zgody. Założenie obejmuje też właściwy dzień przygotowania, realny czas nieobecności i ochronę prywatności. [Przykłady](product.md), [instrukcja modelu](../app/schemas/agenda_plan.md) i [zmiana zachowania agendy](https://github.com/pbuchman/librus-calendar/pull/39).

| Zagadnienie | Co obowiązuje i dlaczego | Jak sprawdzić |
| --- | --- | --- |
| Nauka preferencji i historia | [Dawne uczenie na wyborach](https://github.com/pbuchman/librus-calendar/pull/21) wycofano. Decyzja dotyczy konkretnej sprawy, więc kolejna propozycja nie może dziedziczyć zgody. Historia, flagi, przykłady i uzasadnienia pozostają lokalne także po skróceniu wejścia. SQLite chroni wcześniejsze wybory. | [Kontrola obu formatów wejścia](../tests/test_stage14_privacy.py), [granice decyzji](product.md#co-rozstrzyga-rodzic). |
| Wieloterminowa oferta | Nowa informacja o alternatywach daje jedno przypomnienie z listą. Rezerwowanie kilku terminów sugerowałoby udział. [Istniejące grupy](https://github.com/pbuchman/librus-calendar/pull/7) zachowują jeden wybór i ochronę odrzucenia. Demo zawiera takie grupy. | [Kontrakt wyboru](contracts.md#czas-decyzje-i-oferty), [test grup](../tests/test_offer_groups.py). |
| Odwołanie i edycja ręczna | Oznaczenie własnego wydarzenia jako odwołanego zachowuje informację dla rodzica. Usunięcie wymaga potwierdzenia. Przy obu operacjach nadal chronimy ręczne zmiany. | [Reguły zapisu](contracts.md#zapis-konflikty-i-odzyskiwanie), [testy edycji](../tests/test_calendar_edits.py). |
| Spóźniona wiadomość | Przeszły alarm niczego nie przypomni. Obowiązuje harmonogram z ciszą nocną i zbiorczym alarmem. Dawne godziny ze specyfikacji wcześniejszych etapów straciły moc. | [Przykład z godzinami](product.md#alarm-po-opóźnionej-synchronizacji), [testy alarmów](../tests/test_reminder_schedule.py). |

### Dostawa i diagnostyka · 20–23.12.2026

- Wydanie zachowuje stan, kolejkę i zweryfikowane wpisy. [Kontrola szczególnej migracji przyszłych wpisów](https://github.com/pbuchman/librus-calendar/pull/40) nie jest zwykłym krokiem wdrożenia. [CI może ponownie użyć sprawdzonego pakietu](https://github.com/pbuchman/librus-calendar/pull/41) wyłącznie dla zgodnej rewizji. Właściciel określa środowiska. [Dostęp zależy od celu](https://github.com/pbuchman/librus-calendar/pull/43). [Procedura wydania](operations.md#rutynowe-wydanie-dev-i-prod).
- Alarm ma pozwolić rozpoznać etap, przyczynę i późniejszy powrót do normy bez ujawniania treści. [Diagnostyka SentryBox](https://github.com/pbuchman/librus-calendar/pull/46) i [klasyfikacja błędów uwierzytelnienia](https://github.com/pbuchman/librus-calendar/pull/48) rozdzielają różne przyczyny. Ograniczone ponowienia [odczytu Calendar](https://github.com/pbuchman/librus-calendar/pull/49) i [odczytów Librusa](https://github.com/pbuchman/librus-calendar/pull/50) dotyczą określonych operacji GET. Niepewny zapis wymaga dowodu z odczytu. [Diagnostyka](operations.md#diagnostyka-synchronizacji-i-sentrybox).

### Ponowna decyzja o wycieczce · 24.12.2026

Zwykła prośba planera o sprawdzenie zmienionego wydarzenia mogła ponownie pokazać rodzicowi odrzuconą uroczystość, nawet gdy szkoła nadal nie potwierdziła terminu. Teraz [wyjątek dla wcześniej niepewnej wycieczki](product.md#co-rozstrzyga-rodzic) wymaga osobnego oznaczenia w [odpowiedzi planera](contracts.md#czas-decyzje-i-oferty). Aplikacja sprawdza dowody i uprawnienia lokalnie. Dotychczasowa decyzja pozostaje w historii. [Test odpowiedzi i zachowania odrzucenia](../tests/test_direct_compact_calendar.py) używa fikcyjnego transportu.

### Dokumentacja razem ze zmianą · 24.12.2026

Dawne plany i powielone opisy podawały sprzeczne instrukcje. Utrzymuj jeden polski opis każdego zagadnienia w tym katalogu. Zasady dla agentów i skille kierują do niego. Odpowiedzialność za aktualność spoczywa na autorze i recenzencie każdej zmiany. [Kontrola formalna](development.md#kontrola-dokumentacji) dopuszcza udokumentowany brak wpływu.

### Wspólny interfejs Material 3 · 26.12.2026

Osobne style panelu i lokalnej ewaluacji oraz ręcznie powielane kontrolki zastąpiły [wspólne role i makra](material.md). Granatowy znak terminarza, polskie etykiety, adresy stron, natywne formularze i odrębne serwery stanowią podstawę kolejnej zmiany wyglądu. Prywatne dane i lokalny podgląd ewaluacji pozostają poza pakietem aplikacji.

### Logowanie do Librusa · 29.12.2026

Przejściowy błąd pierwszego GET mógł opóźnić pobranie danych do kolejnej synchronizacji. Dotychczasowe wyłączenie całego logowania z ponowień zastępuje [wyjątek dla wejścia do Synergii](contracts.md#źródła-i-checkpoint). Na tym etapie klient nie wysłał jeszcze poświadczeń. Wspólna grupa błędów logowania łączyła różne awarie, dlatego [grupowanie w SentryBox](operations.md#diagnostyka-synchronizacji-i-sentrybox) rozróżnia operację i przyczynę.

### Odczyt ogłoszeń · 29.12.2026

Pojedynczy błąd połączenia przy pobieraniu ogłoszeń mógł pozostawić całą listę niezweryfikowaną do następnej synchronizacji. Dlatego rozszerzamy [regułę ponowienia wybranych odczytów Librusa](contracts.md#źródła-i-checkpoint) na listę ogłoszeń. Ponowienie dotyczy tylko tego żądania. Pozostałe źródła i zapisy zachowują własne zasady.

### Material 3 Expressive i pierwszeństwo decyzji · 31.12.2026

Rodzic ma od razu zobaczyć, która możliwość wygaśnie najwcześniej. Agenda zastępuje sam licznik na ekranie startowym jedną wyróżnioną decyzją i odnośnikiem do pozostałych. O pierwszeństwie oferty decyduje jej najwcześniej wygasająca dostępna opcja. Pełna lista zachowuje swoją kolejność i liczy ofertę jako jedną decyzję.

Wariant [„Mocny akcent”](material.md) obejmuje wszystkie widoki panelu i lokalną ewaluację. Cztery sekcje zastępują płaskie menu. Wiadomości są częścią Źródeł, a Aktywność, Podgląd, diagnostyka i dostępna ewaluacja DEV należą do Stanu. Interfejs dalej korzysta z FastAPI, Jinja i wspólnych zasobów. Oczekiwane zachowanie i sposób weryfikacji opisują [produkt](product.md#panel-na-telefonie-i-komputerze), [kontrakty](contracts.md#panel-podgląd-i-granice-danych) i [testy offline](testing.md).

### Pierwsze otwarcie terminarza · 01.01.2027

Przejściowy błąd otwarcia terminarza mógł opóźnić sprawdzenie wydarzeń i zastępstw o cały cykl synchronizacji. [Jedno ponowienie](contracts.md#źródła-i-checkpoint) zastępuje pojedynczą próbę tylko przy pierwszym odczycie, zanim kolektor zmieni miesiąc w sesji. Przywracanie widoku używa tego samego adresu w innym stanie sesji, dlatego o ponowieniu decyduje etap pobierania.

## Znane rozbieżności i granice dowodu

- [Pomoc CLI](../app/cli.py) oznacza `reanalyze` i `source-activate` jako wycofane. [Ponowna analiza wybranych wiadomości](../app/sync.py) zwraca `agenda_whole_snapshot_required`, a [aktywacja starego silnika](../app/source_admin.py) odmawia działania. Do podglądu całej agendy służy `agenda-preview`. Korzysta z dostępnych w SQLite źródeł zweryfikowanego ucznia, również z danych zapisanych podczas częściowego pobrania. Blokujący brak może wyłączyć z planowania starszą treść, której pobranie nie potwierdziło. Na pustej bazie podgląd może zwrócić `agenda_learner_unverified`. Podgląd może odczytać Google Calendar i wywołać płatny model. [Warunki podglądu](operations.md#pierwsze-uruchomienie-i-zmiany-powiązania-oauth).
- Prywatne dane i narzędzia do pełnego odbioru nie są częścią klonu. Publiczne testy obejmują kontrakty i fikcyjne przypadki. Brak wyniku na rzeczywistych tekstach oznacz jako brak dowodu, również gdy testy przeszły. [Pełny odbiór](evaluation.md#pełny-odbiór-kalendarza).
