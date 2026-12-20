# Etap 10 · Co się wydarzy, o czym decyduję, co mam wiedzieć

Projekt do omówienia. Punktem wyjścia są [zasady rodzica z etapu 9.1](2026-12-17-stage91-parent.md). Przykłady są fikcyjne. Wariant roboczy zakłada jedną agendę, neutralne terminy odpowiedzi i lokalny odbiór.

## Cel i wybór rozwiązania

Rodzic ma móc zamknąć decyzję i nadal rano znaleźć miejsce zbiórki. Potwierdzenie planu przez szkołę i zgoda rodzica mogą przyjść w różnym czasie. W 9.1 spadła liczba poważnych braków treści, ale pozostało 11 poważnych problemów z miejscem prezentacji. Sama obecność poprawnej informacji w odpowiedzi modelu nie wystarcza.

Dzisiaj widok decyzji zbiera propozycje zapisu i grupy ofert. Prosty podział wizualny tej listy byłby tańszy, ale prośba bez daty nadal wymagałaby sztucznej propozycji. Trzy osobne moduły pozwoliłyby działać niezależnie kosztem powielania źródeł i nawigacji. Proponuję jedną agendę i odrębne stany w jej obrębie. Rodzic przechodzi od dowolnego elementu do jednej sprawy, wszystkich jej skutków i dokładnych wersji źródeł.

Jedna wiadomość może opisywać kilka spraw. Kilka wiadomości może zmieniać jedną sprawę. Każda może mieć zero lub wiele terminów, decyzji i informacji. Brak skutku dla rodziny pozostaje pominięciem. Nie tworzymy trzech kart dla każdej wiadomości.

## Jedna sprawa w czasie

```mermaid
flowchart TD
    S["Wiadomość szkoły"] --> A["Warsztaty · jedna sprawa"]
    A --> E["Kalendarz · 18 marca"]
    A --> D["Decyzja · sposób powrotu"]
    A --> N["Dla mnie · zabierz bidon"]
    D --> R["Termin odpowiedzi · 12 marca"]
    D --> H["Wybieram powrót z grupą"]
    H --> K["Potwierdzam przekazanie odpowiedzi"]
    K --> L["Historia decyzji"]
    E --> W["17 marca wieczorem · zbiórka i bidon"]
    N --> W
    U["Zmiana zbiórki"] --> E
    U --> Z["Prywatna aktualizacja po 19:00"]
```

## Tak korzysta z tego rodzic

Szkoła potwierdza warsztaty 18 marca. Prosi o wybór sposobu powrotu do 12 marca do południa. Zbiórka o 8:10, zajęcia od 9:00. Trzeba zabrać podpisany bidon.

```text
AGENDA             Ostatnia synchronizacja 10 marca, 16:00
Najbliższe         12 marca · do 12:00   Termin odpowiedzi
                   18 marca · 08:10      Warsztaty · zajęcia od 09:00
Do decyzji · 1     Jak dziecko wraca z warsztatów?
                   [Z grupą]  [Odbiorę osobiście]    do 12 marca, 12:00
Dla mnie · 1       Weź podpisany bidon.  [Przeczytane]
                   [Zobacz całą sprawę i źródła]
```

Po wyborze „Z grupą” licznik decyzji spada do zera. W szczegółach widać „Wybrano w aplikacji · odpowiedz szkole w Librusie”. Rodzic może oddzielnie oznaczyć „Odpowiedź przekazana”. Do tego czasu obowiązek pozostaje widoczny przy terminie i w skrócie. Aplikacja niczego nie wysyła do szkoły. Gdy wiadomość nie wymaga czynności poza aplikacją, sam wybór zamyka sprawę decyzji.

```text
18 marca · Warsztaty                     [Źródła · 2]
08:25  Zbiórka przy bocznym wejściu · zmiana z 08:10
09:00  Początek zajęć
Przygotuj podpisany bidon
Powrót z grupą · odpowiedź oznaczona jako przekazana
```

17 marca o 19:00 skrót przypomina o przygotowaniu nawet po przeczytaniu pierwszej informacji. W nowszej wiadomości o 19:20 szkoła przesunęła zbiórkę. Pierwsze skuteczne przetworzenie aktualizuje jeden wpis i przekazuje tylko zmianę. Bez ponawiania pytania o powrót. Gdy czas wyjścia z domu jest nieznany, aplikacja pokazuje zbiórkę i tę lukę. Nie wylicza arbitralnego alarmu.

## Granice skutków

