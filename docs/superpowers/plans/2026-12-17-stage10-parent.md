# Etap 10 · Jedna sprawa, trzy rodzaje skutków — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Praca w bieżącym wątku.

**Goal:** Rodzic otwiera plan klasy, decyduje o swojej części sprawy i nadal widzi aktualne przygotowanie po zamknięciu decyzji.

**Architecture:** Jedna agenda SQLite. Do dotychczasowych działań kalendarzowych dołączamy powiązane lokalne wybory i informacje z oddzielną historią. Najpierw testujemy mechanikę od gotowego planu do widoku rodzica w izolacji.

**Tech Stack:** Python 3.12+, SQLite, unittest, FastAPI, Jinja2, VirtualCalendar, Google Chrome na MacBooku.

**Spec:** [Projekt etapu 10, przykłady i reguły brzegowe](../specs/2026-12-17-stage10-parent-design.md)

Projekt wykonawczy do oceny. Proponowana granica etapu to lokalny wariant na danych fikcyjnych. Ten dokument nie uruchamia implementacji.

## Global Constraints

- Czytaj AGENTS.md i projekt przed kodem. Zachowaj bieżący worktree feat/local-baseline. Przed obsługą konfiguracji Home Dev sprawdź wymaganą politykę sekretów.
- Bez dostępu do Librusa, rzeczywistego Google Calendar, API modeli, DEV i PROD. Bez zmian promptów, ich legend, schematu odpowiedzi modelu, wzorca i historycznych wyników. Bez migracji aktywnych baz. Bez pushowania.
- Użyj istniejącego AppStore w symulacji, jednego planu, zegara Europe/Warsaw i istniejącego wykonawcy operacji. Dane testowe opisują skutki wprost. Nigdy nie odgaduj ich z tytułu, uzasadnienia lub słów kluczowych. Nie traktuj wyników fikcyjnego planera jako dowodu jakości modelu.
- Przed zmianami uruchom w katalogu repozytorium i zachowaj prywatnie wynik kontroli. Oczekuj zgodnego zamrożenia oraz 155 wersji, 2876 godzin i 5 decyzji. Nie odświeżaj zbioru.

```bash
umask 077
source "$HOME/.local/state/librus-evaluation-2026-12-16/run/venv/bin/activate"
export P="$HOME/.local/state/librus-calendar/local-evaluation/stage10"
mkdir -p "$P"
python -m local_eval verify
(cd "$P/../stage9.1" && shasum -c delivery.sha256)
```

## Review Focus

1. Wybór zamknięty w jednej karcie, starszy formularz w drugiej. Odrzuć zapis bez utraty pierwszego wyboru (2).
2. Zmiana zbiórki oraz usunięcie wybranej opcji mają inne skutki dla decyzji (2). Przy chronionym wpisie pokazuj stan szkoły i stan Calendar (4).
3. Niedostępny temat, błąd pobrania i powrót treści przy tym samym skrócie muszą być rozróżniane (1, 2).
4. Przerwa przez północ i awaria po odbiorze przed potwierdzeniem nie mogą powodować utraty lub dublowania skrótu (3).
5. Poufność obowiązuje także w treści generowanej przez dotychczasowy mechanizm opisów wydarzeń, odsyłaczach i dziennikach (1, 5).

## 1 · Jeden plan i zapis niezależnych skutków

**Pliki.** Dodaj `app/parent_effects.py`, `local_eval/stage10_fixture.py`, `tests/test_stage10_effects.py`. Rozszerz `app/agenda.py` w funkcji `materialize_plan`. Wzoruj się na `local_eval/parent_checks.py` i `app/agenda_incremental.py`.

**Interfejs.** Dodaj opcjonalny argument nazwany `parent_batch: dict | None = None` wyłącznie do lokalnego wywołania materializacji. W aplikacji bez symulacji obecność takiego pakietu jest błędem. `validate_batch(batch: dict, snapshot: dict, plan: dict) -> dict` sprawdza zamknięty zestaw pól. `apply_batch(db, batch: dict, prepared: list, plan_id: str, stamp: str) -> None` działa w transakcji właściciela. `workshop_fixture() -> dict` zwraca fikcyjne źródła, plan kalendarzowy i odrębny pakiet skutków z projektu.

