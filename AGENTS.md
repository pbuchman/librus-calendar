# Librus Calendar — instrukcje dla agentów

## Zanim zaczniesz

1. Przeczytaj [mapę projektu](docs/README.md). Gdy zadanie może wpłynąć na zachowanie aplikacji, przeczytaj [zasady produktu](docs/product.md).
2. Z mapy wybierz rozdziały dla obszaru pracy. Sprawdź dotyczące go [obowiązujące decyzje](docs/decisions.md), kod i testy. Do pracy nad kodem stosuj [procedurę rozwoju](docs/development.md).
3. Ustal oczekiwany efekt dla rodzica lub operatora, stan aktualny, kryteria odbioru, testy i dokumenty do zmiany. Sprawdź zakres upoważnienia w zleceniu. Plan historyczny, wcześniejszy eksperyment ani przykład w dokumentacji nie zlecają pracy.
4. Najnowsza jednoznaczna decyzja właściciela określa wymaganie. Jeśli kod działa inaczej, opisz rozbieżność i jej dowód. Otwarte kwestie wpływające na wynik zbierz w jednej rundzie pytań. Nie przywracaj wycofanej funkcji na podstawie starego opisu.

W Codex przy pierwszym zleceniu w nowym czacie użyj `set_thread_title`. Polski tytuł ma format `[Librus] Kontekst • Temat` i do 65 znaków. Zachowuj tytuły nadane ręcznie.

## Zmiana widoku

Przed edycją panelu lub lokalnej ewaluacji przeczytaj [przewodnik Material 3 Expressive](docs/material.md). Znajdź właściciela w rejestrze, użyj wspólnych makr i uruchom testy spójności. Zachowaj cztery sekcje panelu, wyróżnienie jednej najpilniejszej sprawy i osobną nawigację lokalnego podglądu. Porównaj wygląd i działanie na tych samych fikcyjnych danych. Prototyp bez trasy wykonaj zgodnie z sekcją „Przykład bez trasy”.

## Obowiązek aktualizacji dokumentacji

**Zadanie pozostaje otwarte, dopóki dokumentacja nie odpowiada wprowadzonej zmianie.** Uzupełniaj ją razem z kodem, również przy poprawkach po review. Ta zasada dotyczy także uzgodnionych trwałych zmian procesu i wymagań bez zmiany kodu.

| Zakres zmiany | Sprawdź i popraw wszędzie, gdzie zmienia się treść |
| --- | --- |
| Zachowanie aplikacji widoczne dla rodzica, ekran, decyzja | [Produkt](docs/product.md), [scenariusze testowe i demo](docs/testing.md) |
| Prompt, model, interpretacja | Produkt, [architektura](docs/architecture.md), [kontrakty](docs/contracts.md), [ewaluacja](docs/evaluation.md) |
| Źródła, SQLite, synchronizacja, API, Calendar | Architektura, kontrakty i testy, przy zmianie efektu również produkt |
| Dane i kryteria porównawcze | Ewaluacja i instrukcja właściwej symulacji |
| Zależności, narzędzia, CI, sposób pracy | [Development](docs/development.md), testy, w razie zmiany zasad także ten plik |
| Konfiguracja, wdrożenia, monitoring, incydenty | [Eksploatacja](docs/operations.md) i właściwy skill |
| Zasady pracy agentów | Ten plik i procedura rozwoju |
| Istotny wybór przekrojowy | [Decyzje](docs/decisions.md) oraz rozdział opisujący skutek |

