# Konfiguracja, wdrożenia i utrzymanie

[Dokumentacja](README.md) · [Kontrakty aplikacji](contracts.md) · [Testy](testing.md)

## Instancje i dostęp

Każda instancja używa sprawdzonego wydania aplikacji, osobnego użytkownika usługi, własnego SQLite i własnego powiązania Google. Gdy obie czytają tę samą skrzynkę Librusa, pobranie treści może oznaczyć wiadomość jako przeczytaną także w drugiej instancji. Do pierwszego uruchomienia potrzebujesz Python 3.12+, prywatnego dostępu przez Tailscale Serve, uprawnionego konta Librusa, klienta Google OAuth typu Web i zatwierdzonego projektu OpenAI. [Demonstracja i praca lokalna](development.md).

| | Instalacja główna (PROD) | Instalacja druga (DEV) |
| --- | --- | --- |
| Kod | Wydanie `~/.local/lib/librus-calendar/releases/FULL_SHA`, wybierane przez `current` | Wydanie wersjonowane pod `/opt/librus-calendar-dev`, wybierane przez `current`, z kodem należącym do root |
| Konfiguracja | `~/.config/librus-calendar` użytkownika usługi | `~/.config/librus-calendar-dev` dedykowanego użytkownika bez logowania |
| Usługi | Jednostki użytkownika `librus-web.service`, `librus-sync.*`, `librus-monitor.*` | Jednostki systemowe `librus-calendar-dev-web.service` i `librus-calendar-dev-sync.{service,timer,path}` |
| Panel | Loopback `127.0.0.1:8795` za istniejącą trasą HTTPS Tailscale Serve na porcie 8445 | Prywatne gniazdo Unix za własną trasą HTTPS Tailscale Serve |
| Timer synchronizacji | Co godzinę o `:00` w `Europe/Warsaw` | Co godzinę o `:15` w `Europe/Warsaw` |

Oba timery są trwałe (`Persistent=true`), a przebieg usługi ma limit 45 minut. Uruchomienie timera może od razu nadrobić zaległy przebieg. W DEV przycisk panelu budzi usługę przez jednostkę `.path`, którą trzeba zatrzymać wraz z timerem przy przerwie serwisowej. W PROD przycisk wywołuje usługę użytkownika bezpośrednio, więc podczas przekazania stanu wstrzymaj też ręczne uruchomienia. [Jednostki systemd](../deploy) · [Jednostki DEV](../deploy/secondary).

Zachowaj dokładną nazwę hosta i port, ACL oraz nagłówki tożsamości z zaufanego Tailscale Serve. Sprawdź dostęp właściciela, odmowę dla innego użytkownika tailnetu i brak dostępu spoza tailnetu oraz z niezaufanego konta lokalnego. `allow_local` pozostaje `false`. Zachowaj pozostałe trasy Serve i zostaw Funnel wyłączony. Dla wdrożenia z gniazdem Unix użyj wydania Tailscale obsługującego taki upstream i katalogu gniazda `0700`. Główny wariant loopback przed uruchomieniem OAuth wymaga opartego na wykonanych kontrolach, należącego do root, rekordu `/etc/librus-calendar/isolation.json`. Walidator sprawdza jego właściciela, tryb, pola i zgodność z dokładnym hostem. [Kontrola ingressu w aplikacji](../app/instance.py).

## Chronione ustawienia

Przed obsługą konfiguracji lub wdrożeniem na Home Dev sprawdź zainstalowaną politykę `~/.config/pbuchman-dev/policies/secrets-policy.md` i jej pochodzenie zgodnie z `AGENTS.md`. Katalogi konfiguracji i `google-tokens/` mają tryb `0700`, a chronione pliki są zwykłymi plikami właściciela z trybem `0600`. Uzupełniaj je poza repozytorium i poza argumentami poleceń. Dane szkoły, granty OAuth, dzienniki, wyniki planowania i baza pozostają prywatne. Ewentualna migawka konfiguracji hosta nie zawiera SQLite ani grantów OAuth i nie służy do zmiany powiązania Librusa.

