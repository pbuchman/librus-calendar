# Dlaczego zmieniamy terminarz i jak weryfikujemy zmianę

12 grudnia 2026 · [Specyfikacja i kryteria](../specs/2026-12-12-agenda-dev-design.md) · [Plan wykonawczy](../plans/2026-12-12-agenda-dev.md)

Ten dokument zachowuje ustalenia techniczne, uzasadnienie wyborów i zakres regresji razem z kodem. Opisuje stan wyjściowy i wymagania. Nie jest raportem z odbioru przyszłego wydania. Przykłady do odtworzenia są syntetyczne. Repozytorium nie wymaga prywatnych materiałów audytora.

## Od objawu do przyczyny

Porównanie dotyczy kodu bazowego `68502dc`. Wersji działającej podczas pierwotnego audytu nie udało się potwierdzić. Rozbieżność w UI jest dowodem zachowania widoku. Sama w sobie nie dowodzi utraty rekordu, awarii harmonogramu ani błędnego zapisu w Google.

| Ustalenie | Co wynika z kodu bazowego | Decyzja i konsekwencja |
|---|---|---|
| F01, U03 | `app/web.py:page` pobiera propozycje bez członków grup i dokłada oferty oraz wybrane opcje do ponownej oceny. `app/source_store.py:get_action` odczytuje działanie i wskazywaną propozycję. Licznik jest obliczany jeszcze inaczej. | Jedna lista rzeczywistych decyzji zasila licznik, karty oraz linki. Sprawdź osobno wiele działań w jednej grupie i rzeczywiście brakującą relację. Podobny tytuł nie identyfikuje sprawy. Przyczyna pierwotnej rozbieżności pozostaje do sprawdzenia. |
| F02 | `AppStore.list_events` wybiera ostatnio modyfikowane wpisy z limitem 100. Sortowanie tych stu po renderowaniu wciąż zgubi bliski, dawno dodany termin. | Uporządkuj cały zbiór przed podziałem. Łącz wpisy z propozycjami, oddziel potwierdzony czas od projektu zmiany. Dokładne `due_at` jest ważniejsze w agendzie niż całodniowa reprezentacja w Google. |
| F03, F08, F10, V09 | `inbox.html` buduje link z `message_id`. `app/agenda.py:_message` może dostarczyć techniczną reprezentację źródła innego typu. `action_sources` zachowuje starsze powiązania, a `agenda_sources` i `agenda_source_versions` dotyczą konkretnej propozycji. | Pokaż właściwy typ materiału i wersję. Unikaj fałszywej pustej wiadomości oraz cytowania nowej treści jako powodu dawnego wyboru. Dla realnego braku tekstu zachowaj uczciwy stan pusty. |
| F04, F09, U01, U05 | Linki z listy źródeł pomijają filtr i przesunięcie. Czas publikacji, pobrania i wykonania są różnymi pojęciami. Po złożeniu kolumn szczegół trafiał za długą listę. | Zachowaj kontekst w bezpiecznych parametrach, etykietuj daty według znaczenia, pokaż wybór i przenieś fokus do treści. |
| F05–F07, V06 | Wartość początkowa mogła zawierać `None`. Walidacja wymagalności nie wykrywa sprzecznych dat. Powrót przez historię nie gwarantuje zachowania pól. | Waliduj przy polach i w transakcji. Chroniony szkic nie może zamienić się w decyzję. Odrzucenie i przywrócenie oryginału mają odrębne skutki. |
| U02, U04, U06, U07 | `page` oblicza kolejny termin ze wskazania zegara. `sync_runs` odnotowuje rzeczywistą próbę. Historyczny sukces, sonda dostępu i pauza zapisu informują o innych rzeczach. | Na początku widoku pokaż pracę rodzica, aktualne wyjątki i wiek danych. Dostęp do diagnostyki pozostaje. Ręczne odświeżenie nie potwierdza uruchomienia timera. |
| V01–V05, V10 | Długi identyfikator wychodzi z panelu. Granica szerokości okna nie uwzględnia minimalnej sumy szerokości kolumn, wysokości panelu i pasków. | Decyduje miejsce w komponencie. Oceniaj widoczność treści, obszar trafienia i dostępność nawigacji przy małej wysokości, nie tylko brak poziomego paska. |
| V07, V08 | Słaby obrys i wybór sygnalizowany wyłącznie kolorem znikają w niektórych paletach. | Mierz kontrast w rzeczywiście wyrenderowanych stanach. Użyj też semantyki bieżącej pozycji, widocznego oznaczenia i drogi pomijającej nawigację. |