- [ ] Dodaj testy z wejściem z 10 marca, drugą sprawą z jednej wiadomości i jedną sprawą z dwóch wiadomości. Użyj poniższych asercji po przejściu kolejki, bez ręcznego dodawania wpisów wynikowych.

```python
# test_three_effects_one_case
self.assertEqual((len(events), len(choices), len(notes)), (2, 1, 1))
self.assertEqual({e["kind"] for e in linked_calendar_items}, {"event", "deadline"})
self.assertEqual(len(case_ids), 1)
# test_rollback_stale_preview_and_replay
self.assertEqual(before, after_failed_transaction)
self.assertEqual(after_once, after_retry)
```

- [ ] Uruchom `python -m unittest discover -s tests -p test_stage10_effects.py -v`. Potwierdź brak obsługi pakietu.
- [ ] Zdefiniuj pakiet v1 z odciskiem migawki, rewizją stanu rodzica i listą spraw. Dla każdej jawny klucz lokalny albo istniejące ID z rewizją, odwołania do pozycji planu według indeksu od zera, dokładne wersje źródeł dla każdego skutku, osobne listy wyborów i notatek. Wybór ma pytanie, dozwolone opcje, ewentualny termin i informację o wymaganej odpowiedzi zewnętrznej. Notatka ma treść, rodzaj i opcjonalne powiązanie z momentem użycia. Rozróżnij początek, zbiórkę, wyjście i termin odpowiedzi. Nie wymuszaj daty prywatnej notatki.
- [ ] Użyj osobnych tabel na sprawy, powiązania z istniejącymi ID działań i wersje skutków. Inicjalizuj je wyłącznie w prywatnej bazie symulacji. Zamień indeks na ustalone ID z przygotowanego planu. Przy samym skutku prywatnym użyj istniejącego `ignore` wyłącznie dla części kalendarzowej. Nie przetwarzaj ponownie odrzuconych historycznych źródeł. Sprawdź spójność uprawnień, wersji i kluczy w obrębie ucznia. Nie utrwalaj zależności od odroczonego działania.
- [ ] Zwiąż identyfikator próby z pakietem i stanem rodzica. W tej samej transakcji przed `commit_processed_sources` weryfikuj rewizję i zapisz skutki. Przy ponowieniu przyjętej identycznej próby rozpoznaj istniejący wynik. Brak danych, konflikt, awaria i podgląd nie mogą powodować częściowego zapisu. Brak pakietu zachowuje dotychczasową ścieżkę i jej identyfikatory.
- [ ] Dodaj `test_subject_only_never_creates`, `test_fetch_error_not_a_hint`, `test_restored_version_same_hash`, `test_no_live_store`, `test_private_fields_absent_from_calendar`. Sprawdź także opis zapisany przez wykonawcę. Uruchom ponownie zestaw i `python -m unittest discover -s tests -p 'test_agenda*.py'`. Oczekuj OK.
- [ ] Przejrzyj diff i utwórz lokalny commit wyłącznie tych plików po sprawdzeniu tożsamości.

## 2 · Wybór, odpowiedź i ważność

**Pliki.** Utwórz `app/parent_state.py` i `tests/test_stage10_state.py`. Korzystaj z dokładnych wersji i ID z kroku 1. Istniejące oferty pozostają własnością `app/offer_groups.py`.

**Interfejs.** `record_parent_action(store, *, effect_id: str, revision: int, command: str, option: str | None, at: datetime) -> dict`, `read_parent_state(db, *, at: datetime) -> dict`. Wynik odczytu zawiera cases, choices, pending_replies, notes i history. Odczyt nie zmienia stanu.

- [ ] Dodaj `test_choice_is_not_external_reply`, `test_two_tabs_conflict`, `test_update_changes_place_only`, `test_selected_option_removed`, `test_exact_deadline_and_midnight`, `test_unknown_enrollment_end` i `test_monthly_hint_scope`. Po wyborze sprawdź poniższe wartości.