- `config.json` określa `state_path`, `credentials_path`, dokładny `allowed_hosts`, `tailscale_owner`, wyłączony `allow_local` i `backup_enabled` oraz limit `timeout` od 1 do 300 sekund. Przy wiązaniu nowej, pustej bazy pola `calendar_id` i `calendar_owner` mogą pozostać puste do potwierdzenia w panelu. Istniejące wartości muszą się zgadzać ze stanem. `calendar_id` jest dokładnym ID bez skrótu `primary`. [Szablon konfiguracji](../deploy/config.json.example).
- `LIBRUS_CONFIG_FILE` wybiera konfigurację instancji. Wskazany brakujący plik powoduje błąd, a pusty wybór wyłącza wyszukiwanie konfiguracji JSON. `LIBRUS_<NAZWA_POLA>` może nadpisać ustawienia. `LIBRUS_ALLOWED_HOSTS` to lista rozdzielona przecinkami, a przełączniki środowiskowe przyjmują `0` lub `1`. W PROD panel i worker muszą widzieć ten sam stan i kalendarz. Nie ustawiaj globalnych nadpisań `LIBRUS_*` w menedżerze usług użytkownika. [Szablon środowiska panelu](../deploy/web.env.example).
- `credentials.json` zawiera pola `login` i `password`. DEV dostaje poświadczenia przez `LoadCredential=credentials.json:/absolute/private/source` w chronionym drop-inie usługi. Kopia sesyjna znika po zakończeniu usługi. Opcjonalny [`import_credentials.py`](../scripts/import_credentials.py) migruje stary plik `login password` i usuwa źródło dopiero po weryfikacji chronionego celu. Użyj go tylko w ramach zamierzonego przeniesienia pliku.
- `google-oauth.json` zawiera `client_id`, `client_secret` i dokładny zarejestrowany `redirect_uri` HTTPS z końcówką `/integrations/google/callback`. Użyj klienta z dostępem offline odpowiednim do pracy bez nadzoru. Monitoruj cofnięcie i wygaśnięcie zgody. Zachowuj adresy wywołań zwrotnych poza logami.
- `google-account.json` wskazuje `expected_account_email`. W DEV wymagane jest także `allowed_calendar_id` wskazujące drugi kalendarz należący do tego konta, a jednostki ustawiają `LIBRUS_REQUIRE_CALENDAR_PIN=1`. Uprawnienie OAuth do wydarzeń obejmuje kalendarze należące do konta, dlatego druga instalacja powinna korzystać z własnego konta Google.

## Pierwsze uruchomienie i zmiany powiązania OAuth

1. Zainstaluj sprawdzone wydanie i uruchom panel przy wyłączonych wyzwalaczach synchronizacji. Użyj pustego, odrębnego stanu wyłącznie dla nowej instancji. Nowa baza zaczyna z wstrzymanymi zapisami. Sprawdź stan w panelu albo poleceniem `status` z interpretera tej instancji. `pause-writes` wstrzymuje mutacje Calendar. Synchronizacja nadal może pobierać Librusa, rozliczać operacje odczytem i planować.
2. Właściciel loguje się w Google w prywatnym panelu. Sprawdź oczekiwane konto, własność i dokładne ID kalendarza, potem potwierdź wybór. W DEV sprawdź, czy przeznaczony do pierwszego uruchomienia kalendarz jest pusty. W razie istniejących wpisów zostaw je i wyjaśnij przeznaczenie celu przed zapisem. Powiązanie chroni podmiot Google, ID, rolę, właściciela danych i generację grantu. Odczytowa sonda sprawdza dokładny cel przez Google API.
3. Wykonaj rzeczywisty `sync` przy wstrzymanych zapisach. Sam `sync --dry-run` na pustej bazie nie pobierze danych. Może zakończyć się `agenda_learner_unverified`. Po stronie DEV uruchom skonfigurowaną usługę, żeby systemd dostarczył jej poświadczenia. Sprawdź w panelu Źródła zweryfikowanego ucznia, czasy i pokrycie wiadomości, ogłoszeń oraz terminarza. Oczekuj `calendar_writes: 0`. Z zatwierdzonym profilem zwykły przebieg może zapisać lokalny plan, statusy źródeł i kolejkę. Sprawdź wówczas również plan aktywny. Jeżeli pierwszy podgląd ma poprzedzać aktywne planowanie, w nowej instalacji dostarcz `responses.json` dopiero po pierwszym pobraniu. `sync` może wtedy zapisać źródła i zakończyć się `partial` z `planner_configuration_required`. Sprawdź powodzenie samego pobrania w panelu, zanim przejdziesz dalej.
4. Po zatwierdzeniu projekcji i finansowania uruchom `agenda-preview` lub `sync --dry-run`. Podgląd używa bieżącego stanu SQLite dla zweryfikowanego ucznia oraz świeżego odczytu Calendar. Po częściowym pobraniu porównaj brakujące pozycje z lukami w panelu Źródła. Nie loguje się do Librusa. Może wywołać płatne planowanie. Wynik w `/preview` ma własny czas pobrania źródeł i osobny status. Porównaj go z planem aktywnym i kolejką decyzji. Po wcześniejszym przetworzeniu źródeł podgląd może nie mieć nowych działań. Podgląd nie przesuwa rejestru obsłużonych wersji, nie tworzy aktywnych decyzji ani operacji i nie zapisuje Calendar.
5. Po odbiorze dopuszczonych źródeł i ustawień wznów zapis przez `pause-writes --resume`, który ponownie sprawdza grant, kalendarz i dopuszczenie planera. Uruchom zwykłą synchronizację, porównaj jej wynik z rzeczywistym Calendar i powtórz sprawdzenie pod kątem duplikatów. Włącz właściwy timer, a w DEV również wcześniej zaplanowaną jednostkę `.path`. Potwierdź co najmniej jeden przebieg z timera.

