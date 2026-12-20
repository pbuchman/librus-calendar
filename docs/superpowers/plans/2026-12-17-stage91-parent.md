# Etap 9.1 · Jakość informacji dla rodzica — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Koordynacja i odbiór w bieżącym wątku.

**Goal:** Porównać ogólne zasady planowania z kontrolą SOL 6.1 High w formacie B i wskazać, które potrzeby rodzica wymagają zmian aplikacji.

**Architecture:** Mac weryfikuje prywatny materiał, odtwarza stany w czasie i ocenia skutki. Izolowana kopia planera korzysta z istniejącego klienta DEV. Specyfikacja, oczekiwania, oceny i wcześniejsze odpowiedzi pozostają poza wejściem planera.

**Tech Stack:** Python 3.12+, unittest, SQLite, local_eval, VirtualCalendar, Jinja2, Google Chrome na MacBooku.

**Spec:** [Pięć zatwierdzonych zasad i warunki odbioru](../specs/2026-12-17-stage91-parent.md)

## Global Constraints

- Start z istniejącego checkoutu feat/local-baseline. Czytaj AGENTS.md i local_eval/README.md. Przed obsługą konfiguracji lub klienta DEV przeczytaj politykę sekretów Home Dev. Dane, nazwy spraw, identyfikatory, raporty i zrzuty pozostają poza Git.
- Istniejące środowisko Maca i katalog prywatny przygotuj w powłoce z katalogu repo. Wszystkie polecenia poniżej używają tego środowiska. Weryfikacja ma poprzedzać porównanie.

```bash
umask 077
source "$HOME/.local/state/librus-evaluation-2026-12-16/run/venv/bin/activate"
export P="$HOME/.local/state/librus-calendar/local-evaluation/stage9.1"
python -m local_eval verify
export COHORT="$(python -c 'import json,os,pathlib; print(json.loads((pathlib.Path(os.environ["P"])/"plan-inputs.json").read_text())["cohort"])')"
```

- Prywatny `$P/plan-inputs.json` już istnieje. Zawiera skróty audytu, liczby kontrolne, ścieżki i identyfikatory wszystkich zapisanych wyników. Utrzymać katalogi 0700, robocze pliki 0600, zamrożone 0400. Nowe nienadpisywalne koperty przez frozen.publish. Nie odświeżać danych ani uruchamiać skryptów przepisujących audyt.
- Zegar Europe/Warsaw. Odtworzenie od początku, ocena od 1 września do odcięcia, także znane późniejsze skutki. Zachować źródła, kolejność i wersje, decyzje, maskowanie, schemat, model gpt-6.1-sol/high, profil A oraz format B z indeksem. Bez zmiany usług i zapisów do Google Calendar.
- Nie edytować archiwalnych plików stage9*.py, baseline.py, bridge.py, dev_client.py ani app/. Funkcja stage9.fingerprint obejmuje również **nowe** moduły stage9*.py. Nowe moduły nazwać parent_*.py. Oddzielny punkt wejścia `python -m local_eval.parent_cli`.
- Najpierw prace offline. Przed płatną częścią podać kosztorys oddzielnie dla próby fikcyjnej i historii, zweryfikować zgodę na konkretną serię zgodnie z dotychczasową procedurą. Jeden wynik na zmieniony stan, bez dodatkowego sędziego AI, ponawiania dla lepszego wyniku ani kolejnych wersji promptu w tym etapie.
- Po każdym zadaniu sprawdzić diff, uruchomić testy i publiczny skaner. Przed lokalnym commitem sprawdzić repo, autora i zakres. Bez push, PR, wdrożenia i pracy na PROD. Niezależny przegląd końcowego diffu zgodnie z AGENTS.md.

## Review Focus

