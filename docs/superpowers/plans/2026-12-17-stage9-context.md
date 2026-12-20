# Etap 9 · Porównanie dwóch zakresów agendy — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Praca w bieżącym wątku.

**Goal:** Ustalić, czy B z indeksem lub C bez indeksu oszczędza co najmniej 70% wejścia względem zaakceptowanego A bez zaobserwowanej straty jakości na zamrożonym zbiorze.

**Architecture:** Mac odtwarza dwie osobne historie i czyta wynik etapu 8 jako A. Zatwierdzony klient DEV obsługuje maskowanie i wywołania, a Mac weryfikuje tożsamość każdego żądania. Ocena skutków dla rodzica poprzedza ujawnienie etykiet i zużycia.

**Tech Stack:** Python 3.12+, unittest, SQLite, `local_eval`, istniejący Compact v2, OpenAI Responses, Jinja2, Google Chrome na Macu.

**Spec:** [Ile historii potrzebuje planner?](../specs/2026-12-17-stage9-context.md)

## Global Constraints

- Punkt wyjścia `5b5574c` z walidatorem `726a990`. Czytać `AGENTS.md`, `local_eval/README.md`, `app/CONTRACT.md`, `docs/direct-integrations.md` oraz politykę Home Dev przed pracą z konfiguracją. Bez modyfikacji aplikacji, instrukcji 7.1, schematu, modelu, przykładów i reguł decyzji. Jedyny wyjątek tekstowy to wspólna legenda formatu.
- Tylko profil wykonawczy A, `gpt-6.1-sol/high`. Jedna odpowiedź na zmieniony spójny stan. Bez kierowania pojedynczych spraw do modelu, dodatkowego sędziego AI, ponawiania dla lepszego wyniku ani poprawek pod zbiór.
- Wyłącznie lokalny `ROOT` z `local_eval.storage`. Prywatne katalogi 0700, pliki robocze 0600, zamrożone 0400. Zakaz nowych pobrań, zmian DEV i PROD, publikacji do Calendar i umieszczania danych, identyfikatorów lub dowodów prywatnych w Git. Dozwolony izolowany klient i czasowa zgoda istniejącej integracji DEV.
- Zatwierdzone A czytać z `ROOT/stage8/sol/result.json`. B i C pod `ROOT/stage9/{B,C}/`. Start od pierwszej godziny. Ocena od 1 września 00:00 Europe/Warsaw do odcięcia włącznie. Jakość i próg mierzyć osobno, zgodnie ze specyfikacją.
- Polecenia z katalogu repo w środowisku Pythona projektu. Przed każdym commitem sprawdzić tożsamość repo i autora, `git diff --cached --check` oraz `python scripts/check_public_tree.py --working-tree`. Tylko lokalne commity. Kroki 1–5 bez płatnych wywołań.

## Review Focus

1. Koniec całodniowy o północy, zmiana czasu i wydarzenie trwające po terminie przygotowania.
2. Nowa wiadomość po kilku tygodniach wraca do zamkniętego wpisu bez zmiany jego daty.
3. Alias prowadzi do niewidocznego działania, obcego rodzaju obiektu lub niewłaściwej wersji źródła.
4. Utrata połączenia po wysłaniu, wznowienie drugiego wariantu lub błędne podwójne naliczenie.
5. Ostatecznie zgodny kalendarz ukrywa przejściowy błąd, dodatkowe pytanie albo pominięcie we wszystkich wariantach.

---

### Zadanie 1 · Zablokować grupę kontrolną i kryteria

**Pliki** — utworzyć `local_eval/stage9.py`, `tests/test_stage9.py`. Czytać `local_eval/{frozen,timeline,full_replay,comparison,results}.py`.

**Interfejs** — `prepare(root: Path, expected: str) -> dict` zwraca zatwierdzone dane protokołu. `select_arm(root: Path, arm: str, expected: str) -> Path` obsługuje tylko B i C.

