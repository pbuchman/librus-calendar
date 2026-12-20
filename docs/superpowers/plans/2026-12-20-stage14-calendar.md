# Librus 14 · Jednorazowe decyzje i pełny kalendarz — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pokazać rodzicowi w Chrome dwa kalendarze odtworzone od zera do tego samego odcięcia, ocenić każdy względem źródeł i zestawić je z zamrożonym PROD oraz etapem 13.

**Architecture:** Model widzi fakty szkolne i bieżącą agendę. SQLite zachowuje decyzje i chroni wpisy przy zapisie. Ten sam kod tworzy treść wydarzeń dla Google i dla dwóch izolowanych kalendarzy wirtualnych.

**Tech Stack:** Python 3.12, SQLite, unittest, FastAPI/Jinja, Google Calendar API v3, Responses API, lokalny `local_eval`, Google Chrome na Macu.

**Spec:** [Ustalenia produktowe etapu 14](../specs/2026-12-20-stage14-calendar.md). Prywatna instrukcja pomiaru na Macu w `~/.local/state/librus-calendar/local-evaluation/stage14-plan/ODBIOR.md` zawiera osiem rzeczywistych spraw, daty i polecenia. Przeczytaj oba dokumenty. Dane prywatne pozostają poza repozytorium.

## Global Constraints

- Plan do przeglądu, bez rozpoczętej implementacji. Po akceptacji pracuj tutaj przez `superpowers:executing-plans`, bez Dota. Jedna gałąź `feat/calendar-first-13`, istniejący worktree, baza kodu `5abafdd`. Numery linii dotyczą tej bazy. Po zmianach szukaj podanych symboli.
- Wszystkie ograniczenia specyfikacji obowiązują w każdym zadaniu. Jeden `gpt-6.1-sol/high`, format B w obu historiach, bez narzędzi modelu, ponownej analizy starej poczty, mechanizmu uczenia albo domyślnej zgody. Zachowaj dokładne wersje źródeł, ochronę ręcznych zmian, uprawnienia, odrzucenia, jednoznaczne ID i wznawianie niepewnych zapisów przez odczyt. Podgląd bez skutków. Limit 320 000 bajtów i niezależny limit klienta bez zmian.
- Przed pracą na konfiguracji przeczytaj politykę sekretów zgodnie z `AGENTS.md`. Bez danych szkoły, kluczy, raportów i adresów środowisk w Git. Bez push, PR, wdrożenia, zmiany klucza, żywego Google, odświeżenia zbioru i modyfikacji dowodów 13. Każda nowa baza jest prywatną bazą symulacji.
- Kod, schemat, instrukcje i testy zawierają wyłącznie ogólne reguły i fikcyjne przykłady. Identyfikatory przypadków i konkretne fakty ze wzorca są wyłącznie w prywatnym odbiorze. Model nigdy nie dostaje wzorca, wyników innych historii ani oceny.
- Każde zadanie programistyczne ma własny test czerwony, zmianę, test zielony i lokalny commit. Polecenia z katalogu głównego po ustawieniu środowiska z dodatku. Funkcja `librus14_tests` wywołuje `"$PY" -m unittest -v` dla podanych modułów. Przed commitem sprawdź tożsamość i diff, dodaj wyłącznie pliki zadania. Nie cofaj pracy użytkownika. Nie uruchamiaj płatnych pomiarów między zadaniami.

## Review Focus

1. Decyzja pojawia się w zagnieżdżonej operacji, starej ofercie lub indeksie po kompakcji. Testy `test_no_parent_history_on_either_wire` i `test_old_dev_codec_parity` w 14.1.
2. Rodzic trzyma kartę otwartą po terminie lub klika dwukrotnie. Test `test_decision_race_and_expiry` w 14.2.
3. Data graniczna, lokalna północ i noc zmiany czasu. Testy `test_timed_deadline_projection` i `test_request_after_midnight` w 14.3.
4. Wcześniejsza zbiórka skraca wyjazd lub brak odpowiedzi Google powiela alarm. Testy `test_arrival_preserves_return` i `test_alarm_restart_and_withdrawal` w 14.4–14.5.
5. Odtworzenie pomija godzinę, dziedziczy decyzję lub pokazuje wynik sprzed zmiany. Test `test_seal_rejects_mixed_history` w 14.6 i kontrola 14.7.

---

## Odbiór zaczyna się od kalendarza

Otwórz końcowy plik HTML. Dla każdej istotnej sprawy odpowiedz, czy na podstawie **samego widocznego wpisu, jego dnia, długości, tytułu i opisu** wiadomo, co zrobić. Następnie odsłoń źródło i sprawdź ostatnią poprawkę. Sama odpowiedź modelu, karta panelu lub wpis w kolejce nie zalicza sprawy.

| Proponowany warunek odbioru | Próg osobno dla A i B |
|---|---|
| Odtworzenie od pustej bazy po kolei | 2 876/2 876 godzin, 155/155 wersji, 0 historycznych kliknięć i prognoz, 0 brakujących lub niepewnych wywołań |
| Istotne sprawy w faktycznym kalendarzu | 45/45 pełnych, 0 częściowych, 0 pominiętych, 0 utraconych spośród 37 pełnych w obu próbach etapu 13 |
| Wcześniejsze rozbieżności | 8/8 rozstrzygniętych według tabeli w dodatku, w tym 5 wymagających poprawy działania i 3 ze zmienioną regułą oceny |
| Terminy i prywatność | 0 fałszywie wolnych przedziałów względem podanego lub wyliczalnego końca, 0 nieuzasadnionych duplikatów, domniemanych zgód, ujawnień danych prywatnych i nadpisanych ręcznych zmian |
| Alarmy aplikacji | 100% wymaganych przypadków z prawidłowym harmonogramem, 0 nowych alarmów zaplanowanych w przeszłości, 0 cichych pominięć. Każdy przypadek bez okna pokaż oddzielnie. Brak okna wyklucza pełny odbiór alarmów do czasu decyzji właściciela |
| Wyjaśnienie | 97/97 spraw sklasyfikowanych, 52/52 wpisów PROD i 100% rzeczywistych wpisów A/B rozliczone po jednym razie, komplet źródeł lub jawny brak dowodu |
| Niezależność | 2/2 oddzielne historie, 0 wymiany wyników. Każda różnica A–B dotycząca działania rodzica opisana. Bez uśredniania i wybierania lepszej próby |

