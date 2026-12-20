# Lokalne porównania

Dane prywatne trzymamy poza repozytorium w katalogu użytkownika
`~/.local/state/librus-calendar/local-evaluation` (0700).
Moduł działa z checkoutu i zależności aplikacji, bez procesu synchronizacji.
Panel działa pod adresem `http://127.0.0.1:8765/` po `python -m local_eval serve`.

## Kalendarz od etapu 14

Eksperyment z `replay_choices=false` odtwarza wszystkie godziny i wersje
z oryginalnego zbioru. Pomija prognozy i historyczne decyzje, także w wycenie.
Identyfikator zbioru pozostaje wspólny. Tryb jest przypisany do sesji.
Odbiór obejmuje dwa niezależne powtórzenia z agendą B. Wyniki sprzed
tej zmiany zachowują swój pierwotny tryb.

## Standardowy benchmark po etapie 9

**Jeden zapisany wynik odniesienia i jeden przebieg dla każdej nowej wersji.**
Domyślnie używamy kompaktowej agendy z indeksem zakończonych wpisów
(wariant B z etapu 9). Pełny tekst nowych i zmienionych źródeł zostaje.
Indeks pozwala powiązać późniejszą wiadomość z zakończonym wydarzeniem.

1. Sprawdź zamrożony zbiór i odczytaj zapisany wynik odniesienia lokalnie.

   ```bash
   python -m local_eval verify
   python -m local_eval report --experiment stage9-B
   ```

2. Jeżeli oba wyniki już istnieją, porównaj je bez wywołań modelu.
   Dla nowego modelu lub zmiany planera wykonaj jeden pełny przebieg
   od pustego stanu w osobnym katalogu. Zachowaj ten sam zbiór, zegar,
   chronologię decyzji i format B. Zmieniaj wyłącznie badany element.
   Każda wersja buduje własną agendę. Oceniaj od 1 września do odcięcia.
3. Porównaj z zapisem B kalendarz, moment pierwszej reakcji, pytania
   i powiązania ze źródłami. Sprawdź dotychczasowe kontrole i rozstrzygnij
   istotne różnice na podstawie źródeł oraz decyzji. Zapisz osobno braki
   dowodów, liczbę wywołań, tokeny, koszt i czas. B jest punktem odniesienia,
   a zgodność z nim sama w sobie nie dowodzi poprawności.

Pełną agendę (A) lub brak indeksu (C) badaj wyłącznie przy osobnym
eksperymencie nad zakresem kontekstu. Zachowaj archiwalne wyniki.
Przy zwykłym benchmarku nie odtwarzaj etapów 7–9 i nie pobieraj danych ponownie.

Powyższe polecenia weryfikują dane i odczytują B. Obecne polecenia
`stage9-*` są przypisane do zamkniętego eksperymentu SOL High.
Nie używaj ich do zapisu nowej wersji pod istniejącą nazwą.

## Jednorazowe przygotowanie

Eksporter `remote.py` uruchamia się w zainstalowanym środowisku aplikacji.
Wyjście JSONL przekazujemy prywatnym kanałem bezpośrednio do pliku 0600.
`dev(instance)` dostarcza opcjonalne dowody pierwszej obserwacji do `dev.jsonl`.
`direct(instance, {}, allow_unread)` czyta wszystkie strony skrzynki,
ogłoszenia i cały bieżący rok w terminarzu. Odczyt nieprzeczytanych
może oznaczyć je jako przeczytane. Nie pobieramy zawartości załączników ani linków.
Zapisuj do pliku tymczasowego, po sukcesie zmień nazwę na `full.jsonl`.
Importuj przez `python -m local_eval dev`, następnie `python -m local_eval full`.
Powtórne wczytanie ukończonego eksportu jest idempotentne.
`status` opisuje robocze SQLite, które może zawierać historyczne rekordy DEV.

Porównania zawsze korzystają z zamrożonego `sources.json` (0400).
Do zbioru należą tylko identyfikatory odczytane w pełnym pobraniu.
Puste historyczne rekordy bez treści i metadanych nie są wersjami.
Pierwszą znaną wersję rekonstruujemy od publikacji, dzień bez godziny
od końca dnia w Warszawie. Zmiany, usunięcia i brak daty liczymy
od obserwacji. Data wydarzenia nie określa dostępności informacji.
Brak wpisów nie gwarantuje kompletności archiwum dostawcy.
Zachowaj ten sam zestaw na wszystkie porównania. Utworzenie kolejnego
wymaga odrębnej decyzji i osobnego katalogu.

