# Architektura, zabezpieczenia i prywatność

[English](architecture.md) · [README](../README.pl.md) · [Konfiguracja](setup.pl.md)

System pobiera listy i treść wiadomości bezpośrednio z Librus Synergia przez HTTPS. Nie przetwarza powiadomień Gmail. Lokalna baza SQLite rozdziela wykrywanie, pobieranie całych wiadomości, analizę AI, propozycje działań, trwałe operacje, zweryfikowane kopie wydarzeń i historię stanu technicznego.

`app/librus_client.py` obsługuje logowanie i pobieranie treści, a `app/sync.py` koordynuje proces z blokadą. W kandydacie planer przyjmuje jedno wejście strukturalne. Adapter Responses nie ma narzędzi ani prawa zapisu. Osobny adapter Google Calendar REST czyta i zapisuje wyłącznie powiązany kalendarz. `app/core.py` kontroluje zapis i dziennik operacji. Panel FastAPI/Jinja pokazuje lokalne źródła, zdarzenia i sprawy do decyzji; siatka tygodnia w dokumentacji jest fikcyjną ilustracją.

## Decyzje i bezpieczeństwo zapisu

Jawnie alternatywne terminy jednej dobrowolnej oferty są zapisywane jako jedna trwała grupa powiązana z wiadomością źródłową. Kolejka decyzji i szczegół wiadomości pokazują komplet opcji niezależnie od limitu starszej listy propozycji; żaden termin nie jest domyślnie wybrany. Minione daty pozostają widoczne, ale nie można ich zaznaczyć. Wybór przyszłego terminu atomowo kolejkuje tę opcję i zamyka pozostałe; odrzucenie zamyka całą ofertę. Sprawdzenie wersji i źródła chroni przed nieaktualną decyzją; działanie na pojedynczej propozycji nie omija grupy. Zamknięta grupa zachowuje stan wyboru albo odrzucenia. Cykl spotkań i osobne obowiązki nie są łączone wyłącznie na podstawie wspólnej wiadomości lub tytułu.

Jednoznaczne przyszłe działania szkolne z potwierdzeniem w źródle mogą być automatyczne, gdy zapisy są włączone. Przygotowanie do szkoły, zajęcia klasowe i terminy oceniane są osobno dla każdego działania. Tworzenie dobrowolnych zajęć dodatkowych wymaga decyzji o udziale nawet przy jasnej dacie; nieznany zakres, niejednoznaczne daty, nakładające się lub powielone początki, niebezpieczny stan wydarzenia i odwołania wymagają sprawdzenia. Sama analiza nie może zatwierdzić odwołania ani uznać, że dziecko zapisano na dodatkowe zajęcia.

Daty używają Europe/Warsaw i rozróżniają wydarzenia godzinowe od całodniowych przypomnień i terminów. Dokładna godzina deadline'u pozostaje w tytule i opisie, a zapis w kalendarzu obejmuje jeden cały dzień. Błędne i niejednoznaczne godziny zmiany czasu są odrzucane. Dla wydarzenia godzinowego bez końca może zostać użyty wyraźnie opisany domyślny czas jednej godziny.

Każdy nowy tytuł otrzymuje jeden prefiks `[Librus]`. Opis przechowuje cytat, odwołanie do wiadomości, znacznik własności i zamrożony czas rozpoczęcia synchronizacji danej operacji. To czas przygotowania, a nie zakończenia zapisu. Te odwołania źródłowe stają się również prywatnymi danymi w kalendarzu docelowym.

Proces sprawdza prawo zapisu do dokładnie skonfigurowanego kalendarza, zmienia tylko własne wpisy, wyklucza zewnętrznych uczestników i nie wysyła zaproszeń. Odciski istniejących wpisów wykrywają ręczne zmiany. Stały znacznik operacji pomaga uniknąć duplikatów; niepewny wynik zewnętrzny jest sprawdzany w trybie odczytu zamiast ponawiany w ciemno. Odwołanie wymaga jawnego potwierdzenia i zachowuje ślad usuniętego wpisu. Wstrzymanie zapisów lub dry-run blokuje zmiany kalendarza; nie wyłącza sieciowego pobierania i analizy.

## Pochodzenie analizy i stan techniczny

Analiza wiadomości zapisuje rzeczywiście zgłoszony model, poziom rozumowania, wersję instrukcji i uzasadnienie decyzji. Brakujące historyczne pochodzenie pozostaje nieznane; samo otwarcie bazy nie dopisuje danych ani nie analizuje historii. Demo ma jawnie oznaczone fikcyjne pochodzenie i nie wywołuje modelu.