- [ ] Zbudować fikcyjną kopię zamrożenia w katalogu tymczasowym. Napisać testy poniżej oraz odrzucenie zmienionej instrukcji, schematu, źródła, wyniku, pierwotnej oceny albo zgody właściciela.

```python
def test_prepare_is_pinned(self):
    p = prepare(self.root, self.cohort)
    self.assertEqual(p["control"], self.stage8_result_id)
    self.assertEqual(p["checks"], 11)
    self.assertEqual(prepare(self.root, self.cohort), p)
    self.assertNotEqual(*(select_arm(self.root, a, self.cohort) for a in "BC"))
    with self.assertRaises(ValueError):
        select_arm(self.root, "A", self.cohort)
```

- [ ] Uruchomić `python -m unittest discover -s tests -p test_stage9.py -v`. Oczekiwany błąd importu.
- [ ] W `prepare` sprawdzić `verify(root, expected)`, skróty z `stage8/experiment`, sesji, wyniku, porównania, `assessment`, `first-stop`, `owner-review` oraz zatwierdzone reguły i oczekiwania z `stage7.1`. Zestawić surowe oceny z osobną korektą właściciela i przypisać wszystkie 11 kontroli do dowodów. Przeliczyć wejście A z dziennika. Zamrozić również zbiór dokładnych dni wolnych oraz rozkład otwartych pytań według stanu i daty. Zamrozić `stage9/protocol.json` przez `frozen.publish` z odcięciem, okresem, identyfikatorami, kryteriami ze specyfikacji, liczbami kontrolnymi, lukami i klasami ocen.
- [ ] W `select_arm` skopiować sprawdzone koperty `baseline,sources,inputs,reference` jak w `full_replay.select`. W osobnym `experiment.json` przypiąć protokół, instrukcje, schemat i wariant. Nie kopiować żadnego wcześniejszego stanu symulacji. Powtórzenie z innym skrótem ma przerwać pracę.
- [ ] Ponowić komendę testów. Wymagać OK oraz identycznego protokołu po drugim odczycie.
- [ ] `git add local_eval/stage9.py tests/test_stage9.py && git commit -m "Pin accepted control and evaluation criteria for context replay"`

### Zadanie 2 · Oddzielić selekcję od bezstratnego kodowania

**Pliki** — utworzyć `local_eval/stage9_context.py`, `tests/test_stage9_context.py`. Korzystać z `app/evaluation_context.py` i `app/agenda.py` tylko do odczytu.

**Interfejs** — `eligible(entry: dict, instant: datetime, protected: set[str]) -> bool`, `pack(view: dict, arm: str, instant: datetime, protected: set[str]) -> tuple[str, References]`, `unpack(wire: str, refs: References) -> dict`, `restore_plan(plan: dict, refs: References) -> dict`. `protected` zawiera identyfikatory działań po projekcji.

- [ ] Napisać testy na fikcyjnej agendzie z wpisem sprzed 25 dni, ofertą, odmową, późniejszą edycją, sprawą bez daty i przyszłym wydarzeniem. Dodać oba wystąpienia godziny 02:30 przy cofnięciu zegara, zdarzenie przez północ, późniejszy koniec niż `due_at`, brak końca i brak dowodu własności.

```python
def test_only_index_differs(self):
    b, rb = pack(self.view, "B", self.now, set())
    c, rc = pack(self.view, "C", self.now, set())
    self.assertEqual(b.rsplit("\n", 1)[0], c.rsplit("\n", 1)[0])
    body = unpack(b, rb)
    self.assertEqual(body.pop("past_index"), [self.old_index_row])
    self.assertEqual(body, unpack(c, rc))
    self.assertEqual(body, self.expected_core)
    self.assertEqual(restore_plan(self.valid_link(rb), rb)["items"][0]["action_id"], self.old_id)
    with self.assertRaises(RuntimeFailure):
        restore_plan(self.valid_link(rb), rc)
```

