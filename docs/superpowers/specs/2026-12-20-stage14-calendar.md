# Etap 14 · decyzje lokalne i kalendarz rodzica

[Plan wykonawczy](../plans/2026-12-20-stage14-calendar.md) · punkt wyjścia `5abafdd`

**Pytanie odbiorowe.** Czy rodzic, który otwiera wyłącznie kalendarz, w obu niezależnych odtworzeniach wie, kiedy dziecko ma być na miejscu, kiedy wróci, co przygotować i do kiedy odpowiedzieć? Zasada przewodnia pozostaje ta sama. W kalendarzu może być za dużo, ale nie za mało. Dodatkowe przydatne przypomnienie ma pierwszeństwo przed ryzykiem przeoczenia. Identyczny obowiązek ma jeden wpis.

## Uzgodnione zachowania

| Nr | Co powinien zobaczyć rodzic |
|---|---|
| 1 | Jeden blok od pierwszej wymaganej obecności do powrotu. Przyjście, odjazd, rozpoczęcie i powrót pozostają odrębnymi godzinami w opisie. Doprecyzowanie zmienia ten sam wpis i zachowuje zgodny koniec. |
| 2 | Gdy wiadomość określa następujące po sobie odcinki, koniec można wyliczyć od początku właściwej czynności. Bez zaokrąglania. Opis zaznacza szacunek. Brak danych pozwala zająć 60 minut z oznaczeniem technicznego końca. Jednoznaczna korekta zastępuje wcześniejszy koniec. |
| 3 | Wcześniejsza prośba o zgłoszenie oraz późniejszy zwrot kartki mogą współistnieć. Wyłącznie jednoznaczne zastąpienie lub odwołanie zmienia wcześniejszy obowiązek. Dla fizycznego formularza wystarcza przypomnienie o zwrocie. |
| 4 | Termin z godziną jest całodniowy w dniu granicznym. Tytuł zawiera dokładną godzinę jeden raz. Dopisanie wymaganych danych do tej samej sprawy zachowuje termin. |
| 5 | Przy zadaniu wymagającym wcześniejszego działania i oddalonym terminie widać przypomnienie po pierwszym przetworzeniu oraz wpis w dniu granicznym. Jeśli to jeden dzień, wystarcza jeden wpis. Samo przygotowanie na konkretny dzień ma wpis na ten dzień i alarm wieczorem wcześniej. |
| 6 | Dla nadal aktualnej prośby bez daty wpis przypada na dzień pierwszego przetworzenia w Warszawie. To dzień przypomnienia. Wyrażenia względne, np. „jutro”, liczymy nadal od publikacji. Nie przenoś przeterminowanych obowiązków na dziś. |
| 7 | W odtworzeniu wystarcza poprawny wpis wraz z wymaganymi przygotowaniami. Zmiana tytułu względem starej akceptacji nie pogarsza oceny. Nie tworzymy sztucznego potwierdzenia rodzica. |
| 8 | „Nie” dotyczy jednej propozycji. Pozostałe działania z tej wiadomości pozostają niezależne. Odtworzenie nie odgaduje, które nowe działanie odpowiada dawnej wyciszonej karcie. |
| 9 | Standardowo alarm całodniowy przypada o 18.00 poprzedniego dnia. Gdy pora już minęła, zaplanuj możliwie szybkie powiadomienie z ciszą nocną. Pokaż, kiedy jest to niewykonalne przed upływem terminu. Po odbiorze etapu 14 cisza trwa od 23:10 włącznie do 06:00 wyłącznie czasu polskiego. Liczy się pora alarmu po doliczeniu pięciu minut i zaokrągleniu w górę. Po rozpoczęciu dnia dla spóźnionych przypomnień powstaje jeden krótki, prywatny wpis z alarmem na synchronizację, bez blokowania czasu. |

## Jednorazowe decyzje

Aplikacja zapisuje wybór, wersję sprawy i skutek w istniejącym SQLite. Model nie otrzymuje historii, flag, uzasadnień, przykładów ani podpowiedzi o preferencjach, również przez skróconą agendę. Aktualny, dozwolony stan kalendarza i fakty szkolne nadal służą aktualizacjom. Ochrona zmian ręcznych, godzin, odrzuceń i uprawnień jest lokalna. Powtórzenie nie otwiera propozycji. Nowe, istotne i dostępne potwierdzenie może dać nową rewizję zgodnie z dotychczasową wąską regułą. Nigdy nie dziedziczy zgody.

W kolejce „Do decyzji” widać tylko nierozstrzygnięte przyszłe propozycje. Dziś wpis godzinowy znika o początku, całodniowy z określoną godziną graniczną o tej godzinie, pozostały całodniowy po zakończeniu dnia. Przeszłe i bez daty nie wymagają kliknięcia. Wygaśnięcie nie oznacza odrzucenia. Historia i diagnostyka pozostają dostępne osobno. Po „Tak” aplikacja raz kolejkuje właściwy zapis, po „Nie” zamyka sprawę bez zmiany kalendarza. Wybór terminu z istniejącej grupy pozostaje atomowy. Jawne potwierdzenie anulowania pozostaje oddzielne. Pewne wpisy nadal powstają automatycznie. Prośba szkoły o odpowiedź nie staje się automatycznie decyzją w panelu. Żadne kliknięcie nie wysyła wiadomości do szkoły.

## Co zachowujemy

- Konkretne polskie tytuły z ikonami, oznaczenie warunku w tytule, [Planowane], [Opcjonalne], [Do sprawdzenia], [ODWOŁANE]. Wybór jednego terminu to jedno przypomnienie z listą. Odwołanie zachowuje wpis, wyłącza alarmy. Sprzeczne godziny tej samej czynności wymagają wcześniejszej godziny i obu wartości w opisie. Różne czynności nie stanowią sprzeczności.
- Brak danych osobowych, zdrowotnych i indywidualnych uwag w publicznych polach, także w alarmach. Teksty wiadomości, ogłoszeń i terminarza, bez załączników, OCR, otwierania linków i bez uczenia na decyzjach.
- Jeden model `gpt-6.1-sol/high`, jedno zadanie na spójną zmianę, dotychczasowy limit wejścia 320 000 bajtów, jedna baza na instancję, jeden mechanizm zapisu. Brak cichego obcinania, drugiego modelu, wyjątków według treści, klasy, daty czy identyfikatora. Testy programistyczne na fikcyjnych danych.
- Mac prowadzi pomiar. Zatwierdzony klient DEV obsługuje wywołania. Dwie nowe bazy od zera, identyczny zamrożony zbiór, zegar, model, instrukcja i format B. Wszystkie realne materiały, raporty i konfiguracja pozostają prywatne poza Git. Bez Dota, nowych pobrań, resetu instancji, wdrożenia i zapisów w prawdziwym kalendarzu.

## Kryterium końca

Wynikiem są kalendarze A i B obok zamrożonego PROD oraz porównanie do etapu 13. Każda ocena ma wynikać z tego, co zapisano i co było wiadomo w danej chwili. Zachowujemy osobno dawne oceny. Zmiany reguł oceny trzeba oddzielić od poprawy oprogramowania. Niepowodzenie jednej historii pozostaje widoczne. Testy jednostkowe ani sama liczba wydarzeń nie wystarczają do odbioru. Progi i sposób oceny znajdują się w planie.