Pełny sukces synchronizacji jest oddzielony od ostatniej próby, dry-run, wstrzymania zapisów i częściowego postępu. Proces godzinowy zapisuje oczyszczone etapy techniczne, czas działania i kody błędów; pełny sukces wymaga braku automatycznych zaległości i niepewnych wyników. Propozycje czekające na decyzję rodzica nie muszą blokować technicznego sukcesu synchronizacji. Eksport Netdata w trybie odczytu zawiera zbiorcze metadane, bez treści wiadomości; zielony wskaźnik nie dowodzi, że model poprawnie zrozumiał wiadomość.

Dotychczasowe powiadomienia synchronizacji i kolejki rozróżniają wynik/etap bieżącej próby oraz wynik/etap i stałą bezpieczną przyczynę błędu ostatniej zakończonej synchronizacji (np. `agenda_context_overflow` oznacza przekroczenie lokalnego limitu pełnego wejścia). Etykiety zawierają wyłącznie dozwolone wartości techniczne. Rozpoczęcie nowej próby zachowuje przyczynę ostatniej zakończonej porażki; zakończony sukces synchronizacji usuwa ją do `none`. Wstrzymanie zapisów i dry-run nie zastępują zakończonej synchronizacji. Nieświeży, błędny lub niedostępny eksport pokazuje `unknown`. Starszy eksport bez pól zakończonego przebiegu również pokazuje `unknown`; historia agendy/podglądu nie służy do zgadywania przyczyny. Zmiana metadanych diagnostycznych nie zmienia progów, powtórzeń ani tożsamości wykresów.

Aplikacja sprawdza dokładne powiązanie kalendarza w Google API. Nie uruchamia zwykłej synchronizacji bez zweryfikowanego celu i uprawnień. Nie ponawia automatycznie niepewnych zapisów: sprawdza ich wynik tylko przez odczyt. Ograniczone ponowienia planera są niezależne od operacji na kalendarzu.

Starsze rekordy diagnostyczne Codex nadal można odczytać jako historię. Nie dowodzą uruchomienia aktualnego transportu i kandydat nie uruchamia Codex CLI ani konektora. Bieżące raporty pokazują ograniczone liczniki, etap, czas i stałe kody bez treści, tokenów i identyfikatorów kont.

## Granice przepływu danych prywatnych

| Dane | Miejsce w rzeczywistej instancji |
| --- | --- |
| Login i hasło Librusa | Chroniony lokalny plik oraz endpointy logowania Librusa |
| Temat, treść i nadawca wiadomości | Prywatna baza SQLite; odpowiednie przekazane pola trafiają do skonfigurowanej usługi AI |
| Kontekst zapisanych wydarzeń | Prywatna baza i wybrany kontekst weryfikacji AI/kalendarza |
| Wybrany tytuł, szczegóły i cytat źródłowy | Skonfigurowany Google Calendar przez adapter REST, tylko po przejściu bramek i do powiązanego kalendarza |
| Zbiorczy stan techniczny | Lokalny JSON monitoringu i opcjonalny kolektor Netdata |
| Kopie SQLite | Prywatne pliki hosta; zabezpiecz nośnik i kopie zewnętrzne |

Produkcyjne hasła, tokeny, baza SQLite, kopie, logi, dowody wykonania, rzeczywiste wiadomości i prywatne zrzuty nie należą do repozytorium. Przykłady używają zastrzeżonych domen fikcyjnych. Publiczne zrzuty zawierają wyłącznie fikcyjne dane napisane od podstaw. Demo nie czyta istniejącej konfiguracji domowej, nasłuchuje lokalnie i używa tymczasowego stanu.

Interfejs ufa lokalnemu proxy Tailscale Serve, dokładnemu hostowi i jednej skonfigurowanej tożsamości. Nie jest publiczną usługą dla wielu użytkowników. Publiczne proxy dopisujące podrobione nagłówki tożsamości narusza tę granicę zaufania. Zachowaj prywatny dostęp, skonfiguruj ACL i chroń host.

## Stan projektu

To nieoficjalny osobisty prototyp, niezależny i niezwiązany z Librusem, Google ani OpenAI. Endpointy Librusa są nieudokumentowane i mogą się zmieniać; kandydat wymaga dostępu do obsługiwanego modelu oraz osobnej, zweryfikowanej autoryzacji Google OAuth. Publiczny kod jest wersją konfigurowalną, a nie kopią zapasową czy dokładnym obrazem prywatnego stanu wdrożenia.

Załączniki są oznaczane do obejrzenia w Librusie; ich zawartość nie jest analizowana. Plan lekcji, oceny i wszystkie szkolne procesy nie mieszczą się w tej wąskiej integracji wiadomości. Testy i fikcyjne zrzuty obejmują określone zachowanie; nie potwierdzają zgodności z działającymi usługami, skuteczności wdrożenia, bezbłędności analizy czy poprawności kalendarza. Szczegółowy [kontrakt aplikacji](../app/CONTRACT.md) opisuje stan i zasady obsługi.