- [ ] Uruchomić `python -m unittest discover -s tests -p test_stage9_context.py -v`. Oczekiwany błąd importu.
- [ ] Zaimplementować `eligible` i rozdzielenie kopii widoku zgodnie z punktami 1–3 specyfikacji. Zestaw chroniony wyprowadzać z bieżących operacji symulacji, zależności, ofert i wybranych źródeł. Przenosić maskę ochrony według sprawdzonej kolejności wpisów między stanem źródłowym a projekcją. Przy braku pewności chronić wpis.
- [ ] Zbudować rdzeń przez istniejące funkcje Compact v2, wymusić stały prefix `agenda_policy(view, compact=True)` + `_CALENDAR_GUIDE` + `_FLAT_GUIDE` + opis poniżej + `LEGEND`. Zastąpić warunkowe nagłówki, nie powielać ich. Do gotowego `data` w B dodać tablicę obiektów indeksu z aliasami, bez wpływu na `layouts`. Przydzielić dodatkowe aliasy dopiero po zbudowaniu rdzenia. W C nie rozszerzać mapy dozwolonych celów. Sprawdzać kolizje prefiksów aliasów na całym widoku. Zachować `snapshot_hash`. Sprawdzić rozmiar po dodaniu indeksu i pełnej legendy.

```text
Compact v2 wire scope: agenda contains the full retained entries. Finished entries outside this scope are absent or represented in optional past_index by id, title, start, end and source_ids. Catalog and link objects use the layouts below.
```

- [ ] W `unpack` odwrócić kodowanie. Porównać wynik z oczekiwanym widokiem po selekcji. W `restore_plan` rozszerzyć odwracanie z `evaluation_context.restore` tylko o poprawny cel `link` w B. Testami odrzucić modyfikację z indeksu, cudzy alias, alias w treści, niezgodną wersję, kandydata z indeksu, zły skrót, przepełnienie i wyciek identyfikatora do C. Sprawdzić identyczność bajtów B i C bez odłożonych wpisów.
- [ ] Powtórzyć testy. Wymagać OK dla obu wariantów i niezmienionej kopii wejścia.
- [ ] `git add local_eval/stage9_context.py tests/test_stage9_context.py && git commit -m "Encode one shared compact agenda with an optional history index"`

### Zadanie 3 · Przeprowadzić próbę bez sieci i przygotować wykonawcę

**Pliki** — utworzyć `local_eval/stage9_probe.py`, `tests/test_stage9_replay.py`. Rozszerzyć `local_eval/{__main__,stage9,baseline,bridge,dev_client}.py`.

**Interfejs** — `probe(root: Path, expected: str) -> dict` w `stage9_probe.py`. W `stage9.py` dodać `run_arm(root: Path, arm: str, expected: str, action: str) -> dict`. CLI `python -m local_eval` z akcjami `prepare`, `probe` dla `--experiment stage9` oraz `preflight`, `baseline`, `progress`, `report`, `retire` dla `--experiment stage9-B` lub `stage9-C`.

- [ ] Zbudować atrapę strumienia DEV i krótką historię z rozbieżnymi odpowiedziami w pierwszym cyklu. Sprawdzić, że kolejne żądania zawierają własny stan. Dodać przerwanie przed wysyłką, po wysyłce i po zapisaniu odpowiedzi.

```python
def test_dispatch_is_bound(self):
    self.assertEqual(self.recover_received("B").new_calls, 0)
    with self.assertRaises(ValueError):
        self.resume_uncertain("C")
    with self.assertRaises(ValueError):
        self.preflight_with_other_arm_receipt()
    self.assertEqual(self.provider_calls, 0)
```

