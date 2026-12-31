# Material 3 Expressive w Szkolnym terminarzu

[Mapa](README.md) · [Rejestr tras i stanów](material-inventory.md) · [Kontrolki](material-controls.md) · [Audyt](material-audit.md) · [Lokalna ewaluacja](material-viewer.md)

Zacznij od [produktu](product.md) i [decyzji](decisions.md). FastAPI renderuje panel i prywatną zakładkę DEV. Lokalny serwer HTTP renderuje osobny podgląd ewaluacji. Oba używają Jinja i tego samego CSS. Podgląd nie przyjmuje decyzji rodzica. Okno zgody Google, selektor daty przeglądarki, odpowiedzi JSON, ilustracja tygodnia i treść wydarzenia w Calendar nie są ekranami aplikacji.

## Mocny akcent

Zacznij od czynności, którą trzeba odnaleźć na danym ekranie. Na Agendzie wyróżnia się najpilniejsza decyzja. W szczególe widać skutek i zmianę godzin. Przy porównywaniu wyników wyróżnij filtr lub różnicę, pozostawiając porównywanym wariantom równą wagę. Wyróżnienie łączy pozycję, kształt, typografię i kolor z konkretnym tekstem. [Badania nad Material 3 Expressive](https://design.google/library/expressive-material-design-google-research)

- Użyj [wspólnej powłoki](../app/templates/inbox.html). Cztery linki `destination` z etykietami tworzą boczne menu na komputerze i dolny pasek na telefonie. `aria-current="location"` wskazuje główną sekcję. Makro `tab` nadaje aktywnej zakładce wewnętrznej `aria-current="page"`. Nie zamieniaj linków w kontrolki przełączane tylko skryptem.
- [Agenda](../app/templates/agenda.html) korzysta z danych [odczytu terminarza](../app/agenda_view.py). Pilność dotyczy jednej sprawy. Przy kilku opcjach w jednej grupie liczy się najbliższa utrata możliwości wyboru. Po upływie tego terminu ponownie wyznacz priorytet z pozostałych opcji. Licznik „Decyzje” obejmuje cały zbiór, a „Jeszcze” pomija już wyróżnioną sprawę. Nie umieszczaj formularza na karcie skrótu.
- Zachowaj porządek stron i adresy. „Wiadomości” są zakładką „Źródeł”. „Stan” otwiera „Aktywność” i udostępnia „Podgląd”, diagnostykę oraz zależnie od instalacji Google i ewaluację. Błędy synchronizacji i ostrzeżenia muszą być widoczne też poza „Stanem”. Lokalny podgląd zachowuje siedem własnych widoków.
- Od 64 rem nawigacja zajmuje bok ekranu. Na węższych ekranach pozostaje przy dolnej krawędzi od wysokości 36 rem i szerokości kontenera 19 em. Przy mniejszej wysokości lub większej czcionce wraca pod nazwę aplikacji w treści strony. Przy powiększeniu sprawdź, czy pasek nie zasłania wybranego pola, jego błędu ani końca dokumentu. Na telefonie przetestuj również ostatnią kontrolkę po zmianie orientacji i powrocie z klawiaturą.

## Jak wybrać szablon

Przy edycji zacznij od właściciela i testu z rejestru. Zapisz przykład przed zmianą. Zachowaj typ ekranu, nazwy pól, kolejność i identyfikatory, chyba że zmienia się cel. Przy dodawaniu wybierz pierwszy pasujący wiersz. [Makro screen](../app/templates/material.html) tworzy jedyny nagłówek h1 i odnośnik akcji. Jego blok zawiera dalsze elementy w kolejności z tabeli. Importuj przez `{% import 'material.html' as ui with context %}`.

| Zadanie | Pierwszy argument screen | Zawartość po tytule |
| --- | --- | --- |
| Wysłać pojedynczą zmianę | `form` | Skutek, obiekt, pola, błędy przy polach, akcje. Osadzony formularz jak [karta decyzji](../app/templates/review.html) pozostaje częścią kolekcji. |
| Ustawić niezależne opcje | `settings` | Sekcje z h2, wartości, czynności i ich skutki. W panelu są już [ustawienia w rozwinięciu](../app/templates/inbox.html). |
| Porównać miary | `dashboard` | Zakres, filtry, miary, wyniki, szczegóły. [Aktywność](../app/templates/activity.html) zachowuje okno czasu. |
| Znaleźć lub przejrzeć wiele pozycji | `collection` | Filtry, lista lub stan pusty, strony. [Źródła](../app/templates/sources.html) łączą listę i wybrany szczegół. |
| Zbadać dowody | `diagnostic` | Czas i zakres, wynik, wyjaśnienie braków, dane techniczne. [Podgląd](../app/templates/source_preview.html) nie zapisuje. |
| Obejrzeć jeden obiekt | `detail` | Stan, dane główne, uzasadnienie i źródła. [Termin](../app/templates/case.html) ma powrót przed tytułem. |

Po `kind, title` podaj razem `action_url, action_label`, opcjonalnie `action_id`. Tylko przejście do decyzji w szczególe otrzymuje `decision=dict(id=…, identity=…)`. `title_id` wiąże tytuł z sekcją, `count` oznacza liczbę decyzji, `total` łączną liczbę wyników. Opuść argumenty, których nie wymaga zadanie. Zakładki i filtry mają prawdziwy adres i `aria-current`. W panelu ikona nawigacji z `nav_icon` jest dekoracyjna. Etykieta tekstowa zawsze pozostaje widoczna. Nie dodawaj zewnętrznych fontów ani ikon.

## Przykład bez trasy

Dla izolowanego widoku przygotuj w katalogu głównym kopii wyłącznie `example.jinja`. Pomiń dokument HTML, menu i własne zasoby. Renderuje je [narzędzie testowe](../tests/test_material_example.py). Nie dodawaj prototypu do rejestru, aplikacji ani Git. Zapisz swoją wersję przed drugą zmianą. Przy edycji zachowaj kolejność obiektów.

Dla listy samodzielnie rozwijanych spraw używaj dokładnie `screen('collection', tytuł)`, bez licznika, i po jednym `ui.record(dict(title=…, delivery=…), opis)` w kolejności zadania. Tytuł wiersza jest jego jedynym wyzwalaczem. W środku zawsze najpierw stan, potem opis. Wszystkie wiersze startują zamknięte. Enter lub spacja na tytule zmienia tylko ten wiersz. Ponowne utworzenie dokumentu przywraca stan początkowy. Dodatkową informację tylko do odczytu dopisz na końcu wewnątrz tego samego rekordu przez `ui.fact(etykieta, wartość)`. Nie dopisuj dwukropka ani kropki do przekazanych tekstów. Stan zapisu zawsze pochodzi z `delivery`, również po zmianie nazwy.

```jinja
{% import 'material.html' as ui with context %}
{% call ui.screen('collection', 'Koła zainteresowań') %}
  {{ ui.record(dict(title='Fotografia', delivery='confirmed'), 'Zabierz aparat.') }}
  {{ ui.record(dict(title='Szachy', delivery='review'), 'Wybierz godzinę spotkania.') }}
{% endcall %}
```

Aby dodać salę, zastąp wyłącznie drugi wiersz. [Uruchamialny przykład](../tests/material_example.jinja) zawiera tę zmianę.

```diff
-  {{ ui.record(dict(title='Szachy', delivery='review'), 'Wybierz godzinę spotkania.') }}
+  {% call ui.record(dict(title='Szachy', delivery='review'), 'Wybierz godzinę spotkania.') %}
+    {{ ui.fact('Sala', 'Aula') }}
+  {% endcall %}
```

Po [instalacji Pythona 3.12 i zależności](development.md#środowisko-lokalne) otwórz plik wynikowy lokalnie w Chrome. Źródło Jinja pozostaje w kopii. Wynikowy HTML musi mieć nową ścieżkę poza kopią, w katalogu tymczasowym dozwolonym dla zadania. Używaj tylko zaufanych szablonów i danych fikcyjnych.

```sh
OUT="$(mktemp -d "${TMPDIR:-/tmp}/librus-example.XXXXXX")"
.venv/bin/python tests/test_material_example.py "$OUT/catalog.html"
.venv/bin/python tests/test_material_example.py "$OUT/example.html" --source example.jinja
.venv/bin/python -m unittest discover -s tests -p 'test_material*.py'
```

## Stany i działanie

Wpis w agendzie, szczegółach, decyzjach i źródłach otrzymuje `ui.status(case)`. [Słownik DELIVERIES](../app/panel.py) ustala tekst. Poza potwierdzeniem nie ma ikony. Nie mapuj statusu na podstawie tytułu.

| delivery | Tekst | Rola |
| --- | --- | --- |
| confirmed | W kalendarzu | sukces i znak ✓ |
| review | Do sprawdzenia | ostrzeżenie |
| offer | Jeden z terminów do wyboru | ostrzeżenie |
| paused | Zapis wstrzymany | ostrzeżenie |
| pending | Czeka na zapis | informacja |
| ignored | Pominięto | neutralna |
| cancelled | Odwołano w kalendarzu | neutralna |
| conflict | Konflikt zapisu | błąd |
| unknown | Wynik zapisu nieznany | błąd |
| error | Błąd zapisu | błąd |
| missing | Brak aktualnego powiązania | błąd |
| unconfirmed, brak lub nowy kod | Brak potwierdzenia zapisu | informacja |

Dla `review` z rodzajem `update` lub `cancel` pokaż „Zmiana do sprawdzenia” lub „Odwołanie do potwierdzenia”. W [formularzu](../app/templates/review.html) przekaż również propozycję do makra. Wybrany termin oferty ma pierwszeństwo, potem odwołanie. Pozostałe oznaczenia, np. „Opcjonalne przypomnienie”, są dodatkową etykietą `status-tag`. [Oferta](../app/templates/offer_group.html) niezależnie ustala dostępność i stan grupy. [Stan usługi](../app/templates/summary.html) podaje świeżość i ostrzeżenia, a [połączenie Google](../app/templates/google_calendar_panel.html) określa możliwość potwierdzenia.

| Zdarzenie | Skutek i powrót |
| --- | --- |
| Odczyt lub odświeżenie | Pierwszy HTML pochodzi z serwera. Przy odświeżeniu pozostają dane i szkic. Błąd wskazuje ostatni odczyt. Starsza odpowiedź nie nadpisuje nowszej. Brak danych, niedostępność i pusty filtr mają osobne komunikaty. |
| Edycja | [Kontrolki](material-controls.md) zachowują natywną klawiaturę. Błąd 422 zostawia próbę i kieruje do błędnego pola. „Przywróć wartości” resetuje jedną kartę. Odejście z niezapisanym szkicem może uruchomić ostrzeżenie przeglądarki. |
| Potwierdzenie | „Otwórz decyzję” przechodzi do właściwej wersji. „Tak, dodaj”, „Tak, zaktualizuj” lub „Potwierdź odwołanie” zatwierdza tę wersję. Treść skutku odwołania zmieniaj w [review.html](../app/templates/review.html), a wspólny komunikat o kolejce u [właściciela kontekstu](../app/web.py). „Nie, pomiń” zamyka propozycję. |
| Oferta | „Wybierz termin” otwiera grupę. Jedno radio, potem „Dodaj wybrany termin”. „Odrzuć całą ofertę” nie wymaga wyboru. Niedostępny termin nie dostaje aktywnej kontrolki. |
| Zapis, konflikt, odmowa | Zwykły POST z CSRF. Zmiana rewizji blokuje ponowny skutek. Po sukcesie odczytaj nowy stan i komunikat, po 409 sprawdź stan bieżący. Przy nieznanym wyniku najpierw odczyt Calendar. Nie ponawiaj po tytule. Powrót odtwarza źródło lub kartę według ID, a po jej zniknięciu początek kolejki. |
| Rozwinięcie lub przejście | Natywne details zwijasz tym samym summary. Brak modalnej warstwy. Wstecz odtwarza poprzedni adres, wybór i pozycję. Anulowanie wyboru Google pozostawia stare powiązanie. |

## Wspólne wartości

Jedynym źródłem jest [style.css](../app/static/style.css). Wartości przed znacznikiem `/* Components */` są ładowane bez generowania. Domyślny motyw jest jasny. Systemowe `prefers-color-scheme: dark` zastępuje role na korzeniu. Wymuszone kolory używają systemowych granic i fokusu. Brak lokalnych przełączników i zapisu preferencji.

- Tło używa `surface`, zgrupowane wpisy ról `surface-container`, a pierwszy plan `on-surface` i `on-surface-variant`. Proponowaną wartość wyróżnia para `secondary-container` i `on-secondary-container`, a licznik korzysta z `badge` i `on-badge`. Używaj odpowiadających sobie par tła i tekstu w obydwu motywach. Zachowaj granatowy znak i tekstową nazwę marki. Nie używaj koloru błędu jako jedynego wyróżnika pilności.
- Przy zwykłym tekście główny nagłówek skaluje się od 32 do 44 px, godzina na karcie priorytetu ma 30 px, tytuł sekcji 22 px, a tytuł wiersza 17 px. Tekst podstawowy ma 16 lub 14 px. Nagłówki używają Avenir Next o grubości 700 z przejściem do kroju systemowego. Godziny i liczniki mają cyfry równej szerokości. Długie nazwy zawijają się.
- Odstępy i promienie dobieraj z ról w arkuszu. Grupuj powiązane wiersze mniejszym odstępem. Zmiana koloru i kształtu akcji trwa 150 ms przy zwykłym ruchu. Przy `prefers-reduced-motion: reduce` stan ma zmienić się od razu. Akcja niedostępna nie reaguje na wciśnięcie.
- Przyciski i rozwinięcia mają co najmniej 44 px wysokości. Sprawdź cel 24 × 24 CSS px lub odstępy i wyjątki dla linków w tekście. Kontrast zwykłego tekstu wynosi co najmniej 4,5 do 1, istotnych obrysów 3 do 1. Fokus ma obrys 3 px i odstęp 3 px. Zachowaj nawigację klawiaturą także w regionach tabel przewijanych przy dużym tekście.

## Odbiór

1. Dla wdrażanego ekranu dodaj trasę, szablon i scenariusz do [rejestru](material-inventory.md) i testu. Nowy plik panelu zarejestruj też w [zasobach wydania](../scripts/deploy.py). Przy usuwaniu prześledź linki, powroty, zaległe operacje i fokus. Usuń ostatnią zbędną regułę razem z odbiorcą.
2. Jeśli brakuje kontrolki, rozszerz najmniejszy wspólny komponent, opis, przykład i test negatywny. Zaktualizuj walidację makr. Bez lokalnego CSS, nowego parametru wyglądu lub obchodzenia rejestru. W przypadku konfliktu z produktem rozstrzygnij wymaganie przed kodem.
3. Uruchom testy powyżej, [Chrome z axe](material-audit.md), [interakcje](testing.md#playwright-i-zrzuty-ekranu), [lokalne widoki](material-viewer.md) oraz [pełne kontrole](development.md#pełna-kontrola-i-publikacja). Porównaj zrzuty, drzewo, czytelność, liczbę kroków i całych wierszy na tym samym zegarze i danych. Sprawdź błędy, reset, ponowienie, odświeżenie i powrót. Dla zmiany instrukcji daj dwóm niezależnym osobom te same dwa zadania w osobnych kopiach. Drugą zmianę ujawnij po zapisaniu pierwszego wyniku. Porównaj także obrazy i zachowanie. Usuń źródło rozbieżności i powtórz próbę.
