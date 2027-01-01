# Kontrakty aplikacji

[Dokumentacja](README.md) · [Architektura](architecture.md) · [Zachowanie aplikacji](product.md)

## Stan i identyfikatory

Stan instancji przechowuje `AppStore` w SQLite. Domyślna ścieżka to
`~/.local/share/librus-calendar/state.sqlite3`. Tabele i migracje są częścią
[AppStore](../app/core.py), a schemat źródeł i agendy jest w [source_store.py](../app/source_store.py).

| Identyfikator lub rekord | Znaczenie |
| --- | --- |
| `messages.id`, `sources.id`, `content_hash` | ID wiadomości pochodzi z konta Librus. Jej ID źródła ma postać `message:<id>`. Dla innych rodzajów ID łączy rodzaj z hashem identyfikatorów ucznia i rekordu dostawcy. `content_hash` identyfikuje wersję treści, a pełna wersja źródła obejmuje też stan obserwacji. |
| `canonical_actions.id`, `action_sources` | Stabilne ID sprawy w agendzie oraz powiązania z wersjami źródeł. Propozycja przechowuje bieżące dowody planu w `agenda_sources`, a historyczne powiązania zachowują wersję pierwotnego dowodu. Niektóre relacje utrwalają tylko kontekst, np. decyzję o zamkniętej ofercie. |
| `proposals.id`, `canonical_decisions`, `decision_intents` | ID konkretnej propozycji oraz zapis decyzji człowieka i jej zakresu. Propozycja może być oczekująca, do sprawdzenia, wykonana, zignorowana albo zastąpiona. `superseded` zachowuje historię i wyklucza kolejne zatwierdzenie lub wykonanie tej rewizji. |
| `operations.id`, `marker` | ID i trwały dziennik intencji zapisu. Znacznik `librus-calendar:<id>` pozwala powiązać wpis z zapisem. Aktualizacja REST zachowuje znacznik istniejącego wydarzenia. |
| `planned_event_id`, `events.id`, `fingerprint` | Planowane ID nowego wpisu wylicza aplikacja z ID operacji. `events.id` oznacza potwierdzony wpis w konkretnym kalendarzu. Fingerprint opiera się na znormalizowanej treści wpisu. ETag pochodzi z bieżącego odczytu Google i warunkuje modyfikację. |

Odczyty `AppStore` zwracają dane serializowalne do JSON. `list_messages()` pomija
przycięte rekordy `retained`, a `get_message()` rozpoznaje ich ID potrzebne do ustalenia
własności. `list_events()` domyślnie zwraca aktywne wpisy. API historii analiz,
w tym `get_analysis_history()`, obsługuje zachowane dane dawnego silnika. Brak
historycznej proweniencji pozostaje brakiem po otwarciu bazy. Pole
`proposals.pending_since` jest migracją addytywną. Dawna wersja z pozycyjnym
zapisem siedmiu kolumn nie może zapisywać do tak zaktualizowanej tabeli.

## Źródła i checkpoint

- Podczas logowania [klient Librusa](../app/librus_client.py) może powtórzyć tylko
  pierwszy GET do Synergii (`login_entry`). Po rozpoznanym przekroczeniu czasu,
  resecie połączenia lub przedwczesnym rozłączeniu czeka dwie sekundy i ponawia
  odczyt raz. Błąd DNS, TLS lub proxy, odrzucony status HTTP i brak wymaganego
  przekierowania kończą próbę. Klient nie powtarza wysyłki danych logowania
  ani kolejnych kroków OAuth i otwierania sesji wiadomości. Nieudane logowanie
  zatrzymuje przebieg przed pobraniem źródeł i zapisem do Calendar.
- Kolektor pobiera tekst wiadomości, ogłoszeń, terminarza i zastępstw, wraz z potrzebnymi
  metadanymi. Treść załączników, obrazów i zewnętrznych linków pozostaje poza zbiorem.
  Kontekst ucznia i klasy jest sprawdzany przed zebraniem źródeł i po nim, także przy
  zmianie i przywracaniu miesiąca w terminarzu. Zmiana kontekstu unieważnia partię.
  Dowód widoku klasy może nadać kolektor po weryfikacji formularza i sesji. Zastosowanie
  wpisu do ucznia i treść dowodu są sprawdzane niezależnie od deklaracji modelu.