1. Zadanie zamknięte przed wydarzeniem nie powinno ukrywać informacji potrzebnej w dniu wydarzenia.
2. Uzasadnienie, link i otwarta karta nie dowodzą, że wpis lub alarm dotarł do rodzica.
3. Brak treści, zmiana wersji i podobna sprawa po odmowie wymagają odrębnej obsługi.
4. Informacja po 19:00, zmiana czasu i nieznana pora wyjścia nie uzasadniają wymyślenia alarmu.
5. Przeciek odpowiedzi, powtórne użycie sesji i ręczna korekta mogą unieważnić eksperyment.

---

### Zadanie 1 · Zamknąć niezależny wzorzec

**Pliki** — utworzyć `local_eval/parent_reference.py`, `local_eval/parent_cli.py`, `tests/test_parent_reference.py`. Czytać frozen.py, timeline.py, prywatny manifest i audyt.

- [ ] Napisać testy `test_changed_audit_fails`, `test_unassigned_outside_score`, `test_future_revision_invisible`, `test_same_case_multiple_sources`. Wymagać odrzucenia zmienionego skrótu, unikalnych spraw, osobnych wyłączeń i braku informacji z przyszłości.
- [ ] Uruchomić `python -m unittest discover -s tests -p test_parent_reference.py -v`. Potwierdzić błąd importu.
- [ ] Dodać `verify_inputs(root: Path, expected: str) -> dict`. Sprawdzić timeline.verify, protokół, oba zestawy SHA-256, dodatkowe skróty manifestu, status i identyfikatory wyników. Sprawdzić komplet kroków, źródeł, okien i decyzji. Odczytać klucze z nagłówków spraw wzorca i uzgodnić liczby z manifestem. U pozostaje osobno.
- [ ] Przygotować prywatne `expectations.json` na podstawie wzorca, historii, dostępnych wtedy źródeł i pięciu zasad. Użyć ręcznej oceny znaczenia. Każda sprawa ma `id, group, versions, known_at, useful_by, actor, facts, allowed_views, forbidden, severity, owner, evidence, amendments`. owner dla każdego wymagania to planner, app albo delivery. Dopuszczać nieznany czas. Wpisy ze zmienioną oceną wymagają uzasadnienia. Bez kopiowania ocen dawnych modeli.
- [ ] Dodać `freeze_reference(root: Path, cases: list[dict]) -> str` i polecenie `python -m local_eval.parent_cli reference --expected "$COHORT"`. Odrzucić powtórki, luki i oczekiwania bez dowodu. Zamrozić zasady, dowody i wyjątki przed oceną. Ponowić testy do OK i sprawdzić identyczność ponownego odczytu. Lokalny commit modułu i testów.

### Zadanie 2 · Ocenić wszystkie zachowane wyniki offline

**Pliki** — utworzyć `local_eval/parent_score.py`, `tests/test_parent_score.py`. Rozszerzyć parent_cli.py. Wykorzystać stage9_review.trace, execution i results.action_sources.

- [ ] Napisać `test_review_only_is_not_calendar`, `test_closed_task_loses_future_fact`, `test_unknown_never_passes`, `test_all_arms_miss`, `test_corrected_run_is_diagnostic`. Przypadek bez żadnej operacji nadal ma znaleźć się w ocenie.
- [ ] Uruchomić `python -m unittest discover -s tests -p test_parent_score.py -v`. Oczekiwać błędu importu.
- [ ] Dodać `evidence_rows(result: dict, reference: dict) -> list[dict]` i `score(reference: dict, rows: list[dict], grades: list[dict]) -> dict`. Łączyć po dokładnych wersjach, odtwarzać stan przed i po zmianie oraz końcowy. Przechowywać powiązania wiele do wielu. Rozdzielić informację, kanał, terminowość i wykonanie. Dla każdego wymiaru użyć pass, minor, major, unknown lub na z powodem i dowodem. Liczyć unikalną sprawę raz według najpoważniejszego skutku. Pokazać osobno niewiadome, braki wspólne i nowe.
- [ ] `python -m local_eval.parent_cli archive --expected "$COHORT"` tworzy anonimowe pakiety i roboczy arkusz. Najpierw ocenić dostępne operacje. Uzasadnienia pokazać oddzielnie. Oceny semantyczne wprowadzić lokalnie bez reguł słów kluczowych, porównywania tytułów, głosowania modeli lub dopasowania do kontroli. Uzupełnić wszystkie sprawy we wszystkich wynikach. Zamknąć `python -m local_eval.parent_cli seal-archive --expected "$COHORT"`. Dopiero potem uzgodnić różnice z wcześniejszą oceną w ciemno. Odnotować, że wyniki historyczne były już znane.
- [ ] Sprawdzić pełny iloczyn spraw i wyników, wyłączenia, zero połączeń z modelem i brak zmian starych plików. Powtórzyć testy do OK. Lokalny commit.