| Skutek | Co go uruchamia | Co kończy jego aktywność |
|---|---|---|
| Termin | Potwierdzony plan właściwej klasy lub jawny termin wykonania czynności | Upływ czasu przenosi wpis do historii. Zmiany i odwołania podlegają dotychczasowym zabezpieczeniom. |
| Decyzja | Faktyczny wybór rodzica, także bez daty i bez wpisu | Zapis wyboru, jawne odrzucenie w dozwolonych przypadkach albo koniec możliwości. Milczenie nie oznacza odmowy. |
| Informacja prywatna | Konkretna czynność, warunek, przygotowanie lub istotny niepełny komunikat | Odczyt usuwa znacznik nowości. Treść potrzebna później zostaje w sprawie. Zmiana istotna dla rodzica może oznaczyć ją ponownie jako nową. |

- Kalendarz otrzymuje wyłącznie dozwoloną treść wydarzenia i ewentualny neutralny termin. Bez odpowiedzi, danych wrażliwych, instrukcji prywatnej i pełnej treści źródeł. Termin to istniejące zadanie typu deadline. Po zadeklarowaniu wykonania znika z otwartych zadań w aplikacji. Zapisany wpis kalendarza pozostaje, bez cichego usuwania i obietnicy wyłączenia alarmów Google.
- Samo zaproszenie ani propozycja daty nie tworzą automatycznego wpisu. Przy pewnej dacie planu klasy i braku godzin pokazujemy wydarzenie całodniowe z oznaczeniem „Godziny do ustalenia”. Udział niepotwierdzony pozostaje jawny. Odrzucenie udziału pozostawia plan klasy i historię, wyłącza przypomnienia dotyczące samego udziału. Zmiany chronionych wpisów nadal wymagają zatwierdzenia.
- Pytanie „Jak wraca dziecko?” i „Zastosować zmianę godzin w kalendarzu?” należą do osobnych sekcji „Twoje wybory” i „Zmiany w kalendarzu” w Decyzjach. Licznik sumuje otwarte karty. Jedna oferta z kilkoma terminami to jedna karta. Wybór związany ze starszą propozycją kalendarzową korzysta z istniejącej ścieżki, bez drugiego pytania o to samo.
- Termin wykonania nie zawsze oznacza wybór. „Oddaj kartkę do piątku” tworzy zadanie. „Wybierz termin rozmowy” może dać wyłącznie decyzję. „Przy następnej wizycie weź dokument” trafia raz do prywatnego skrótu. Informacja ogólna bez skutku nie tworzy żadnej karty.
- Dokładny termin zamyka możliwość od wskazanej chwili. Sama data obowiązuje do końca lokalnego dnia. Północ rozliczamy według dotychczasowych reguł. Po terminie pytanie znika z aktywnych, pozostaje „Termin minął · brak wyboru w aplikacji”. Bez jawnego końca naboru nie zgadujemy go z pierwszych zajęć. Jednorazowe minione wydarzenie nie daje możliwości udziału wstecz. Nie zamykamy późniejszych opcji. Ochrony zmian w kalendarzu nie wygasają automatycznie.
- Dla istotnego tematu bez treści tylko „Sprawdź w Librusie” z linkiem do źródła. Powtórki tej samej sprawy dla tej samej osoby w jednym lokalnym miesiącu nie mnożą wpisów. Wyciszenie dotyczy tej sprawy. Błąd pobrania jest stanem technicznym. Nowa pełna wersja wymaga oceny, bez anulowania wcześniejszej decyzji. Bez domysłów o kwocie lub obowiązku.

## Proponowane rozstrzygnięcia sytuacji granicznych