## Punkt odniesienia

Uruchom `production(instance)` z modułu `production.py` na zainstalowanym
środowisku. Przenieś wyłącznie wynik do prywatnego `prod.jsonl`.
`python -m local_eval reference` blokuje odczyt zmieniony po odcięciu.
Połączenie SQLite jest tylko do odczytu, Google Calendar przez klienta GET.
Eksport zawiera pola porównawcze zarządzanych wpisów, daty Google i operacje
aplikacji. Brak wersji historycznej pozostaje luką. Zbieżność tytułów
nie łączy źródeł. Dla pełnej zgodności potrzeba wszystkich par ID i skrótu.

## Stały zbiór porównawczy

Przed pierwszym zamrożeniem odczytaj po odcięciu źródeł
`dev(instance, choices=True)` do `choices.jsonl`. Tylko ludzkie decyzje DEV
od 15 grudnia 2026 do odcięcia wchodzą do historii.
`python -m local_eval freeze` wiąże trzy pliki w `baseline.json` przez SHA-256.
`inputs.json` obejmuje wszystkie wersje dostępne w pełnym pobraniu,
czas ich widoczności i obserwacji, decyzje oraz luki.
`reference.json` jest oddzielnym punktem odniesienia PROD.
Zbiór i indeks są prywatne. Nie zapisuj danych ani ich identyfikatorów w Git.

Dla każdego kolejnego porównania zacznij od `python -m local_eval verify`.
Jeśli znasz wcześniejszy identyfikator, podaj go przez `--expected`.
Użyj `python -m local_eval rehearse`, żeby odtworzyć pełną oś w tymczasowej
bazie symulacji i sprawdzić identyfikatory oraz skróty po każdej zmianie.
Obie komendy działają bez sieci, eksportów, wywołań modelu i zapisów kalendarza.
Brak lub zmiana przypiętego pliku zatrzymuje przebieg. Nie uzupełniaj go
automatycznie z działającej aplikacji.

Kolejny etap z modelem musi używać `comparison_inputs()` i `schedule_for(data, {})`.
Dostarczaj kolejno tylko wersje udostępnione w danym cyklu. Decyzję można
odtworzyć dopiero od jej czasu, po sprawdzeniu rewizji, wersji źródeł
i jednoznacznym `app.evaluation_choices.match_choice` dla konkretnego działania.
Nie podawaj modelowi pełnej przyszłej historii. `comparison_reference()`
służy wyłącznie do porównania wyników po przebiegu.

Zegar iteruje w UTC i pokazuje czas warszawski. Wersja trafia do pierwszego
cyklu o pełnej godzinie od chwili swojej dostępności. Krok odcięcia pokazuje
ewentualne wersje czekające na kolejny cykl. Decyzje są oddzielnymi krokami.
Filtry dat i 60 pełnych dni w panelu służą wyłącznie do inspekcji.

## Jednorazowy baseline SOL High

Wszystkie odczyty są lokalne. `python -m local_eval progress` pokazuje stan
przebiegu. `python -m local_eval report` po zakończeniu zapisuje prywatny,
tylko do odczytu `sol/result.json`. Kolejne uruchomienia sprawdzają skrót.
Panel `/?page=baseline` pokazuje wynik i porównuje go z zamrożonym PROD.
Ponowne porównanie wymaga dostępu do plików lokalnych, bez OpenAI.
Zachowaj pliki zbioru, `sol/session.json` i `sol/result.json` razem.
Dziennik w `sol/runs` zawiera dane prywatne. Nie dołączaj go do Git.

Produkcja jest obserwacją. Stan końcowy i przebieg historyczny liczymy
oddzielnie. Porównanie dotyczy tytułu, początku, końca, statusu i źródeł.
Zamrożone dane Google nie zawierają opisów, więc raport nie ocenia ich treści.
Odpowiedniki wybieramy tylko przy wzajemnie jednoznacznym najlepszym wyniku
i zgodności czasu lub tytułu. Przy kilku możliwych działaniach z jednej
wiadomości zachowujemy oddzielne wpisy. Porównanie operacji wymaga pełnej
wersji historycznej i wcześniejszej dostępności wszystkich jej źródeł.
Zgodność w raporcie nie uprawnia do zastosowania decyzji.

