---
name: librus-evaluation
description: Odtwórz historię Librusa w prywatnej symulacji DEV, porównaj A/B/C, sprawdź status, wznów lub pokaż wyniki.
---

Wybierz procedurę według [celu ewaluacji](../../../docs/evaluation.md). Ten skill dotyczy izolowanej symulacji DEV. Lokalne porównanie na zamrożonym zbiorze i pełny odbiór kalendarza mają oddzielne procedury. Zmiany symulacji uwzględnij też w rozdziale o ewaluacji.

Polecenia „Postaw DEV od nowa z ostatnich 60 dni” i „Odtwórz historię od 1 grudnia 2026” znaczą wyłącznie symulację.
Nie używaj rebuild ani narzędzi resetowania, nie wskazuj czynnej bazy i nie zmieniaj Google.

Użyj dokładnego interpretera PY zweryfikowanego wydania DEV i istniejącego właściciela instancji.
W prywatnym środowisku użytkownika DEV ustaw wyłącznie w bieżącym procesie
`LIBRUS_CONFIG_FILE="$HOME/.config/librus-calendar-dev/config.json"` oraz `LIBRUS_REQUIRE_CALENDAR_PIN=1`.
Nie ustawiaj zmiennych nadpisujących stan ani konto. Zamiast PY użyj "$PY", a daty, DATASET i RUN podstaw z wyników poprzednich kroków.
Przed każdą pracą sprawdź wersję i zakres zgody, związanie kalendarza i dostęp do profilu.
Najpierw pokaż jawne granice Europe/Warsaw oraz zakres utracony, jeśli żądanie wykracza poza ten rok szkolny.

1. Pierwsza fraza: PY -I -m app.cli evaluation preflight --last-days 60 --profiles A,B,C
2. Druga fraza: PY -I -m app.cli evaluation preflight --from 2026-12-01 --profiles A,B,C
3. Zamroź daty z preflight: PY -I -m app.cli evaluation import --from START --until END
4. PY -I -m app.cli evaluation estimate --dataset DATASET --profiles A,B,C
5. Pokaż koszt całej serii i każdego profilu, podstawę cen i niepewność. Nie uruchamiaj bez dowodu doręczenia i rzeczywistego pokrycia kosztów. Nowa płatna seria poza uzgodnionym zakresem wymaga nowej wyraźnej zgody. Sprawdź dowód wymuszenia ograniczenia po stronie dostawcy, obsługę schematu, uprawnienie do modeli i projekcji; nie zmieniaj providera.
6. PY -I -m app.cli evaluation run --dataset DATASET --profiles A,B,C
7. Zachowaj RUN i link do prywatnego panelu. PY -I -m app.cli evaluation status --run RUN
8. Tylko przy potwierdzonym przerwaniu: PY -I -m app.cli evaluation resume --run RUN . Nigdy nie powielaj eksperymentu. Niepewną wysyłkę wyjaśnij bez ponowienia.
9. PY -I -m app.cli evaluation report --run RUN . Nie publikuj danych, nie oceniaj za właściciela.

Zamiast --profiles można podać kolejno --profile gpt-6.1-sol,high,original,v1 i --profile gpt-6.1-sol,high,compact,v2 oraz zatwierdzony tańszy model z high,compact,v2. Bez zmiany adresu ani tekstu instrukcji. Odczyt statusu i raportu nigdy nie uruchamia zadania.
