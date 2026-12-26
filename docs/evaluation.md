# Ocena planera i kalendarza

Lokalne widoki korzystają z [Material 3](material.md). Ich [testy na fikcyjnych danych](material-viewer.md) nie wymagają prywatnego archiwum i nie są porównaniem historycznym.

[Dokumentacja](README.md) · [Testy](testing.md) · [Zasady produktu](product.md) · [Operacje](operations.md) · [Historia](history.md)

| Cel | Dane i przebieg |
| --- | --- |
| Sprawdzić zachowanie kodu | Testy offline na fikcyjnych danych i podstawionych odpowiedziach modelu. |
| Porównać efekt zmiany planera lub modelu | Zapisany wynik B i jeden nowy przebieg dla każdej badanej wersji na zamrożonym zbiorze. Dwa zapisane wyniki można porównać lokalnie. |
| Odebrać kalendarz rodzica | Dwa niezależne pełne odtworzenia w formacie B, oba bez historycznych kliknięć i prognoz decyzji. |
| Odtworzyć żądany okres na DEV | Osobny import i prywatna symulacja DEV, ze zgodą oraz wyceną dla jej zbioru i profili. |

## Testy offline

Zacznij od [testów](testing.md). Fikcyjne dane pozwalają sprawdzić oś czasu, dostępność dokładnych wersji źródeł, izolację bazy i odcięcia, ochronę decyzji i edycji ręcznych, kształt żądania, odtworzenie zapisu i alarmów oraz wznowienie bez powielania skutków. Testy z podstawioną odpowiedzią potwierdzają zachowanie aplikacji po otrzymaniu planu. Ocenę wnioskowania rzeczywistego modelu daje pomiar. Odbiór kalendarza sprawdza jeszcze, co faktycznie zapisano i co zobaczy rodzic.