Samo przejście testów lokalnych nie dowodzi zgodności zdarzeń ani gotowości do wdrożenia. Właściciel sam loguje się w Google; aplikacja sprawdza konto, pokazuje wybór i prosi o potwierdzenie konkretnego kalendarza. W próbie na żywo używamy wyłącznie zatwierdzonego kalendarza należącego do konta testowego, dopóki niezależnie nie potwierdzimy zgodności uprawnień i widoku właściciela dla kalendarza współdzielonego. Kalendarz testowy, dane fikcyjne, klucze i stan instancji dev są oddzielone; panel wymaga faktycznej izolacji Tailscale i blokady dostępu lokalnego z niezaufanych kont. Nie ma zgody na wdrożenie produkcyjne, nowe koszty ani wysyłanie rzeczywistych danych szkolnych. Lokalna projekcja nie jest anonimizacją. Porównanie zamrożonych wyników jest osobną bramką; narzędzie porównawcze nie wykonuje przebiegów.

## Kontrola przed publicznym udostępnieniem

Przed publikacją uruchom `python scripts/check_public_tree.py --working-tree --all-history`. Sprawdza pliki robocze, przygotowane zmiany oraz całą lokalnie osiągalną historię i metadane Git; ignorowane, nieśledzone pliki roboczego stanu są pomijane, lecz zawartość śledzona i historyczna nadal podlega kontroli. Opcjonalny zewnętrzny JSON `{"patterns": ["literal private pattern"]}` można wskazać przez `--denylist` lub `PUBLIC_TREE_DENYLIST`. Prywatna lista musi pozostać poza repozytorium. Skaner nie jest pełnym dowodem braku sekretów i danych osobowych: sprawdź również ręcznie kod, historię, piksele obrazów i metadane.

## Źródła i jedna agenda

Jedno zadanie `gpt-6.1-sol/high`, bez narzędzi, otrzymuje pełne nowe lub zmienione teksty wiadomości, ogłoszeń i terminarza, kontekst zmienionych decyzji lub Calendar, zwarty katalog wszystkich źródeł oraz całą agendę z aktualnym kalendarzem, decyzjami i ofertami. Zwraca `create`, `link`, `update`, `review` lub `ignore`. Kod sprawdza plan, nadaje stabilne ID i używa dotychczasowego trwałego wykonawcy. Kilka źródeł tego samego obowiązku może wskazywać jedną czynność. Zastępstwa pozostają informacyjne; treści załączników, obrazów, PDF, OCR i stron z linków są wyłączone.

Zmiana źródeł, kalendarza, decyzji lub polityki planera unieważnia ponowne użycie planu. Niezmieniony przebieg, także następnego dnia, pomija inference, ale nadal rozlicza operacje i sprawdza health. Pominięta wcześniej historia nie jest ponownie analizowana. Dodatkowy rejestr wersji źródeł uwzględnia hash treści, usunięcie, retencję i dostępność tekstu. Tylko jawnie obsłużone źródła dostają checkpoint razem z zapisem lokalnego planu. Sam katalog lub dawny tekst przekazany jako kontekst nie uprawnia do nowego automatycznego wpisu. Udany własny zapis aktualizuje baseline treści i decyzji. Przepełnienie wejścia daje widoczny błąd przed wywołaniem modelu; bez cichego obcinania. Ta sama baza SQLite zachowuje ID wydarzeń, propozycji i grup, własność, zgody, poprawione godziny, odrzucenia i dzienniki. Niepewne zmiany i anulowania wymagają sprawdzenia; brak źródła lub pozycji planu nie uprawnia do usunięcia.

`multi_source_mode` jest dawnym ustawieniem zgodności i nie steruje aktywnym silnikiem. `/sources` pokazuje źródła wspólnej czynności, a `/preview` najnowszy podgląd całej agendy, czas zebrania zapisanych źródeł i proponowane zmiany. Podgląd nie tworzy aktywnych propozycji, decyzji, operacji ani zapisów Calendar. Czyta świeży kalendarz, ale nie pobiera ponownie Librusa. Zapisany podgląd nie potwierdza bieżącej aktualności. Zobacz [obsługę i aktualizację](setup.pl.md#obsługa-jednej-agendy).

Monitoring odczytuje `agenda_engine`, aby interpretować bieżące kolejki źródeł. Eksportuje tylko ustalone wyniki, kody błędów i liczniki. Starsze bazy można odczytać bez migracji.