## Dlaczego historia potrzebuje osobnych faktów

`_mirror_message_source` oraz `_ingest_sources` odświeżają `fetched_at`. `commit_processed_sources` zastępuje stan obsłużonej wersji. `record_result` zapisuje ostatni obraz wydarzenia. Żaden z tych pojedynczych czasów nie wystarcza do odpowiedzi, ile wiadomości przetworzono przez ostatnią dobę i co z nich wynikło.

1. Zapisuj powiązanie z próbą przy obserwacji, obsłużeniu dokładnej wersji, rzeczywistej decyzji i potwierdzonym skutku. Używaj tej samej transakcji co dany fakt. Wycofana transakcja ma wycofać także wpis w historii.
2. Oddziel historię od uprawnień. Historia nie uczestniczy w wejściu planera, jego skrócie, doborze przykładów ani w kontroli zgody na zapis. Nie dodawaj wywołań modelu. Ręczna decyzja poza próbą ma własny czas, bez przypisywania jej do najbliższego uruchomienia.
3. Po niepewnym zapisie licz efekt dopiero po potwierdzeniu przez dziennik. Unikalność wyniku zależy od operacji, nie od liczby wywołań. Osobno pokaż zewnętrzną zmianę tylko przy dostępnym dowodzie. Metadane historii nie przedłużają życia wiadomości.
4. Odświeżenie statusu w trakcie edycji nie może przeładować dokumentu. Obecna polityka `script-src 'none'` wyklucza zwykłe dołożenie skryptu. Plan dopuszcza na stronach aplikacji wyłącznie jeden wskazany plik z kontrolą integralności. Nie dodawaj obcych źródeł ani skryptów osadzonych w danych. Podstawowe odczyty i decyzje pozostają po stronie serwera.

## Dlaczego oddzielamy dokumentację od surowego audytu

Kontrola `scripts/check_public_tree.py --working-tree --all-history --check-commit-identity` zgłosiła na gałęzi materiałów roboczych 23 nieobsługiwane pliki JPG oraz niezgodność tożsamości jednego commita. Każdy JPG wystąpił w indeksie i katalogu roboczym. 47 zgłoszeń nie oznacza 47 różnych plików. To klasyfikacja skanera, a nie stwierdzenie ujawnienia danych.

- `Scanner.all_history` przechodzi po wszystkich lokalnych referencjach. Usunięcie zrzutów w późniejszym commicie zachowuje je w historii. Drugi worktree korzysta z tych samych referencji. Zmiana autora następnego commita również nie naprawi poprzedniego.
- Osobny pełny klon z zaufanego zdalnego repozytorium, bez obiektów ani referencji lokalnego audytu, pozwala zachować oryginały prywatnie i przeskanować cały zakres publikacji. Kontrola bazowej wersji w niezależnym klonie przeszła przy 89 commitach i 905 wersjach plików. Nie wyłączaj skanera ani nie dodawaj wyjątków.
- Przenieś wyłącznie ten dokument, powiązaną specyfikację i plan jako **jeden commit dokumentacyjny** na początku gałęzi dostawy. Utrzymaj ten commit w historii PR i po merge. Nie kopiuj katalogu audytu, lokalnych instrukcji sesji, ścieżek użytkownika, stanu koordynacji i dowodów z działającej instalacji. Dla kolejnych commitów sprawdź autora i committera według `PROJECT_COMMIT_EMAIL`. Sama zmiana konta GitHub nie ustawia tych pól.

## Dlaczego wdrażamy przed merge