```python
self.assertEqual(len(state["choices"]), 0)
self.assertEqual(len(state["pending_replies"]), 1)
self.assertEqual(len(state["notes"]), 1)
self.assertEqual(virtual_calendar.history(), before_choice)
```

- [ ] Uruchom `python -m unittest discover -s tests -p test_stage10_state.py -v`. Potwierdź brak interfejsu.
- [ ] Obsłuż choose, mark_sent, read i mute z kontrolą rewizji, dozwolonego polecenia, opcji i czasu na serwerze. Zapisz historię lokalną, bez wpisu do preferencji i bez wysyłki. Zablokuj podwójny wybór. Stan po czasie wylicz także podczas odczytu i ponownie przed zapisem. Rozróżnij przekazanie oznaczone po terminie od terminowej odpowiedzi. Zostaw istniejące zabezpieczenia aktualizacji i odwołań.
- [ ] Wprowadź jawne odwołania do wcześniejszych skutków przy korekcie. Zachowaj wybór przy zmianie logistyki. Gdy wybrana opcja przestała istnieć, zachowaj historię i pokaż nową decyzję, jeśli nadal jest możliwa. Rozdziel wyciszenie tematu od przeczytania i odrzucenia udziału. Scal tylko jednoznacznie powiązany temat w tym samym miesiącu i dla tego samego ucznia.
- [ ] Dodaj próby oferty z terminem zapisów przed zajęciami, bez znanego zamknięcia i z późniejszą dostępną opcją. Sprawdź brak zgłoszenia i prywatną decyzję bez terminu. Uruchom zestaw ponownie oraz `python -m unittest discover -s tests -p 'test_offer*.py'`. Oczekuj OK.
- [ ] Przejrzyj i zatwierdź lokalnie pliki kroku 2.

## 3 · Wieczorny skrót i późne zmiany

**Pliki.** Utwórz `app/parent_digest.py`, `tests/test_stage10_digest.py`. Dodaj testowy odbiornik do `local_eval/stage10_fixture.py`.

**Interfejs.** `deliver_due(store, *, at: datetime, receiver) -> list[dict]` korzysta ze stanu z kroku 2. `receiver.accept(key: str, payload: dict) -> str` zwraca stały identyfikator przyjęcia dla tego samego klucza. Odbiornik wyłącznie lokalny.

- [ ] Dodaj `test_digest_1900`, `test_correction_after_digest`, `test_lost_ack_restart`, `test_catch_up_after_midnight`, `test_dst_23_and_25`, `test_unknown_departure`, `test_decline_and_cancel`. Dla godzin lokalnych 18:59, 19:00, 19:15 oraz 20:00 z korektą z 19:20 wymagaj kolejno 0, 1, 0, 1 nowych przyjęć. Ostatnie zawiera wyłącznie zmianę i jej odniesienie.
- [ ] Uruchom `python -m unittest discover -s tests -p test_stage10_digest.py -v`. Oczekuj braku mechanizmu.
- [ ] Przy cyklu lokalnej symulacji, również bez nowych źródeł, wybierz materiał zgodnie z projektem. Zapisz oczekujące przekazanie i stabilny klucz z rodzaju, dnia, sprawy i wersji treści przed przekazaniem. Powtórzenie po restarcie ma zwrócić istniejące przyjęcie. Sprawdź aktualność przed ponowieniem. Osobno rejestruj zaplanowanie, odbiór testowy, brak dowodu i spóźnienie. Żadnego automatycznego oznaczania przeczytania.
- [ ] Potwierdź zachowanie po 19:00 bez zmian, po przerwie do rana przed i po granicy użyteczności, późnej korekcie, odwołaniu i dwóch zmianach czasu. Powtórz testy do OK, bez nowego zadania systemowego i wywołań modelu.
- [ ] Zatwierdź lokalnie pliki kroku 3.

## 4 · Widok rodzica i zapis z przeglądarki

**Pliki.** Rozszerz `app/agenda_view.py`, `app/web.py`, `app/templates/agenda.html`, `app/templates/decisions.html`, `app/templates/case.html`, `app/static/style.css`. Dodaj `app/templates/parent_case.html` i `tests/test_stage10_web.py`. Wzór testu w `tests/test_agenda_web.py`.