### Zadanie 3 · Jedna ogólna zmiana i niezależna próba

**Pliki** — utworzyć `local_eval/agenda_plan_parent.md`, `local_eval/parent_policy.py`, `tests/test_parent_policy.py`. Rozszerzyć parent_cli.py. Oryginał `local_eval/agenda_plan_stage71.md` pozostaje bez zmian.

- [ ] Napisać `test_only_policy_differs`, `test_expectations_never_sent`, `test_policy_change_breaks_pin`, `test_held_cases_disjoint`. Uruchomić `python -m unittest discover -s tests -p test_parent_policy.py -v` i potwierdzić błąd.
- [ ] Autor zmiany dostaje wyłącznie oryginalną instrukcję, kontrakt i ogólne zasady produktowe, bez raportu, wiadomości i ocen. Użyć świeżego kontekstu wykonawcy zgodnie z AGENTS.md. Zmienić wyłącznie zasady identyfikacji podmiotu, zachowania istotnych warunków przy właściwym skutku, rozdzielenia planu i udziału oraz wyboru faktycznie należącego do rodzica. Pogodzić je z dotychczasową regułą ignorowania samej dostępności. Pozostawić zabezpieczenia i granice schematu.
- [ ] Przejrzeć diff. Każde zmienione zdanie musi wynikać z reguły produktowej obowiązującej także w innym kontekście. Zabronione nowe przykłady z historii, parafrazy wiadomości, listy tematów, nazwy, daty, wzorce leksykalne, wyjątki dla testów i zmiany w walidatorze. Dla identycznego stanu sprawdzić identyczność danych, legendy i schematu poza instrukcją. `pin_policy(root: Path) -> str` utrwala skróty diffu, instrukcji, kryteriów i kodu.
- [ ] Po zamknięciu instrukcji niezależny recenzent bez wglądu w kandydacki prompt, prywatne dane i wyniki tworzy prywatną próbę fikcyjną. Minimum dwie przeciwstawne sytuacje na każdą z pięciu zasad, różne dziedziny i sformułowania, w tym brak obowiązku, korekta i zmiana adresata. Przed pierwszym wywołaniem zamknąć oczekiwania i przypisanie do warstw. Przypadki wyłącznie aplikacyjne sprawdzić lokalnie. Zakaz użycia tej próby do zmian kandydata.
- [ ] Uruchomić ponownie testy do OK. Lokalny commit zmiany i mechanizmu zamrożenia. Odsłonić autorowi szczegóły próby dopiero po zamknięciu oceny.

### Zadanie 4 · Sprawdzić decyzje i terminowość w izolacji

**Pliki** — utworzyć `local_eval/parent_checks.py`, `tests/test_parent_checks.py`. Rozszerzyć parent_cli.py. Czytać app/evaluation_choices.py, app/evaluation_replay.py, test_evaluation_replay.py.

