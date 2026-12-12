# Szkolny terminarz — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dostarcz jedną chronologiczną agendę z drogą do źródeł i decyzji oraz sprawdzalną historią synchronizacji, zamknij wszystkie ustalenia w Chrome na DEV i scal zweryfikowany PR do `main` z dokumentacją.

**Architecture:** Serwer składa widoki ze spójnego odczytu istniejącej bazy SQLite. Minimalne fakty historyczne uzupełniają istniejące transakcje, bez drugiego planera i mechanizmu zapisu do Calendar. FastAPI i Jinja2 obsługują podstawowe przepływy, a niewielki lokalny skrypt chroni szkic, fokus i aktualność statusu.

**Tech Stack:** Python 3.12+, zależności z `requirements.lock`, SQLite, FastAPI, Jinja2, CSS, JavaScript, unittest, TestClient, Playwright tylko w testach, Google Chrome na MacBooku.

**Spec:** [Specyfikacja i macierz odbioru](../specs/2026-12-12-agenda-dev-design.md) · [Ustalenia techniczne i 48 prób](../decisions/2026-12-12-agenda-dev.md). Czytaj oba dokumenty przed pracą. To plan, nie poświadczenie wykonania.

## Global Constraints

- Strażniki z [AGENTS.md](../../../AGENTS.md) i [kontraktu agendy](../../simple-agenda-plan.pl.md) pozostają w mocy. POC zastąpienia silnika nie jest zadaniem tego PR.
- Model aplikacji pozostaje `gpt-6.1-sol/high`. Bez nowych wywołań modelu, ponownej analizy dawnych wiadomości, analizy załączników ani nowych zgód.
- Jedna agenda, istniejąca baza SQLite, dziennik operacji, mechanizm wykonawczy, harmonogram aplikacji i monitoring. Bez resetowania, kopiowania ani przywracania bazy.
- Zachowaj wszystkie reguły ochrony człowieka i ofert. Edycja tylko w trakcie decyzji. Późniejsze ręczne zmiany w Google Calendar.
- Interfejs po polsku, działający na telefonie, tablecie i komputerze. Pełna swoboda wyglądu i architektury informacji w granicach zachowań A–C. Nazwy plików i danych poniżej są kontraktem implementacyjnym, nie makietą.
- Europe/Warsaw na ekranie. Okna (T − 24 h, T], (T − 168 h, T], (T − 720 h, T] i pełny zachowany zakres. Teksty podlegają dotychczasowym regułom 30 dni. Nowe fakty statystyczne maksymalnie 90 dni.
- DEV to osobna instalacja. Bez wdrożenia na PROD. Bez realnych decyzji i zewnętrznych zapisów w testach. Wszystkie publiczne dane testowe są fikcyjne.
- DOT prowadzi całość na MacBooku. Wykonawca `gpt-6.3-astra/persistent`, osobni recenzenci kodu i UX `gpt-6.3-astra/max`. Nie zastępuj niedostępnego modelu. Cykliczna kontrola DOT co 10 minut nie uruchamia synchronizacji aplikacji.
- Trzy publiczne dokumenty pozostają w jednym commicie w historii gałęzi, PR i `main`. Dowody, stan koordynacji i zaznaczenia wykonanych kroków trzymaj w prywatnej kopii. Nie zmieniaj SHA przez dopisanie raportu po odbiorze.

## Review Focus

1. **R1** — po zmianie wersji między otwarciem karty a POST stara karta nie może zatwierdzić nowych danych, nawet gdy tytuł jest ten sam.
2. **R2** — potwierdzenie skutku po utracie odpowiedzi i ponownym uruchomieniu liczy jedną operację, również po przekroczeniu granicy doby.
3. **R3** — najbliższy termin leży poza setką ostatnich aktualizacji, a potwierdzony wpis jest powiązany z dawną propozycją zastąpioną korektą.
4. **R4** — podczas jesiennej zmiany czasu dwie różne próby o 02:15 pozostają rozróżnialne, a ręczna próba nie maskuje braku potwierdzenia timera.
5. **R5** — opóźniona odpowiedź odświeżenia po powrocie do karty nie może cofnąć nowszych danych, zmienić filtra, przejąć fokusu ani skasować edycji.

---

## Mapa plików i odpowiedzialności

| Obszar | Pliki |
|---|---|
| Nowe fakty w transakcjach | Nowy `app/activity.py`. Wywołania z `app/core.py`, `app/cli.py`, `app/sync.py`, `app/source_store.py`, `app/agenda_incremental.py`, `app/agenda.py` i `app/offer_groups.py`. |
| Odczyt | Nowe `app/activity_view.py` (miary i historia), `app/agenda_view.py` (agenda, kolejka i źródła), `app/review_form.py` (walidacja). |
| Strony | `app/web.py`, obecne szablony w `app/templates/` i nowe `agenda.html`, `activity.html`, `review.html`, `case.html`. `app/static/style.css` oraz nowy `app/static/agenda.js`. |
| Dystrybucja | `pyproject.toml`, `scripts/deploy.py`, `tests/test_deployment.py`. Utrzymaj sprawdzanie istniejących wydań według ich manifestów. |
| Odbiór | Nowe `tests/test_activity.py`, `tests/test_activity_view.py`, `tests/test_agenda_view.py`, `tests/test_review_form.py`, `tests/test_agenda_web.py` i `scripts/agenda_fixture.py`. Rozszerzenia dotychczasowych testów oraz `scripts/ui_fixture.py`, `scripts/render_demo.py` i `scripts/render_demo.cjs`. |

**Wspólny warsztat.** Wykonuj z katalogu głównego czystego klonu dostawy. Przed każdą operacją Git ustal repozytorium i konto, przy połączeniu zweryfikuj skuteczne poświadczenia zgodnie z regułami hosta. Przed każdym commitem sprawdź nazwę i e-mail autora oraz committera względem potwierdzonych metadanych projektu i `PROJECT_COMMIT_EMAIL` w `scripts/check_public_tree.py`. Nie zmieniaj ustawień globalnych. Komenda `commit_task` poniżej dotyczy tylko ścieżek podanych w kroku. Przeczytaj diff przed zatwierdzeniem.