**Interfejs.** `read_agenda(store, *, at)` udostępnia dodatkowy stan z kroku 2 wewnątrz jednego odczytu. Włącz nowe widoki tylko w lokalnym demo symulacji. `GET /parent/{case_id}` obsłuży także sprawę bez działania kalendarzowego. `POST /parent/{effect_id}` przekazuje polecenie z kroku 2. Żadnych odpowiedzi w parametrach URL.

- [ ] Dodaj `test_one_choice_count_and_back_link`, `test_undated_note_without_action`, `test_no_duplicate_offer`, `test_two_versions_protected_calendar`, `test_conflict_after_second_submit`, `test_csrf_and_no_side_effect_get`, `test_note_unavailable_outside_demo`. Sprawdź zmianę licznika 1 → 0, widoczność zadania „Odpowiedz szkole”, trwałe przygotowanie oraz powrót ze źródła.
- [ ] Uruchom `python -m unittest discover -s tests -p test_stage10_web.py -v`. Potwierdź brak nowego widoku.
- [ ] Zachowaj najbliższe terminy na początku agendy. Dodaj skróty do decyzji i prywatnych informacji z niezależnymi licznikami. W Decyzjach rozdziel wybory rodzica i zmiany w kalendarzu. Sortuj według najbliższego terminu, następnie bez daty, stabilnie według ID. Użyj jednej listy kart dla licznika, paginacji i linku powrotnego. Usuń z aktywnych wyłącznie zakończone możliwości. Nie duplikuj istniejących ofert.
- [ ] W szczegółach umożliwiaj przejście od dowolnego skutku do źródła i historii. Przy braku wersji pokaż brak. Pokaż rozbieżność szkoła–kalendarz przy trwającej lub odrzuconej zmianie. Formularze mają CSRF, kontrolę rewizji, czytelny konflikt i powrót do właściwej sprawy. Po zmianie użyj przekierowania 303. Zamknięcie wyboru nie ukrywa zewnętrznej czynności. Widok skrótu rozróżnia przyjęcie przez odbiornik testowy od odczytu.
- [ ] Uruchom ponownie zestaw, następnie `python -m unittest discover -s tests -p 'test_agenda*.py'` oraz `python -m unittest discover -s tests -p 'test_review*.py'`. Oczekuj OK dla starych i nowych ścieżek.
- [ ] Przejrzyj diff i utwórz lokalny commit kroku 4.

## 5 · Cała ścieżka w Chrome i odbiór

**Pliki.** Dodaj `local_eval/stage10.py` i `tests/test_stage10_acceptance.py`, uzupełnij `local_eval/README.md`. Użyj kroków 1–4, `app.evaluation_state.Workspace`, `VirtualCalendar` oraz `app.web.create_app` z wstrzykniętym magazynem i zegarem. Dowody tylko w prywatnym katalogu etapu.

**Interfejs.** `python -m local_eval.stage10 check` wykonuje scenariusze i zapisuje `checks.json` z obserwacjami. `python -m local_eval.stage10 demo --port 8796` udostępnia wyłącznie 127.0.0.1 z kontrolowanym przesuwaniem zegara po kolejnych krokach. Osobna tymczasowa baza dla każdej sesji, bez dostępu do aktywnego magazynu i bez projektowania nowego serwera aplikacji.

- [ ] Dodaj `test_no_network_and_no_real_store`, `test_full_parent_journey`, `test_private_marker_absent`, `test_repeated_run_same_outcomes`. Wpisz fikcyjny wyróżnik wyłącznie do prywatnej treści. Sprawdź jego brak w operacjach i odczycie VirtualCalendar, logach, URL oraz przykładach preferencji. Wymuś błąd przy próbie ruchu zewnętrznego.
- [ ] Uruchom `python -m unittest discover -s tests -p test_stage10_acceptance.py -v`. Potwierdź brak gotowego scenariusza.
- [ ] Dodaj poniższe przypadki. Dla każdej zmiany zapisz obserwację źródła, sprawy, otwartych kart, kalendarza i odbiornika. Wynik oblicz na podstawie zapisanych stanów. Nie wpisuj oczekiwań jako obserwacji.