Przykład poleceń aplikacji dla PROD, wykonywanych jako użytkownik usługi z właściwym `current` lub sprawdzonym wydaniem. Skrypt sondy pochodzi z checkoutu tego samego SHA i odczytuje bazę oraz rzeczywisty kalendarz. Każde polecenie z zainstalowanego wydania używa `-I`.

```sh
release_python="$HOME/.local/lib/librus-calendar/current/.venv/bin/python"
"$release_python" -I -m app.cli status
"$release_python" -I -m app.cli pause-writes
"$release_python" -I -B scripts/probe_runtime.py
"$release_python" -I -m app.cli sync
"$release_python" -I -m app.cli agenda-preview
```

Dla poleceń administracyjnych DEV użyj interpretera aktywnego wydania i środowiska użytkownika usługi z `LIBRUS_CONFIG_FILE="$HOME/.config/librus-calendar-dev/config.json"` oraz `LIBRUS_REQUIRE_CALENDAR_PIN=1`. Do pobrania Librusa użyj jednostki z `LoadCredential`. Opcjonalne globalne `--config` i `--state` występują przed nazwą polecenia. W pracy na rzeczywistej instancji trzymaj się zatwierdzonej konfiguracji i właściwej bazy.

Przy ponownym łączeniu zachowaj dokładne powiązanie. Dla istniejącej bazy bez grantu aplikacja akceptuje poprzednika tylko przy zgodności `calendar_id`, `calendar_owner` i niezależnie zweryfikowanego `verified_sub` z chronionego `google-predecessor.json`. Przy rotacji klienta zatrzymaj wyzwalacze tej instancji, pozwól workerowi skończyć, zweryfikuj istniejący stan, użyj zatwierdzonej konfiguracji i tego samego adresu powrotu. Potwierdź nowy grant w panelu i zweryfikuj powiązanie oraz zwykłą synchronizację przed wznowieniem harmonogramu. Wybór innego konta lub kalendarza wymaga osobnej migracji. Zachowaj bazę i dzienniki. [Powiązanie grantu](../app/google_binding.py) · [Obsługa OAuth](../app/google_oauth.py).

## Dopuszczenie planera i koszty

`responses.json` jest prywatnym profilem `openai-responses` dla `gpt-6.1-sol/high`. Ustaw zatwierdzony projekt, klucz projektu, `prompt_version`, losowy 32-bajtowy `projection_key` zapisany szesnastkowo, `additional_redaction_terms`, `context_tokens` i `max_output_tokens`. Obowiązują `egress_class=approved-private-projection-v1` oraz potwierdzenie `owner_data_and_retention_approved`. Projekcja zastępuje odwołania i kontakty aliasami. Tekst szkolny nadal może identyfikować osoby. Przed włączeniem planera sprawdź rzeczywiste pola i odbiorcę, zasady przetwarzania i retencji, dostęp do modelu, ceny i pokrycie kosztów. Planer nie ma narzędzi ani poświadczeń Google.

`calendar_binding_sha256` oblicza `calendar_binding_digest` z potwierdzonego powiązania. `approved_fingerprint` oblicza funkcja o tej samej nazwie z tożsamości planera, instrukcji i schematu z zainstalowanego pakietu, uwzględniając bieżącą politykę projekcji i wersję zwartego formatu. Zmiana instrukcji lub schematu odpowiedzi zmienia ten skrót. Niezgodny profil zatrzyma planowanie z `planner_egress_unapproved`. Przed aktywacją nowej wersji sprawdź rzeczywistą projekcję i odnowione zatwierdzenie dla każdego celu. Pole `PLAN_FIELDS`, walidator `_planner` i `calendar_binding_digest` opisują dokładny profil. [Profil instancji](../app/instance.py) · [Dopuszczenie żądań](../app/responses_planner.py).

| Profil | Kontrola kosztu |
| --- | --- |
| PROD z rejestrem lokalnym | `credits_only`, ceny wejścia i wyjścia w mikro-USD za milion tokenów oraz dzienny, miesięczny i łączny limit w mikro-USD. Rejestr SQLite sprawdza rezerwację, a stan środków, politykę kredytową i ceny potwierdza operator u dostawcy. |
| PROD z limitem u dostawcy | `financial_policy` z `mode=provider-enforced-v1` oraz prawdziwymi potwierdzeniami `funding_verified`, `hard_limit_verified`, `credits_only` zastępuje pola `FINANCIAL`. Zachowaj dawny rejestr na wypadek powrotu do jego polityki. |
| DEV | Osobne konto i konkretny drugi kalendarz oraz wymagany pin wybierają politykę DEV w chronionym katalogu. Zwykła synchronizacja nie rezerwuje kosztów w dawnym rejestrze. Potwierdź finansowanie i rzeczywiste twarde ograniczenie dla użytych poświadczeń u dostawcy. |