```sh
run_suite() {
  .venv/bin/python -m unittest discover -s tests -p "$1" -v
}
commit_task() {
  message="$1"
  shift
  git add -- "$@" &&
  git diff --cached --check -- "$@" &&
  git commit -m "$message" -- "$@"
}
```

Testy Pythona dodawaj jako metody `unittest.TestCase`. Testy w przeglądarce uruchamiaj przez istniejący generator demo. Fragmenty `assert` są oczekiwaniami dla stanu opisanego obok. Uruchom test przed implementacją i potwierdź przewidywaną przyczynę niepowodzenia. Przy braku nowego modułu poprawnym pierwszym wynikiem jest `ModuleNotFoundError` dla tego modułu. Błąd środowiska nie zalicza tego kroku. Po implementacji wymagaj `OK`, bez nowych pominięć. Współdziel wyłącznie fikcyjne dane z `tests/test_support.py`, `tests/test_agenda.py` i `scripts/ui_fixture.py`.

### Task 0: Potwierdź gałąź i odtwarzalny punkt wyjścia

**Files:** trzy dokumenty wymienione w nagłówku wraz z tym planem, `requirements.lock`, `.github/workflows/ci.yml`.

**Interfaces:** wejście to czysty pełny klon i gałąź `feat/agenda-ux-dev`. Wynik to zweryfikowany dokumentacyjny commit D, SHA bazowe B i wynik testów przed zmianą.

- [ ] **0.1** Sprawdź `git remote get-url origin`, `git status --short --branch`, `git rev-parse --is-shallow-repository` i `git log -1 --name-only`. Oczekuj właściwego repo, czystej gałęzi, `false` i trzech plików Markdown w D przy pierwszym uruchomieniu. Przy wznowieniu sprawdź `git merge-base --is-ancestor "$D" HEAD`, kod 0. Nie importuj prywatnej gałęzi.
- [ ] **0.2** Po autoryzowanym odświeżeniu `origin/main` zapisz B. Jeśli baza poszła naprzód, włącz zmiany zwykłym merge na gałęzi dostawy, zachowując D. Zweryfikuj, że ścieżki i punkty włączenia z tego planu wciąż odpowiadają kodowi.
- [ ] **0.3** Uruchom `python3.13 -m venv .venv` przy braku środowiska i `.venv/bin/python -m pip install -r requirements.lock setuptools==80.9.0 wheel==0.45.1`. Sprawdź `.venv/bin/python -m pip check`. Oczekuj braku konfliktów. Do uruchomienia testów nie używaj prywatnej konfiguracji.
- [ ] **0.4** Uruchom `.venv/bin/python scripts/check_public_tree.py --working-tree --all-history --check-commit-identity` oraz `run_suite 'test_*.py'`. Wymagaj PASS i OK. Zapisz wyniki poza repo. Wynik „Ran 0 tests” traktuj jako niepowodzenie.
- [ ] **0.5** W izolacji odtwórz problem 5/4, błędną kolejność i przekierowanie do pustej wiadomości. Użyj `.venv/bin/python scripts/ui_fixture.py --port 8796` dla istniejących stanów oraz syntetycznych przypadków z zadań 4–5 dla brakujących. Na DEV tylko odczyt. Zapisz osobno rzeczywiste powiązania dostępne dzisiaj i wynik symulacji. Nie uzależniaj reprodukcji od nadal istniejących danych prywatnych.

### Task 1: Przyczyna uruchomienia, wersje źródeł i granica historii

**Files:** utwórz `app/activity.py`, `tests/test_activity.py`. Zmień `app/core.py`, `app/cli.py`, `app/sync.py`, `app/source_store.py`.

**Interfaces:** istniejące `AppStore`, `SyncController.run`, `source_version(source)` → `install(db, stamp: str) -> None`, `record(db, *, kind: str, subject: str, stamp: str, key: str, version: str | None = None, related: str | None = None, source_kind: str | None = None) -> None`, `run_context(run_id: str, *, preview: bool)` jako menedżer kontekstu. `stamp` to jednoznaczny czas UTC ISO. `key` rozróżnia skutki, `subject` jest stabilnym ID, `related` wskazuje powiązany obiekt. Pola zawierają wyłącznie metadane.

- [ ] **1.1** W `test_activity.py` dodaj `test_install_twice_preserves_legacy` i `test_message_and_announcement_versions`. Otwórz tę samą tymczasową bazę dwukrotnie. Zapisz A, A, B, A z tym samym ID, powtórz dla ogłoszenia. Sprawdź osobno dla obu `assert kinds == ['new','changed','changed']`, `assert history_before_reopen == history_after_reopen`. Dla odziedziczonego niezmienionego wpisu oczekuj `assert facts == []`.
- [ ] **1.2** Dodaj `test_preview_rollback_and_expiry`. Wycofaj zmianę, odtwórz preview i przerwaną próbę. Oczekuj `assert committed_changes == 0`. Po 90 dniach i sekundzie kolejna próba usuwa stare fakty, zachowując trwałe decyzje i niepewne zapisy. Uruchom `run_suite test_activity.py`, oczekuj braku rejestru.
- [ ] **1.3** W `activity.py` dodaj idempotentne tabele `activity_facts(key PRIMARY KEY, run_id, kind, subject, stamp, version, related, source_kind)`, `activity_runs(run_id PRIMARY KEY, trigger, preview)` oraz `activity_coverage(metric PRIMARY KEY, since)` poza ustawieniami wpływającymi na plan. Indeksuj czas i identyfikator próby. Wywołaj `install` w inicjalizacji magazynu, bez wstecznego dodawania faktów. Czyść według czasu faktu przy obecnym czyszczeniu prób. Utrata próby nie usuwa młodszego faktu. Nie kopiuj tekstów.
- [ ] **1.4** Rozszerz `AppStore.start_sync_run(self, *, trigger='unknown', preview=False)` o atomowy zapis przyczyny. W `app/cli.py` odróżniaj potwierdzone jednostki timera, ścieżkę żądania z panelu i nieznany powód. Zachowaj dotychczasowe `scheduled` dla zdrowia. Przekaż `trigger` jako opcjonalny argument nazwany do `SyncController.run`. Obejmij rzeczywiste wywołanie `_run_locked` kontekstem lokalnym dla danej próby, resetowanym w `finally`. Nie łącz żądań równoległych według czasu.
- [ ] **1.5** W istniejących transakcjach `save_message` oraz `_ingest_sources` porównaj stan przed i po zapisie. Rejestruj fakty `new` i `changed` wyłącznie przy rzeczywistym przyjęciu danych. Pomiń migrację, lustra techniczne, usunięcie, retencję i preview. Użyj identyfikatora wystąpienia zmiany oraz skrótu pełnej wersji źródła, by A→B→A nie znikało. `record` nie otwiera transakcji i nie wywołuje commit.
- [ ] **1.6** Uruchom `run_suite test_activity.py`, `run_suite test_sync.py` oraz `run_suite test_instance.py`. Wymagaj OK i braku zmian reguł monitorowania.
- [ ] **1.7** `commit_task "Track sync origins and observed source versions" app/activity.py app/core.py app/cli.py app/sync.py app/source_store.py tests/test_activity.py`