To cele planu. Nawet przy wyniku poniżej progów oddaj obie historie, wskazując **FAIL** i dowód dla niespełnionych warunków. Nie zmieniaj kryteriów po pomiarze. Niekompletna historia wyklucza odbiór. Nie wymagaj jednakowej liczby wpisów, tokenów ani zapytań. Osobno zmierz skutek uproszczenia w liniach netto dla `app/`, `local_eval/`, testów i reszty.

## Kiedy przechodzimy dalej

| Krok | Najprostszy sprawdzian |
|---|---|
| 14.0 | 15/15 sum poprawnych, 2 876 identycznych godzin przed i po wyłączeniu dawnych wyborów. |
| 14.1 | 0 pól i treści decyzji w obu formatach, 0 nowych wywołań z powodu samego kliknięcia. |
| 14.2 | 1 wybór zapisany raz, 0 czynnych kart po wyborze lub upływie czasu, 0 zapisów z wygasłej karty. |
| 14.3 | 1 całodniowy termin z godziną w tytule raz. Prośba po północy trafia na właściwy dzień. Dwa różne cele w różnych dniach dają 2 wpisy. |
| 14.4 | 1 ID przez trzy wersje. Pełny czas w siatce, 0 utraconych końców, wyliczony koniec odróżniony od technicznych 60 minut. |
| 14.5 | 5/5 granic czasowych z testu, 3 spóźnione pozycje z jednej synchronizacji dają 1 alarm zbiorczy, restart dodaje 0. |
| 14.6 | 0 błędów regresji, 0 niespójnych symulacji zaakceptowanych przez kontrolę wyniku. Recenzja końcowego SHA przed wydatkiem. |
| 14.7 | Oba kalendarze spełniają każdy próg powyżej, a porównanie w Chrome pozwala prześledzić każdy wyjątek. |

W 14.0–14.6 poprawiaj kod do spełnienia warunku i zachowania zielonych kontroli z wcześniejszych kroków. W 14.7 zamroź kod oraz ocenę przed pierwszą próbą. Po parze przekaż wyniki właścicielowi także wtedy, gdy wymagany jest dalszy wybór produktowy.

## Mapa zmian

| Część | Odpowiedzialność |
|---|---|
| `app/agenda.py`, `agenda_incremental.py`, `planner_projection.py` | Pełny stan lokalny i ograniczony widok przekazywany modelowi |
| `app/agenda_view.py`, `core.py`, `offer_groups.py`, `web.py`, szablony | Te same zasady dla widoku, licznika i kliknięcia |
| `app/calendar_plan.py`, `runtime_contract.py`, `schemas/agenda_plan.*` | Jedna reprezentacja terminów na wejściu do istniejącego zapisu |
| `app/core.py`, `google_calendar.py`, `evaluation_calendar.py` | Treść i czas wpisu, bezpieczne alarmy, zgodność wirtualnego zapisu |
| `local_eval/`, `app/evaluation_context.py`, `app/evaluation_replay.py` | Format B, kolejność danych i pełny przebieg bez kliknięć |
| Prywatny katalog etapu 14 | Kopia narzędzi, odrębne wyniki, zestawienie, oceny i dowody |

### Task 14.0 — Ustalić punkt odniesienia przed zmianami

**Files:** Odczyt `local_eval/README.md:1–44`, `local_eval/timeline.py:28–62,170–220`, `local_eval/baseline.py:24–42`. Nowe prywatne `$R14/START.json` i `$R14/kryteria.md`.

**Interfaces:** Wejście stan 13 i zamrożone manifesty. Wyjście skróty danych, chronologii, wzorca i porównania przed zmianą.

- [ ] Wykonaj część „Start” dodatku. Przerwij zależny pomiar przy rozbieżności któregokolwiek pliku. Zostaw oryginały tylko do odczytu.
- [ ] Zapisz oddzielnie wyniki 13 według starej i nowej oceny. Przelicz tylko reguły 3, 7 i 8, pozostałe oceny pozostaw. Nie uwzględniaj tych trzech spraw jako poprawy kodu.
- [ ] Zapisz historie dwóch niewłaściwych godzin końca i jednej dawnej decyzji o wyciszeniu jako dowody sprzed zmian. Skorzystaj z archiwalnych zapisów w dodatku. Zero wywołań modelu. To punkt kontrolny danych, bez commitu materiałów prywatnych.

### Task 14.1 — Zatrzymać historię decyzji w SQLite

**Files:** Zmień `app/agenda.py:24,77–167,270–315,335–365,563–591,724–766,1057–1137`, `app/agenda_incremental.py:100–186`, `app/evaluation_context.py:16–20,69–95,246–295`, `local_eval/stage9_context.py:10–46,98–130,165–221`, `local_eval/bridge.py:33–65,164–185`, `local_eval/calendar_trial.py:23–52`, `app/schemas/agenda_plan.md:5,13,19,24`. Sprawdź `app/planner_projection.py:56–165`, `local_eval/dev_client.py:135–154`, `app/instance.py:282–287`, `app/source_store.py:825–839`. Uzgodnij `AGENTS.md` i `app/CONTRACT.md:42–44` z nowymi decyzjami właściciela, usuń przestarzałe wymagania uczenia i wysyłania przykładów. Zachowaj pozostałe zabezpieczenia.
**Tests:** `tests/test_agenda_wire.py`, `tests/test_agenda_incremental.py`, `tests/test_agenda_integration.py`, `tests/test_calendar_first_replay.py`, `tests/test_evaluation_context.py`, `tests/test_stage9_context.py`.