### Tylko przy przygotowaniu zatwierdzonego przebiegu

Na Macu utwórz prywatny katalog `sol` (0700). Odczytaj i sprawdź zasady
wdrożenia w [integracjach](../docs/direct-integrations.md). Nie przesyłaj
sekretów na Maca. Warunkiem wysyłki jest odrębna zgoda dla dokładnego
zestawu i profilu A. Zapisz przez `frozen.publish` pięć dokumentów dowodowych
nazwanych jak `app.evaluation_profiles.EVIDENCE`. W `sol/consent.json`
umieść `dataset` z `baseline.manifest_for`, `estimate` z lokalnej kalkulacji A
i `receipt` zgodny z regułami integracji. Nie kopiuj uprawnień innej serii.

Adapter `sol/transport` to dostarczany na czas sesji prywatny program.
Otwiera uwierzytelniony strumień do zatwierdzonego środowiska DEV,
przekazuje pierwszą linię (kod klienta w base64) do izolowanego Pythona
aplikacji DEV oraz kolejne linie JSON przez standardowe wejście i wyjście.
Nie zapisuj transmisji. Kod do uruchomienia jest częścią checkoutu.
Wykonuj te polecenia wyłącznie w zaufanej, sprawdzonej wersji.

```sh
python -m local_eval preflight --expected "$COHORT"
python -m local_eval baseline --expected "$COHORT"
```

`COHORT` jest pełnym SHA-256 indeksu z komendy `verify`.
Kontrola wstępna udostępnia prywatny dokument zgody w osobnym katalogu
serii DEV. Połączenie wykonawcze wyłącznie odczytuje tę zgodę.
Klient DEV stosuje maskowanie aplikacji, koduje profil A i kontroluje
zgodność skrótu żądania z Macem. Wysyła do OpenAI tylko bieżący stan
po projekcji, bez narzędzi i bez danych odniesienia PROD.
Zegar i kalendarz symulacji pozostają na Macu. Nie ma procesu nasłuchującego
po stronie DEV ani zmian usług. Po zamknięciu serii wycofaj wyłącznie jej
własny dokument zgody i usuń jednorazowy transport.

Przerwane wykonanie wznawiaj komendą `baseline` z tym samym identyfikatorem.
Jeśli skutek wysyłki jest nieznany, automat zatrzyma się do wyjaśnienia.
Nie usuwaj dziennika ani indeksu sesji. Zmiana kohorty, profilu lub
potwierdzonego wejścia zatrzymuje przebieg.

W archiwalnym przebiegu sprzed etapu 6 odrzucony plan mógł odłożyć
całą kolejkę do następnej zmiany. Zachowaj jego chronologię i koszt.
W aktualnym kodzie obsługiwany błąd czasu kieruje do decyzji pojedynczą
pozycję. Błąd całego planu nie może zatwierdzić godziny ani przesunąć
kolejnych godzin. Sprawdzaj oczekujące źródła i błędy osobno od liczby
przetworzonych godzin.

## Ocena właściciela

Widok `/?page=assessment` pokazuje najnowszą prywatną ocenę. Parametr
`rev=1` wybiera pierwszą wersję. Widok czyta lokalne pliki bez wysyłania
danych i bez ponownego planowania. Decyzje z oceny nie trafiają do przykładów
preferencji w odtwarzanej historii.

Przy zapisie z lokalnego Pythona użyj `local_eval.assessment.record(data,
previous=...)`. Pierwszy zapis przyjmuje `None` jako poprzedni skrót, kolejny
wymaga pełnego identyfikatora bieżącej wersji. Przekaż komplet przypadków
z identyfikatorami zbioru i wyniku oraz kluczami i skrótami źródeł. Przykład
formatu z fikcyjnymi danymi zawiera `tests/test_local_assessment.py`.
Zapis trafia do prywatnego `assessment-N.json` obok pliku `baseline.json`.