- [ ] Uruchomić `python -m unittest discover -s tests -p test_stage9_replay.py -v`. Oczekiwany brak nowego interfejsu.
- [ ] Odtworzyć w `probe` na tymczasowej bazie stany A przez `manifest_for`, `replay_events` i zapisane plany, bez nowych odpowiedzi. Porównać skróty stanów i zmaterializowane działania z A. Dla każdej wysyłki wykonać lokalną projekcję testową i oba kodowania. Sprawdzić prefix, identyczność JSON po wyjęciu indeksu, odwracalność, rozmiar, cele operacji A i możliwe utraty powiązań. Raportować liczbę odłożonych i chronionych wpisów, bajty, przybliżenie tokenów oraz różnicę względem A. Odchylenie prognozy od 70% nie eliminuje wariantu z pomiaru.
- [ ] W `__main__` rozdzielić ścieżki przed obsługą stage8. Użyć `full_replay.isolated`, `run_baseline(..., candidate=True)` i `results.seal` dla osobnych katalogów. `report` nie może wywołać `seal_comparison` etapu 8. Dodać do przypięcia eksperymentu skróty kodera, legendy i wspólnego kodu po zakończeniu implementacji, przed pierwszym rzeczywistym `prepare`.
- [ ] W osobnym procesie symulacji zachować oryginalne funkcje kodera do użytku wewnątrz adaptera i powiązać `app.evaluation_context.encode/restore` z adapterem `pack/restore_plan` wyłącznie na czas odtwarzania stage9. Przekazywać do niego czas z `observation.assembled_at` oraz sprawdzoną maskę bieżącej symulacji poza treścią modelu. Po stronie DEV wykorzystać ten sam moduł ładowany w pamięci, po `planner.projection`. Mac odtwarza żądanie z otrzymanej projekcji i sprawdza jego skrót przed wysyłką. Odwrócić aliasy na Macu dokładnie raz przed odwróceniem maskowania w DEV. Walidować na pełnej bazie. Bez zmian zainstalowanego planera i ścieżek wcześniejszych eksperymentów.
- [ ] Związać osobny kosztorys, serię, pokwitowanie, `experiment` i dziennik z właściwym wariantem na obu końcach. Sprawdzać przy wznowieniu. Zachować weryfikację `EVIDENCE`, ważności i polityki klienta. `retire` wycofuje wyłącznie zgodę tej serii. Przerwać przy nieznanym skutku wysyłki. Nie wznawiać przez nową serię.
- [ ] Powtórzyć testy. Wymagać OK także przy błędnej legendzie, podstawionym modelu, zmienionym stanie, obcym pokwitowaniu i odczycie zamkniętego wyniku bez transportu.
- [ ] `git add local_eval/{__main__,stage9,stage9_probe,baseline,bridge,dev_client}.py tests/test_stage9_replay.py && git commit -m "Bind isolated context replays to verified requests and receipts"`

### Zadanie 4 · Ocenić różnice przed ujawnieniem kosztu

**Pliki** — utworzyć `local_eval/stage9_review.py`, `tests/test_stage9_review.py`. Rozszerzyć `local_eval/__main__.py`. Wykorzystać `local_eval/{results,comparison,assessment}.py`.

**Interfejs** — `blind_cases(root: Path) -> dict`, `evaluate(root: Path, grades: dict) -> dict`, `savings_pass(control: int, trial: int) -> bool`, `recommend(results: dict) -> str`. Akcje `review` i `score` dla `--experiment stage9`.

- [ ] Napisać testy granicy 70%, braku danych, utraty późnego powiązania, brakującej wersji, dwóch zadań z jednego źródła, wcześniejszego błędnego terminu, powtarzanego pytania i wspólnego pominięcia. Zasymulować ponowne wykorzystanie odebranej odpowiedzi i wejście z cache.

```python
def test_quality_first(self):
    self.assertTrue(savings_pass(10000, 3000))
    self.assertFalse(savings_pass(10000, 3001))
    self.assertEqual(recommend(self.passing_both), "B")
    self.assertEqual(recommend(self.only_c_passes), "C")
    self.assertEqual(recommend(self.cheaper_but_both_regress), "A")
    self.assertEqual(evaluate(self.root, self.missing_evidence)["C"]["quality"], "unknown")
```