**Interfaces:** `app.agenda.model_snapshot(snapshot: dict) -> dict` zwraca nową strukturę w kolejności widocznych wpisów. Pełny `snapshot` pozostaje lokalny. `agenda._prepare_item` nadal rozstrzyga prawa do zapisu po przywróceniu identyfikatorów.

- [ ] Dodaj `test_no_parent_history_on_either_wire`. Użyj zamkniętej oferty, akceptacji, odrzucenia, ręcznej edycji, starej rewizji, wpisu bez mapowania i niepewnej operacji. Wstaw różne znaczniki prywatne do decyzji, powodów, ręcznego opisu i surowego payloadu operacji. Przechwyć słownik przed `DevBridge.call`, zwykłe body Responses i zdekodowane B po kompakcji. Porównuj klucze i wartości, w tym tabele i `past_index`, nie samo słowo „decision” w tekście.
  ```python
  self.assertEqual(leaked_fields, [])
  self.assertEqual(leaked_markers, [])
  self.assertEqual(snapshot, original)
  self.assertEqual(sent_changed_body, school_body)
  self.assertEqual(restored_action_id, local_action_id)
  ```
- [ ] Dodaj `test_old_dev_codec_parity` w `tests/test_calendar_first_replay.py:150` w klasie `BridgeSerializationTests`. Zasymuluj starsze `ec.LEGEND` z `proposalDelta`. Wymagaj `self.assertEqual(local_body, remote_body)` i `self.assertNotIn(b'proposalDelta', local_body)`. Dodaj `test_parent_click_without_source_change` oraz `test_protected_create_after_edit_and_retention`. Oczekuj odpowiednio 0 nowych wywołań tylko z powodu kliknięcia, 0 zdublowanych zapisów i 1 niezależnego przygotowania z tej samej wiadomości.
- [ ] Uruchom `librus14_tests test_agenda_wire test_agenda_incremental test_agenda_integration test_calendar_first_replay test_evaluation_context test_stage9_context`. Potwierdź wyciek pól lub ponowny wybór źródła na starej wersji.
- [ ] W `model_snapshot` buduj dozwolony widok przed `self.projection` w obu gałęziach `AgendaPlanner.run`, również przed `runtime.plan_agenda` i przy pomiarze rozmiaru. Zachowaj spójny lokalny identyfikator żądania, źródła, katalog, zegar, identyfikatory działań, linki oraz bieżące fakty organizacyjne. Pomiń `decision_only`, rozstrzygnięte oferty, `decisions`, `current_decision`, `selected_proposal_id`, flagi rodzica, przyczyny, przykłady, rewizje, surowe operacje i wyniki. Dla chronionych działań zostaw minimalne odniesienie ID i źródła, bez treści ręcznych zmian, również z `calendar.current`. Bez jawnych statusów wskazujących „tak” lub „nie”. Dla otwartych ofert zostaw wyłącznie powiązania. Nie wycinaj tekstu zmienionych wiadomości. Utrzymaj maskowanie identyfikatorów i kontaktów, weryfikację przywróconych ID oraz lokalny limit.
- [ ] W `assemble_incremental_snapshot` oddziel zmianę decyzji od zmiany źródła lub zewnętrznej korekty Google. Sama decyzja unieważnia stary podgląd i zapis w locie, lecz nie kwalifikuje starej wiadomości ponownie. Zaktualizuj właściwe oczekiwanie w `test_old_decisions_do_not_select_bodies_new_decision_does_then_checkpoint_quiets`. Zostaw pełny lokalny hash, wersje źródeł i porównanie w transakcji. Po odtworzeniu lokalnych ID `expand` i walidacja mają używać właściwego `snapshot_hash`. Nie zastępuj pełnego stanu widokiem modelu przy sprawdzaniu bieżącej wersji. Zmień `AGENDA_VERSION` na `calendar-first-14`, unieważnij podglądy 13 bez resetu rejestru. Zmiana instrukcji lub schematu zmienia odcisk. Zweryfikuj go w `calendar_pin` dla klienta pomiarowego. Nie zmieniaj klucza pseudonimizacji, wdrożonego klienta ani odcisku instancji.
- [ ] W B licz ochronę lokalnie na oryginalnym stanie i mapuj chronione ID na pozycje **po** pominięciu niewysyłanych rekordów. Zwróć lokalny zbiór przez `protected_ids(snapshot: dict) -> set[str]` w `app/agenda.py`. Dla ścieżki eksperymentu dodaj lokalne `CalendarBridge.project_trial(snapshot, view)`. Zbierz ID z `protected_ids(snapshot)` oraz z pozycji zwróconych przez `stage9_context.protection(snapshot, db)` na pełnym stanie, zanim usuniesz pola potrzebne do porównania markera i zdarzenia. Do `DevBridge.__call__(view, *, positions=None)` przekaż wyłącznie oczyszczony widok i przeliczone pozycje. Przekaż je w operacji `project`, bez przyczyn. Zachowaj mapowanie odpowiedzi z `CalendarBridge.__call__`. Dla innych profili zachowaj dotychczasowe wywołanie jednym argumentem. Waliduj kolejność w `pack_projected`. Usuń `_deltas` z kodowania i z dekodowania nowych danych, usuń z legendy instrukcję odtwarzania decyzji. Nie składaj legendy B z zależnej od wersji zainstalowanej na DEV części `ec.LEGEND`. Przesyłany w pamięci moduł `stage9_context` ma zdefiniować stały nagłówek dla obu końców. Zapisane wyniki 13 pozostają czytelne. Testuj zarówno pełne dekodowanie jak i uproszczone wiersze z `past_index`.
- [ ] Egzekwuj zapis lokalnie w `_protected`, `_rejected`, `_reconsideration_review`, `_prepare_item`. Powtórzenie nie tworzy nowego wpisu nawet przy `create` bez ID. Wykorzystaj istniejące porównanie dziewięciu pól i wspólnego źródła. Przed pierwszą ręczną zmianą zachowaj lokalnie skrót pierwotnych znormalizowanych pól w istniejącym payloadzie propozycji, jeżeli po retencji utraciłyby tożsamość. Nie wysyłaj go. Nigdy nie dopasowuj po samym źródle lub tytule. Po nowym potwierdzeniu wcześniej niepewnej wycieczki dopuszczaj tylko ponowną weryfikację tego samego działania. Brak nowej dostępnej wersji, zamknięta oferta albo sama zmiana etykiety nie otwiera decyzji. Zachowaj ochronę zmian i anulowań przy kolejce i próbie zapisu.
- [ ] Powtórz polecenie z kroku czerwonego oraz `librus14_tests test_planner_projection test_responses_planner test_calendar_first_agenda test_calendar_edits test_write_reviews`. Wymagaj 0 wycieków, 0 zapisów z nieaktualnego podglądu, 0 nieuprawnionych wznowień i zielonych testów. Sprawdź rozmiar faktycznie wysłanego body.
- [ ] Commit lokalny `Keep parent decisions local on every planner path`.