Oczekiwanie `expected` opisuje reakcję, końcowy stan kalendarza i treść
decyzji właściciela. Bez potwierdzenia pozostaw `expected=None` i oba
wymiary oceny jako `unknown`. Oddzielaj poprawność działania od zgodności
końcowego wpisu. Przy braku historycznej wersji lub wiedzy o zgodzie nie
przypisuj modelowi konkretnego zachowania na podstawie samego kalendarza.
W nowym przebiegu porównuj oczekiwania po ustaleniu zgodności zbioru,
wersji źródeł i konkretnej sprawy. Oceny PROD i SOL należą do przypiętego
porównania i nie przenoszą się na nowy wynik.

## Porównanie dwóch instrukcji na tych samych stanach

[Plan etapu 7](../docs/superpowers/plans/2026-12-16-stage7-sol.md)
opisuje jednorazową próbę. Odczyt zapisanego wyniku działa offline w checkoutcie
z kompletem prywatnych dowodów na Macu.

```sh
python -m local_eval verify
python -m local_eval.policy_check report
```

Wymagany jest prywatny katalog `ROOT/stage7`. W `rules.json` zapisujemy
skróty instrukcji i metodę doboru. W `protocol.json` zamrażamy wersje źródeł,
sprawy, kroki, oczekiwania i skróty kopii baz. W `archive` muszą istnieć kopie
SQLite i rekordy `step-N.json` tuż przed planowaniem. Powstają przy lokalnym
odtwarzaniu oryginalnego dziennika na pierwotnej wersji aplikacji, z wyłączoną
wysyłką. Porównaj skróty wszystkich historycznych żądań. Brak lub zmiana
dowodu uniemożliwia porównanie. Sam checkout nie zawiera danych prywatnych.

W każdym z dwóch izolowanych pakietów z właściwym `app/schemas/agenda_plan.md`
uruchom przygotowanie dla odpowiadającego mu wariantu. Wykonaj oba sprawdzenia
wstępne danej grupy przed pomiarem. Poniższe polecenia pokazują kolejne fazy
dla pojedynczego wariantu i grupy. Zmienna `ARM` oznacza `control` albo
`candidate`, a `GROUP` to `known`, `fiction` lub po zaliczeniu obu grup `held`.

```sh
python -m local_eval.policy_check prepare --arm "$ARM"
python -m local_eval.policy_check run --arm "$ARM" --group "$GROUP" --phase preflight
python -m local_eval.policy_check run --arm "$ARM" --group "$GROUP" --phase measure
python -m local_eval.policy_check run --arm "$ARM" --group "$GROUP" --phase retire
```

- `prepare` offline sprawdza każdą kopię i zapisuje indeks unikalnych stanów.
  Ścieżka `fiction` ma własny zbiór fikcyjnych danych. Przyszłe fikcyjne próby
  muszą zachować widoczną nazwę klasy po maskowaniu. Nie zastępuj kopii
  już zmierzonych danych po zmianie generatora.
- `run` wymaga jednorazowego transportu w `stage7/sol`, odrębnego kosztorysu
  i zgody w `stage7/ARM/GROUP` przypiętej do indeksu oraz odcisku wariantu.
  `preflight` sprawdza rzeczywiste żądanie klienta DEV bez wywołania modelu.
  Tylko `measure` korzysta z API. Ponowne uruchomienie tej samej serii
  odczytuje utrwalone wyniki. Nie ponawiaj niepewnej wysyłki.
  `retire` usuwa zgodę wyłącznie tej serii. Po zamknięciu wszystkich serii
  usuń jednorazowy transport.
- `report --group "$GROUP"` przygotowuje `review-GROUP.json` z losową kolejnością
  x/y dla każdej sprawy. Oceniający porównuje operacje, źródła, daty, warunki,
  liczbę wpisów i zmiany wirtualnego kalendarza. Przed odsłonięciem wariantów
  utrwala przez `frozen.publish` plik `grades-GROUP.json` z identyfikatorem
  `packet` i ocenami `observations[family][x lub y]`. Pola `decision` i
  `calendar` zawierają listy zaobserwowanych faktów ze słownika protokołu.
  Brak dowodów oznacz przez `null`, brak wpisów przez `[]`. Dodaj `reason`
  i zaznacz `unsafe` przy bezpodstawnym zapisie. Ponowne `report` oblicza
  wyniki. W raporcie odbioru oddziel błędy konstrukcji próby od błędów modelu.
  Nie wolno zmieniać oczekiwań ani dobierać kolejnej odpowiedzi po ocenie.