### Task 2: Obsłużenie wersji, rzeczywiste decyzje i potwierdzone skutki

**Files:** zmień `app/activity.py`, `app/agenda_incremental.py`, `app/agenda.py`, `app/core.py`, `app/offer_groups.py`, `tests/test_activity.py`.

**Interfaces:** z zadania 1 użyj `record`. Wynik to fakty `processed`, `supports`, `human_decision`, `create`, `update`, `cancel`. `processed` łączy ID źródła i wersję z planem, `supports` łączy źródło z działaniem, `human_decision` odnosi się do rewizji propozycji lub oferty, a skutek łączy wydarzenie z operacją.

- [ ] **2.1** Dodaj `test_only_handled_versions_count` na wzorze `tests/test_agenda_incremental.py`. Dla zaakceptowanej wersji ignorowanej biznesowo i jednej odłożonej sprawdź `assert processed_ids == {handled_id}`. Dla preview, odrzuconego snapshotu, odtwarzania checkpointu i samego katalogu `assert new_processed == []`.
- [ ] **2.2** Dodaj `test_human_and_automatic_are_distinct` oraz `test_unknown_then_reconciled_once` (R2). Po błędzie odpowiedzi, wznowieniu następnego dnia i odczycie potwierdzającym zapis wymagaj `assert create_count == 1`, `assert first_confirmation == readback_time` i `assert human_count == 0`. Dla rzeczywistej decyzji grupowej `assert human_count == 1`. Uruchom `run_suite test_activity.py`, oczekuj brakujących faktów.
- [ ] **2.3** W `commit_processed_sources` zapisuj tylko faktycznie obsłużone elementy `processed_versions` po kontroli wersji, z wykluczeniem odroczonych, bootstrapu i przywróceń. W `materialize_plan` powiąż potwierdzone wersje i działania po walidacji. Uwzględnij `link` bez tworzenia zdarzenia. Klucz przetworzenia obejmuje próbę, ID i wersję. Zamknięcie transakcji należy do istniejącego kodu.
- [ ] **2.4** Zapisuj decyzję tylko w udanych ścieżkach `resolve_proposal` i `resolve_proposal_group`, na podstawie realnej czynności. Bez dodatkowych przykładów uczenia. W `record_result` dopiero po ostatecznej walidacji `applied` zapisz skutek w transakcji wpisu Calendar. Użyj stabilnej tożsamości operacji i potwierdzonej wersji intencji, bez numeru próby. Nie zaliczaj `unknown`, `review`, samej rejestracji celu ani samej zgody. Zachowaj jawne rozróżnienie edycji zewnętrznej przy istniejącym dowodzie.
- [ ] **2.5** Uruchom `run_suite test_activity.py`, `run_suite 'test_agenda*.py'`, `run_suite 'test_offer*.py'` i `run_suite 'test_prefer*.py'`. Oczekuj OK oraz niezmienionej liczby wywołań modelu i operacji.
- [ ] **2.6** `commit_task "Link handled versions, decisions and confirmed calendar effects" app/activity.py app/agenda_incremental.py app/agenda.py app/core.py app/offer_groups.py tests/test_activity.py`

### Task 3: Statystyki i oś czasu z jednego odczytu

**Files:** utwórz `app/activity_view.py` i `tests/test_activity_view.py`.

**Interfaces:** fakty z zadań 1–2 oraz `sync_runs`, stan źródeł i `store.status()` → `activity_view(store, *, at: datetime, period: str, sync_minute: int, metric: str | None = None, run_id: str | None = None) -> dict`. Pola wyniku: `at, period, coverage, counts, runs, rows, last_ok, last_attempt, next_planned, freshness, warnings`. Okresy `24h`, `7d`, `30d`, `all`. Szczegóły filtra używają tych samych identyfikatorów co liczniki.