### Task 14.2 — Jedna przyszła propozycja, jedno rozstrzygnięcie

**Files:** Zmień `app/core.py:1088–1187`, `app/agenda_view.py:56–75,228–234,247–425`, `app/offer_groups.py:205–248,271–312`, `app/web.py:399–429,470,757–815`, `app/templates/review.html:92–114`, `app/templates/offer_group.html:28–48`. Sprawdź `app/review_form.py:39–104,165–171`, `app/templates/decisions.html:25–37`, `app/panel.py:265–296`, `scripts/ui_fixture.py:222–250` i odnośniki ze źródeł.
**Tests:** `tests/test_agenda_view.py:122–151`, `tests/test_agenda_web.py`, `tests/test_offer_groups.py`, `tests/test_offer_web.py`, `tests/test_write_reviews.py`.

**Interfaces:** `app.core.decision_open(item: dict, at: datetime) -> bool` sprawdza **czas proponowanej czynności**. Status, właściciel, rewizja i wiarygodność są sprawdzane oddzielnie. Ten sam predykat obowiązuje przy odczycie i wewnątrz transakcji.

- [ ] Zastąp oczekiwanie aktywnych odnośników w `test_undated_and_past_decisions_keep_their_routes` przez `test_only_actionable_future_cards`. Zachowaj dowód dostępności historii. Dodaj granice dla terminu, zdarzenia trwającego, dnia całodniowego i korekty z inną datą niż stary wpis.
  ```python
  self.assertTrue(decision_open(item, cutoff - timedelta(seconds=1)))
  self.assertFalse(decision_open(item, cutoff))
  self.assertFalse(decision_open(dict(item, start=None, due_at=None), cutoff))
  self.assertIsNone(decision_target(expired_view, action_id, 2))
  self.assertEqual(len(expired_view['decisions']), 0)
  ```
- [ ] Dodaj `test_decision_race_and_expiry` dla „Tak” i „Nie” z dwóch otwartych kart. Po upływie czasu lub zmianie rewizji `self.assertEqual(response.status_code, 409)`. Wyścig dwóch żądań daje 1 zapis decyzji i najwyżej 1 operację. Powtórzenie nie zmienia skutku. Dodaj `test_mixed_group_has_only_future_options` z 1 minioną i 1 aktualną opcją oraz grupą bez przyszłych opcji.
- [ ] Uruchom `librus14_tests test_agenda_view test_agenda_web test_offer_groups test_offer_web test_write_reviews`. Oczekiwany błąd przed zmianą to karta albo akceptacja po terminie.
- [ ] Dla prawidłowych danych stosuj `at < due_at`, następnie dla godzinowych `at < start` (porównanie chwil UTC), dla całodniowych bez godziny `local_day(at) <= start_day`. Nieznany termin nie daje binarnego wyboru. Nie zmieniaj znaczenia „trwa” w agendzie ani możliwości aktualizacji kalendarza podczas trwania. Dla usunięcia użyj czasu docelowego wydarzenia. Przy aktualizacji użyj nowej propozycji. Braki wymagające ręcznej korekty zachowaj jako problem danych bez aktywnego „Tak/Nie”.
- [ ] Zastosuj filtr w `_project` przed `positions`, stronicowaniem i zliczaniem. Przy grupie oceniaj każdego członka z istniejącym `eligible`, bez zmiany zapisanej grupy. 0 dostępnych opcji usuwa kartę i odnośniki. Zostaw wcześniejsze decyzje w szczegółach historii. Po odświeżeniu nie ma przeterminowanych kart, licznik = liczba dostępnych kart. Bez timera i masowej zmiany statusów w bazie.
- [ ] W `resolve_proposal` i `resolve_proposal_group` sprawdź czas po odczytaniu aktualnej rewizji pod `BEGIN IMMEDIATE`, również dla odmowy i po edycji terminu. Przy rzeczywistym zegarze pobierz świeży czas pod blokadą, w testach zachowaj wstrzykiwany zegar. Zachowaj `confirm_cancel`, ręczne poprawki, grupy i sprawdzenie uprawnień. Dla prostego wpisu użyj „Tak, dodaj” / „Nie, pomiń”, dla zmiany „Tak, zaktualizuj”. Pokaż, że wybór nie wysyła odpowiedzi do szkoły. Nie dodawaj nowego typu kart ani pytania do każdego wydarzenia.
- [ ] Powtórz oba zestawy testów panelu i `librus14_tests test_review_form test_review_forms test_web`. Potwierdź w Chrome na fikcyjnej bazie, że karta znika po wyborze i po odświeżeniu po terminie, a licznik i powrót ze źródła są spójne. Ponowny start nie odtwarza karty.
- [ ] Commit lokalny `Resolve only current future proposals once`.