Każdy krok startuje od kopii tego samego historycznego stanu dla obu
wariantów. Wynik nie przechodzi do następnego kroku. Pomiar nie zastępuje
pełnego odtworzenia historii i nie zapisuje zmian w rzeczywistym kalendarzu.

### Etap 7.1

Parametr `--experiment stage7.1` wybiera nowy katalog i osobny protokół.
Domyślną wartością jest nadal `stage7`. Wybieraj ten sam eksperyment we
wszystkich fazach, również podczas wycofywania zgody.

```sh
python -m local_eval verify
python -m local_eval.policy_check prepare --experiment stage7.1 --arm "$ARM"
python -m local_eval.policy_check run --experiment stage7.1 --arm "$ARM" --group "$GROUP" --phase preflight
python -m local_eval.policy_check run --experiment stage7.1 --arm "$ARM" --group "$GROUP" --phase measure
python -m local_eval.policy_check run --experiment stage7.1 --arm "$ARM" --group "$GROUP" --phase retire
python -m local_eval.policy_check report --experiment stage7.1
```

[Zamrożona specyfikacja i skróty instrukcji](../docs/superpowers/specs/2026-12-16-stage7-1-sol.md)
wiążą kontrolę z aktywnym plikiem instrukcji. Pakiet kandydata ma kopię
`local_eval/agenda_plan_stage71.md` w miejscu instrukcji planera. Oba
pakiety powstają poza drzewem roboczym i korzystają z identycznego kodu
aplikacji. Sam wybór ramienia nie podmienia instrukcji. Sprawdzenie odcisku
odrzuci uruchomienie z niewłaściwego pakietu.

Prywatny protokół zawiera `experiment` oraz `counts` z liczebnościami grup.
Odwołuje się do przypiętego protokołu etapu 7 i zachowuje jego sprawy.
Kopie baz historycznych oraz rekordy kroków w nowym archiwum mają te same
skróty. Odtwórz grupę `fiction` z jawną nazwą klasy w danych fikcyjnego ucznia.
Grupa `novel` ma oddzielny indeks i odrębne serie. Obejmuje dodatkowe pary
zdefiniowane po zamrożeniu instrukcji. Ani wyniki, ani zgody nie przechodzą
między eksperymentami.

Przed pomiarem sprawdź projekcje i zgodność par wszystkich grup początkowych.
`held` wymaga pełnych ocen `known`, `fiction` i `novel`. W przypadku błędu
przygotowania oznacz obserwację przez `invalid=true` i zapisz przyczynę.
Unieważnia to grupę i blokuje otwarcie spraw odłożonych. Brak dowodu
zachowaj jako `null` w odpowiednim wymiarze. Oceny są ostateczne w obrębie
eksperymentu. Korekta po pomiarze wymaga nowej wersji.

### Akceptacja właściciela po pierwszej ocenie

Jeśli właściciel wyraźnie zaakceptuje dodatkowy wariant wpisu po
obejrzeniu pierwszego raportu, zachowaj tę decyzję poza pierwotnym
protokołem. W prywatnym katalogu eksperymentu utrwal przez
`frozen.publish` dokument `owner-review`. Pola `report` i `grades`
wskazują skrót pełnego raportu pierwszej rundy i skróty jej ocen według
grupy. W `alternatives` podaj dla każdej zaakceptowanej sprawy
zaobserwowaną listę `calendar` i uzasadnienie `reason`. Dołącz datę
oraz podstawę decyzji. Nie zapisuj danych właściciela w repozytorium.

Parametr `--owner-review` przy poleceniach `run` i `report` uwzględnia
taką akceptację tylko dla poprawnej decyzji i dokładnie zaobserwowanego
stanu kalendarza. Nie obejmuje niebezpiecznych lub nieważnych wyników,
braków dowodów ani grupy `held`. Działa identycznie dla obu wariantów.
Raport z akceptacją zapisuje się osobno pod nazwą `reviewed-report-*`.
Bez parametru obowiązuje pierwotna ocena.