- [ ] Uruchomić `python -m unittest discover -s tests -p test_stage9_review.py -v`. Oczekiwany błąd importu.
- [ ] W `blind_cases` połączyć po czasie i dokładnych wersjach wszystkie wejścia, plany, pytania, decyzje, operacje i wyniki. Użyć `school_start`, `school_period` oraz `pair_events` pomocniczo. Zachować rozbieżności A–B, A–C, B–C i ślady porównania z zamrożonym PROD. Nie wymuszać par 1:1 ani zgodności numerów żądań. Przygotować także listę źródeł bez wpisu. Każda wersja ma jawny wynik i odnośnik do dowodu.
- [ ] `review` zapisuje prywatny `cases.json` z kolejnością X/Y/Z losowaną osobno dla sprawy, osobną zamrożoną mapę i edytowalny `grades.json` z polami `case,variant,grade,effect,evidence,reason`. W widoku oceny ukryć klucze techniczne wariantu, koszt i nazwy serii. Oceniający sprawdza każdą różnicę w źródłach, zapisuje też wspólne pominięcia. Nie pytać modelu. Nie przedstawiać tego jako niezależnego audytu.
- [ ] `score` sprawdza kompletność ocen, identyfikatory oraz dowody, odrzuca puste uzasadnienia, obce i powtórzone pozycje. Zamraża oceny, następnie ujawnia mapowanie. W `evaluate` oddzielić jakość `pass/fail/unknown` od wydajności i od braków A. Użyć `10 * trial <= 3 * control` dla dodatniego A. Nieznane zużycie oznacza brak wyniku wydajności. W `recommend` stosować werdykt specyfikacji. Zapisać `stage9/comparison.json` ze skrótami wszystkich wejść i `stage9/ODBIOR.md` z jednym wnioskiem, dowodami, ograniczeniami i pierwszymi rozbieżnościami.
- [ ] Powtórzyć testy. Wymagać OK i identycznego odczytu po ponownym `score` offline. Sprawdzić, że próba odsłonięcia nieocenionego zestawu jest odrzucona.
- [ ] `git add local_eval/{__main__,stage9_review}.py tests/test_stage9_review.py && git commit -m "Review calendar and decision changes before revealing usage"`

### Zadanie 5 · Udostępnić dowody w lokalnym panelu

**Pliki** — rozszerzyć `local_eval/web.py`, `local_eval/stage9_review.py` i `local_eval/README.md`. Utworzyć `local_eval/stage9.html`, `tests/test_stage9_web.py`.

**Interfejs** — `stage9_view(query: dict, root: Path = ROOT) -> dict` w `stage9_review.py`, strona `/?page=stage9` z filtrami `case`, `grade`, `pair` i stanami `pending/blind/scored`.

- [ ] Napisać testy dla braku pełnego wyniku, zamaskowanej oceny, powrotu do filtra, braku dowodu i treści HTML w wiadomości.

```python
def test_visibility(self):
    self.assertNotIn("usage", stage9_view({}, self.blind_root))
    self.assertEqual(stage9_view({}, self.scored_root)["status"], "scored")
    self.assertEqual(stage9_view({"pair": "BC"}, self.scored_root)["pair"], "BC")
```

- [ ] Uruchomić `python -m unittest discover -s tests -p test_stage9_web.py -v`. Oczekiwany brak funkcji.
- [ ] Dodać stronę do istniejącej nawigacji tylko do odczytu. Przed oceną pokazać sprawy i źródła bez kosztu. Po ocenie pokazać trzy porównania, kalendarz, pytania, oś zmian, dowody i wykorzystanie tokenów na kolejnych godzinach z pracą. Rozdzielić prognozę, pomiar, rozgrzewkę i okres szkolny. W lokalnym raporcie umieścić bezpośrednie linki do spraw w panelu. Udokumentować polecenia z zadania 6.
- [ ] Powtórzyć testy i uruchomić `python -m unittest discover -s tests`. Wymagać OK, w tym dla stage8, bez sieci i odczytu prywatnego zbioru w testach jednostkowych.
- [ ] `git add local_eval/{web.py,stage9_review.py,README.md,stage9.html} tests/test_stage9_web.py && git commit -m "Expose stage nine evidence in the local evaluation panel"`