Po [przygotowaniu środowiska](development.md#środowisko-lokalne) przećwicz odtworzenie w czystym klonie. Poniższe testy używają wyłącznie fikcyjnych danych i katalogów tymczasowych.

```sh
PYTHONPATH=tests .venv/bin/python -m unittest -v \
  test_local_timeline.Timeline.test_isolated_rehearsal_repeat_and_missing_data \
  test_calendar_first_replay
```

[Pierwszy test](../tests/test_local_timeline.py) zamraża zbiór, dwukrotnie wywołuje `rehearse` i sprawdza, czy `verify` wykrywa zły identyfikator oraz brak pliku. [Drugi zestaw](../tests/test_calendar_first_replay.py) sprawdza m.in. dziennik, wpisy, alarmy i zatrzymanie przed wysłaniem zbyt dużego żądania. Oczekuj `OK`. Polecenia z następnej sekcji dotyczą prywatnego zbioru.

## Zamrożony zbiór do lokalnych porównań historycznych

W katalogu głównym repozytorium aktywuj [środowisko Pythona](development.md#środowisko-lokalne) przez `source .venv/bin/activate`. Każde lokalne porównanie historyczne zacznij od `python -m local_eval verify`. Jeśli znasz przypięty identyfikator, przekaż go przez `--expected`. Zatrzymaj pracę przy braku przypiętego pliku albo zmianie jego skrótu. Użyj `rehearse`, by bez sieci, wywołań modelu i zapisów w Google sprawdzić pełną oś w tymczasowej bazie.

```sh
python -m local_eval verify
python -m local_eval rehearse
```

Narzędzie korzysta z istniejącego [prywatnego katalogu](../local_eval/storage.py) `~/.local/state/librus-calendar/local-evaluation` użytkownika prowadzącego pomiar. Czysty klon nie zawiera tych plików. `baseline.json` wiąże skrótami `sources.json`, `inputs.json` i `reference.json`. `inputs.json` zawiera wersje źródeł, czasy ich widoczności i obserwacji, decyzje oraz luki. `reference.json` jest osobnym, zamrożonym odczytem zarządzanych wpisów i operacji PROD. W każdym porównaniu zachowaj te same pliki, identyfikator, zegar, zakres od początku roku szkolnego i dokładne odcięcie. Nowy zbiór lub ponowny eksport wymaga odrębnego polecenia. Przy takim eksporcie pobranie pełnej treści nieprzeczytanych wiadomości może oznaczyć je jako przeczytane. Filtry zakresu w panelu służą wyłącznie do oglądania danych.

Pierwszą znaną wersję odtwarzamy od publikacji, a datę publikacji bez godziny od końca dnia w Warszawie. Zmiany, usunięcia i wersje bez daty liczymy od zaobserwowania. Dane trafiają do pierwszego cyklu o pełnej godzinie od dostępności. Zegar iteruje w UTC, a panel pokazuje czas warszawski. Wersje oczekujące na kolejny cykl przy odcięciu są jawne i blokują pełny przebieg. Puste historyczne rekordy i brak wersji u dostawcy opisuj jako ograniczenia dowodu. Data wydarzenia nie wyznacza dostępności źródła.

Do odtworzenia użyj `comparison_inputs()` i pełnej [osi czasu](../local_eval/timeline.py) `schedule_for(data, {})`. Wybór trybu decyzji odbywa się przy odtworzeniu. Model otrzymuje w danym cyklu wersje już dostępne i własny bieżący stan symulacji. Zachowaj pełne teksty nowych i zmienionych źródeł w granicach projekcji danych. Referencja PROD, późniejsze wersje, oceny oraz wyniki innych historii są dostępne przy porównaniu po przebiegu. Tekst pochodzi z wiadomości, ogłoszeń i terminarza. Zawartość załączników, obrazów i linków pozostaje poza zbiorem.

### Zwykłe porównanie z zapisanym B

Po weryfikacji zbioru sprawdź zapisany wariant B w `stage9/B` pod katalogiem pomiaru. Do odczytu stanu służy `progress`. [Polecenie `report`](../local_eval/stage9.py) może utrwalić wynik ukończonej sesji lokalnie i działa bez wywołań modelu. Po `serve` otwórz [panel lokalny](http://127.0.0.1:8765) na tej samej maszynie i zakończ serwer przez Ctrl+C. [Serwer panelu](../local_eval/web.py) nasłuchuje tylko na interfejsie lokalnym.

```sh
python -m local_eval progress --experiment stage9-B
python -m local_eval report --experiment stage9-B
python -m local_eval serve
```

B oznacza kompaktową agendę z indeksem zakończonych wpisów, który pomaga powiązać późniejszą wiadomość z zakończoną sprawą. Zachowaj format B i chronologię historycznych decyzji zapisaną w tym porównaniu. Historyczny wybór można odtworzyć od jego czasu, po sprawdzeniu rewizji, wersji źródeł i jednoznacznego dopasowania konkretnego działania. Nierozstrzygnięte dopasowanie pozostaje luką. Dla każdej nowej wersji uruchom jeden pełny przebieg od pustej bazy w odrębnym katalogu. Zmieniaj wyłącznie badany element. Każda wersja buduje własną agendę.

Procedury zapisu `stage9-*` są związane z zamkniętym eksperymentem. Nowy pomiar wymaga osobnego, sprawdzonego przygotowania przebiegu i zgody. Zachowaj zapisane wyniki. Pełną agendę oraz wariant bez indeksu badaj w odrębnym eksperymencie nad kontekstem. Standardowe porównanie korzysta z istniejącego B bez ponawiania dawnych etapów.

### Pełny odbiór kalendarza

Ustal kryteria przed pomiarem. Oba przebiegi mają ten sam zweryfikowany commit, zbiór, zegar, odcięcie, instrukcję, schemat, model `gpt-6.1-sol/high` i format B. Każdy ma oddzielną sesję, pustą bazę, dziennik i wirtualny kalendarz. W obu ustaw `replay_choices=false`. Ten tryb zachowuje wszystkie godziny i wersje źródeł, a pomija historyczne kliknięcia i prognozy decyzji także przy wycenie. Identyfikator zbioru się nie zmienia. Zapisane wyniki zachowują swój pierwotny tryb.

Repozytorium zawiera [obsługę klienta DEV](../local_eval/calendar_trial.py), [kontrolę wyników i dziennika](../local_eval/results.py) oraz [testy odtworzenia](../tests/test_calendar_first_replay.py). `python -m local_eval` nie ma polecenia `stage14` ani publicznego polecenia uruchamiającego nową parę. Przeprowadzenie pomiaru wymaga prywatnego, zweryfikowanego przygotowania dwóch sesji i jednorazowego transportu do zatwierdzonego klienta DEV. Najpierw sprawdź przygotowanie na fikcyjnych danych bez wywołań modelu. Mac prowadzi zegar, dziennik i symulację, a klient DEV wysyła zatwierdzone, ustrukturyzowane zadania bez narzędzi modelu. Porównaj odciski żądań po projekcji. Mierz kompletne ograniczone wejście przed wysłaniem. Przekroczenie limitu kończy krok jawnym błędem bez obcinania. Zapisy przechodzą przez istniejący mechanizm operacji w wirtualnym kalendarzu.

Przed oceną sprawdź osobno każdy dziennik. Wymagaj pełnej, zgodnej osi wszystkich godzin, dokładnych wersji i skrótów, zgodności sesji i odcięcia, zera kliknięć i prognoz oraz rozstrzygniętego wyniku każdego wymaganego wywołania. Sprawdź zapisane zmiany i końcowy kalendarz. Po ocenie obu historii względem źródeł pokaż je obok zamrożonego PROD. Gdy porównujesz także z wcześniejszym odbiorem, odnotuj zmiany kryteriów od tamtego pomiaru. Rozlicz każdy wpis raz. Zachowaj wszystkie prawidłowe wpisy jednej sprawy oraz sprawy, w których poprawny jest brak wpisu. Każda próba musi samodzielnie spełnić warunki. Opisz różnice istotne dla rodzica i pokaż oba wyniki również wtedy, gdy jeden z nich nie spełnia warunków.

## Ocena i raport

Zacznij od tego, co rodzic widzi w kalendarzu. Dzień, pełny przedział, tytuł, opis i alarm mają wskazać, kiedy trzeba się stawić, kiedy aktywność się kończy, co przygotować i do kiedy odpowiedzieć. Następnie sprawdź źródło i ostatnią korektę dostępną w danej chwili. Odpowiedź modelu, karta do decyzji i kolejka dostarczają dowodów przebiegu. O zaliczeniu wpisu decyduje jego faktyczny zapis.

- **Przebieg.** Zanotuj moment pierwszej trafnej reakcji, korekty, pytania i ich podstawę, oczekujące źródła oraz błędy. Oceniaj działanie i stan końcowy osobno. Sprawdź pochodzenie po identyfikatorach i skrótach dokładnych wersji. Podobny tytuł nie rozstrzyga dopasowania, a jedno źródło może zawierać kilka niezależnych działań.
- **Ponowna decyzja.** W próbie z odtworzeniem wyborów sprawdź [przykłady po odrzuceniu](product.md#co-rozstrzyga-rodzic). Porównaj tekst dostępny w danym cyklu z wyborem `review_trip_confirmation` przez model. Sprawdź oddzielnie, czy przy istotnym potwierdzeniu pojedynczej wycieczki zachowano tę samą sprawę i wstrzymano zapis do zgody, a po powtórzeniu informacji nie pojawiła się nowa karta. Przebieg bez kliknięć nie dowodzi zachowania po odrzuceniu.
- **Kalendarz.** Sprawdź dzień, początek i koniec, tytuł, opis, status, warunki udziału, terminy i przygotowania. Przy dwóch sprzecznych godzinach zbiórki sprawdź, czy model wybrał wcześniejszą, oznaczył niepewność i podał obie w opisie. Odróżnij ten przypadek od wyraźnej korekty oraz różnych godzin zbiórki i odjazdu. Oceń zachowanie tego samego ID po korekcie, odróżnienie końca szacowanego od technicznego i zachowanie osobnych obowiązków do czasu jawnego zastąpienia. Wymagaj kompletności istotnych spraw, zera nieuzasadnionych duplikatów, domniemanych zgód, nadpisanych edycji ręcznych, ujawnień danych prywatnych i przedziałów skróconych wbrew dostępnym dowodom. Zasady dla wpisów i stanów opisuje [produkt](product.md).
- **Alarmy.** Sprawdź faktyczny harmonogram, poprawną strefę, ciszę nocną, brak nowych alarmów w przeszłości i brak duplikatu po wznowieniu. Wpis techniczny zbiorczego alarmu rozlicz przy zapisach, osobno od spraw szkolnych. Każdy przypadek bez okna przed terminem pokaż jawnie. Wymaga rozstrzygnięcia właściciela przed pełnym odbiorem alarmów. Symulacja dowodzi zapisu harmonogramu w kalendarzu wirtualnym. Potwierdzenie powiadomienia na urządzeniu wymaga osobnego dowodu.
- **Dowody i oceny.** Stan PROD jest obserwacją porównawczą. Oczekiwanie uzasadnij źródłem i znaną decyzją właściciela. Jeżeli nie ma dokładnej wersji, treści opisu, jednoznacznego dopasowania albo dowodu decyzji, oznacz odpowiedni wymiar jako nieustalony. Zamrożony odczyt Google może nie zawierać opisów. Zachowaj oceny właściciela przy dokładnym zbiorze, wyniku, sprawie i wersjach źródeł. Ocena w panelu pozostaje lokalnym zapisem, bez skutku dla agendy i przyszłych preferencji.
- **Koszt i czas.** Dla każdego przebiegu podaj pokrycie godzin, wersji, spraw i wpisów, liczbę wywołań, rozmiar wejścia, tokeny, koszt według datowanego cennika i czas. Wykaż brakujące dane o użyciu lub cache. Rozróżnij prognozę, koszt katalogowy i potwierdzoną opłatę. Łączna liczba wpisów, tokenów i wywołań może się różnić. Zliczaj względem właściwego zbioru i raportuj skutki dla rodzica.

Za regresję uznaj utratę wcześniej prawidłowej informacji lub pojawienie się nowego błędu według tych samych kryteriów. Pokaż liczbę spraw pełnych, częściowych i pominiętych oraz zmianę w każdej kategorii. Osobno wykaż korekty samej oceny. Poprawę przypisz programowi wyłącznie wtedy, gdy tę samą sprawę obsłużył lepiej na tych samych danych. Brak dowodu nie pozwala jej zaliczyć.

Właściciel otrzymuje prywatne zestawienie kalendarzy wraz z krótkim raportem i dowodami. Uwzględnij wynik każdego kryterium, istotne różnice, braki dowodów oraz wpływ na rodzica. Dołącz identyfikatory i odciski danych, kodu, sesji oraz wyników wyłącznie w prywatnym raporcie. Archiwalne wyniki i kryteria zachowują swój kontekst. [Historia](history.md)

## Izolowana symulacja DEV

Żądanie odtworzenia DEV od daty lub za ostatnie dni oznacza symulację. Użyj interpretera zainstalowanego wydania DEV, konta właściciela usługi, właściwej konfiguracji DEV i wymaganego przypięcia konta oraz kalendarza. Użyj prywatnej przestrzeni symulacji odrębnej od czynnej bazy. Zachowaj zwykły timer. Import ma dostęp do źródeł i odczytu czynnego stanu, a zapis wyników odbywa się w bazach wirtualnych. Szczegóły konfiguracji są w [skill librus-evaluation](../.agents/skills/librus-evaluation/SKILL.md) i procedurach [operacyjnych](operations.md).

W `preflight` podaj `--last-days` lub `--from`. Pokaż właścicielowi uzyskany zakres, lokalne północe w `Europe/Warsaw`, wyłączny koniec i ewentualny fragment poza bieżącym rokiem szkolnym. Wstaw daty z wyniku do importu. `PY` oznacza zweryfikowany interpreter DEV, `START` i `END` daty z kontroli, a `DATASET` i `RUN` identyfikatory zwrócone przez kolejne polecenia.

```sh
"$PY" -I -m app.cli evaluation preflight --last-days 60 --profiles A,B,C
"$PY" -I -m app.cli evaluation import --from "$START" --until "$END"
"$PY" -I -m app.cli evaluation estimate --dataset "$DATASET" --profiles A,B,C
```

`preflight` wskazuje konfigurację i profile. Uprawnienie do modeli i projekcji sprawdź u dostawcy. Import zamraża własny zbiór wraz z pokryciem, lukami, dostępnymi dowodami decyzji i powiązaniem z referencją, jeśli jest dostępna. Pierwsze uzupełnienie archiwum może czytać Librusa. Gdy archiwum nie zawiera wersji wiadomości i brakuje potwierdzenia jej przeczytania, importer zapisuje lukę i pomija pobranie treści. Referencja obejmuje wąski odczyt zarządzanych wpisów i potwierdzonych zapisów. Baza PROD, ludzkie preferencje, referencja i oceny pozostają poza żądaniem modelu. Ten import ma własny zbiór oraz własną zgodę.

Profile DEV to A z oryginalnym formatem i B z bieżącą kompakcją dla `gpt-6.1-sol/high` oraz C z tą kompakcją i zatwierdzonym tańszym modelem. Można używać `--profiles` albo jawnych `--profile` zgodnie z instrukcją skilla. Zgodność potwierdź dokładnym odciskiem z wyceny. Litera C w dawnym eksperymencie nad kontekstem oznaczała wariant bez indeksu i ma znaczenie wyłącznie w tamtym eksperymencie.

Przejdź do `run` dopiero po zweryfikowaniu zgody na dokładny zakres i koszt na zasadach poniżej. Zachowaj `RUN` i link do prywatnego panelu zwrócony przez polecenie.

```sh
"$PY" -I -m app.cli evaluation run --dataset "$DATASET" --profiles A,B,C
"$PY" -I -m app.cli evaluation status --run "$RUN"
"$PY" -I -m app.cli evaluation report --run "$RUN"
```

`status` i `report` służą do odczytu. `"$PY" -I -m app.cli evaluation resume --run "$RUN"` jest dostępne przy potwierdzonym stanie `interrupted`, z tym samym identyfikatorem i aktualną zgodą. Pojedynczy wykonawca ma wyłączność na serię. Stan `uncertain` wymaga wyjaśnienia skutku wysyłki lub zapisu z dziennika przed jakąkolwiek ponowną próbą. Zachowaj dowody i istniejące identyfikatory.

## Zgody, dane i przerwanie pomiaru

Przed płatnym pomiarem dostarcz właścicielowi kosztorys całego zakresu, także dwóch prób, jeśli odbierasz kalendarz. Rozpisz koszt profili, założenia i niepewność. Potwierdź dostęp do projektu, obsługę schematu, modele, projekcję i zasady przetwarzania danych, faktyczne pokrycie kosztów oraz ograniczenie wydatków wymuszane u dostawcy. Alert budżetowy i lokalny kosztorys nie potwierdzają pokrycia. Zweryfikuj aktualne stawki i zasady liczenia cache u wskazanego dostawcy. [Cennik](https://developers.openai.com/api/docs/pricing/) · [Zasady cache](https://developers.openai.com/api/docs/guides/prompt-caching/)

Zgoda dotyczy dokładnej serii, zbioru, odcisków profili, powiązania kalendarza, doręczonej wyceny i czasu ważności. Chroniony dokument zgody przypina dowody dostępu do projektu, wymuszenia ograniczenia, finansowania, doręczenia kosztorysu i decyzji właściciela. Skróty odnoszą się do zweryfikowanych dowodów. Zmiana zakresu płatnej pracy wymaga nowej wyraźnej zgody. Zatrzymaj nową wysyłkę przy braku zgody, niezgodnym powiązaniu, zmianie danych lub profilu, przekroczeniu limitu wejścia bądź niepewnym skutku wysyłki. Dokończenie prywatnego raportu z istniejących danych pozostaje możliwe w granicach dowodów.

Używaj prywatnych katalogów i chronionych plików. Przy pracy z konfiguracją lub dostępem stosuj zainstalowaną politykę sekretów Home Dev. Po zakończeniu nadzorowanego pomiaru wycofaj wyłącznie jego jednorazową zgodę i transport. Zachowaj dane, dzienniki i oceny poza Git, bez sekretów w poleceniach, potwierdzeniach i logach. Materiały publiczne opieraj na fikcyjnych przykładach. Żaden z opisanych pomiarów nie wymaga resetowania instancji, wdrożenia ani zapisu do rzeczywistego kalendarza.