[Standardowe wydania](../../setup.md) sprawdzają, czy źródło należy do `origin/main`. Wyłączenie tej kontroli oznaczałoby zmianę zasad wdrażania innej instalacji. Użyj [odrębnej instalacji DEV](../../direct-integrations.md#separate-linux-installation), zachowując istniejący stan, powiązania i izolację. Zbuduj pakiet ze sprawdzonego HEAD gałęzi PR. Porównaj manifest i zasoby działającego procesu z tym HEAD. Raport z przeglądarki dołącz do dowodów tej samej rewizji. Po zmianie kodu ponów review, CI, wdrożenie i odbiór. Sam merge do głównej gałęzi nie wdraża produkcji.

## Zakres powtórki audytu

Numery odpowiadają 48 pierwotnym próbom. Wykonaj każdą osobno. Zachowaj krótkie wyniki i dowody według specyfikacji. Zestaw opisuje działania, dlatego można go stosować także po zmianie adresów, nazw i układu.

| Numery | Co sprawdzić w kolejności |
|---|---|
| 01–04 | 01 Powrót do agendy i liczniki. 02 Menu w poziomie oraz aktywna pozycja. 03 Przewijanie i trafienia przy długiej etykiecie. 04 Ostatnia próba, pełny sukces, czas trwania, sonda i pauza. |
| 05–08 | 05 Granica planowanej godziny bez uruchomienia. 06 Rozwijanie etapów diagnostyki także klawiaturą. 07 Wszystkie pola na wąskim ekranie. 08 Lista wiadomości, długie i krótkie tytuły, wybór i powrót. |
| 09–12 | 09 Treść, brak tekstu i załącznik. 10 Zgodność rezultatów analizy. 11 Długi polski tekst, obrót i przejście do decyzji. 12 Stan każdego typu źródła oraz odzyskany dostęp. |
| 13–16 | 13 Cztery filtry i komplet. 14 Kolejna strona i powrót. 15 Otwieranie 52 fikcyjnych materiałów. 16 Zachowanie filtra, wiersza, historii i pozycji. |
| 17–20 | 17 Porządek i podpisy dat. 18 Wieloźródłowe działania w obie strony. 19 Relacja statusu do rzeczywistej decyzji. 20 Kolejność na przełomie roku po odświeżeniu. |
| 21–24 | 21 Sześć przejść z wydarzeń do treści. 22 Liczba kart, linków i grup. 23 Powtarzalne tytuły i puste cytaty. 24 Polskie znaki, wymagane pola i granica 300 znaków. |
| 25–28 | 25 Odwrócony zakres, puste lub nieprawidłowe dane. 26 Godzina, strefa, przełom roku, zmiana czasu. 27 Cel kliknięcia i tryb całodniowy. 28 Szkic, cofnięcie zmian i odświeżenie. |
| 29–32 | 29 Pusty podgląd bez skutków. 30 Następny krok dla rodzica. 31 Stan połączenia, cel i pauza. 32 Treść bez przewijania i położenie wznowienia. |
| 33–37 | 33 Klawiatura i obrys. 34 Kontrast i wymuszone kolory. 35 Powiększenie 200%. 36 Wolna i przerwana nawigacja, ponowienie. 37 Konsola i zasoby. |
| 38–43 | W izolacji: 38 Żądanie synchronizacji i ponowienie. 39 Pauza i wznowienie. 40 Decyzje zwykłe, odwołanie, podwójne wysłanie. 41 Grupy i zmiana rewizji. 42 Integracja Google z atrapą, odmowa i anulowanie. 43 Cykl zmian przez decyzje i atrapę wykonawcy. Bez nowego CRUD i bez rzeczywistych operacji zewnętrznych. |
| 44–48 | 44 Warianty podglądu, graniczna godzina i kolejka wielostronicowa. 45 Trwająca praca, awarie, niepewny wynik, przepełnienie wejścia i puste listy. 46 Zachowanie faktycznie dostępnych kontrolek. 47 Regresja API odczytu na fikcyjnej bazie. 48 Zapisz wykorzystaną przeglądarkę i granice emulacji. Inne silniki, urządzenia fizyczne oraz czytnik ekranu poza zakresem. |

Wyniki 01–48 nie zastępują macierzy F01–F10, V01–V10, U01–U07 i A1–A5. Jedna próba może dostarczyć dowodów dla kilku kryteriów.