- Zapisuj trwałe ustalenia w odpowiednim rozdziale. Przy zmianie decyzji zachowaj powód i wskaż, co zastępuje. Odróżnij wymaganie, implementację, propozycję i potwierdzony wynik. Usuń nieaktualne instrukcje i przykłady. Z pozostałych miejsc odsyłaj do jednego opisu.
- Zlecając pracę, przydziel odpowiedzialność za testy i wpływ na dokumentację. Agent prowadzący integruje wynik i sprawdza jego spójność. Przy istotnych zmianach inny agent przegląda rzeczywisty diff, także po poprawkach.
- Przed zakończeniem przejrzyj cały diff, sprawdź komendy i przykłady bez nieuprawnionych skutków, uruchom [kontrolę dokumentacji](docs/development.md#kontrola-dokumentacji) i właściwe testy. W PR i raporcie wymień zmienione rozdziały lub podaj konkretną przyczynę braku wpływu. Wskaż zweryfikowany wynik i pozostałe luki.

## Ograniczenia implementacji

- Czytaj tekst wiadomości, ogłoszeń i terminarza. Bez treści załączników, obrazów, PDF, OCR i otwierania odnośników. Zastępstwa są informacyjne. Zachowaj jedną agendę w istniejącym SQLite, jeden proces zapisu, dotychczasowe powiązanie Calendar, godzinowy timer aplikacji i Netdata. Nie dodawaj godzinowych automatyzacji odbiorowych Codex.
- Jedno zadanie bez narzędzi na spójną zmianę. Pełne nowe i zmienione teksty, potrzebny kontekst Calendar, zwarty katalog, bieżące fakty szkolne oraz otwarte oferty. Decyzje i historia pozostają lokalne. Mierz całe ograniczone wejście przed wysłaniem. Przepełnienie ma być widoczne. Bez cichego obcinania, własnej paginacji, słownikowych reguł semantycznych, drugiego modelu kontrolnego, certyfikatów, grafów, baz wektorowych, zapytań na kandydata i dynamicznych macierzy prób.
- Kod nadaje stabilne ID, sprawdza plan i zapisuje lokalne skutki atomowo z dokładnymi, jawnie obsłużonymi wersjami. Zmiana retencji lub usunięcie to nowa wersja także przy niezmienionym skrócie. Podgląd, błąd i nieaktualne wejście nie przesuwają rejestru. Sam katalog ani tekst kontekstowy nie wystarczą do automatycznego utworzenia. Nie analizuj ponownie pominiętej historii.
- Zachowaj identyfikatory, własność, godziny, ręczne edycje, odrzucenia, wybory grup, dziennik i ostatnią wiążącą decyzję. Nowe potwierdzenie wcześniej niepewnej pojedynczej wycieczki może dać wyłącznie nową rewizję do oceny na warunkach [produktu](docs/product.md). Nie resetuj bazy. Sprawa do ręcznej decyzji blokuje tylko zależne działania. Wybór w grupie jest atomowy.
- Zweryfikuj stan Calendar przed zapisem. Istotna zmiana wpisu pod kontrolą rodzica i operacja usunięcia wymagają zgody. Jawne odwołanie przez szkołę może oznaczyć istniejący wpis i wyciszyć alarmy zgodnie z kontraktem aktualizacji. Brak danych nigdy nie uprawnia do usunięcia. Przed ponowieniem niepewnego zapisu rozlicz go przez odczyt. Podgląd nie zmienia czynnych decyzji, kolejki ani Calendar.
- Edycje zewnętrzne, decyzje i zmiany polityki lub planera unieważniają użycie nieaktualnego planu. Własny udany zapis aktualizuje stan odniesienia treści i uprawnień. Samo kliknięcie, data lub czas pobrania nie wymuszają wywołania modelu. Przy braku zmian nadal rozlicz operacje i sprawdź stan usługi.

## Modele i dowody

Deleguj implementację z jawnym zakresem i kryteriami. Sprawdź katalog hosta. W Codex wybieraj najnowszy dostępny Sol, w Claude Code Sonnet (`model: sonnet`), oba na `high`. Używaj `xhigh` tylko przy wykazanej trudności w ograniczonym zadaniu. Astra, Opus (`model: opus`), `max` i `ultra` wymagają późniejszego wyraźnego zlecenia. Zgłoś niedostępność modelu lub poziomu. Model aplikacji na obu hostach pozostaje jawnie ustawiony na `gpt-6.1-sol/high`.

Przed zmianą po nieudanej próbie pokaż prywatnie konkretny błędny przypadek wejścia i wyniku oraz wąską przyczynę. Używaj kilku istotnych scenariuszy odbioru. Każde [lokalne porównanie historyczne](docs/evaluation.md) zaczynaj od `python -m local_eval verify`. Zachowaj ten sam zamrożony zbiór, odcięcie i odizolowaną referencję PROD. Ponowne pobranie wymaga osobnego zlecenia. Oddziel braki dowodów od wyników.

## Prywatność i dostawa

Repozytorium jest publiczne. Tylko fikcyjne przykłady. Dane szkolne, rozmowy, prywatne wyniki, poświadczenia i identyfikatory instalacji pozostaw poza Git. Przed pracą z konfiguracją, sekretami lub wdrożeniem przeczytaj zainstalowaną politykę sekretów Home Dev. Nowe koszty, zmiany dostępu i zabezpieczeń oraz czynności destrukcyjne pozostają poza zwykłym zakresem.

- Wyraźne polecenie wdrożenia, także przy naprawie, obejmuje review, PR, zielone CI, merge, aktywację i weryfikację. Nie pytaj ponownie o zwykłe kroki, poprawki i bezpieczne ponowienia w tym zakresie. Sam merge nie zleca wdrożenia.
- DEV oznacza tylko DEV. PROD oznacza tylko PROD, bez warunku wcześniejszego DEV. Dla obu środowisk użyj tego samego sprawdzonego SHA. Najpierw potwierdź DEV. Błąd zatrzymuje promocję.
- Stosuj [procedurę wdrożenia](.agents/skills/librus-deployment/SKILL.md). Dla każdego celu oddzielnie sprawdź bieżący rejestr operacji. Preferuj obsługiwaną ścieżkę bez podnoszenia uprawnień. Wpis tylko do weryfikacji służy wyłącznie do odczytu. Gdy rejestr nie obsługuje wdrożenia, przed zgłoszeniem blokady sprawdź istniejący upoważniony skrypt. PROD obsługuje operator bez sudo. Na DEV sprawdzaj wyłącznie upoważnienie właściwego pomocnika.
- Zachowaj rozdzielne konta, kalendarze i stan. Poczekaj na aktywny zapis. Rozlicz niepewne skutki przed ponowieniem. Raportuj potwierdzone SHA, stan i blokady osobno dla każdego celu.
