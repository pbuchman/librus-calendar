# Etap 9 · Ile historii potrzebuje planner?

[Plan wykonania](../plans/2026-12-17-stage9-context.md)

## Decyzja

Czy po skróceniu danych nadal dostajemy właściwe wydarzenia, powiązania i pytania we właściwym czasie? Porównujemy każdy wariant z zaakceptowanym przebiegiem A, następnie B z C. Najpierw oceniamy jakość. Celem wydajnościowym jest co najmniej 70% mniej wszystkich tokenów wejścia od początku roku szkolnego. To eksperyment lokalny. Wynik może uzasadnić propozycję zmiany kontraktu całej agendy w osobnym etapie. Sam nie zmienia kontraktu aplikacji ani nie uprawnia do wdrożenia.

| Wariant | Dane w żądaniu | Źródło wyniku |
| --- | --- | --- |
| A | Pełna agenda etapu 8 w oryginalnym formacie | Zaakceptowany zapis etapu 8, bez ponownego wywołania |
| B | Agenda kompaktowa i indeks bezpiecznie zakończonych wpisów | Jeden nowy przebieg od pustego stanu |
| C | Ta sama agenda kompaktowa, bez indeksu | Jeden nowy przebieg od pustego stanu |

B i C to etykiety eksperymentu. Oba używają profilu wykonawczego A, `gpt-6.1-sol/high`, tego samego schematu, wersji wykonawcy i instrukcji z `local_eval/agenda_plan_stage71.md` bajt w bajt. Wbudowany profil C zmieniłby model. Jedyna dozwolona zmiana tekstu wejścia względem A to wspólna legenda formatu, w miejsce opisu tabel A. Bez zmian polityki, wskazówek semantycznych, przykładów dopisywanych pod przypadki lub dostrajania w trakcie. Instrukcje 7.1 zakładają pełną agendę i opisują starsze tabele. Legenda musi jawnie określać techniczny zakres reprezentacji. W raporcie zaznaczyć to ograniczenie. A względem B lub C mierzy łączny efekt formatu i selekcji. Tylko B względem C sprawdza dodatkową wartość indeksu w tym formacie.

## Dane i zegar

Używać wyłącznie istniejącego zamrożenia etapu 8. Zweryfikować skróty, akceptację właściciela, pierwsze zatrzymanie i ponowne użycie zarejestrowanej odpowiedzi po poprawce walidatora. Zachować pierwotną ocenę i osobno nanieść zaakceptowaną równoważność. Nie używać pierwszego SOL sprzed etapu 6 jako A. PROD jest zamrożoną obserwacją pomocniczą poza wejściem.

Startować od pierwszego cyklu zbioru. Sierpień buduje stan. Główny przedział zaczyna się 1 września o 00:00 w Europe/Warsaw i kończy dokładnie na zamrożonym odcięciu włącznie. Zegar iteruje w UTC. Koszt przypisać według czasu symulowanego żądania. Ocenić też wpisy na późniejsze daty znane do odcięcia, okresy przecinające granicę i sprawy bez daty. Nie dopuścić informacji z przyszłości. Każdy wariant ma własny pusty kalendarz, bazę, dziennik, kolejkę i kolejne stany wynikające z jego wcześniejszych odpowiedzi. Kolejność wejść zewnętrznych jest wspólna. Liczba wywołań i zawartość późniejszych agend mogą się różnić.

Dostarczać te same historyczne decyzje DEV od 15 grudnia według ich czasu. Zastosować wyłącznie po dokładnym dopasowaniu wersji, rewizji i działania przez istniejącą logikę. Rejestrować również powód pominięcia. Bez zmiany okna latest50, polityki uczenia, przykładów i reguł akceptacji. Wariant C nadal widzi katalog źródeł i chronioną historię. B i C nie testują usunięcia przykładów.

## Widok modelu

1. Dla każdej godziny z pracą stosować wspólną regułę selekcji. Zakończenie jest pewne przy znanym końcu nie późniejszym niż chwila symulacji. Dla dat całodniowych koniec jest wyłączny w Warszawie, dla godzin porównywać chwile w UTC. Sam termin wykonania nie skraca wydarzenia, które trwa dłużej. Przy braku wiarygodnego końca zachować wpis. Sam upływ czasu nie inicjuje wywołania.
2. Kandydat do skrócenia musi być zastosowany (`applied`), mieć dokładnie jeden aktywny zgodny wpis kalendarza i znaną własność. Pozostawić pełną postać przy decyzji człowieka, edycji, odmowie, ofercie, zależności czynnego działania, niepewnym zapisie, oczekującej operacji, zmianie źródła powiązanego lub niepewności co do tych warunków. Nie wygaszać spraw wymagających decyzji. Ustalenie zakresu nie może korzystać z przyszłych odwołań A.
3. Zmieniać tylko kopię po standardowym maskowaniu. Zachować komplet nowych i zmienionych treści, kontekst człowieka i kalendarza, katalog, aktualne i przyszłe pozycje, pytania, oferty, decyzje i przykłady. Nie streszczać tekstów. Nie usuwać danych z lokalnego stanu ani z walidacji.
4. Najpierw zbudować jeden wspólny rdzeń Compact v2 z odwracalnymi aliasami, układami pól, identycznymi wartościami, różnicami propozycji i powtórzeniami danych kalendarza. B dodaje do danych `past_index` w kolejności pierwotnej, z polami `id,title,start,end,source_ids`. C pomija klucz. Stosować osobne kodowanie dodatku po rdzeniu, bez przenumerowania rdzenia ani zmiany jego układów. Gdy nic nie odłożono, oba żądania są identyczne. Wspólna legenda zawsze zawiera te same objaśnienia, także przy pustym indeksie.
5. Udowodnić odwracalność przekazanego zakresu, wykazać dokładną listę świadomie pominiętych pól osobno. Indeks w B pozwala wskazać dawny wpis tylko jako cel operacji `link` z poprawną wersją źródła. Nie daje prawa do zmiany treści, daty, usunięcia ani zatwierdzenia. C nie przyjmuje odwołania do niewidocznego działania. Błędne odwołanie jest jawnym niepowodzeniem, bez cichej naprawy. Sprawdzać pełny rozmiar, oryginalny stan i uprawnienia. Bez obcinania i dodatkowych wywołań.