- [ ] Napisać `test_accept_reject_retry`, `test_revision_mismatch`, `test_later_similar_issue`, `test_private_once`, `test_after_evening_change`, `test_unknown_departure`, `test_dst`, `test_expired_offer`. Uruchomić `python -m unittest discover -s tests -p test_parent_checks.py -v` i potwierdzić błąd importu.
- [ ] W `check_choices() -> list[dict]` użyć fikcyjnego stanu, rzeczywistej logiki dopasowania i replay z VirtualCalendar. Sprawdzić zaakceptowaną i odrzuconą zgodną wersję, ponowienie bez duplikatu, zmienioną wersję, niejednoznaczność i następną podobną sprawę. Zachować stan przed, po i w kolejnym cyklu. W historii rozliczyć każdą decyzję według statusu. Nie wymuszać dopasowania.
- [ ] W `check_delivery() -> list[dict]` przejść przez dostępne ścieżki aplikacji na zegarze testowym. Weryfikować faktyczny komunikat, adresata, czas, zmianę po 19:00, jednorazowość, brak wycieku do kalendarza i wygaśnięcie. Użyć izolowanego odbiornika wyłącznie tam, gdzie istnieje prawdziwy nadawca. Gdy brakuje mechanizmu, utrwalić lukę oraz oczekiwany scenariusz. Nie budować zastępczego nadawcy, który zalicza własny test.
- [ ] Uruchomić `python -m local_eval.parent_cli checks --expected "$COHORT"`. Raportować oddzielnie wyniki symulacji, brak funkcji i brak dowodu rzeczywistej dostawy. Ponowić testy do OK. Lokalny commit.

### Zadanie 5 · Jedna próba przenoszenia reguł i jedno odtworzenie historii

**Pliki** — utworzyć `local_eval/parent_replay.py`, `tests/test_parent_replay.py`. Rozszerzyć parent_cli.py. Wzorować się na full_replay.isolated, policy_run, stage9.select_arm i stage9.run_arm.

- [ ] Napisać `test_empty_new_history`, `test_reject_wrong_identity`, `test_no_old_receipt`, `test_no_retry_unknown_dispatch`, `test_archive_unchanged`. Uruchomić `python -m unittest discover -s tests -p test_parent_replay.py -v`. Potwierdzić błąd. Testy nie wywołują API.
- [ ] Dodać `prepare(root: Path, expected: str) -> Path` i `run(root: Path, expected: str, action: str) -> dict`. Osobne katalogi pod `$P/fiction` i `$P/history/B`. Utrwalić protokół historii w `$P/history/protocol.json`, kopiować wyłącznie sprawdzone koperty wejściowe. Uruchamiać kopię pakietu w procesie tymczasowym z nową instrukcją. Wiązać tożsamość z właściwą projekcją, nową instrukcją, kodem, odrębnym pokwitowaniem oraz profilem i schematem kontroli. Nie wyłączać żadnej kontroli. Obsłużyć poniższe polecenia przez parent_cli.
- [ ] Uruchomić testy do OK, sprawdzić archiwalny odczyt i przejrzeć diff przed wysyłką. Lokalny commit. Polecenie `quote` tylko szacuje koszt. Przed każdym wywołaniem płatnej serii wymagana zgodność z kosztorysem i zakresem zgody dla tej serii.
- [ ] Próbę fikcyjną wykonać tylko dla przypadków dotyczących planera, na osobnych fikcyjnych stanach w formacie B, bez przykładów historycznych. Zamknąć obserwacje bez redakcji odpowiedzi. Wynik merytoryczny nie zmienia instrukcji ani zasad porównania. Awaria izolacji lub niezgodność wersji blokuje wysyłki.
- [ ] Wykonać dokładnie jedno historyczne odtworzenie. Zachować kolejność niżej. Po przerwaniu odczytać progress i wznawiać wyłącznie z tego samego dziennika po rozstrzygnięciu stanu wysyłki. Bez ręcznej naprawy odpowiedzi. Przy niepowodzeniu zachować konkretny dowód prywatnie i wskazać wąską przyczynę. Zamknąć wyłącznie własne zgody i transporty po każdej serii.