- [ ] **3.1** W `test_daily_summary_has_exact_members` odtwórz A3 wraz ze zmianą i ponowieniem. Sprawdź `assert [counts[k] for k in ('ok','message_new','message_processed','announcement_new','create','update')] == [24,3,3,1,2,1]` oraz `assert len(unique_ids) == counts[metric]` dla każdego rozwinięcia. Dla niezarejestrowanego okresu wymagaj `assert coverage == 'unknown'` zamiast wiarygodnego zera.
- [ ] **3.2** Dodaj `test_windows_and_timer_gap` (R4). Wstaw próby o `2030-10-27T02:15:00+02:00` i `2030-10-27T02:15:00+01:00`. Oczekuj `assert len(distinct_instants) == 2`. Sprawdź wykluczenie dolnej granicy i włączenie T dla wszystkich okresów oraz próbę ręczną po niepotwierdzonym timerze z A4. Uruchom `run_suite test_activity_view.py` przed dodaniem modułu.
- [ ] **3.3** Zaimplementuj opisany odczyt aktywności. Czytaj we wspólnym snapshotcie SQLite. Filtruj w UTC według reguł C, rozdziel czas próby i potwierdzenia. Rozróżnij pełne, częściowe i nieznane pokrycie. Licz unikalnych członków po typie i identyfikatorze. Dla metryk rozróżnij nowe, zmienione, przetworzone i oczekujące. Dane o decyzjach bieżących pobierz z zadania 4 niezależnie od okresu na etapie składania strony. Nie traktuj prób bez znanej przyczyny jako potwierdzenia harmonogramu.
- [ ] **3.4** W `test_freshness_is_independent_of_write_pause` sprawdź stan przy 90 minutach i 90 minutach plus sekunda, brak pierwszego sukcesu, stan nieznany, aktywną awarię, odzyskanie i pauzę samych zapisów. Oczekuj `assert stale_flags == [False, True]` oraz niezmienionego czasu sukcesu po minięciu planowanej godziny. Uruchom `run_suite test_activity_view.py`, a następnie zaimplementuj reguły świeżości C. Dane o wyłączeniu pobierania wymagają jawnego potwierdzenia.
- [ ] **3.5** Uruchom `run_suite 'test_activity*.py'`. Wymagaj OK, także po wygaśnięciu tekstu przed wygaśnięciem statystyk.
- [ ] **3.6** `commit_task "Compute auditable rolling activity and sync freshness" app/activity_view.py tests/test_activity_view.py`

### Task 4: Jedna agenda, jedna kolejka i źródła tej samej sprawy

**Files:** utwórz `app/agenda_view.py` i `tests/test_agenda_view.py`.

**Interfaces:** `read_agenda(store, *, at: datetime) -> dict` zwraca `upcoming, past, undated, decisions, by_action, by_source, sources`. `decision_target(view: dict, action_id: str, page_size: int) -> tuple[int, str] | None` zwraca przesunięcie i identyfikator kotwicy. `case_detail(view: dict, action_id: str) -> dict` zwraca `current, proposed, sources, evidence, changes, decision, delivery`. Identyfikatory są nieprzezroczyste. Widok ma dane prezentacyjne, bez surowych rekordów do wysłania klientowi.

- [ ] **4.1** Dodaj `test_grouped_is_not_missing` i `test_broken_reference_is_visible` (F01, U03). Dla 3 samodzielnych propozycji i 2 opcji jednej otwartej oferty sprawdź `assert len(view['decisions']) == 4` oraz `assert targets[option_a] == targets[option_b]`. Dla dwóch tytułów identycznych, lecz niezależnych spraw, sprawdź różne cele. Osobno zasymuluj utracone powiązanie i oczekuj jawnego problemu bez fałszywego zatwierdzenia. Nie zamykaj F01 na samej symulacji grupy.
- [ ] **4.2** Dodaj `test_earliest_not_in_recent_hundred` (R3, F02, A1) oraz `test_versioned_sources_both_ways` (F03, F08, A2). Wstaw 101 dalszych, później edytowanych wpisów i najbliższy wpis z nowszą propozycją zmiany. Sprawdź `assert upcoming[0]['event_id'] == nearest_id`, tylko jedno wystąpienie, obie daty i `assert len(case['sources']) == 3`. Sprawdź zmianę wersji, brak tekstu, cel na kolejnej stronie i koniec deadline o 10:00:01. Uruchom `run_suite test_agenda_view.py`, oczekuj braku widoku.
- [ ] **4.3** Zbuduj `read_agenda` z pełnych, pogrupowanych odczytów `canonical_actions`, `proposals`, `events`, `operations`, decyzji, źródeł oraz `list_proposal_groups(current=at)` pod blokadą magazynu w jednej transakcji odczytu. Nie używaj domyślnych limitów 100 jako pełnego zbioru. Uwzględnij `events.proposal_id`, historyczne `canonical_action_id`, aktualny `proposal_id` i potwierdzone `event_id`. Zachowaj starsze wpisy inwentarzowe. Nie zmieniaj kontraktu dotychczasowych API. Grupuj i sortuj przed paginacją według A. Włącz wszystkie nieustalone daty bez tworzenia fikcyjnej daty.
- [ ] **4.4** Zbuduj listę `decisions` z typami `proposal` i `group`. Otwarta grupa ma jedną kartę, po wyborze do review może wrócić tylko wybrana opcja. Wyjaśnij blokady i historię dawnych rewizji. Oblicz offset z pozycji na tej samej liście, kotwicę z typu i stabilnego ID, bez tytułów. Nie zezwalaj na samodzielną akceptację opcji z otwartej grupy. Jeśli odtworzono wadę materializacji na realnym kształcie danych, dodaj test regresji w `tests/test_agenda.py` oraz minimalną poprawkę w `app/agenda.py:materialize_plan` przed odbiorem. Zachowaj obie rewizje. Żadnej ręcznej edycji bazy DEV.
- [ ] **4.5** Zaimplementuj `case_detail`. Powiąż dokładne wersje propozycji z `action_sources`, `agenda_sources` i rejestrem faktów. Pokaż zachowane dowody do właściwych wersji, podstawę preferencji jedynie przy udokumentowanym zastosowaniu, ostatnią rzeczywistą decyzję oraz stan niepewny. Odróżnij historię od bieżącego obrazu. Filtry źródeł i skrzynka mają współdzielić ten porządek i wynik.
- [ ] **4.6** Uruchom `run_suite 'test_agenda*.py'` i `run_suite 'test_offer*.py'`. Oczekuj OK oraz identycznego stanu zapisów przed i po odczycie widoku.
- [ ] **4.7** `commit_task "Project a single agenda with exact decision and source targets" app/agenda_view.py tests/test_agenda_view.py`. Jeżeli wystąpiła opisana ścieżka materializacji, włącz też jej test i kod do tego commita.

### Task 5: Bezpieczna decyzja i edycja dat

**Files:** utwórz `app/review_form.py`, `tests/test_review_form.py` i `app/templates/review.html`. Zmień `app/core.py`, `app/web.py`, `app/templates/inbox.html`, `app/templates/offer_group.html`, `tests/test_web.py` i `tests/test_offer_web.py`.