### Task 14.3 — Ujednolicić termin i dzień przypomnienia

**Files:** Zmień `app/schemas/agenda_plan.md:7–9,17,21–24`, `app/schemas/agenda_plan.json:63–127`, `app/calendar_plan.py:9–32`, `app/core.py:203–218,307–380`. Sprawdź `app/runtime_contract.py:122–178`, `app/agenda.py:367–494,611–725`, `app/schemas/agenda_internal.json`. Nie osłabiaj wewnętrznego walidatora.
**Tests:** `tests/test_calendar_first_agenda.py`, `tests/test_calendar_first_writer.py`, `tests/test_calendar_first_replay.py`.

**Interfaces:** `app.calendar_plan.canonical_time(action: dict, *, as_of_date: str) -> dict` działa na kopii przed zwróceniem planu z `expand`. Używają jej oba warianty wejścia. Wewnętrzne typy pozostają `event`, `reminder`, `deadline`.

- [ ] Dodaj `test_timed_deadline_projection`. Fikcyjna prośba o zwrot klucza ma `start == due_at == "2031-02-14T13:20:00+01:00"`, `all_day=False`, `end=None`. Po rozwinięciu i normalizacji oceń gotowe `event_body`. Dodaj wariant już prawidłowy, późniejsze doprecyzowanie, wyraźne przesunięcie daty, niepasujący offset, różne godziny i północ.
  ```python
  self.assertEqual(body['start'], {'date': '2031-02-14'})
  self.assertEqual(body['end'], {'date': '2031-02-15'})
  self.assertEqual(body['summary'].count('13:20'), 1)
  self.assertEqual(saved['due_at'], '2031-02-14T13:20:00+01:00')
  ```
- [ ] Dodaj `test_request_after_midnight` dla publikacji o 23.58, przetworzenia o 00.02 następnego dnia i oddzielnie po 3 dniach awarii. `self.assertEqual(created_day, first_processing_day)`, `self.assertIsNone(due_at)`, `self.assertEqual(count_after_restart, 1)`. W tej samej grupie prawdziwy miniony termin nie zostaje przesunięty. Sprawdź korektę tego samego dnia, podczas jesiennej zmiany czasu i błędną wiosenną godzinę. Dodaj `test_early_action_and_due_day` dla 2 różnych dni, 1 wspólnego dnia i przygotowania na określony dzień.
- [ ] Uruchom `librus14_tests test_calendar_first_agenda test_calendar_first_writer test_calendar_first_replay`. Potwierdź obecny przeskok do `review` albo `ignored`. Test integracyjny ma przejść przez odpowiedź fikcyjnego dostawcy, nie tylko przez gotowy słownik zapisu.
- [ ] Dodaj jeden typ wejściowy `request` do enum `temporal_kind` wyłącznie w odpowiedzi modelu. Oznacza nadal aktualną prośbę bez daty. Model podaje dzień przetworzenia, `all_day=true`, `due_at=end=null`. Przy pierwszym utworzeniu sprowadź go do `reminder` i daty `view['as_of_date']` w Warszawie. Przy aktualizacji użyj ID i daty dotychczasowego wpisu. W razie braku jednoznacznego celu skieruj zmianę do weryfikacji. Nie przesuwaj wszystkich przeszłych przypomnień. Datę względną licz od chwili publikacji.
- [ ] Zwykła odpowiedź dla `deadline` to dzień, `all_day=true`, `end=null`, opcjonalne `due_at`. Napraw tylko jednoznaczny zapis równoważny z identycznym początkiem i godziną graniczną, po `deadline_datetime`. Przy niejednoznacznym 00.00 wymagaj jawnego dnia. Zachowaj prawidłowe `ends_day` i etykietę „do końca dnia”. Sprzeczne lub nieważne dane pozostaw do istniejącej obsługi `time_reviews` tylko dla tej pozycji. Nie zmieniaj zegara innych wydarzeń ani odwołań.
- [ ] W instrukcji zapisz ogólną zasadę dwóch celów. Gdy zadanie wymaga wcześniejszego działania, a koniec jest później, model zwraca osobno przypomnienie `reminder` na dziś i termin graniczny `deadline`. Rodzaj `request` pozostaje wyłącznie dla próśb bez daty. Jeden dzień oznacza jeden wpis. Nie dodawaj mechanicznie drugiej pozycji do każdego terminu. Godzinę w tytule dodaje `normalize_proposal` dokładnie raz, również po edycji. Nie usuwaj godzin innych czynności. Bez odsyłania do nieistniejącego wpisu. Przy aktualizacji zachowaj wcześniejsze `due_at` i datę w pełnej propozycji, chyba że szkoła je koryguje lub wycofuje.
- [ ] Powtórz testy oraz `librus14_tests test_agenda test_calendar_edits test_core test_review_forms test_responses_planner`. Odbiór obejmuje oba sposoby zapisu tej samej godziny, 0 utraconych terminów, 0 podwójnych godzin, 0 automatycznych wpisów wstecz.
- [ ] Commit lokalny `Canonicalize school deadlines and date undated requests on first processing`.

### Task 14.4 — Zachować cały przedział i spójne aktualizacje

**Files:** Zmień `app/schemas/agenda_plan.md:5,11–17,21–24`, `app/agenda.py:_prepare_item` po ustaleniu celu przed `normalize_proposal` (698–715). Zweryfikuj istniejące `app/core.py:381–398,1260–1276`, `app/calendar_logistics.py:79–116,140–196`, `app/calendar_facts.py:46–70`. Nie buduj drugiego parsera czasu.
**Tests:** `tests/test_calendar_first_agenda.py`, `tests/test_calendar_logistics.py`, `tests/test_calendar_first_writer.py`.