- **Widoczność zmian.** Jeśli aktualna informacja szkoły przeczy chronionemu wpisowi, pokazujemy obie wersje obok siebie, np. „Szkoła 08:25 · w kalendarzu 08:10”. Skrót podaje godzinę ze szkoły i ostrzega o rozbieżności. Odrzucenie korekty zapisu zachowuje tę różnicę. Przy potwierdzonym odwołaniu zamiast przygotowań pokazujemy komunikat o odwołaniu. Nie kasujemy wydarzenia wbrew decyzji właściciela. Sama niedostępność źródła nie oznacza odwołania.
- **Przypomnienie.** Jawny termin wykonania zewnętrznej czynności dotyczącej rodziny otrzymuje jeden neutralny wpis, np. „Termin odpowiedzi”. Bez wpisu dla samego terminu ważności wyboru lokalnego, nieprzyjętego dobrowolnego zaproszenia, niepewnego adresata lub sprawy oznaczonej jako wyłącznie prywatna. Przy nieznanej poufności pozostaje w aplikacji. Kalendarz nie dostaje wariantów ani treści decyzji.
- **Koniec terminu.** Wybór bez oznaczenia wysłania przechodzi do historii jako „Termin minął · brak potwierdzenia przekazania”. Użytkownik może później uzupełnić fakt przekazania z czasem rejestracji. Nie otwiera to naboru ani nie dowodzi odpowiedzi na czas. Bez zapisanego wyboru pokazujemy „Brak wyboru w aplikacji”. Przy obowiązku niezależnym od decyzji zachowujemy historię zadania bez uznawania go za wykonane.
- **Przerwa w synchronizacji.** Po restarcie nadrabiamy przy pierwszym cyklu tylko aktualną treść. Dla przygotowań do znanego wyjścia granicą jest wyjście, a gdy go nie znamy, najwcześniejsza znana zbiórka lub początek. Bez godziny granicą jest koniec lokalnego dnia. Po granicy zapisujemy brak terminowej dostawy i zachowujemy historię. Bieżące korekty lub odwołanie nadal pokazujemy przy sprawie. Jednorazową informację bez terminu pokazujemy przy najbliższym skrócie, dopóki jest aktualna. Nie powtarzamy niezmienionego skrótu przy każdym cyklu.

## Projekt i ograniczenia

Etap 10 to działająca ścieżka lokalna na Macu. Nowy kontrakt testujemy na fikcyjnych, jawnie opisanych wynikach planowania. Obecne operacje create, update, link, review, ignore nie opisują wszystkich skutków. Nie odtwarzamy znaczenia słowami kluczowymi z opisów, uzasadnień ani archiwalnych odpowiedzi. Porównanie zamrożonych instrukcji wymaga później osobnego eksperymentu ze wspólnym rozszerzeniem formatu. Obie instrukcje i oryginalny schemat pozostają bez zmian.

- Jedna baza SQLite, ten sam zapis kalendarza, te same kontrole właściciela, rewizji, odrzuceń i przerwanych operacji. ID nadaje aplikacja. Powiązanie ze sprawą jawne w danych strukturalnych. Przypisanie przez tytuł, zbieżną datę lub samą wiadomość jest niedopuszczalne. Niepewność nie może połączyć dwóch rodzin ani podstawić cudzego wyboru.
- Weryfikuj dokładne wersje źródeł, także po zmianie dostępności. Przyjęcie planu i zapis lokalnych skutków atomowe z postępem przetwarzania. Podgląd, błąd lub nieaktualny plan nie przesuwają wskaźnika. Brak elementu nie odwołuje wcześniejszego. Stary formularz po zmianie opcji zostaje odrzucony. Korekta miejsca nie unieważnia wybranej formy powrotu. Usunięcie wybranej opcji wymaga nowej decyzji z zachowaniem historii.
- Fikcyjne wejścia, wirtualny Calendar i testowy odbiornik bez sieci. Ten sam zegar Europe/Warsaw. Jeden skrót na dzień przy pierwszym skutecznym cyklu od 19:00, tylko gdy ma treść. Spóźniona zmiana dotycząca najbliższego przygotowania przy pierwszym przetworzeniu, także po restarcie. Rano sprawa widoczna przed znanym wyjściem, o ile źródło było już przetworzone. Odbiornik potwierdza przyjęcie, nie odczyt przez rodzica. Prywatne dane poza publicznymi metadanymi kalendarza, adresami, logami i uczeniem preferencji.
- Zachowujemy widok nadchodzących wydarzeń, sprawy bez terminu, historię, stan synchronizacji i podsumowanie ostatnich 24 godzin. Każdy skutek prowadzi do właściwej wersji źródła i czasu pozyskania. Nie ukrywamy braków dowodów. Nie zmieniamy historycznych ocen, aktywnego DEV, PROD ani rzeczywistych kalendarzy. Bez nowych pobrań, płatnych wywołań i wysyłek.

## Odbiór

W Chrome na MacBooku rodzic przechodzi od źródła przez wszystkie trzy skutki, zapisuje wybór, odświeża stronę i sprawdza następny dzień. Weryfikujemy oddzielnie rzeczywistą zawartość wirtualnego kalendarza, aktywne karty, prywatny skrót, historię i potwierdzenie odbiornika. Warunek powodzenia to zgodność wszystkich scenariuszy, brak wycieku, ponownego pytania po niezwiązanej zmianie i podwójnego zapisu po restarcie. Zaliczenie potwierdza działanie aplikacji przy podanych danych strukturalnych. Jakość ekstrakcji modelu, rzeczywiste powiadomienia i wdrożenie wymagają osobnego odbioru.