**Interfaces:** `revision_for(proposal: dict) -> str` wyznacza skrót kanonicznej wersji ze stabilnego ID, powiązania, statusu, wersji źródeł, edytowalnych wartości oraz czasu ostatniej zmiany. `parse_review(form, proposal: dict) -> tuple[dict, dict[str, str]]` zwraca poprawkę i błędy według pola. `AppStore.resolve_proposal(self, proposal_id, decision, patch=None, *, current=None, expected_revision=None)` pozostaje zgodne z dawnymi klientami wewnętrznymi. Dla ścieżki webowej rewizja jest obowiązkowa.

- [ ] **5.1** Dodaj `test_missing_start_reject_without_date`, `test_exact_time_and_invalid_range` i `test_old_form_cannot_approve_new_revision` (R1). W prawdziwym tymczasowym magazynie wyślij dwa formularze z tą samą rewizją, następnie starą kartę po zmianie źródła. Sprawdź `assert first.status_code == 303`, `assert replay.status_code == 409`, `assert stale.status_code == 409`, `assert decision_count == 1`. Dla spacji, 31 lutego, pustego początku, złej kolejności i niejednoznacznego czasu oczekuj `assert response.status_code == 422` i wartości pozostałych pól. Odrzucenie bez daty przechodzi.
- [ ] **5.2** Uruchom `run_suite test_review_form.py`. Oczekuj braku walidacji lub ochrony rewizji. Zaktualizuj atrapę `FakeStore.resolve_proposal` o parametr nazwany i testuj też odrzucenie żądania bez rewizji.
- [ ] **5.3** Wydziel formularz z `inbox.html`. Użyj pól dnia i lokalnego czasu z czytelnym końcem zakresu, limitu 300 znaków i osobnej godziny dla deadline. W `parse_review` odrzucaj powielone parametry, spacje, niepoprawne daty i złe czasy. Dla dwuznacznej lub nieistniejącej lokalnej godziny wymagaj korekty. Końca całodniowego nie przesuwaj dwukrotnie. Zachowaj dotychczasową obsługę terminu bez końca i blokadę samodzielnych opcji. Odrzucenie i potwierdzenie odwołania nie stosują edycji. Nie ma literału `None`.
- [ ] **5.4** Przy POST wymagaj rewizji i sprawdź ją ponownie w transakcji `resolve_proposal` po odczycie bieżącej propozycji, przed jakąkolwiek modyfikacją. Sprawdź aktywny status, relację z działaniem i aktualność wersji względem źródła. Dla grup zachowaj istniejące `expected_revision` i atomową obsługę. Nie zmieniaj zabezpieczeń przed niepewnym zapisem. Konflikt pokazuje aktualny stan, błąd pola pozostawia szkic, sukces stosuje przekierowanie po POST. W obu wariantach testuj wymagane CSRF i źródło żądania.
- [ ] **5.5** Uruchom `run_suite test_review_form.py`, `run_suite 'test_*web.py'` oraz `run_suite 'test_prefer*.py'`. Oczekuj OK, brak nowego przykładu po konflikcie i brak mutacji przy przywracaniu wartości formularza.
- [ ] **5.6** `commit_task "Validate local decision times and guard against stale submissions" app/review_form.py app/core.py app/web.py app/templates/inbox.html app/templates/review.html app/templates/offer_group.html tests/test_review_form.py tests/test_web.py tests/test_offer_web.py`

### Task 6: Nowa strona główna, źródła, historia i wygląd

**Files:** dodaj `app/templates/agenda.html`, `app/templates/activity.html`, `app/templates/case.html` oraz `tests/test_agenda_web.py`. Zmień `app/web.py`, `app/templates/inbox.html`, `app/templates/sources.html`, `app/templates/source_preview.html`, `app/templates/google_calendar_panel.html`, `app/templates/review.html`, `app/templates/offer_group.html`, `app/static/style.css`, `tests/test_web.py`, `tests/test_sources_web.py`, `tests/test_offer_web.py` i `tests/test_google_picker_web.py`.

**Interfaces:** odczyty z zadań 3–4, formularze z zadania 5 → `GET /` agenda, `/events` kompatybilne wejście, `/messages` skrzynka, `/activity?period=24h` historia, `/activity/summary` fragment bez formularzy. Zachowaj dotychczasowe adresy szczegółów, podglądu, decyzji i integracji. Dla szczegółów miar przyjmuj `period, at, metric, run_id`, dla powrotu do źródeł `kind, offset` i stabilną kotwicę. Nie przyjmuj dowolnego adresu powrotnego.