| Próba | Co sprawdzić w przeglądarce i danych |
|---|---|
| A · Warsztaty | Na początku wydarzenie, neutralny termin, jedna decyzja, jedna informacja. Po wyborze i odświeżeniu pozostaje odpowiedź do przekazania. Po oznaczeniu przekazania pozostaje wydarzenie z przygotowaniem. |
| B · Korekta | Skrót o 19:00, potem jedna poprawka o 20:00. Bez duplikatu po restarcie i ponownego wyboru. Przy ochronie widać obie godziny. Po odwołaniu bez przypomnienia o przygotowaniu. |
| C · Wiadomość bez daty | Jedna prywatna informacja, zero wpisów i pytań. Po przeczytaniu znika licznik, pozostaje historia. Ogłoszenie ogólne nie tworzy skutków. |
| D · Dostępny tylko temat | Dwie powtórki dają jeden komunikat. Wyciszenie działa w zakresie sprawy. Awaria pobrania jest widoczna oddzielnie. Pełna treść dostaje własną ocenę. |
| E · Dobrowolny nabór | Przed upływem jedna karta, po upływie brak wyboru także ze starej karty. Nie dopisano zgody. Zachowana późniejsza opcja bez znanego zamknięcia. |
| F · Role i termin | Samo zadanie bez pytania, wybór bez daty bez wydarzenia, poufny wybór bez śladu w Calendar. Historyczne stany bez odpowiedzi i bez potwierdzenia przekazania rozróżnione. |
| G · Chronione dane | Podgląd, błędna wersja, odroczony zapis, dwie karty, odrzucenie i późniejsza podobna sprawa. Bez utraty historii i bez nieuprawnionego zapisu. |

- [ ] Uruchom `python -m local_eval.stage10 check` i `python -m local_eval.stage10 demo --port 8796`. W Google Chrome na MacBooku przejdź A–G z poziomu ekranu, zapisz dowody. Sprawdź 390 i 1280 px oraz 200% powiększenia, brak poziomego obcięcia i przechwytywania kliknięć, nawigację klawiaturą, odświeżenie i powrót do tej samej karty. Zakończ wyłącznie własne demo.
- [ ] Uruchom poniższe kontrole. Wymagaj OK, identycznych skrótów wcześniejszych dowodów, pustego diffu dla zamrożonych instrukcji i braku niezamierzonych plików. Powtórz po poprawkach.

```bash
python -m unittest discover -s tests -p 'test_stage10*.py' -v
python -m unittest discover -s tests
python -m local_eval verify
(cd "$P/../stage9.1" && shasum -c delivery.sha256)
git diff --exit-code 00adcba -- app/schemas local_eval/agenda_plan_stage71.md local_eval/agenda_plan_parent.md
python scripts/check_public_tree.py --working-tree
git diff --check
```

- [ ] Zleć niezależne sprawdzenie pełnego diffu i końcowej rewizji po poprawkach zgodnie z AGENTS.md. Zatwierdź lokalnie tylko planowane pliki. Sprawdź `git diff --check 00adcba HEAD` i `git status --short`. Zapisz prywatny `RAPORT.md` z rewizją, dowodami i werdyktem dla każdego przypadku.

## Kryterium zakończenia i następny eksperyment

Zaliczenie wymaga pełnych A–G, kontroli izolacji, testów i odbioru w Chrome. Brak lub błąd dowodu oznacz osobno. Wynik potwierdza działanie aplikacji od jawnego planu do odbiornika testowego. Nie dowodzi poprawności planowania z surowej wiadomości, wysyłania odpowiedzi ani odbioru powiadomień na urządzeniu.

Po przyjęciu etapu 10 osobno zaprojektuj rozszerzenie formalnego wyjścia jednego zadania SOL i minimalnego kontekstu otwartych spraw. Zaplanuj niezależne próby po zamrożeniu kontraktu i porównanie na tej samej historii. Zachowaj poprzednie oceny, pięć zasad i pełne 95 spraw. Nie przypisuj efektów nowego schematu samej zmianie instrukcji ani nie dosztukowuj brakujących pól do archiwum. Bez ponawiania opłat w tym etapie.