- Po rozpoznanym przekroczeniu czasu, resecie połączenia lub przedwczesnym rozłączeniu
  klient ponawia raz po dwóch sekundach ten sam GET listy wiadomości, profilu ucznia
  (`/informacja`), listy ogłoszeń (`/ogloszenia`) lub pierwszej strony terminarza
  (`GET /terminarz` w kroku `calendar_initial`). Nie ponawia żądania przy błędzie
  DNS, TLS, proxy, nierozpoznanym błędzie połączenia, odrzuconym statusie HTTP,
  nieprawidłowej sesji ani błędzie parsowania. Znane odrzucenie odpowiedzi ma
  pierwszeństwo nawet przy przerwanym pobieraniu jej treści. Po drugiej awarii
  odczytu ogłoszeń pozostaje jedna blokująca luka listy. Po dwóch nieudanych
  próbach otwarcia terminarza pozostają dwie blokujące luki list, po jednej dla
  wydarzeń szkolnych i zastępstw. Kolektor nadal sprawdza pozostałe źródła.
  Ponowienie pierwszego GET nie obejmuje szczegółów wpisów, zmiany miesiąca
  ani przywracania widoku, nawet gdy używa ono tego samego adresu `/terminarz`. [Diagnostyka ponowień](operations.md#diagnostyka-synchronizacji-i-sentrybox).
- Niekompletny odczyt zachowuje luki na poziomie listy, rekordu lub pola. Buforowany
  fakt może pomóc zrozumieć historię, a brak bieżącego potwierdzenia ogranicza prawo
  zapisu. Wyjątek dla nowego całodniowego terminu z częściowego wpisu terminarza
  wymaga potwierdzonego dnia i zakresu klasy oraz `day_evidence` z dosłowną treścią
  zadania. Gdy luka dotyczy zapisu, aplikacja może odroczyć wersję i zachować
  poprzedni kompletny checkpoint. Brak wiersza w odpowiedzi lub przesunięcie okna
  pobierania nie uprawniają do odwołania.
- Tylko wpisy z `/terminarz/szczegoly_wolne` mogą dzielić ID dostawcy pomiędzy
  datami. Rodzaj, tytuł, szczegóły wraz z zakresem oraz publikacja muszą się zgadzać.
  Identyfikator źródła zostaje ten sam. Posortowane `event_dates` występują w metadanych
  i tekście objętym hashem. `event_periods` dzieli je na spójne przedziały z wyłącznym
  końcem. Luki w datach zostają zachowane. Skrócenie istniejącego zakresu poza bieżącym
  oknem obserwacji kieruje tylko dany wpis do sprawdzenia.
- `agenda_processed_sources` zapisuje ID źródła, fingerprint wersji, wersję,
  zastosowany plan i czas. Wersja obejmuje `content_hash`, usunięcie, retencję,
  dostępność tekstu i ewentualne częściowe pola. Usunięcie lub retencja pojawiają
  się jako zmiana także przy identycznym hashu. Inicjalizacja starszych wpisów
  z historii wymaga statusu `analyzed` i dokładnego `analyzed_at` zgodnego z czasem
  zastosowanego pełnego planu `simple-agenda-v4-shared-learner` z SOL/high.
  Dotyczy wyłącznie rekordów bez usunięcia i retencji. Oczekujące oraz nieudane
  odczyty wymagają własnego rozliczenia.

Implementacja w [source_collectors.py](../app/source_collectors.py),
[source_audience.py](../app/source_audience.py) i [agenda_incremental.py](../app/agenda_incremental.py).
Przypadki graniczne mają testy w [test_agenda_incremental.py](../tests/test_agenda_incremental.py),
[test_source_audience.py](../tests/test_source_audience.py) i
[test_holiday_batch_recovery.py](../tests/test_holiday_batch_recovery.py).

## Wejście planera i zatwierdzenie planu

`assemble_incremental_snapshot(database, calendar_events, ...)` wykonuje spójny
odczyt. Przyjmuje istniejącą bazę otwartą w trybie tylko do odczytu i świeżą mapę
obserwacji z zarządzanego kalendarza. Błąd odczytu Google musi zatrzymać przygotowanie.
Funkcja zwraca stan do projekcji oraz kontrakt używany wyłącznie lokalnie.

| Wartość | Na czym polega |
| --- | --- |
| `local_state_hash` i `snapshot_hash` | Token CAS obejmuje pełny lokalny stan źródeł, także pominięte teksty, stan agendy i uprawnień, niezakończone operacje oraz checkpoint. `snapshot_hash` przenosi token w żądaniu i planie wewnętrznym. CAS zawiera dzień `as_of_date` i pozostaje poza limitem tekstu wysyłanego do modelu. |
| `full_snapshot_hash`, `agenda_planner_baseline`, `agenda_authority_baseline` | Porównanie treści pomija zegary pobrania i zmianę bieżącego dnia. Tożsamość planera wiąże konfigurację modelu, instrukcje, schemat i projekcję. Baseline uprawnień pozwala odróżnić własny zapis od zmiany Calendar zaobserwowanej z zewnątrz. |
| `request_hash`, `input_bytes` | Pomiar i SHA-256 dokładnych bajtów UTF-8. Lokalny kontrakt mierzy serializowany prompt. W aktywnym adapterze Responses metadane otrzymanego planu opisują pełne wysłane body z instrukcją, schematem i ustawieniami. |

Katalog obejmuje każde znane źródło i bieżący stan jego wersji. Pełne dostępne
teksty są wybierane jako `source_role=changed` po zmianie wersji albo jako
`context` przy zmianie powiązanego wpisu Calendar. Decyzja rodzica zmienia
lokalny stan i unieważnia stary plan, lecz sama nie dobiera ponownie przetworzonego
tekstu. Katalog i kontekst nadają się do wiązania dowodów. Nowy automatyczny
wpis wymaga dostępnego zmienionego tekstu. Wybrane źródło musi być wskazane
co najmniej raz. Jedno `ignore` może rozliczyć kilka źródeł bez wskazywania sprawy.
Obsłużona, zignorowana historia pozostaje rozliczona także po zmianie polityki.

Aktywny planer używa jednego strukturalnego zadania `gpt-6.1-sol/high` bez
narzędzi. `model_snapshot` wybiera pola dla modelu, prywatna projekcja ogranicza
dane i podmienia odwołania, a Compact B koduje widok bez zmiany lokalnej bazy
uprawnień. Zakończone wpisy kwalifikujące się do `past_index` mogą zostać tylko
powiązane przez `link`. Ochrona obejmuje m.in. decyzje, członków ofert, operacje
dziennika i zewnętrzne zmiany Calendar. Krótkie odwołania obowiązują tylko w
konkretnym żądaniu. Limit kompletnego promptu wynosi 320 000 bajtów. Adapter
[Responses](../app/responses_planner.py) wysyła żądanie z `store=false`,
`truncation=disabled` i ścisłym schematem. Mierzy całe żądanie i sprawdza limit
kontekstu z zapasem na odpowiedź. Tylko [profil PROD z lokalnym rejestrem](operations.md#dopuszczenie-planera-i-koszty)
rezerwuje koszt w SQLite. Przekroczenie limitu
kończy się jawnym błędem bez obcinania danych lub dzielenia ich na partię wywołań.

Pola odpowiedzi modelu określa [schemat Calendar](../app/schemas/agenda_plan.json)
z operacjami `create`, `update`, `link`, `review`, `review_trip_confirmation` i `ignore`.
[Adapter](../app/calendar_plan.py) rozszerza odwołania do źródeł o hashe z
bieżącego wejścia i normalizuje czas. Operację `review_trip_confirmation`
tłumaczy na `review` z oznaczeniem `trip_confirmation=true`.
Po odtworzeniu lokalnych referencji
obowiązuje [schemat wewnętrzny](../app/schemas/agenda_internal.json), z dodatkowymi
polami celu, dowodów, zmiany do sprawdzenia i oferty. Aplikacja sprawdza schemat,
referencje, pokrycie źródeł i uprawnienia. AppStore
przydziela ID i zapisuje plan oraz materializację wraz z wersjami źródeł i
baseline uprawnień w jednym `BEGIN IMMEDIATE` po porównaniu CAS. Kalendarz jest
odczytywany ponownie po odpowiedzi planera. Status powiązanej wiadomości zmienia
się tylko przy zgodności jej ID i bieżącego hasha. Podgląd, błąd, nieaktualny plan
i pominięcie wybranego źródła nie przesuwają aktywnego checkpointu.

Własne potwierdzone zapisy aktualizują baseline. Powtórzenie przy zgodnej treści,
tożsamości planera i bez nowych wersji wymagających obsługi pomija inferencję.
Identyczny zbiór odroczonych wersji sam nie ponawia wywołania. Synchronizacja
nadal sprawdza stan usługi i rozlicza zapisy. Zobacz
[AgendaPlanner](../app/agenda.py), [Compact B](../app/agenda_compact.py) i
[testy żądania Compact B](../tests/test_direct_compact_calendar.py).

## Czas, decyzje i oferty

- Znaczniki techniczne zapisujemy w ISO 8601 UTC. Terminy i daty szkolne obowiązują
  w `Europe/Warsaw`. Znacznik z godziną ma offset właściwy dla danego dnia i
  godziny, a zakres całodniowy ma koniec wyłączny. Domyślny techniczny koniec
  jest oznaczony jako oszacowanie, aby zachować rozróżnienie od informacji
  ze szkoły. Jeśli zmiana początku nadal pasuje do ustalonego końca tego samego dnia,
  aplikacja może go zachować. Nieprawidłowy czas w poprawnym strukturalnie planie
  prowadzi do sprawdzenia danej pozycji bez proponowanej daty, z zachowaniem celu
  i źródeł. Inne prawidłowe pozycje mogą przejść. Zły schemat, referencje lub CAS
  zatrzymują cały plan.
- `deadline` to jeden wpis całodniowy `[D, D+1)` z osobnym opcjonalnym `due_at`.
  Godzina musi należeć do dnia D albo być dokładnie początkiem kolejnej daty
  lokalnej. Ta druga postać oznacza „do końca dnia”, a `00:00` dnia D to jego
  początek. Formularz zachowuje tę różnicę i odrzuca niejednoznaczną lub
  nieistniejącą godzinę przy zmianie czasu. `request` bez daty przechodzi na
  całodniowy `reminder` na dzień pierwszego przetworzenia.
- Powiadomienia Google są wyliczane według przyszłych chwil. Dla wpisu z godziną
  standard to 1440 i 60 minut przed rozpoczęciem. Powiadomienie całodniowe
  standardowo przypada o 18.00 poprzedniego dnia. Przy późnym przetworzeniu
  stosuje się odroczenie z ciszą od 23.10 do 06.00. Gdy alarm wypada po początku
  wpisu, aplikacja może użyć zbiorczego przypomnienia. Brak bezpiecznej chwili
  przed granicą terminu daje `no_window`. Aktualizacja zwykle zachowuje
  ustawienia powiadomień. Ich przeliczenie wymaga potwierdzenia, że poprzednie
  ustawienia należały do aplikacji, z osobną regułą wyciszenia odwołanego wpisu.
- Najnowsza kanoniczna decyzja ma pierwszeństwo. Zatwierdzenie, ręczne godziny,
  edycja, odrzucenie i potwierdzone usunięcie chronią właściwe ID, także po zmianie
  źródła. Istotna zmiana chronionego wpisu lub konflikt z edycją w Google
  wymagają ponownej decyzji. Zwykłe `review` nie otwiera ponownie odrzuconej sprawy.
- Przy [nowym potwierdzeniu wycieczki](product.md#co-rozstrzyga-rodzic) planer
  wskazuje `review_trip_confirmation`, ID tej samej sprawy i propozycję wydarzenia.
  [Aplikacja](../app/agenda.py) sprawdza lokalne odrzucenie, rodzaj działania,
  zmianę szczegółów i odwołanie do dostępnego, zmienionego tekstu w bieżącym
  wejściu. Porównuje znormalizowane daty i opis. Usunięcie samego oznaczenia
  `[Planowane]` po potwierdzeniu może wystarczyć nawet przy tych samych godzinach.
  Sama zmiana ikony, pusty opis zamiast braku opisu i techniczny koniec dnia
  nie wystarczą. Błędne wskazanie zatwierdzonej propozycji pozostawia jej zapis
  w kolejce. Sam katalog, kontekst, zastępstwo, niejednoznaczny cel, powiązanie z ofertą
  lub istniejący wpis w kalendarzu wykluczają ten wyjątek. Nowa rewizja zachowuje
  wcześniejsze odrzucenie w historii i wymaga zgody przed zapisem. Rozpoznanie
  znaczenia tekstu pozostaje zadaniem modelu.
- `school_cancelled=true` to aktualizacja istniejącego wpisu po jawnym
  odwołaniu przez szkołę. Zachowuje ID i aktualne granice, pokazuje `[ODWOŁANE]`
  i wycisza powiadomienia. Nadal obowiązuje ochrona decyzji i edycji w Google.
  Operacja `cancel` oznacza usunięcie z Calendar. Wymaga ręcznego
  `confirm_cancel`, a w bazie zostawia rekord `events.state=cancelled` jako
  dowód własności i rozliczenia. Brak nowej pozycji w planie nie daje tej zgody.
- Jawne alternatywy w zachowanych grupach ofert wiąże wersja źródła, dowód oraz
  lista stabilnych propozycji. Stan grupy to `open`, `selected` lub `rejected`.
  Wybór jednego przyszłego terminu zatwierdza go i odrzuca pozostałe atomowo
  razem z zapisaniem decyzji. Odczyt grupy zwraca pełny skład niezależnie od
  stronicowania propozycji. Formularz wyboru pokazuje dostępne przyszłe terminy.
  Rewizja, stan źródła i uprawnienie do wyboru są
  sprawdzane we wspólnej transakcji. Otwartych i niewybranych opcji nie rozstrzyga
  się osobno. Wybrany członek może przejść własny proces korekty z zachowaniem
  zamknięcia pozostałych. Identyczna ponowiona decyzja w AppStore jest idempotentna.
  Zamkniętą grupę i minimalny zakres decyzji zachowuje retencja. Aktywny schemat
  Calendar opisuje nowe wzajemnie wykluczające się terminy jako jedno przypomnienie
  o wyborze, bez rezerwowania któregokolwiek.
- `decision_cutoff` wyznacza wyłączną granicę czasu decyzji. Obowiązuje `due_at`,
  początek terminu godzinowego albo początek następnego dnia warszawskiego
  przy terminie całodniowym bez godziny granicznej. Dla odwołania panel bierze
  czas nadal aktywnego wydarzenia wskazanego przez propozycję. `decision_open`
  wymaga, aby bieżąca chwila była wcześniejsza od granicy. Wygaśnięcie wpływa
  na kolejne odczyty bez zapisu odrzucenia. Pozycja bez ważnej granicy czasu
  może pozostać sprawą do ustalenia.

Reguły wykonawcze są w [core.py](../app/core.py), [runtime_contract.py](../app/runtime_contract.py),
[reminder_schedule.py](../app/reminder_schedule.py) i [offer_groups.py](../app/offer_groups.py).
Zobacz [testy czasu](../tests/test_calendar_timing.py),
[decyzji](../tests/test_human_event_decisions.py) i
[odwołań](../tests/test_calendar_first_writer.py).

## Zapis, konflikty i odzyskiwanie

Żądanie do Google Calendar REST pochodzi z kolejki po lokalnej materializacji.
`queue_operations()` sprawdza propozycję i utrwala intencję. `claim_operation()`
pod jedną rezerwacją SQLite ponownie sprawdza cel, aktualność pełnego payloadu,
uprawnienie z decyzji, ofertę i blokadę po niepełnej odbudowie, po czym zmienia
`pending` na `inflight`. Nowa decyzja lub edycja formularza wyklucza wykonanie
wcześniej przygotowanego payloadu. Wstrzymanie zapisów domyślnie jest włączone.

Writer używa dokładnego potwierdzonego wiązania konta i kalendarza. Przed
utworzeniem weryfikuje planowane ID i znacznik, a przed aktualizacją lub usunięciem
świeży stan, własność, fingerprint i ETag. `PATCH` i `DELETE` mają warunek
`If-Match`. Zapisy nie dodają uczestników i używają `sendUpdates=none`.
Odczyt sprawdza zgodność ID i kompletność stron. Uznanie braku wpisu wymaga
ustrukturyzowanej odpowiedzi Google `404/notFound` albo `410/deleted` oraz
pozytywnego potwierdzenia dostępu do tego samego kalendarza przez ten sam grant.
Etykieta „Synchronizacja rozpoczęta” oznacza utrwalony czas przygotowania
operacji, także przy wznowieniu. Potwierdzenie wykonania pochodzi z wyniku
dziennika i odczytu Google.

- `applied` wymaga sprawdzonego wyniku dla dokładnego ID i operacji.
  `review` zatrzymuje sporny zapis. Ręczna zmiana zachowuje dowód konfliktu i
  może wymagać nowego zatwierdzenia na świeżej wersji. Tekst ręcznej notatki oraz
  ustawienia przypomnień i lokalizacja są chronione. Aplikacja porównuje opis
  z wersją wysłaną wcześniej i utrwala zakres zgody na zmianę. Przy wygaśnięciu
  źródła albo niepewnej granicy ręcznej notatki zachowuje opis. Zmiana zakresu
  między zatwierdzeniem i przygotowaniem wymaga świeżej decyzji.
- Wynik `failed` pozwala wrócić do `pending` tylko wtedy, gdy definitywnie nie
  doszło do zapisu. Bezpieczna ponowna próba zachowuje intencję i ponawia
  sprawdzenie stanu. `unknown` i porzucone `inflight` przechodzą uzgodnienie
  tylko przez odczyt. Timeout lub brak zdarzenia po niepewnym utworzeniu nie
  dają podstaw do ponownego wysłania mutacji. Odczyt może potwierdzić dokładnie
  oczekiwany stan albo pozostawić sprawę do uzgodnienia.
- Usunięcie przechowuje niezmienny poprzedni snapshot, fingerprint i znacznik.
  Aby rozliczyć brak po DELETE, writer weryfikuje ich zgodność i utrwala rekord
  anulowanego wpisu z dawnym znacznikiem. `_content_pruned=true` oznacza
  przyciętą kopię, której zapisany fingerprint nadal opisuje pełny poprzedni
  stan. Pełny stan przed destrukcyjną operacją trzeba odczytać i utrwalić
  przed wysłaniem żądania, a po przerwaniu korzystać z tego dowodu w dzienniku.

Odświeżenie metadanych ma osobny dziennik `metadata_refresh` ze stałym ID dla
pary `(event_id, wersja)`. Dotyczy 1–30 jawnie wskazanych aktywnych własnych
wpisów bez uczestników zewnętrznych, cykliczności i konfliktujących operacji.
Zmienia prefiks oraz etykietę czasu przygotowania na istniejącym wpisie. Zachowuje
czas wydarzenia, powiadomienia, lokalizację, widoczność, znacznik i decyzje.
Podgląd nie utrwala intencji. Wykonanie trwa pod `sync.lock` i weryfikuje pełną
poprzednią wersję. Ponowienie używa utrwalonej intencji i czasu. Wykonana
operacja pozostaje wykonana także po retencji. Niejednoznaczny wynik uzgadnia
wyłącznie jawne wznowienie tej samej operacji administracyjnej. Zwykła
synchronizacja wykrywa osierocone `inflight` i zapisuje `unknown`.

Implementacja w [google_calendar.py](../app/google_calendar.py),
[metadata_refresh.py](../app/metadata_refresh.py) i [core.py](../app/core.py).
Zobacz [testy konfliktów](../tests/test_calendar_edits.py),
[metadanych](../tests/test_metadata_refresh.py) oraz [procedury operacyjne](operations.md).

## Panel, podgląd i granice danych

- Konfiguracja instancji jest walidowana przed otwarciem panelu. Prywatny plik
  konfiguracyjny i jawne nadpisania `LIBRUS_<NAZWA_POLA>` opisuje
  [config.py](../app/config.py). Oddzielna konfiguracja Google wskazuje dokładny
  potwierdzony cel i konto. Rotacja grantu wymaga zachowania wiązania, a
  nieaktualny grant traci uprawnienie do wysłania zapisu.
- Prywatny panel przyjmuje żądania od właściciela przez skonfigurowany transport
  Tailscale, z dozwolonym hostem. Mutacje wymagają zgodnego `Origin` i pojedynczego
  tokenu CSRF zgodnego z cookie. Widok koduje znaki specjalne HTML w treści ze źródeł i od
  modelu, a odpowiedzi mają `Cache-Control: no-store`. Demo używa fikcyjnych
  danych, osobnej bazy i zegara przekazanego jawnie przez fixture.
- `GET /api/status` odczytuje `AppStore.status()`. `/api/sources` paginuje wyniki
  po `limit` i `offset` i zwraca `next_offset`. `/api/actions/{action_id}`
  zwraca sprawę wraz z powiązanymi źródłami i decyzją. `/api/agenda` i `/preview`
  rozróżniają ostatni plan aktywny i ostatnią próbę podglądu. Późniejszy błąd
  podglądu zasłania starszy sukces. `/api/source-previews` zwraca historyczne
  rekordy `legacy-source-planner` bez uprawnień do zapisu.
- `GET /` wyróżnia kartę o najwcześniejszej granicy czasu wśród kart dostępnych
  w `/review`. Granica otwartej oferty to minimum z opcji nadal dostępnych
  w chwili odczytu. Przy remisie pierwszeństwo ma wcześniejsza pozycja w pełnej
  kolejce. Wyróżnienie korzysta z kolejki bez zmiany jej sortowania. Licznik
  obejmuje każdą kartę raz, a liczba przy **Jeszcze** pomija kartę wyróżnioną.
  Lista problemów `issues` i luki źródłowe mają własne komunikaty. Odnośnik karty
  prowadzi do `/review` z przesunięciem strony w `offset`, gdy jest potrzebne,
  oraz z kotwicą tej karty.
- `POST /proposals/{proposal_id}` sprawdza `expected_revision` i przyjmuje
  `approve`, `reject` albo `confirm_cancel`. Panel mapuje odrzucenie na
  `ignore`. AppStore ponownie waliduje warunki wykonania. Do edycji służą tytuł, opis,
  początek, koniec, tryb całodniowy i opcjonalna lokalna godzina graniczna.
  Pusty koniec przywraca domyślny zakres. Nieaktualna rewizja daje 409, a błędy
  pól formularza 422. Decyzja o grupie przechodzi przez
  `POST /api/proposal-groups/{group_id}/decision` z własną rewizją.
  `POST /sync` odnotowuje żądanie i wywołuje callback do uruchomienia usługi.
- `agenda-preview` i `sync --dry-run` korzystają z bieżącego stanu SQLite dla
  zweryfikowanego ucznia i świeżego odczytu Calendar. Po częściowym pobraniu
  dostępne źródła mogą trafić do planera. Tekst zablokowany przez lukę
  (`observation_unavailable`) pozostaje poza jego wejściem, nawet gdy
  poprzednia treść jest w bazie. Podgląd zapisuje osobne
  rekordy z czasem zebrania źródeł oraz `sources_refreshed_by_preview=false`.
  Nie zatwierdza decyzji, nie przesuwa kolejki i nie wykonuje mutacji Google.
  Ponowne użycie poprzedniego podglądu wymaga zgodności aktualnego wejścia.
- Prywatna projekcja ogranicza dane przekazywane w zatwierdzonym żądaniu modelu.
  Jej wynik nadal traktujemy jako dane prywatne. Cytaty, prywatne identyfikatory
  i treści dotyczące danych osobowych lub zdrowia nie należą do publicznych
  pól wpisu Calendar. Diagnostyka eksportowana nie zawiera treści, ID źródeł,
  argumentów, odpowiedzi dostawcy ani kluczy. Artefakt błędu formularza,
  jeśli powstaje, pozostaje prywatny. Używa tej samej uprzednio odczytanej
  odpowiedzi, pomija wartości kontrolek i surowy HTML oraz ma limit 128 KiB i
  retencję do 100 plików. Zwykły status dopuszcza kod wyniku zapisu i niejawny
  identyfikator artefaktu.
- Retencja treści trwa domyślnie 30 dni. Zachowuje minimalne przyszłe fakty,
  decyzje, własność, rekordy anulowania i dowody nierozliczonych zapisów. Pełne
  kopie przechowują tylko nierozliczone dzienniki, gdy są potrzebne do uzgodnienia.
  Retencja nie zgaduje wieku źródła bez wiarygodnej daty. Odbudowa uzupełnia
  własność przez odczyt, a przeniesienie decyzji wymaga zgodnego wiązania i
  zachowuje jawne intencje zamiast interpretować dawne automatyczne `ignore`
  jako ludzką decyzję. Automatyczne kopie bazy pozostają domyślnie wyłączone.

Implementacja w [web.py](../app/web.py), [planner_projection.py](../app/planner_projection.py)
i [data_admin.py](../app/data_admin.py). Zobacz [testy prywatności](../tests/test_stage14_privacy.py)
i [formularzy](../tests/test_review_forms.py).

## Zdrowie synchronizacji

Uruchomienie zajmuje `sync.lock` i utrwala próbę przed inicjalizacją klientów
zewnętrznych. Równoległe wywołanie zwraca `already_running`. Następny proces
z blokadą zamyka porzucone próby jako `interrupted`. Główny worker ma limit 45
minut i zapisuje przerwanie po SIGTERM lub SIGINT. Limit konfiguracji czasu
planera wynosi do 300 sekund.

Tylko `ok` aktualizuje `last_successful_sync` i zeruje licznik błędów.
Wymaga m.in. zakończonego rozpoznania historii i rozliczenia wymaganej kolekcji
oraz kolejek automatycznych. Pusta skrzynka i same sprawy do ręcznej decyzji
dopuszczają sukces. `last_sync` jest czasem startu ostatniej próby, także
nieudanej. `partial`, `failed` i `interrupted` podnoszą licznik i dają
niezerowy status CLI. `paused` oraz `dry_run` zachowują poprzedni wynik
pełnej synchronizacji i jej licznik.

`read_monitoring_state()` otwiera istniejącą bazę w `mode=ro` z `query_only`
i spójną transakcją. Nie inicjuje AppStore ani migracji. Zwraca wersjonowane
metadane, a przy braku wcześniejszych pomiarów dopuszcza `null`. Historyczne
metryki `calendar_probe_*` mają okno 24 godzin tam, gdzie nazwa zawiera
`_24h`. Druga próba oznacza odzyskanie dopiero po jej potwierdzonym sukcesie.
Same historyczne rekordy nie dowodzą ponowień w aktualnym adapterze REST.
Wiek kolejki liczy się od `pending_since`, przez przygotowanie i kolejne próby. Nowa wersja
po zakończonej obróbce zaczyna nowy czas oczekiwania. Dawne schematy używają
dostępnych czasów utworzenia lub inicjalizacji. Propozycje jeszcze bez operacji
wchodzą do backlogu, a ręczne sprawdzenie jest liczone osobno. Zwykłe `inflight`
wchodzi do licznika nieznanych wyników. `metadata_refresh.inflight` pozostaje
w kolejce oczekującej do czasu ustalenia porzucenia zapisu.

Historia techniczna ma retencję 90 dni. Rekordy diagnostyki ostatniej próby są
ograniczone do 512 wpisów oraz 128 KiB, z licznikiem pominięć. Etapy zbierania
źródeł zapisują poszczególne próby i kody błędów, w tym oddzielne wyniki
przełączenia i przywrócenia miesiąca. Rekord wywołania planera może potwierdzić
odbiór wyniku strukturalnego przed odrębną walidacją planu. Udane odzyskanie
jednego odczytu nie wystarcza do wyniku `ok`. Zestaw metryk pozwala rozróżnić
plan aktywny i podgląd, źródła oczekujące i z błędem oraz luki otwarte i
blokujące. Luka pozostaje otwarta do potwierdzenia odzyskania właściwego
pola, rekordu, listy lub usługi. Powiązanie ze źródłem jest widoczne wyłącznie
w uwierzytelnionym panelu.

Kontrakt pól i zgodności wstecznej definiują [health_state.py](../app/health_state.py)
oraz [monitoring.py](../app/monitoring.py). Testy offline opisuje
[Weryfikacja](testing.md). Warunki użycia prywatnych danych przy porównaniach
zobacz w [Ewaluacji](evaluation.md).