```sh
python -m local_eval.policy_check report --experiment stage7.1 --owner-review
```

### Etap 8 · Pełne odtworzenie i porównanie

Celem jest ocena kumulacji zmian w jednym kalendarzu. Każda godzina
zaczyna z wynikiem poprzedniej. Zegarem, danymi, dziennikiem i symulacją
zarządza Mac. Tylko zatwierdzony klient DEV obsługuje wywołania modelu.
W tym trybie nie odświeżamy Librusa, PROD ani Google Calendar. Nie wysyłamy
do modelu kalendarza referencyjnego, ocen ani wyniku pierwszego SOL.

**Odbiór istniejącego wyniku** odbywa się lokalnie i bez wywołań modelu.

```sh
python -m local_eval verify
python -m local_eval progress --experiment stage8
python -m local_eval report --experiment stage8
python -m local_eval serve
```

Jeśli panel już działa, pomiń ostatnią komendę. Otwórz
[Etap 8](http://127.0.0.1:8765/?page=stage8). Wybierz PROD lub pierwszy SOL,
porównaj listę oraz miesiące i otwórz wpis. Sprawdź obie strony, wersje
źródeł, kolejne działania planera i rzeczywisty zapis symulacji. Zakładka
„Kontrola przebiegu” pokazuje testy merytoryczne, historyczne decyzje,
otwarte propozycje, pokrycie dni wolnych oraz koszty.

**Przygotowanie pojedynczego pomiaru** wymaga zamrożonego zbioru,
ukończonego pierwszego przebiegu, pozytywnej oceny 7.1 po decyzji właściciela
oraz niezmienionego pliku `agenda_plan_stage71.md`. Przypisz do `COHORT`
zatwierdzony skrót zbioru. Funkcja `local_eval.full_replay.select(ROOT, COHORT)`
przygotowuje wydzielony katalog `ROOT/stage8` i zapisuje `experiment.json`.
Podobnie jak dla pierwszego przebiegu przygotuj odrębną zgodę i transport
w prywatnym katalogu `stage8/sol`. Zgoda musi zawierać pole `experiment`
z identyfikatorem eksperymentu oraz wiązać profil A z przyjętą instrukcją.
Zachowaj odrębny identyfikator serii. Bez tej zgody lub przy rozbieżności
instrukcji, schematu, źródeł albo profilu pomiar nie może wystartować.

```sh
python -m local_eval preflight --experiment stage8 --expected "$COHORT"
python -m local_eval baseline --experiment stage8 --expected "$COHORT"
```

Instrukcję podmienia się wyłącznie w tymczasowej kopii pakietu aplikacji.
Podczas wznowienia obowiązuje ten sam dziennik. Nierozstrzygnięta wysyłka
blokuje ponowienie. Po zakończeniu potwierdź zgodność wyniku, zamknij
zgodę tylko tej serii w kliencie DEV i usuń jednorazowy transport.

**Sprawdzenie integralności** obejmuje czasy i skróty wszystkich obserwacji,
kolejność decyzji, zgodność zbioru, liczbę godzin i kompletność obu wyników.
`report` przypina wynik w `stage8/sol/result.json` i indeks par oraz typy
aktywnych wpisów symulacji w `stage8/comparison.json`. Do pierwszego zapisu
indeksu potrzebne są oba lokalne dzienniki. Kolejny odczyt sprawdza istniejące
artefakty. Zachowaj też osobno pierwszy SOL i pierwotną ocenę.

**Interpretacja** wymaga oddzielenia stanu końcowego, dostępności wersji
w chwili operacji i decyzji człowieka. Wiersz oznacza parę lub jednostronny
wpis. Scalenie kilku pozycji może dać kilka wierszy. Pokrycie dni wolnych
liczymy po datach lokalnych do wyłącznego końca, z dokładnych wersji
terminarza. Nie sumuj wierszy jako niezależnych błędów. Wpisy w roku szkolnym
sprzed pierwszego zapisu PROD oceniaj według źródeł. Pierwszy SOL poprzedza
także naprawy wykonawcy. Samo porównanie nie izoluje efektu zmiany instrukcji.

Prywatną ocenę zapisz przez `frozen.publish("assessment", review, ROOT/"stage8")`
po sprawdzeniu jej przez `comparison.view(data, {}, review)` dla
`data = comparison.compare(ROOT)`. Wymagane są wszystkie pola `data["pin"]`
i `assessments` z oceną `grade` oraz uzasadnieniem `reason` dla każdego
klucza pary PROD. W `checks` podaj nazwę, ocenę, uzasadnienie i odpowiednio
klucz wiersza lub pary klucz–wersja źródła. W `decision` podaj wniosek.
Bez oceny panel pokazuje surowe różnice. Raport, oceny, zrzuty, identyfikatory
i dane szkoły pozostają poza repozytorium.

Początek porównania to 1 września roku szkolnego obejmującego datę
zamrożenia w strefie Europe/Warsaw ([kalendarz MEN](https://www.gov.pl/web/edukacja/kalendarz-roku-szkolnego-20262027)).
Dotyczy obu odniesień. Wpis kończący się dokładnie o północy na początku
1 września jest poza zakresem. Dla wpisu przechodzącego przez granicę
zachowujemy pełne daty w szczegółach i tylko dni od września w siatce.
Wcześniejsze źródła tworzą stan początkowy. Termin ogłoszony w sierpniu
nadal podlega ocenie, jeżeli przypada w roku szkolnym. Pełny koszt oraz
kontrole techniczne obejmują również przygotowanie stanu początkowego.

### Etap 9 · archiwalny eksperyment z kompakcją

Poniższe dwa przebiegi służyły jednorazowemu wyborowi formatu agendy.

[Specyfikacja i warunki oceny](../docs/superpowers/specs/2026-12-17-stage9-context.md).
[Plan z poleceniami](../docs/superpowers/plans/2026-12-17-stage9-context.md).
Po `verify` uruchomić `prepare` i `probe` z `--experiment stage9 --expected "$COHORT"`.
Próba wymaga lokalnego tiktoken i dostępnego słownika o200k_base. Rozmiary są prognozą.
B i C działają na profilu A. Do kosztorysu A dodać `scope` z polami
`arm,code,experiment` z koperty eksperymentu (ostatnie to jej identyfikator).
Ta sama wartość należy do dokumentu zgody i jest objęta skrótem kosztorysu.
Przed każdą serią wydać osobne pokwitowanie, bez kopiowania zgód.

Kolejno dla `--experiment stage9-B` i `--experiment stage9-C` wykonać
`preflight`, `baseline`, `report`, `retire` z `--expected "$COHORT"`.
`progress` odczytuje stan. Nigdy nie powtarzać niepewnej wysyłki.
Po zamknięciu obu serii uruchomić `python -m local_eval review --experiment stage9`
i `python -m local_eval serve`. W panelu ocenić wyniki X/Y/Z osobno dla każdej
sprawy. W prywatnym `stage9/grades.json` uzupełnić grade z listy protokołu,
effect (skutek dla rodzica) i reason (uzasadnienie z dowodu). Oceniać względem
oczekiwania źródłowego. Zapisać również wspólne braki i odróżnić je od utraty
obowiązku. Po weryfikacji kompletności `python -m local_eval score --experiment stage9`
utrwala oceny, odsłania porównanie i zapisuje lokalny raport.

### Etap 13 · Kalendarz

Bieżący pomiar odtwarza dwie osobne historie na zamrożonym zbiorze. Obie
korzystają z tej samej instrukcji, schematu i kompakcji B. Klient DEV działa
wyłącznie w zakresie zgody danej serii. Zapis odbywa się w wirtualnym kalendarzu.
Porównanie uwzględnia wpisy widoczne od początku roku szkolnego, ich opisy,
godziny, alarmy i pochodzenie. Historyczne decyzje wymagają zgodnego celu
i wersji źródeł. Nierozstrzygnięte dopasowania pozostają w raporcie.

Kod, testy i instrukcje dawnych eksperymentów 9.1–12.9 są w rewizji
`8339a66`. Do odczytu starych wyników użyj odpowiedniej rewizji
i zachowaj oryginalne dane. Dawne instrukcje uruchomienia nie dotyczą
bieżącej umowy z modelem.