**Interfaces:** `app.agenda._retain_known_end(raw: dict, entry: dict) -> dict` zachowuje zgodny znany koniec aktualizowanego, automatycznego wydarzenia. `default_duration` nadal oznacza wyłącznie techniczne 60 minut. Szacunek wynikający z treści model zapisuje jako rzeczywiste pole `end` i oznacza w opisie.

- [ ] Dodaj `test_arrival_preserves_return` na innym wydarzeniu, np. pokazie naukowym. Pierwotnie 11.20–15.35, potem przyjście o 10.50 i brak końca w aktualizacji. Sprawdź historię zapisów tej samej pozycji po kolejnej korekcie powrotu na 15.10.
  ```python
  self.assertEqual(len(set(event_ids)), 1)
  self.assertEqual(intervals, [('11:20','15:35'), ('10:50','15:35'), ('10:50','15:10')])
  self.assertFalse(updated['default_duration'])
  ```
- [ ] Dodaj `test_sequence_estimate_and_unknown_end` z obecnością o 11.05, właściwym startem 11.30, odcinkami 35 i 12 minut. `self.assertEqual(end_local, '12:17')`, oznaczenie szacunku widoczne raz. W drugim przykładzie bez danych `self.assertEqual(elapsed_minutes, 60)`, później podany koniec zastępuje techniczny. Dodaj `test_independent_requests_survive_until_explicit_replacement` z prośbą, formularzem, powtórzeniem i wyraźną korektą. Licz aktywne obowiązki, nie słowa w tytule.
- [ ] Uruchom `librus14_tests test_calendar_first_agenda test_calendar_logistics test_calendar_first_writer`. Na starym zachowaniu oczekuj końca o 11.50 po zmianie początku. Zapisz ten przykład w dowodach.
- [ ] W modelu określ chronologię ogólnie. Początek to pierwsza wymagana obecność. Pierwszeństwo ma przekazany powrót lub koniec. Następnie koniec wynikający wyłącznie z jawnych kolejnych odcinków od właściwej godziny. Nie sumuj równoległych zajęć i nie dodawaj własnego bufora. Podaj etapy oraz przybliżony charakter obliczenia w opisie. Stosuj rozróżnienie między pierwszą prośbą a późniejszym formularzem z reguły 3. Nie wpisuj przykładów testowych do promptu.
- [ ] Lokalnie zachowaj poprzedni koniec tylko przy `update` tego samego aktywnego automatycznego wpisu godzinowego z jednym właścicielem, gdy zmienia się początek w tym samym dniu, nowy koniec jest pusty i poprzedni nietechniczny koniec nadal jest późniejszy. Sprawdź obie chwile w UTC. Bez przenoszenia między datami, bez dziedziczenia technicznej godziny, odwołania, ręcznej zmiany i cofniętej godziny końca. Przy wyraźnym wycofaniu końca bez zastępstwa model ma zwrócić `review`, nigdy zgadywać. Nowa jawna korekta ma pierwszeństwo. Zachowaj dotychczasowe sprawdzanie skrócenia dni wolnych i aktualizacji trwającej aktywności.
- [ ] Powtórz testy oraz `librus14_tests test_calendar_facts test_agenda_integration test_calendar_edits`. Wymagaj 0 utraconych zgodnych końców i 0 dodatkowych ID. Odpowiedź fikcyjna sprawdza przeniesienie faktów do kalendarza. Rzeczywiste wnioskowanie i obliczenia modelu sprawdza dopiero 14.7.
- [ ] Commit lokalny `Preserve the full school interval across clarifications`.

### Task 14.5 — Zaplanować spóźniony alarm bez duplikatu obowiązku