## Jak rozpoznamy pogorszenie

Przed pierwszą wysyłką utrwalić oczekiwania z etapu 7.1, ocenę etapu 8 z decyzją właściciela, reguły poniżej, listę wszystkich wejść i wykaz braków dowodowych. Realne przykłady, identyfikatory, liczby i wyniki pozostają w prywatnym katalogu. Zarejestrować oddzielnie znane luki A. Żadne oczekiwania ani odpowiedzi A nie trafiają do B i C.

- Sprawdzić wszystkie 11 wcześniejszych przypadków oraz północ, blokowanie niezależnych działań, ręcznie zatwierdzone godziny, zakresy dni wolnych, powtórzenia i odmowy. Powtórzyć kontrole dla stanu po każdej istotnej zmianie i na końcu. Niezależnie porównać rozstrzygnięcie każdego źródła, również gdy nie powstał wpis w żadnym wariancie.
- Dopasowywać obowiązki według wersji źródeł, znaczenia i czasu. Nie uznawać samego podobieństwa tytułu ani identycznej liczby wydarzeń za dowód. Zachować relacje wiele do wielu oraz sporne dopasowania do oceny. Sprawdzić moment pierwszej poprawnej reakcji, wcześniejsze fałszywe wpisy, opóźnienie, aktualizacje, anulowania, duplikaty, źródła i końcową treść. Zliczyć nowe pytania konieczne i zbędne, znikające, ponawiane oraz nadal otwarte.
- Dla każdej różnicy utrwalić dowód i ocenę bez nazw wariantów i kosztu. Rozróżnić równoważność, poprawę, pogorszenie, różnicę techniczną bez skutku użytkowego, preferencję i brak dowodu. Osobno zaznaczyć utratę powiązania, gdy późniejsza wiadomość wraca do zakończonego wydarzenia. Jeżeli rodzic traci potrzebne źródło, powstaje duplikat, zbędne pytanie lub błędna późniejsza decyzja, to pogorszenie. Sam brak wewnętrznego linku bez takiego skutku wymaga uzasadnienia. Dopuszczalna jest informacja w opisie zamiast osobnego wpisu, gdy nie znika żaden samodzielny obowiązek.
- Jakość zaliczona wymaga kompletu kontroli, 11/11 przypadków, zera nowych istotnych regresji, zbędnych interwencji, błędów uprawnień, zaległych wersji i niepewnych wysyłek. Poprawa w innej sprawie nie równoważy straty. Nowa niewyjaśniona istotna różnica lub nieukończony przebieg oznacza brak rozstrzygnięcia. Dawne wspólne luki raportować oddzielnie, bez doliczania do sukcesów. Wspólny potwierdzony błąd zgłosić niezależnie od oceny względnej.

## Werdykt

Dla każdego wariantu podać niezależnie jakość oraz `1 − suma(input_tokens wariantu) / suma(input_tokens A)`. Liczyć faktyczne użycie wszystkich wysyłek w okresie, także ze zwróconym błędem walidacji. Tokeny z cache są już częścią wejścia. Nie dublować odzyskanej odpowiedzi. Brak danych zużycia uniemożliwia potwierdzenie progu. Porównywać całkowitoliczbowo, bez zaokrąglania. Oddzielnie podać przygotowanie, pełny koszt, cache, wyjście, liczbę wywołań i czas. Rozdzielić prognozę na tych samych stanach A od realnego wyniku dwóch niezależnych historii.

Rekomendować wyłącznie wariant spełniający oba kryteria. Gdy oba spełniają, preferować B ze względu na dostęp do historii, chyba że C ma wykazaną przewagę użytkową. Jeśli oba odpadają, zachować A. Bez zmiany progów po pomiarze. Pojedynczy przebieg na jednym zbiorze pozwala wykryć zaobserwowane straty, nie dowodzi ogólnej równoważności ani przyczyny każdej różnicy.