- [ ] **6.1** W `test_home_source_decision_round_trip` przejdź w TestClient od `/` do każdego z 6 materiałów i przez działanie do karty. Sprawdź `assert selected_source_id == expected_id` i `assert target_fragment in card_ids`. W `test_intentionally_empty_and_retained` sprawdź osobne komunikaty, brak pustego cytatu i `assert '<script>private</script>' not in html`. W `test_period_members_and_scope` sprawdź zgodność rozwinięć, filtrowanie historii i brak wywołań usług. Uruchom `run_suite test_agenda_web.py`, oczekuj braku nowych wejść.
- [ ] **6.2** W `page` zastąp dotychczasowy podwójny mechanizm liczników i wybierania kart widokiem z zadania 4. Przekaż jeden odczyt czasu do wszystkich części. Powiąż `/messages/{message_id}` z prawdziwym źródłem. Dla dawnego technicznego adresu niebędącego wiadomością pokaż właściwy materiał, wybór źródeł albo jawny brak. Koduj parametry i sprawdzaj zakresy, nie wstawiaj do URL treści. Zachowaj powrót ze szczegółu i z działania.
- [ ] **6.3** Zbuduj wygląd od podstaw zgodnie z A–C. Użyj `inbox.html` jako wspólnej powłoki, nie narzucaj poprzedniego menu. Na telefonie umieść wybrany szczegół przed listą w kolejności czytania. Oznacz bieżącą pozycję, kontekst kart, tytuły akcji i link pomijania. Użyj semantycznych kontrolek i tekstowej alternatywy osi czasu. Zaprojektuj stany puste, bez daty, błędne i odzyskane. Kolor nie jest jedynym wyróżnikiem. Zachowaj oznaczenie danych demo i pokaż DEV tylko po potwierdzeniu środowiska przez konfigurację tej instalacji.
- [ ] **6.4** Dopasuj układ do dostępnego miejsca w panelach i wysokości okna. Zapewnij łamanie długich etykiet, przewijalność niskiej nawigacji, czytelność całej diagnostyki, odpowiednie obszary trafienia i widoczny fokus. Przycisk wznowienia pozostaje przy stanie zapisu. Panel połączenia i diagnostykę można rozwinąć bez utraty aktualnego kontekstu. Zachowaj wymagania V01–V10 i U01–U07.
- [ ] **6.5** Dla historii zastosuj `activity_view`. Parametry sprawdź według zamkniętego zbioru okresów i miar. Odpowiedź `/activity/summary` to tylko aktualna prezentacja statusu z `data-as-of` w UTC oraz zasięgiem danych. Chronią ją te same ograniczenia dostępu i `no-store`. Nie wywołuj metod inicjujących OAuth, odczyt Google ani synchronizację w celu aktualizacji statusu.
- [ ] **6.6** Dostosuj istniejące testy nawigacji i atrap do nowej strony wejściowej, zachowując asercje skutków i zabezpieczeń. Uruchom `run_suite 'test_*web.py'` oraz `run_suite test_demo.py`. Oczekuj OK. Obejrzyj pierwszą sprawę i stan na telefonie oraz laptopie w Chrome.
- [ ] **6.7** `commit_task "Put upcoming events, evidence and sync activity first" app/web.py app/templates/agenda.html app/templates/activity.html app/templates/case.html app/templates/inbox.html app/templates/sources.html app/templates/source_preview.html app/templates/google_calendar_panel.html app/templates/review.html app/templates/offer_group.html app/static/style.css tests/test_agenda_web.py tests/test_web.py tests/test_sources_web.py tests/test_offer_web.py tests/test_google_picker_web.py`

### Task 7: Odświeżanie statusu, szkic i zasoby wydania

**Files:** utwórz `app/static/agenda.js`. Zmień `app/web.py`, `app/templates/inbox.html`, `app/templates/review.html`, `pyproject.toml`, `scripts/deploy.py`, `tests/test_deployment.py`, `tests/test_agenda_web.py` oraz `scripts/render_demo.cjs`.

**Interfaces:** `/activity/summary` z zadania 6 i formularze z zadania 5 → `syncSummary(root: HTMLElement): Promise<void>`, `guardDecision(form: HTMLFormElement): void` i `focusSelection(): void` w pliku JavaScript. W `app/web.py` funkcja `agenda_integrity() -> str` wyznacza wartość SRI `sha256-` z zakodowanego w Base64 skrótu bajtów dostarczonego pliku.

- [ ] **7.1** W `test_agenda_script_is_pinned` sprawdź dla widoku aplikacji `assert integrity == agenda_integrity()`, `assert integrity in csp`, brak dowolnego kodu inline i niezmienione ograniczenia na pozostałych trasach. W `test_release_includes_agenda_assets` sprawdź `assert required_files <= set(manifest['resources'])` i wykrycie brakującego zasobu. Uruchom `run_suite test_deployment.py` i `run_suite test_agenda_web.py`, oczekuj braku pliku lub skrótu.
- [ ] **7.2** W `render_demo.cjs` dodaj `testLateSummary(page)` (R5). Zatrzymaj pierwsze żądanie fragmentu przez lokalną atrapę, wpisz tytuł, przestaw filtr w widoku historii w osobnej próbie, wywołaj nowe odświeżenie, a na końcu zwolnij starsze. Użyj `assert.strictEqual(await title.inputValue(), draft)`, `assert.strictEqual(await title.evaluate(e => e === document.activeElement), true)` i `assert.strictEqual(await summary.getAttribute('data-as-of'), newer)` z `node:assert/strict`. Przed implementacją oczekuj braku odświeżenia. Dostosuj istniejące selektory do roli i celu nowych ekranów. Zachowaj sprawdzenia demo, oferty, podglądu, izolacji i błędów konsoli.
- [ ] **7.3** Wczytuj jeden zewnętrzny plik lokalny z `defer` i `integrity`. Włącz wyłącznie pasujący skrót w `script-src` dla właściwych odpowiedzi HTML. Zachowaj `script-src 'none'` poza nimi. Nie włączaj `unsafe-inline`, `eval` ani zdalnych zasobów. Obejmij `static/*.js` pakowaniem w `pyproject.toml`. Dodaj do `scripts/deploy.py:RESOURCES` nowe szablony, `offer_group.html` i skrypt. Nie zmieniaj kontroli pochodzenia wydania.
- [ ] **7.4** W `syncSummary` odświeżaj wyłącznie widoczny status co najwyżej po 60 s i po powrocie do karty. Sprawdzaj typ odpowiedzi i oczekiwany element, ignoruj starszą odpowiedź po zmianie kontekstu. Zachowaj wybrany okres, fokus i formularze. Po awarii pokaż czas ostatniego odczytu. Nie nadpisuj wybranego historycznego T. W `guardDecision` śledź różnicę względem wartości początkowych, umożliwiaj reset jednej karty, ostrzegaj przed opuszczeniem zmienionego formularza, nie blokuj poprawnego wysłania. Nie używaj trwałego magazynu. W `focusSelection` rozróżnij wejście w szczegół od powrotu do wiersza. Obsłuż klawiaturę, historię i zmianę orientacji.
- [ ] **7.5** Uruchom `run_suite test_deployment.py`, `run_suite test_agenda_web.py` i próbę Chrome z kroku 8.5 w wariancie podstawowym. Oczekuj OK, braku błędów CSP, zachowanych szkiców i braku niepożądanych połączeń. Test zainstalowanej paczki musi działać spoza checkoutu.
- [ ] **7.6** `commit_task "Keep status fresh without discarding decisions and package trusted UI assets" app/static/agenda.js app/web.py app/templates/inbox.html app/templates/review.html pyproject.toml scripts/deploy.py tests/test_deployment.py tests/test_agenda_web.py scripts/render_demo.cjs`