Alarm wydatków informuje o progu. Dowód wymuszania limitu musi dotyczyć użytego projektu i klucza. Powtórz weryfikację przy zmianie warunków finansowania. Zwykły profil nie upoważnia do wysyłania historycznych eksperymentów, które mają odrębny zakres, wycenę i potwierdzenie. [Ewaluacja](evaluation.md) · [Runbook ewaluacji DEV](../.agents/skills/librus-evaluation/SKILL.md).

Zwykła synchronizacja używa jednego spójnego wejścia planera na zmienioną migawkę. Przy niezmienionym wejściu pomija wywołanie modelu i nadal sprawdza aktualny stan Calendar oraz rozlicza operacje. Godzinowy timer aplikacji wystarcza do obsługi tej ścieżki. [Kontrakty aplikacji](contracts.md).

## Rutynowe wydanie DEV i PROD

Przy [wersjonowanym wydaniu](development.md#wersja-pakietu-i-github-release) porównaj SHA tagu z zatwierdzonym `origin/main`, a sumę SHA-256 pliku wheel z CI i GitHub Release. Dla obu instalacji wymagaj tego samego SHA oraz identycznego pakietu. Jeśli między krokami zmieni się źródło albo pakiet, zatrzymaj przejście na następne środowisko i ustal faktyczny stan. Po poprawce wydaj nową wersję i zacznij odbiór od pierwszego zamówionego środowiska.

Przy zmianie szablonów panelu sprawdź listę zasobów w [instalatorze](../scripts/deploy.py) oraz [test pakietu](../tests/test_deployment.py). Wydanie zawiera także wspólne makra `controls.html` i `material.html`. Lokalny serwer ewaluacji, przykłady i narzędzia audytu pozostają poza wheel.

Obowiązują wyłącznie zamówione środowiska. Dla obu środowisk zweryfikuj DEV przed uruchomieniem PROD i użyj tego samego SHA. PROD można wdrożyć bez DEV. Scalony commit sam nie aktywuje wydania. Sprawdź `codex-ops doctor` i `codex-ops projects list` w środowisku operatora. Rejestr ma osobne wpisy DEV i PROD. Dla każdego celu sprawdź zakres `deploy_targets` i aktualny stan przez `codex-ops verify PROJECT`. Użyj zatwierdzonej ścieżki bez eskalacji, jeśli jest dostępna. Gdy wpis obsługuje samą weryfikację lub brak w nim działania wdrożeniowego dla celu, sprawdź istniejącą autoryzację kanonicznego launchera. [Runbook wdrażania](../.agents/skills/librus-deployment/SKILL.md).

Poniższy launcher aktualizuje już przygotowaną instalację na Linuksie z czystego checkoutu `origin/main` po aktualnym pobraniu referencji. Zgodnie z instrukcjami repozytorium potwierdź tożsamość Git/GitHub, przejrzany pełny SHA oraz zielone CI dla tego SHA na `main`. Launcher pobiera jeden wheel z udanego przebiegu CI tego samego repozytorium i sprawdza integralność artefaktu. Jeśli artefakt wygasł, uruchom `ci.yml` na `main` w ramach uzgodnionego wydania, sprawdź SHA i ukończone CI, a następnie ponów wybór artefaktu. `--dry-run` sprawdza źródło i artefakt. Wynik dry-run nie potwierdza przełączenia usług ani kalendarza.

**Jeśli zlecenie obejmuje DEV**, wykonaj kontrolę i sprawdź wynik przed uruchomieniem drugiej komendy.

```sh
.venv/bin/python scripts/release.py dev --dry-run
.venv/bin/python scripts/release.py dev
```

DEV wymaga obu aktywnych wyzwalaczy dla rutynowego wydania i korzysta z `sudo -n` wyłącznie dla dedykowanego `scripts/release_dev.py`. Ewentualną kontrolę istniejących uprawnień do tego helpera i wywołanie launchera wykonaj w tej samej sesji SSH z PTY. Helper zatrzymuje timer i `.path`, czeka na worker, bierze blokadę zapisu i przywraca wyzwalacze po sprawdzeniu jednostki WWW. Jeśli błąd nastąpił po przełączeniu `current`, wyzwalacze pozostają zatrzymane do diagnozy.

**Jeśli zlecenie obejmuje PROD**, wykonaj poniższą parę po sprawdzeniu celu. Przy zleceniu obu środowisk przejdź do niej dopiero po udanej weryfikacji DEV. Sprawdź wynik kontroli przed aktywacją.

```sh
.venv/bin/python scripts/release.py prod --dry-run
.venv/bin/python scripts/release.py prod
```

PROD uruchamia operator bez sudo. Rutynowe wydanie wymaga aktywnego timera. Jeśli katalogi `deploy/` w checkoutcie są zapisywalne dla grupy lub innych użytkowników, użyj czystego checkoutu tego samego SHA utworzonego z `umask 077`. Instalator zachowuje tryby kopiowanych katalogów. Launcher odracza przełączenie przy aktywnym workerze i po zmianie sprawdza świeżość monitora.

Po aktywacji potwierdź niezależnie dla każdego celu aktywny SHA, stan web, timerów i workera, w DEV także `.path`. Sprawdź rzeczywisty wynik synchronizacji z tego wydania, stan oczekujących i `unknown`, zachowane wpisy oraz brak duplikatów. Sprawdź aktualne alarmy i świeży eksport monitoringu, jeśli są skonfigurowane. Rozróżnij wynik aktywacji, synchronizacji i monitoringu w odbiorze.

## Pierwsza instalacja pakietu i migracja jednostek PROD

[`deploy.py`](../scripts/deploy.py) obsługuje ręczne przygotowanie pakietu, aktywację i weryfikację. W czystym checkoutcie `HEAD` musi wskazywać zatwierdzony pełny SHA osiągalny z pobranej referencji `origin/main`. Przygotuj [środowisko robocze](development.md#środowisko-lokalne) z Pythonem 3.12 i `requirements.lock`. Polecenie `prepare` uruchamia testy tym samym interpreterem, którym wywołujesz skrypt.

Przy budowie nowego wydania skrypt sprawdza prywatność drzewa i osiągalnej historii, testuje offline w osobnym katalogu domowym, buduje wheel i sprawdza zainstalowane zasoby. Narzędzia budowy określa [pyproject.toml](../pyproject.toml). Instalacja wheel w osobnym środowisku wydania używa wersji z [requirements.lock](../requirements.lock). Gotowe wydanie dla tego SHA może zostać ponownie użyte po weryfikacji. Przygotowanie nie otwiera produkcyjnej bazy i nie zatrzymuje usług.

```sh
.venv/bin/python scripts/deploy.py prepare --sha FULL_SHA
.venv/bin/python scripts/deploy.py activate --sha FULL_SHA --no-sync
```

Do wyraźnie zatwierdzonej migracji znanych jednostek dodaj do aktywacji `--migrate-legacy`. To jedyny wariant, który zastępuje znane stare jednostki i usuwa ich jednostki backupu. Aktualizacja z istniejącym stanem zachowuje ścieżkę bazy, powiązanie, identyfikatory, decyzje i oba dzienniki operacji. Przed przekazaniem zakończ aktywne przebiegi i rozlicz zapisy o nieznanym wyniku. `--no-sync` przy przekazaniu stanu z aktywnym grantem wymaga wstrzymanych zapisów i rozliczonych dzienników zwykłych operacji oraz odświeżania metadanych. Aktywacja sprawdza pakiet i ustawienia przed zatrzymaniem timera. Odmawia podczas pracy writera i odrzuca m.in. obce jednostki, niebezpieczne dowiązania i nieuzgodnione nakładki. [Runbook wdrażania](../.agents/skills/librus-deployment/SKILL.md).

`--no-sync` uruchamia web i monitor przy wyłączonym timerze synchronizacji. Po utworzeniu stanu i uzyskaniu świeżego odczytu monitora wykonaj `verify --no-sync` przy bezczynnym workerze. Po odbiorze pierwszego przebiegu włącz `librus-sync.timer` i wykonaj zwykłe `verify`. Sprawdza ono pakiet, konfigurację, stan jednostek, WWW, bazę i świeży eksport wygenerowany po przełączeniu. Osobno sprawdź prywatną trasę użytkownika, rzeczywistą synchronizację i odbiór agregatów przez Netdata. `scripts/install_linux.sh --sha FULL_SHA` instaluje same jednostki. Ustawienia prywatne pozostają poza pakietem.

Pierwsze przygotowanie DEV wymaga oddzielnego użytkownika, pakietu należącego do root, jego własnych jednostek systemd i drop-inu poświadczeń oraz prywatnej trasy HTTPS do gniazda Unix. Zastosuj procedurę pierwszego uruchomienia przed włączeniem `.path` i `.timer`. Launcher rutynowych wydań korzysta z istniejącej instalacji. [Jednostki DEV](../deploy/secondary) · [Walidacja aktywacji DEV](../scripts/release_dev.py).

## Monitoring Netdata i luki źródłowe

`librus-monitor.timer` w instalacji głównej uruchamia eksport co minutę. `monitor.env` ma pusty `LIBRUS_CONFIG_FILE=`, jawne `LIBRUS_BACKUP_ENABLED=0`, ten sam host i właściciela panelu oraz `LIBRUS_STATE_PATH` wskazujący tę samą bazę. Użyj ścieżki bezwzględnej lub `~`, bo systemd nie rozwija `$HOME` w pliku środowiska. Piaskownica ogranicza dostęp do chronionej konfiguracji i poświadczeń. Eksporter odczytuje agregaty SQLite bez migracji i domyślnie zapisuje `/var/lib/librus-monitor/status.json`. [Szablon monitoringu](../deploy/monitor.env.example).

Opcjonalny instalator `deploy/install-librus-monitor.sh APP_USER` wymaga uprawnień administracyjnych. Przed zmianą weryfikuje kontrolowane pliki i właściciela. `--migrate-legacy` dotyczy dokładnie rozpoznanych poprzednich plików. Późniejsze aktualizacje sprawdzają rejestr skrótów należący do root. Wczytanie nowego kolektora Python wymaga kontrolowanego restartu odpowiedniego procesu lub Netdata. Przy pierwszym wdrożeniu okna serwisowego wczytaj kolektor przed aktywacją aplikacji. [Instalator](../deploy/install-librus-monitor.sh) · [Konfiguracja Netdata](../deploy/netdata).

- Zatrzymanie aktywnego, włączonego timera przez aktywację otwiera 15-minutowe okno wyłącznie dla alarmu `librus_sync_timer_down`. Wznowienie timera kończy okno. Przerwane wdrożenie ma pierwotny termin wygaśnięcia, a ponowienie przy zatrzymanym timerze go nie przedłuża. Po wznowieniu sprawdź świeży odczyt kolektora i stan alarmu po jego ponownej ocenie.
- `librus_local.diagnostics` pokazuje bieżący wynik i ostatni zakończony przebieg z bezpieczną przyczyną. Etykiety wykresów alarmowych pozostają stałe, a mail opisuje alarm i wskazuje wykres diagnostyczny. Nieświeży, błędny albo niepełny eksport może dać `unknown`. Wykres `librus_local.calendar_probe` pokazuje liczniki rozpoczętych ponowień i odzyskań w ostatnich 24 godzinach. Pominięte pole i wartość `null` oznaczają brak pomiaru. Wyłączony backup nie uruchamia alarmów backupu.
- Panel Źródła rozróżnia pełne, częściowe i pominięte rekordy i pokazuje odzyskanie konkretnych źródeł. Niepełna lista pozostawia nieznaną resztę. Brak szczegółu może nadal pozwolić użyć potwierdzonego tytułu i dnia. Wartość historyczna nie potwierdza bieżącego odczytu. Zamknij lukę po dowodzie odzyskania właściwego rekordu, pola, listy lub usługi.
- `librus_delivery_blocked` otwiera się przy blokującej luce obserwowanej w trzech kolejnych godzinach timera lub przy włączonym timerze bez zarejestrowanej próby przez ponad 195 minut. Ręczne próby i podglądy nie nabijają godzin, a opcjonalne luki pozostają widoczne w diagnostyce. Alarmy timera, bazy, kolektora i nieznanych zapisów są niezależne. Alarm dostarczania prosi o mail otwarcia. Sprawdź zamknięcie w Netdata i diagnostyce także przy braku maila o powrocie.

Trasę mailową Netdata Cloud można zweryfikować na wyznaczonej instancji testowej z tym samym zakresem powiadomień. Tymczasowy fikcyjny wykres z kontekstem `librus_local.collection` i wymiarem `impact_blocked` powinien przejść przez 0 → 1 → 0, po utrzymaniu każdego stanu do przejścia alarmu. Sprawdź `clear → warning → clear` i jedną wiadomość o otwarciu, z pominięciem produkcyjnych danych i eksportów. Obsługę i archiwizację maili po potwierdzonym odzyskaniu opisuje [runbook alertów Gmail](../.agents/skills/librus-gmail-alerts/SKILL.md).

## Diagnostyka synchronizacji i SentryBox

Przy zgłoszeniu z Gmaila zastosuj [procedurę obsługi alertów](../.agents/skills/librus-gmail-alerts/SKILL.md) w granicach zlecenia. Na hoście aplikacji wybierz interpreter zainstalowanego wydania i odczytaj raport. `--at` wskazuje ostatni incydent do chwili z alertu wraz z przesunięciem UTC. `--run` odczytuje wskazany przebieg, także udany. Bez wyboru zobaczysz najnowszy incydent. Raport ma chronologiczne etapy i wyniki, ostatni punkt kontrolny, dostępne dowody i `next_success`, jeśli później zapisano pełny sukces. Sprawdź zgodność czasu, etapu i stanu alarmu. Przy braku raportu sprawdź dziennik właściwej jednostki systemd w tym oknie. `sync-diagnostics` czyta SQLite bez zapisu i bez kontaktu z usługami. Przy niedostępnej konfiguracji użyj globalnego `--state` z istniejącą, właściwą bazą.

```sh
release_python="$HOME/.local/lib/librus-calendar/current/.venv/bin/python"
"$release_python" -I -m app.cli sync-diagnostics
"$release_python" -I -m app.cli sync-diagnostics --at '2030-04-09T09:37:00+02:00'
"$release_python" -I -m app.cli sync-diagnostics --run "$run_id"
```

- Dla [ponawianych odczytów Librusa](contracts.md#źródła-i-checkpoint) sprawdź w obserwacjach `source` wynik `retry_succeeded` lub `retry_failed` oraz pierwotną przyczynę `transport_cause`. Dla ogłoszeń szukaj operacji `announcement` i kroku `read_announcement`. Przy niepowodzeniu sprawdź też osobny incydent z końcową przyczyną. Odzyskanie listy potwierdź w `collection.coverage.announcement.list_complete` i historii luk. Zmiana miesiąca i odczyt treści wiadomości nie korzystają z tego mechanizmu.
- Przy błędzie logowania odszukaj w `source` operację i numer przekierowania (`redirect_hop`, od zera). [Tylko pierwszy GET logowania](contracts.md#źródła-i-checkpoint) dopuszcza ponowienie. W `retry_succeeded` lub `retry_failed` pole `transport_cause` opisuje pierwszą awarię. Osobny incydent z decyzją `abort_login` opisuje końcowy błąd. `connect_timeout` oznacza przekroczenie czasu nawiązania połączenia, `read_timeout` na odczyt, a `timeout` brak rozstrzygnięcia fazy. Sam czas trwania nie wskazuje strony odpowiedzialnej za błąd.
- Odczyty zdarzeń do migawki Calendar współdzielą budżet jednej dodatkowej próby po timeoutcie GET, także podczas końcowej kontroli świeżości. Znany kod inny od 200 lub upływ budżetu i czasu blokują ponowienie. Szukaj obserwacji `read_timeout` i etapów `calendar_timeout_phase`, `calendar_retry_outcome`, `calendar_retry_timeout_phase`. Sam odczyt po timeoutcie nie dowodzi pełnej synchronizacji. Żaden zapis Calendar nie korzysta z tej polityki ponowień.
- `agenda_context_overflow` pokazuje zmierzoną wielkość pełnego wejścia, limit 320 000 bajtów UTF-8 i dostępny podział na sekcje. Limit bajtowy działa przed wywołaniem modelu, osobno od limitu tokenów dostawcy. Odtwarzaj problem na fikcyjnym materiale w największej sekcji, bez cichego obcinania wejścia. Starsze rekordy Codex i `lifecycle_failures` w `tool_result_rejected` są historią transportu wcześniejszych wydań.
- Przy odrzuconym formularzu lub komórce terminarza zacznij od obrysu w diagnostyce przebiegu i [odtwórz błąd na fikcyjnej stronie](testing.md#odtwarzanie-błędu-terminarza). Parser dopuszcza jeden dodatkowy, niezagnieżdżony formularz `POST` do `/przegladaj_oceny/uczen` na zaufanym adresie Librusa. Formularz musi być oddzielony od tabeli terminarza i zawierać tylko jedno pole ukryte, które parser pomija. Rozpoznana lista języków może wystąpić poza formularzem.

Przy błędzie formularza pracownik może zapisać `form-<opaque-id>.json` w prywatnym `calendar-form-diagnostics` obok bazy. Przechowuje do 100 plików o rozmiarze do 128 KiB każdy. Odszukaj artefakt lokalnie po `private_capture_id`, dostępny status to `written`, `capture_failed` albo `not_configured`. Plik pochodzi z tej samej odpowiedzi, zawiera ograniczony opis struktury bez surowego HTML i wartości formularza. Filtrowanie nazw jest heurystyczne, więc artefakt pozostaje prywatny. Błąd zapisu artefaktu nie zastępuje błędu pobrania.

Opcjonalny `sentrybox.json` trzyma w katalogu instancji przypisany DSN HTTPS (`dsn`) i `environment` (`staging` lub `prod`). Wczytują go panel przy starcie i zwykły worker. Usunięcie pliku wyłącza wysyłkę przy kolejnym starcie procesu. Nieprawidłowy plik daje ogólne ostrzeżenie. Raporty mogą dotyczyć awarii panelu, API, startu workera, utrwalenia grantu oraz przerwanych, nieudanych lub technicznie niepełnych synchronizacji. Każdy raport ma jedną krótką próbę HTTPS bez przekierowań. Zawiera dozwolone kody, etap, szablon trasy, wersję i ograniczone liczniki lub ramki. Treść szkoły, Calendar, żądania, tekst wyjątku i dane logowania zostają poza raportem. Zgłoszenia są grupowane według kodu i etapu. Przy `login_failed` synchronizacji klucz uwzględnia też operację logowania (`login_operation`) i końcową przyczynę. Rozpoznana przyczyna transportowa (`transport_cause`) ma pierwszeństwo przed ogólną kategorią błędu (`reason`). Dzięki temu ten sam timeout odczytu na tym samym etapie trafia do jednej grupy, nawet gdy biblioteka HTTP zwróci różne typy wyjątków. Wcześniejsze grupy zachowują swoją historię. Losowy `request_id` synchronizacji podaj lokalnie do `sync-diagnostics --run`. Sam podgląd i sama zaległość nie wysyłają raportu. [Zakres danych SentryBox](../app/sentrybox.py).

## Retencja, naprawa i wyjątkowe operacje

Zwykła synchronizacja stosuje 30 dni retencji treści źródeł, planów, podglądów i zbędnych danych audytu. `prune --days 30` pokazuje podgląd. `--apply` usuwa przeterminowane treści w miejscu tylko w uzgodnionym zakresie. Pozostają minimalne identyfikatory, skróty, decyzje, przyszłe fakty, znaczniki własności i usunięć oraz dzienniki. Pełny ślad `unknown` i `inflight` pozostaje do rozliczenia. Retencja technicznej historii synchronizacji, prób i pokrycia wynosi 90 dni. Otwarta luka zachowuje stan do udowodnionego odzyskania. Raport incydentu ma limit 32 KiB i liczniki pominięć. Oddzielna lista szczegółów technicznych mieści do 512 rekordów i 128 KiB na przebieg.

Po awarii zatrzymaj nowe wyzwalacze właściwego celu, poczekaj na zakończenie aktywnego zapisu i sprawdź `current`, jednostki oraz dzienniki. Zwykła synchronizacja rozlicza nieznany zapis przez odczyt dokładnego celu i porównanie znacznika oraz stanu z intencją. Wstrzymany zapis nadal pozwala na taki odczyt. Konflikt ręcznej zmiany kieruj do przeglądu. Przy nieznanym wyniku zapisu ani wysyłki do planera sam błąd transportu nie jest podstawą do ponowienia. Preferuj sprawdzone wydanie z poprawką. Starszy pakiet wolno aktywować po potwierdzeniu zgodności z aktualnym schematem i dziennikami. Zachowaj bieżące SQLite. Przywrócenie starszej bazy może utracić dowód wykonanego zapisu i spowodować duplikat. Przygotowanie, instalacja, aktywacja i retencja nie tworzą kopii bazy. Planowe kopie aplikacji są wyłączone.

Rzadkie działania wymagają ustalenia celu i oddzielnego odbioru. Poniższe odnośniki wskazują implementację oraz granice tych działań.

- `migrate-decisions --from OLD_DB` przenosi minimalne jawne decyzje, własność i nierozliczone dzienniki między zgodnie powiązanymi bazami. Wyjątek `--allow-legacy-binding` wymaga weryfikacji właściciela przez odczyt Google, niepustej tabeli własności z jednym oczekiwanym kalendarzem i skrótu konta Librusa.
- `rebuild --days 30` loguje się do Librusa, przegląda strony skrzynki i pobiera treść wiadomości z wybranego okresu. **Może oznaczyć wiadomości jako przeczytane.** Odczytuje też rzeczywisty Calendar, sprawdza własność po znacznikach i dokładnym ID, rekonstruuje lokalny stan i stosuje retencję. Używaj wyłącznie do uzgodnionego odzyskania. Do podglądu służy `agenda-preview`, a do odtworzenia historii [symulacja](evaluation.md). [Narzędzia stanu](../app/data_admin.py).
- `metadata-refresh --event-id ID` pokazuje odświeżenie metadanych wskazanego własnego wpisu. `--apply` korzysta z osobnego dziennika i może zapisać Calendar. Tego dziennika zwykły `sync` nie rozlicza. Wznów jego dokładny zakres tym samym poleceniem po sprawdzeniu stanu. `group-existing` oraz `cleanup-existing` przyjmują jawnie wskazane prywatne dane i plan związany z odciskiem stanu. Działają lokalnie. Sprawdź wynik podglądu przed ewentualnym `--apply`. Dawne `reanalyze` i `source-activate` zostały wycofane. [Metadane](../app/metadata_refresh.py) · [Grupy](../app/offer_groups.py) · [Lokalne porządkowanie](../app/source_admin.py).
- Jednorazowe rozszerzenie horyzontu PROD obejmuje wyłącznie przyszłe operacje po zatwierdzeniu. Zatrzymaj timer, rozlicz dzienniki i wstrzymaj zapis. Wybierz datę 60–335 dni do przodu w `Europe/Warsaw`, tak aby cały zakres z 30 dniami wstecz mieścił się w 12 miesiącach kalendarzowych. Użyj `sync --collect-through YYYY-MM-DD`, potem `migration-preview --through YYYY-MM-DD --plan-file PATH` z nowym prywatnym plikiem. Zweryfikuj źródła, decyzje, własność, wersje wpisów i alarmy. Po odbiorze wykonaj `pause-writes --resume` oraz `sync --migration-apply PATH`. Przy przerwaniu wstrzymaj zapisy, ustal wynik przez odczyt i w razie potrzeby odśwież pobranie oraz podgląd. Bramka zwykłego zapisu pozostaje aktywna do ukończenia zatwierdzonego planu i rozliczenia dziennika. Sprawdź Calendar i brak duplikatów w zwykłym przebiegu przed przywróceniem timera. [Procedura w kodzie](../app/future_migration.py).
