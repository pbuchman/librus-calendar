# Librus Calendar — przewodnik po projekcie

**Rodzic ma móc zaplanować dzień na podstawie samego Google Calendar.** Kiedy szkoła doprecyzuje godzinę zbiórki albo poprosi o przyniesienie zgody, rodzic powinien zobaczyć skutek we właściwym dniu. Panel służy do sprawdzania źródeł, podejmowania decyzji i wyjaśniania braków.

Aplikacja pobiera tekst bezpośrednio z Librusa. Uruchamiany co godzinę proces synchronizacji korzysta z jednej agendy w SQLite, jednego planera i jednego mechanizmu zapisu do powiązanego kalendarza. Gmail służy do obsługi alertów. Panel otwiera Agendę z najpilniejszą decyzją. Źródła i stan synchronizacji mają własne sekcje. **Ten przewodnik opisuje kod w bieżącej wersji repozytorium.** Wersję i stan działającej instancji sprawdza się osobno.

## Pierwsze kroki

1. Przeczytaj [instrukcje dla agentów](../AGENTS.md) i [zasady produktu](product.md). Przy zmianie istniejącego zachowania sprawdź też [uzasadnienia decyzji](decisions.md).
2. Obejrzyj [demo na ekranach](testing.md#demo-na-ekranach) lub przygotuj [środowisko programistyczne](development.md) i uruchom [demo na danych fikcyjnych](testing.md#demo-i-szybkie-sprawdzenie-interfejsu). Do rozwoju lokalnego wystarcza czysty checkout. Podgląd na rzeczywistym koncie może wysłać dane do modelu.
3. Znajdź obszar zadania w tabeli. Sprawdź wskazane dokumenty i odpowiadające im testy. Popraw w tej samej zmianie każdy opis, który przestałby być prawdziwy.

## Gdzie czytać i co aktualizować

| Gdy zmieniasz lub sprawdzasz | Tu utrzymujemy ustalenia |
| --- | --- |
| Jak dodać lub edytować ekran i sprawdzić jego zgodność | [Material 3 Expressive](material.md) |
| Co widzi rodzic, kiedy pojawia się termin lub decyzja, jakie są wyjątki | [Produkt i scenariusze](product.md) |
| Który moduł odpowiada za pobranie, planowanie, prywatność, zapis lub panel | [Architektura i przepływ danych](architecture.md) |
| Jakie są pola, stany, warunki zapisu, reguły ponowień, zgodność danych i API | [Kontrakty techniczne](contracts.md) |
| Jak pracować nad zmianą, przygotować PR, przejść CI i utrzymać dokumentację | [Development](development.md) |
| Jak odtworzyć usterkę, dobrać testy, zweryfikować interfejs i uruchomić demo | [Testowanie](testing.md) |
| Jak zmierzyć jakość decyzji planera i skutki w kalendarzu | [Ewaluacja](evaluation.md) |
| Jak skonfigurować i zweryfikować instancję, wdrożyć wydanie, zbadać alert lub odzyskać ciągłość pracy | [Eksploatacja](operations.md) |
| Dlaczego obowiązuje dana zasada, co zastąpiła i jak obsłużyć rozbieżność | [Rejestr decyzji](decisions.md) |
| Gdzie odnaleźć pierwotne plany i specyfikacje | [Indeks historii Git](history.md) |

Jeśli przypomnienie wypada dzień za wcześnie, najpierw ustal z [przykładów produktu](product.md), na który dzień ma trafić wpis, a kiedy ma zabrzmieć alarm. Następnie rozdziel wynik planera, datę zapisaną przez aplikację i harmonogram powiadomień. Popraw regułę w odpowiednim miejscu. Zmiana alarmu może wymagać testu czasu i zapisu. Zmiana rozumienia wiadomości wymaga również oceny jakości planera.

## Granice wiedzy

- **Wymaganie** opisuje oczekiwany efekt. **Implementację** potwierdzają kod i konkretne testy. **Wynik na rzeczywistych danych** wymaga prywatnego dowodu. Zielone CI nie potwierdza jakości rozpoznawania ani wdrożenia.
- Gdy stan kodu odbiega od decyzji właściciela, opisz obie strony i wskaż test. Po usunięciu rozbieżności zaktualizuj właściwy rozdział. Propozycję oznacz jako otwartą do chwili rozstrzygnięcia.
- Procedury korzystające z kont, chronionych danych lub narzędzi operatora wskazują swoje wymagania. W razie braku dostępu wykonaj możliwe kontrole offline i nazwij pozostałą lukę. Dawne plany i jednorazowe zgody nie uprawniają do nowych działań.