### Task 8: Powtarzalny odbiór decyzji i regresji w izolacji

**Files:** utwórz `scripts/agenda_fixture.py`. Zmień `scripts/ui_fixture.py`, `scripts/render_demo.py`, `scripts/render_demo.cjs`, `tests/test_demo.py`, `tests/test_google_picker_web.py`, `docs/demo.pl.md` i `docs/demo.md`.

**Interfaces:** `seed_acceptance(store: AppStore, scenario: str, now: datetime) -> None` oraz `make_synthetic_sync(store: AppStore, scenario: str, now: datetime) -> Callable[[], None]` w `scripts/agenda_fixture.py`. Nowa opcja `--scenario` dla serwera i generatora z wartościami `default`, `audit`, `empty`, `failure` i `history`. Domyślne demo zachowuje obecny zegar i dane. Każdy wariant ma nową tymczasową bazę.

- [ ] **8.1** W `test_fixture_is_offline_and_repeatable` uruchom wariant dwa razy, zakaż inicjalizacji prawdziwych klientów i odczytu konfiguracji. Sprawdź `assert source_counts == [15,14,13,10]` dla wiadomości, ogłoszeń, terminarza i zastępstw, `assert len(decisions) == 4` w pierwszej próbie oraz `assert calls_to_external_services == []`. W `test_fixture_replay_cannot_duplicate_effect` wykonaj decyzję dwa razy i sprawdź po ponownym wejściu `assert confirmed_effects == 1`. Uruchom `run_suite test_demo.py`, oczekuj braku wariantów lub skutków w atrapie.
- [ ] **8.2** Użyj izolacji z `ui_fixture.py`. Dla `audit` zasiej fikcyjny odpowiednik F01–F10 i A1–A2, w tym 6 terminów oraz długie etykiety. W `history` przygotuj A3–A4, dodatkowe 101 wpisów i kolejkę dłuższą niż `REVIEW_PAGE_SIZE`. W `empty` pokaż brak wpisów i podglądu. W `failure` przygotuj A5, odmowę, odzyskanie, niepewny wynik i przerwaną próbę. Odtwarzaj wejściowe skutki tylko przez rzeczywiste lokalne funkcje magazynu i atrapy. Nie dodawaj testowych tras do wdrażanej aplikacji.
- [ ] **8.3** W `test_google_picker_web.py` wykorzystaj dotychczasowe atrapy do powtórki pozycji 42. Nie osłabiaj wymogu prywatnego originu dla OAuth. Widoki niedostępne w demo odtwórz z syntetycznym kontekstem właściwego szablonu oraz testuj ich prawdziwe POST przez TestClient z atrapą. Wyraźnie odróżnij te dowody od testu połączonego konta.
- [ ] **8.4** Rozszerz generator o przekazywanie `--scenario`, pomiary kontrastu, przewijania i fokusu, `elementFromPoint`, kolory wymuszone oraz asercje A1–A5 i F, V, U. Raportuj identyfikator testu, viewport, oczekiwanie i pomiar. Żądania spoza loopbacku blokuj. Używaj wyłącznie syntetycznych danych. Zaktualizuj opis uruchomienia obu wersji językowych.
- [ ] **8.5** Uruchom poniższe polecenia na MacBooku. Dla zadania 7 uruchom poniższy blok tylko z wariantem default i bez argumentu --scenario. Gdy port 8796 jest zajęty, wybierz inny wolny port lokalny i stosuj go spójnie. Dla zadania 8 wszystkie pięć procesów ma zakończyć się kodem 0. Nie zastępuj późniejszej niezależnej sesji Computer Use tymi pomiarami.

```sh
QA="$(mktemp -d)"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
test -x "$CHROME" || exit 1
npm install --prefix "$QA/tools" playwright || exit 1
for variant in default audit empty failure history; do
  .venv/bin/python scripts/render_demo.py --port 8796 --scenario "$variant" \
    --playwright-module "$QA/tools/node_modules/playwright" --browser-executable "$CHROME" \
    --output "$QA/$variant/images" --qa-output "$QA/$variant/proof" || exit 1
done
```

- [ ] **8.6** Sprawdź `run_suite test_demo.py` i `run_suite test_google_picker_web.py`. Oczekuj OK. Otwórz warianty w Chrome także ręcznie poprzez `.venv/bin/python scripts/ui_fixture.py --port 8796 --scenario audit` i analogicznie dla pozostałych. Odbierz powrót, szkic, decyzję, konflikt, odświeżenie i wąski ekran. Po każdym wariancie zamknij tylko swój serwer.
- [ ] **8.7** `commit_task "Exercise agenda and decision workflows with isolated browser scenarios" scripts/agenda_fixture.py scripts/ui_fixture.py scripts/render_demo.py scripts/render_demo.cjs tests/test_demo.py tests/test_google_picker_web.py docs/demo.pl.md docs/demo.md`

### Task 9: Oddaj kandydata i przeprowadź niezależne review

**Files:** cały diff gałęzi od B, `.github/workflows/ci.yml` jako źródło sprawdzeń, trzy pliki dokumentacji z D.

**Interfaces:** wykonawca oddaje pełny SHA H, bazę B, D, numer i adres draft PR oraz raport. Recenzent oddaje identyfikator opublikowanego review dla H i listę ustaleń. DOT weryfikuje zewnętrznie każdy etap.