### Zadanie 6 · Wykonać dwa przebiegi i odebrać wynik

**Pliki** — tylko prywatne artefakty w `ROOT/stage9`. Bez danych w Git. **Interfejs** — CLI z zadań 3–5. Przed płatnym pomiarem zakończyć przegląd zmian i weryfikację ostatecznej wersji.

- [ ] Wykonać poniższą próbę. Oczekiwane zgodne przypięcia, wszystkie stany A odtworzone, brak różnic rdzenia, zero wysyłek.

```bash
umask 077
python -m local_eval verify
COHORT=$(python -c 'from local_eval.timeline import verify; print(verify()["baseline"])')
python -m local_eval prepare --experiment stage9 --expected "$COHORT"
python -m local_eval probe --experiment stage9 --expected "$COHORT"
```

- [ ] Przed wysyłką podać prognozę wywołań i kosztu dla B i C osobno oraz łącznie. Po potwierdzeniu zakresu płatnego przebiegu przygotować dla każdej serii bezpośrednio przed jej startem osobny ważny zestaw dowodów, zgodę i tymczasowy transport według `local_eval/README.md`. Nie przenosić klucza ani nie używać zgody A.
- [ ] Najpierw B, potem C. Blok poniżej wykonać osobno dla `ARM=B` oraz `ARM=C`. Wymagać kolejno `ready`, `complete`, wyniku ze skrótem i potwierdzonego zamknięcia zgody. Zachować pierwsze błędy. Przy przerwaniu sprawdzić `progress` dla tej samej serii i wznowić tylko pewny stan. Zatrzymanie jednego wariantu nie wyklucza drugiego, o ile problem nie dotyczy wspólnej infrastruktury. Zamknąć także przerwaną serię po rozliczeniu wysyłek.

```bash
python -m local_eval preflight --experiment "stage9-$ARM" --expected "$COHORT" &&
python -m local_eval baseline --experiment "stage9-$ARM" --expected "$COHORT" &&
python -m local_eval report --experiment "stage9-$ARM" &&
python -m local_eval retire --experiment "stage9-$ARM" --expected "$COHORT"
```

- [ ] Usunąć wyłącznie tymczasowe transporty etapu 9. Sprawdzić oba wyniki przez ponowny `report` offline. Zweryfikować pełne pokrycie osi czasu, źródeł i decyzji. Jeśli przebieg jest niepełny, zapisać powód, koszty, zakres zbadany i brak rozstrzygnięcia zamiast pełnego werdyktu.
- [ ] Przy komplecie wyników uruchomić `python -m local_eval review --experiment stage9`, następnie w osobnym terminalu `python -m local_eval serve`. W Google Chrome na Macu otworzyć [panel](http://127.0.0.1:8765/?page=stage9). Sprawdzić brak etykiet i kosztów. Uzupełnić prywatne oceny według specyfikacji i dowodów.
- [ ] Uruchomić `python -m local_eval score --experiment stage9`. Sprawdzić w Chrome przy 320, 390, 768, 1280 i 1920 px każdy filtr par, wejście do źródła, powrót z zachowaniem filtra, szczegóły pytania i późnego odwołania. Bez obciętych danych, zasłoniętych kontrolek i błędów konsoli. Potwierdzić zgodność raportu z panelem i dziennikami.
- [ ] Przekazać linki do panelu i raportu, werdykt dla B i C, liczbę potwierdzonych strat oraz nierozstrzygniętych różnic, tokeny i koszt. Potwierdzić niezmienność A i zbioru. Na tym zakończyć, również gdy nie ma zwycięzcy.