```bash
python -m local_eval.parent_cli quote --expected "$COHORT"
# Po weryfikacji zakresu i pokwitowania próby fikcyjnej
python -m local_eval.parent_cli fiction --expected "$COHORT"
python -m local_eval.parent_cli retire-fiction --expected "$COHORT"
# Po weryfikacji zakresu i pokwitowania historii
python -m local_eval.parent_cli preflight --expected "$COHORT"
python -m local_eval.parent_cli baseline --expected "$COHORT"
python -m local_eval.parent_cli progress --expected "$COHORT"
python -m local_eval.parent_cli retire --expected "$COHORT"
```

- [ ] Sprawdzić kompletność wszystkich godzin i wersji, stan decyzji, zgodność każdego żądania, liczbę wywołań wynikającą z rzeczywistych zmian, tokeny, koszt i czas. Zero nierozstrzygniętych wysyłek. Brak wyniku oznaczyć wprost. Zachować również nieudaną próbę.

### Zadanie 6 · Odbiór w Chrome i werdykt

**Pliki** — rozszerzyć `local_eval/parent_score.py`, `local_eval/parent_cli.py`, `local_eval/web.py`, `local_eval/README.md`. Utworzyć `local_eval/parent.html`, `tests/test_parent_web.py`.

- [ ] Napisać `test_unknown_blocks_promotion`, `test_regression_not_offset`, `test_blind_view_hides_cost_and_model`, `test_escaped_evidence`. Uruchomić `python -m unittest discover -s tests -p test_parent_web.py -v` i potwierdzić błąd.
- [ ] Dodać `parent_view(query: dict, root: Path = ROOT) -> dict` i widok `?page=parent`. `python -m local_eval.parent_cli review --expected "$COHORT"` tworzy arkusz do oceny według zamkniętego wzorca. Ukryć mapę modeli, wcześniejsze stopnie i koszt w widoku oceny, także w HTML. Przejrzeć każdą sprawę kandydata, również brak operacji. Druga osoba lub niezależny kontekst sprawdza każdą poważną różnicę na podstawie źródeł. Nierozstrzygniętych sporów nie zamieniać na sukces.
- [ ] `python -m local_eval.parent_cli score --expected "$COHORT"` weryfikuje pełne pokrycie, zamyka oceny i odkrywa wyniki. Zapisać prywatnie `$P/RAPORT.md`, `$P/score.json` i dowody. Pokazać stopień każdej zasady, zyski, regresje, braki wspólne, nowe i przeterminowane pytania, prawdziwe skutki decyzji, luki wykonania, koszty, status próby niezależnej oraz trzy werdykty ze specyfikacji. Oddzielić różnice obserwowane od wniosków o przyczynie. Jeden przebieg nie mierzy zmienności.
- [ ] Uruchomić `python -m local_eval serve`. W Chrome na Macu wejść na `http://127.0.0.1:8765/?page=parent`. Dla każdej zasady przejść od licznika przez sprawę do źródła, momentu wiedzy i obu wyników. Otworzyć też brakujące dane i wspólne pominięcie. Sprawdzić filtry, powrót, brak ujawnienia prywatnej treści w URL, brak obcięcia na 390 i 1280 px oraz działanie poprzedniego panelu stage9.
- [ ] Uruchomić `python -m unittest discover -s tests -p 'test_parent*.py' -v`, następnie `python -m unittest discover -s tests`, `python -m local_eval verify`, `python scripts/check_public_tree.py --working-tree` i `git diff --check`. Porównać skróty archiwum z manifestem. Lokalny commit i niezależna weryfikacja końcowej rewizji. Przekazać link do panelu i raportu, werdykt o kandydacie oraz zakres koniecznych zmian aplikacji. Zakończyć bez wdrożenia.