**Decyzje właściciela.** Po zmianie zasad cisza 23:10–06:00 w Warszawie i jeden zbiorczy wpis bez blokowania czasu. Proponowany margines zapisu wynosi 5 minut, a długość wpisu 1 minutę. [Google Calendar Events](https://developers.google.com/workspace/calendar/api/v3/reference/events) przyjmuje 0–40 320 minut **przed** początkiem wydarzenia. Po północy rozpoczętego dnia nie da się ustawić późniejszego alarmu tego samego wpisu całodniowego. Grupuj wyłącznie wymagające tego pozycje z tej samej synchronizacji. Nie wprowadzaj innego kanału ani drugiego mechanizmu synchronizacji.

**Files:** Nowe `app/reminder_schedule.py` i `tests/test_reminder_schedule.py`. Zmień `app/core.py:event_body 410–422, queue_operations 1228–1395, claim_operation 1426–1558, hydrate_owned_operation 1562–1588, record_result 1604+`, `app/google_calendar.py:23,106–117,187–194,274–285,349–418,532–587`, `app/runtime_contract.py:80–108`, `app/sync.py:_run 541–690`, `app/evaluation_replay.py:_operations 214–221`, `app/evaluation_calendar.py:45–91`. Sprawdź `app/evaluation_reference.py:56–103` oraz `local_eval/results.py:143–168`. Zachowaj techniczny wpis w wykazie rzeczywistych zapisów razem z oznaczeniem jego pochodzenia. Nie licz go jako sprawy szkolnej. Odfiltruj tylko własne techniczne wpisy w `app/agenda.py:_agenda` i `app/agenda_view.py:_project` (247 i dalej). Pokaż je w porównaniu.
**Tests:** Nowy moduł oraz `tests/test_calendar_first_writer.py`, `tests/test_calendar_first_replay.py`, `tests/test_google_calendar.py`, `tests/test_write_reviews.py`.

**Interfaces:** `app.reminder_schedule.all_day_alarm(day: date, now: datetime, *, due_at: datetime | None = None) -> tuple[str, datetime | None]`. Wynik `native`, `summary` lub `no_window` plus świadoma strefowo chwila albo `None`. `AppStore.queue_alarm_summary(current: datetime) -> list[str]` zwraca ID operacji pomocniczych, używa trwałej kolejki również w symulacji.

- [ ] Dodaj `test_late_all_day_alarm` z datą 12 lutego 2031 i czasem lokalnym. Zmienna `at` jest konstruktorem fikcyjnego czasu w Warszawie.
  ```python
  self.assertEqual(all_day_alarm(day, at(11, 12, 0)), ('native', at(11, 18, 0)))
  self.assertEqual(all_day_alarm(day, at(11, 18, 0)), ('native', at(11, 18, 5)))
  self.assertEqual(all_day_alarm(day, at(11, 23, 5)), ('summary', at(12, 6, 0)))
  self.assertEqual(all_day_alarm(day, at(12, 10, 0)), ('summary', at(12, 10, 5)))
  self.assertEqual(all_day_alarm(day, at(12, 5, 0), due_at=at(12, 6, 0)), ('no_window', None))
  ```
- [ ] Dodaj `test_alarm_restart_and_withdrawal` i `test_alarm_does_not_feed_planner`. Trzy aktywne spóźnione sprawy w jednej synchronizacji dają 3 główne ID, 1 zbiorcze ID i 1 alarm. Po restarcie i potwierdzającym GET liczby identyczne. Odwołanie ostatniego składnika przed alarmem wycisza podsumowanie. Edycja ręczna, odmowa i niepewny zapis nie tworzą nowego alarmu. Pokryj obie zmiany czasu i przypadek przywrócenia odwołanego wpisu.
- [ ] Uruchom `librus14_tests test_reminder_schedule test_calendar_first_writer test_calendar_first_replay test_google_calendar test_write_reviews`. Potwierdź brak harmonogramu lub przeszły alarm 360 minut.
- [ ] Ustal logiczny czas przed pierwszą próbą zapisu z zegara aplikacji, w symulacji z `simulated_time`. Jeśli standardowy alarm jest przyszły, zostaje. W przeciwnym razie użyj pierwszej pełnej minuty co najmniej 5 minut po bieżącej chwili, w ciszy przesuń na 06:00. Sprawdź najpierw rzeczywisty termin, a bez niego koniec dnia. Jeśli nie ma już czasu, pozostaw wpis i jawny powód `no_window`. Nie zgłaszaj dostarczenia. Dla czasu przed początkiem dnia użyj natywnego offsetu wyliczonego z chwil UTC. Nie wysyłaj nowego przeszłego alarmu. Zachowaj przyszłe alarmy godzinowe, bez dokładania drugiego powiadomienia dla tej samej potrzeby. Potwierdź strefę docelowego kalendarza w istniejącym odczycie, w symulacji przypnij Warszawę.
- [ ] Dla `summary` nie dopisuj przeszłego popupu do wpisu głównego. Po potwierdzeniu zapisów zbierz tylko nadal aktualne pozycje pozbawione skutecznego terminu alarmu. Użyj trwałej, lokalnie oznaczonej propozycji technicznej, własnej operacji i deterministycznego ID dla grupy. Kluczem jest identyfikator instancji, kalendarza i pierwotnej synchronizacji, zachowany także po wznowieniu. `operations.proposal_id` jest unikalne. Powiązanie zapisz w istniejącym payloadzie z ID głównych operacji. Po restarcie odtwórz brakujący krok z zatwierdzonych zapisów. Tekst „🔔 Librus — sprawdź kalendarz”, czas 1 min, `transparency=transparent`, `visibility=private`, popup 0. Bez nazwisk, ucznia, treści wiadomości i drugiej kopii obowiązku. Po zmianie składu nie twórz drugiego alarmu dla tej samej grupy. Wygasłe elementy raportuj oddzielnie. Wyklucz operacje podsumowujące z listy elementów kolejnego podsumowania.
- [ ] Użyj wspólnego zapisu dla trybu wirtualnego i rzeczywistego. Identyfikuj techniczny wpis po lokalnym pochodzeniu i własnym markerze. Nie dopuszczaj tego oznaczenia od modelu. Uwzględnij `transparency` w walidacji i porównaniu tylko tej odmiany, bez zmiany zapisanych odcisków zwykłych zdarzeń. Sprawdź odzyskiwanie wpisu po markerze. Nigdy nie pokazuj go jako szkolnej propozycji ani źródła do kolejnego przebiegu.
- [ ] Nie zmieniaj ręcznych alarmów, ustawień domyślnych i świadomego wyciszenia. Przy korekcie i odwołaniu potwierdź stan Google, ID i własność. Zmianę alarmów dopuść tylko z dowodem, że to nadal ustawienia aplikacji. Odwołanie wyłącza alarmy. Wyraźne przywrócenie odtwarza tylko własny harmonogram. Przed mutacją sprawdź świeżość czasu, po podjętej próbie zachowaj dokładną treść. Niepewny zapis wymaga odczytu przed dalszym działaniem. Bez modyfikacji operacji w locie.
- [ ] Powtórz testy, następnie `librus14_tests test_calendar_edits test_calendar_first_agenda test_evaluation_replay test_core`. Odbiór wymaga zgodności dwóch transportów dla czasu, braku duplikatów, ponownego startu i ochrony edycji. Nie deklaruj, że symulacja potwierdza wibrację telefonu.
- [ ] Commit lokalny `Schedule timely calendar reminders through the existing writer`.

### Task 14.6 — Odtworzyć źródła bez historycznych kliknięć

**Files:** Zmień `local_eval/baseline.py:24–42,47–153`, `local_eval/results.py:96–112,143–244`, `local_eval/README.md:8–36`. Zweryfikuj `local_eval/timeline.py:28–62,161–220`, `app/evaluation_profiles.py:92–122`, `app/evaluation_replay.py:237–304,334–394`. W katalogu prywatnym przygotuj narzędzia opisane w dodatku, bez kopiowania wcześniejszych uprawnień.
**Tests:** `tests/test_calendar_first_replay.py`, `tests/test_local_baseline.py`, `tests/test_stage9_replay.py`.

**Interfaces:** `local_eval.baseline.replay_events(manifest, *, replay_choices=True)` zachowuje pięcioelementowy format generatora. `local_eval.baseline.calendar_inputs(manifest: dict) -> dict` tworzy płytką kopię z `choices=[]` wyłącznie do przygotowania osi i wyceny. `experiment['replay_choices']=False` jest wymagane dla nowej pary. Zapisany identyfikator oryginalnego zbioru pozostaje ten sam.

- [ ] Dodaj `test_forward_replay_equal_clock` z wyborem w tej samej chwili co nowa wersja, zmianą czasu i odcięciem w trakcie godziny. Sprawdź godzinę po godzinie znaczniki i wersje, nie tylko liczbę kroków.
  ```python
  self.assertEqual(forward_hours, original_hours)
  self.assertEqual([x for x in kinds if x in ('choice','prediction')], [])
  self.assertEqual(result['decisions'], [])
  self.assertEqual(human_decisions, 0)
  self.assertEqual(original_manifest, before)
  ```
- [ ] Dodaj `test_seal_rejects_mixed_history`. Każda z osobnych modyfikacji ma uniemożliwić wznowienie lub zapieczętowanie przez `ValueError` — cudza sesja, zamieniona godzina, osierocona prognoza, pojedynczy wybór, brak obserwacji, zmiana wersji i niezgodne odcięcie. Historyczny tryb nadal czyta wcześniejsze wyniki.
- [ ] Uruchom `librus14_tests test_calendar_first_replay test_local_baseline test_stage9_replay`. Oczekuj obecnych kliknięć lub braku parametru.
- [ ] Zweryfikuj pełny oryginał. Dla nowego eksperymentu zastosuj `calendar_inputs` przed `schedule_for`, `inspect_steps`, wyliczeniem remisów i `estimate`. Nie zastępuj wejścia formalnego do `verify`, `manifest_for` ani identyfikatora zbioru. Przekaż skonfigurowany generator do obu wywołań `replay` w `run_baseline`. W tym przebiegu żadne stare kliknięcie nie może dojść do `_foresee` ani `_apply`. Nie otwieraj testowego klonowania decyzji. Zachowaj możliwość odczytu wyników archiwalnych.
- [ ] Powiąż tryb z eksperymentem, sesją i dziennikiem. Przy `collect(run, data, stats, *, replay_choices=True)` oraz `seal` pobierz tryb ze zweryfikowanego eksperymentu sesji. Wymagaj pełnej chronologii, bez cudzych, podwójnych i pominiętych obserwacji. Przed zwrotem istniejącego zapisu ponownie sprawdź zgodność. Czasy zapisz w UTC, wyświetlaj lokalnie.
- [ ] Powtórz testy oraz `librus14_tests test_local_timeline test_evaluation_replay test_evaluation_choices test_evaluation_profiles test_stage9_context`. Sprawdź cały zestaw `"$PY" -m unittest discover -s tests -v`, `"$PY" scripts/check_public_tree.py --working-tree`, `git diff --check`. Wynik to 0 błędów, 0 nieuzasadnionych pominięć, lista wycofanych testów z uzasadnieniem i wynik niezależnej recenzji końcowego diffu przed pierwszym wywołaniem.
- [ ] Commit lokalny `Replay frozen sources without applying historical parent clicks`. Zapisz SHA. Po poprawkach z recenzji powtórz weryfikację na dokładnie tej wersji, która trafi do obu przebiegów.

### Task 14.7 — Odbiór dwóch rzeczywistych kalendarzy

**Files:** Prywatny dodatek `stage14-plan/ODBIOR.md`, kopie `$R14/tools/{freeze,live,pair,budget}.py`, `$R14/view/{extract,compare,verify,inspect_live}.py`, `$R14/view/calendar.html.in`, wyniki `$R14/{KALENDARZ.html,RAPORT.md,ocena.json,SHA256SUMS}`. Bez kolejnych zmian w kodzie.
**Interfaces:** Dwie różne sesje na tej samej zatwierdzonej wersji i zweryfikowanych źródłach. Wyjściem jest samodzielny plik do otwarcia w Chrome, krótki raport i dowody.

- [ ] Wykonaj „Przygotowanie” dodatku. Najpierw próba na fikcyjnych danych, 0 wywołań. Potwierdź, że błędne powiązanie danych, wersji lub sesji zatrzymuje start.
- [ ] Przedstaw wycenę i sprawdź aktualną autoryzację pary w istniejącym mechanizmie DEV. Wykonaj „Pomiar” z dodatku. Każdy przebieg samodzielnie buduje historię. Czas ani stan drugiej historii nie mogą zmieniać jej wejścia. Po pomiarze zamknij tylko przyznane na ten pomiar dostępy.
- [ ] Zweryfikuj oba dzienniki i zapisane rezultaty. Nie używaj starych numerów wpisów. Najpierw oceń obie historie ze źródłami bez podglądania ocen 13. Potem nałóż PROD i dawne wyniki. Każdy rekord rozlicz raz, przy wielu poprawnych wpisach w jednej sprawie zachowaj wszystkie. Poprzedni widok miał tylko 69 ze 97 identyfikatorów wzorca. Dodaj pozostałe 28, również sprawy z poprawnym brakiem wpisu.
- [ ] Wykonaj odbiór w Chrome według dodatku. Uzupełnij tabelę progów rzeczywistym wynikiem obu prób. Pokaż Piotrowi trzy kolumny kalendarza, konkretne przykłady poprawy, każdego braku i niepewności, skutek dla rodzica oraz różnicę w liczbie wpisów i objętości kodu. Podaj linki do plików prywatnych.
- [ ] Zakończ na porównaniu. Bez wprowadzania następnych decyzji produktowych, dopisywania wyjątków ani publikacji. Nie opisuj samego wykonania pomiaru jako pozytywnego odbioru.
