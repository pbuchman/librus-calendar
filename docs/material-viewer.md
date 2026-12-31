# Lokalny podgląd porównań

[Mapa projektu](README.md) · [Ewaluacja](evaluation.md) · [Testowanie](testing.md)

Polecenie `python -m local_eval serve` otwiera podgląd zamrożonego zbioru na `127.0.0.1:8765`. Z archiwum operator otwiera wersje źródeł. Z produkcji, chronologii i porównań przechodzi do wpisów, decyzji i dowodów. Filtry działają przez `GET`. Adres zachowuje zakres i wybrany rekord tam, gdzie widok udostępnia te parametry. [Serwer podglądu](../local_eval/web.py)

## Szablony i kontrole

- Każda karta ma szablon w `local_eval`. `error.html` obsługuje odpowiedzi 400 i 404. W powłoce po odnośniku „Przejdź do treści” są nawigacja, odcięcie danych i stopka. Użyj `ui.screen` z `material.html` dla jednego nagłówka i ewentualnego powrotu. Dobierz `collection` dla listy, `detail` dla rekordu, `dashboard` dla zestawień i `diagnostic` dla przebiegów, oceny lub błędu. [Powłoka](../local_eval/base.html) · [Szablon ekranu](../app/templates/material.html)
- Przy filtrze użyj `input`, `select` i przycisku typu `submit` z `controls.html`. Umieść widoczną etykietę przy każdym polu. Parametry określające stronę i zakres przekazuj w istniejących ukrytych polach. W grupie `analysis-filters` oznacz bieżący odnośnik przez `aria-current`, a aktywne pole na jego etykiecie przez `data-active-filter`. Szczegóły dowodów pozostają natywnymi `details` i `summary`. [Kontrolki](../app/templates/controls.html) · [Przykład filtra i szczegółów](../local_eval/archive.html)
- W stylu Mocny akcent wyróżnij wynik lub ocenę przez `analysis-key`, a istotną rozbieżność w wierszu przez `data-difference`. Warianty mają równą szerokość i ten sam styl nagłówka. W prywatnym DEV wniosek nad kartami dotyczy porównania, a każda karta przedstawia postęp i miary danego wariantu. W szczególe etap 9 pokazuje wyniki wariantów przed rozwijanymi dowodami. Zachowuj opis tekstowy różnicy i stanu oceny. [Etap 9](../local_eval/stage9.html) · [Porównanie DEV](../app/templates/evaluation.html)
- Metryki i kalendarze korzystają z `metric`, `calendar` i `calendar_event`. Na szerokim ekranie kalendarz pokazuje tydzień w siedmiu kolumnach. Na wąskim odnośniki pozostają przy zajętych dniach wraz z dniem tygodnia. Obszar tabeli z przewijaniem jest nazwany i dostępny z klawiatury. Przy 320 px i zwykłym tekście wszystkie pięć kolumn oceny musi się mieścić także przy szerszym kroju systemowym. Pozwól etykietom się zawijać. Przy powiększeniu minimalna szerokość tabeli to 20 em, a przewijanie pozostaje w jej obszarze. Wartości wykresów są atrybutami natywnego `progress`. Brak pomiaru na osi etapu 9 ma osobny znacznik z etykietą, a znana wartość zero pozostaje słupkiem o wartości `0`. [Komponenty podglądu](../local_eval/viewer_components.html) · [Przykład kalendarza](../local_eval/production.html)
- Kolory, typografię, odstępy, cytaty i wygląd interakcji zmieniaj we wspólnym arkuszu. Serwer podglądu obsługuje dokładny adres `/static/style.css` po weryfikacji żądania do pętli zwrotnej. CSP dopuszcza z tego pochodzenia arkusz stylów. Treść pozostaje escapowana przez Jinja. [Arkusz stylów](../app/static/style.css) · [Testy serwera i renderowania](../tests/test_material_viewer.py)

## Audyt na fikcyjnych danych

Przygotuj [środowisko testowe](development.md#środowisko-lokalne) oraz Node.js 20 lub nowszy. W poleceniach ustaw `PAKIETY_QA` na katalog `node_modules` z `playwright` i `axe-core`, `CHROME` na ścieżkę do programu Google Chrome i `DOWODY` na nowy katalog wyników poza repozytorium. Uruchom polecenia z katalogu głównego projektu.

```sh
.venv/bin/python -m unittest discover -s tests -p test_material_viewer.py -v
.venv/bin/python scripts/material_viewer.py "$DOWODY" \
  --node-modules "$PAKIETY_QA" --chrome "$CHROME"
```

Skrypt startuje rzeczywisty serwer podglądu na losowym porcie pętli zwrotnej z fabryką fikcyjnych danych. Używa deterministycznych dat i oddzielnego katalogu tymczasowego. Rejestruje wersję Chrome, stan HTTP, zrzuty, drzewo ARIA, wyniki axe, liczbę wierszy, geometrię kontrolek i poziome przepełnienie. Audyt obejmuje `1440 × 900` w obu motywach oraz `320 × 844` w jasnym motywie i w ciemnym przy rozmiarze tekstu `200%`. Próby funkcjonalne obejmują filtrację i reset archiwum, zachowanie adresu szczegółu i wyniku po powrocie, otwarcie ujawnianej treści klawiaturą, odnośniki do źródła z kalendarza, kroki chronologii oraz powrót z porównań do filtra lub wybranej pozycji. [Skrypt uruchomieniowy](../scripts/material_viewer.py) · [Scenariusze Chrome](../scripts/material_viewer.cjs)

Każdy audyt sprawdza statusy HTTP, obsługę klawiaturą i nawigację. Domyślnie kończy się błędem przy poziomym przewijaniu całej strony, tabeli ocen obciętej przy 320 pikselach i zwykłym rozmiarze tekstu, głównej kontrolce mniejszej niż 24 piksele CSS lub poważnym albo krytycznym zgłoszeniu axe. Do zebrania wersji bazowej z istniejącymi usterkami podaj `--checkout "$KOPIA_BAZOWA" --report-only`. Przy zapisie kandydata dodaj `--baseline "$DOWODY_BAZOWE/report.json"`, aby sprawdzić również zgodność statusów i tytułów, łączną liczbę rekordów oraz gęstość archiwum desktopowego i oceny przy 320 pikselach. `--pilot` ogranicza wykonanie do archiwum. Obejrzyj zrzuty, kolejność Tab, widoczny fokus i nazwy w drzewie ARIA. Audyt interfejsu nie obejmuje oceny jakości planera na danych szkolnych. [Zasady pełnej ewaluacji](evaluation.md)