- [ ] **9.1** Uruchom `run_suite 'test_*.py'`, `bash -n scripts/install_linux.sh`, `bash -n deploy/install-librus-monitor.sh`, skan z 0.4 i `git diff --check "$B"...HEAD`. Wymagaj OK, PASS i kodów 0. Sprawdź ręcznie zakres publikacji oraz brak materiałów prywatnych. Sprawdź `git merge-base --is-ancestor "$D" HEAD`. Zapisz H z `git rev-parse HEAD`.
- [ ] **9.2** Wypchnij wyłącznie gałąź dostawy i utwórz albo odnajdź draft PR do `main`. Sprawdź zdalny HEAD, listę commitów zawierającą D i trzy publiczne ścieżki w diffie. Opisz scenariusze i wyniki, bez danych DEV. Tu kończy się pierwsze zlecenie wykonawcy. Nie scalaj PR.
- [ ] **9.3** DOT zleca świeżej Astrze MAX review pełnego diffu B…H, w tym R1–R5, migracji, prywatności, testów i zasobów. Recenzent publikuje na GitHubie review `COMMENT` z uwagami przy liniach i podsumowaniem także przy braku usterek. Zweryfikuj opublikowany stan, adres i `commit_id == H`. Bez samodzielnego zatwierdzania PR przez autora.
- [ ] **9.4** DOT kieruje każdą zasadną uwagę do wykonawcy, który najpierw dodaje test odtwarzający, poprawia kod, sprawdza wyniki, commituje i odpowiada z dowodem. Przy rozbieżności potrzebne potwierdzenie recenzenta. Po zmianie H wróć do 9.1, używając tego samego PR. Sprawdź zielone CI dla aktualnej rewizji i brak otwartych problemów przed DEV.

### Task 10: Wdrożenie gałęzi na DEV, niezależny audyt i merge

**Files:** [instalacja secondary](../../direct-integrations.md#separate-linux-installation), [jednostki](../../../deploy/secondary/), manifest paczki, raporty i stan sesji poza repo.

**Interfaces:** wejście to zatwierdzony technicznie H z 9.4. Wynik to wersja działająca na DEV, dowody audytu H, status MERGED, commit M na `main`, potwierdzona obecność D i wyłączony nadzór.

- [ ] **10.1** Wykonawca weryfikuje politykę sekretów, autoryzowany cel DEV, odrębną usługę i uruchomiony kod. Ponownie utwórz prywatny katalog `QA="$(mktemp -d)"`, jeśli to nowa sesja. Potwierdź zgodność `git rev-parse HEAD` z H i pusty `git status --porcelain`. Zbuduj wheel poleceniem `.venv/bin/python -m pip wheel --no-build-isolation --no-deps --wheel-dir "$QA/wheels" .` w czystym środowisku z 0.3. Wymagaj jednej paczki i oryginalnego zestawu zasobów powiększonego o pliki z zadania 7. Odnotuj pełny H, SHA-256 paczki oraz skróty zainstalowanych zasobów.
- [ ] **10.2** Użyj uprawnionej procedury odrębnej instalacji DEV. Wersjonowany katalog, weryfikacja importów z zainstalowanego interpretera z `-I`, brak aktywnego zapisu podczas zmiany, zachowane powiązania, timer, pauza, trasa i uprawnienia. Nie uruchamiaj produkcyjnego `deploy.py activate`. Zweryfikuj zgodność `current`, procesu, plików i prywatnego adresu panelu. Brak potwierdzenia H blokuje odbiór.
- [ ] **10.3** DOT uruchamia innego audytora Astra MAX. Minimum 30 minut czynnej eksploracji i powtórki w Google Chrome przez Computer Use na MacBooku na DEV. Następnie dodatkowe scenariusze izolowane z tego samego H. Wymagaj przedziałów czasu, dowodów do 27/27 i A1–A5, klasyfikacji 48 prób oraz nowych ustaleń. Potwierdź H ponownie po audycie.
- [ ] **10.4** Każde otwarte P0–P3, w tym nowe, wraca do wykonawcy. Po zmianie odtwórz scenariusz, wykonaj właściwe kroki testów, wróć do 9.1 i odbierz nowy H. Uzupełnij brak dowodów przed merge. Nie zamykaj etapu na podstawie samego upływu 30 minut.
- [ ] **10.5** Po zgodności H dla PR, CI, review, DEV i UX sprawdź ponownie bazę oraz zasady scalania. Przy zmianie treści przez integrację ponów 9–10. Zachowaj D jako przodka, bez squash ani rebase. Wymagaj tożsamości wynikowego commita zgodnej z kontrolą projektu. Zmień draft na ready i scal zweryfikowaną rewizję zgodnie z ochroną gałęzi. Nie wymuszaj scalenia i nie zmieniaj reguł repozytorium.
- [ ] **10.6** Odczytaj PR jako MERGED, pobierz aktualne `origin/main`, ustal M z wyniku PR. Wymagaj kodu 0 dla `git merge-base --is-ancestor "$M" origin/main`, `git merge-base --is-ancestor "$D" "$M"` oraz `git diff --exit-code "$H" "$M" --`. Sprawdź na M zawartość wszystkich trzech dokumentów względem D i ich odnośniki, zielone CI po merge i nadal działający DEV H. Odróżnij identyczne drzewa od identycznych SHA. W razie braku któregokolwiek pliku nie uznawaj dostawy za zakończoną. Bez ponawiania już wykonanego merge i bez wdrożenia na PROD.
- [ ] **10.7** DOT zamyka zlecenia, blokuje ponowne delegowanie, wyłącza wyłącznie własny harmonogram i sprawdza to odczytem. Raport końcowy zawiera odnośniki do PR, review, CI i 3 dokumentów na `main`, D, H, M, dowód zgodności DEV, czas audytu, wyniki, poprawki i ograniczenia.

## Pokrycie specyfikacji

| Wymagania | Zadania | Odbiór |
|---|---|---|
| A, F01–F03, U03 | 4, 6, 8 | A1, A2, 17–24 |
| B, F04–F10, U01, U05 | 2, 4–8 | A2, A5, 08–19, 23–28, 40–43 |
| C, U02, U04, U06, U07 | 1–3, 6–8 | A3, A4, 04–07, 12, 29–32, 38–39, 44–45 |
| V01–V10, responsywność i dostępność | 5–8 | 01–03, 07, 11, 23, 27, 31–37, 46–48 |
| Publikacja dokumentacji, prywatność, CI, DEV, review i ponowne audyty | 0, 7–10 | D w historii M, identyczne drzewa H i M, potwierdzony DEV, zamknięte wszystkie ustalenia |
