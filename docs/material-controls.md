# Kontrolki formularzy Material 3 Expressive

[Mapa projektu](README.md) · [Testy interfejsu](testing.md)

Importuj używane makra z [`controls.html`](../app/templates/controls.html). Makra renderują natywne kontrolki, a szablon formularza określa ich etykiety, wartości i reguły przesyłania. Ukryte pola formularza, m.in. CSRF, pozostają zwykłymi `<input type="hidden">`.

| Makro | Parametry i zastosowanie |
| --- | --- |
| `button(label, intent, type='button', …)` | `primary` dla głównej czynności, `secondary` dla drugiej decyzji, `danger` dla potwierdzenia odwołania, `text` dla anulowania lub resetu. W formularzu jawnie wybierz `type='submit'` albo `type='reset'`, gdy przycisk wykonuje jedną z tych czynności. Opcjonalne argumenty to `name`, `value`, `aria_label`, `describedby`, `formnovalidate` i `disabled`. |
| `input(name, type='text', …)` | Typy `text`, `search`, `date`, `time`, `datetime-local`, `checkbox` i `radio`. Opcjonalne argumenty to `value`, `original`, `required`, `checked`, `describedby`, `invalid`, `maxlength`, `step`, `min` i `max`. `original` staje się `data-original`, którego formularz decyzji używa podczas resetu. |
| `select(name, …)` | Użyj bloku `call` i przekaż elementy `option`. Opcjonalne argumenty to `required` i `describedby`. |
| `textarea(name, …)` | Opcjonalne argumenty to `value`, `required`, `describedby` i `maxlength`. Początkowa wartość jest tekstem wewnątrz kontrolki. |

Dodatkowe parametry po `name`, `type` lub `intent` podawaj po nazwie. Flagi domyślnie mają wartość `false`. `describedby` przyjmuje identyfikator elementu z opisem lub kilka identyfikatorów oddzielonych spacjami. Zachowuj etykiety `label` oraz `fieldset` i `legend` dla grup wyboru. Dla błędu walidacji podaj `invalid=true` i `describedby` wskazujące widoczny komunikat. Używaj `formnovalidate=true` dla decyzji, którą można przesłać bez uzupełniania pozostałych pól formularza.

```jinja
{% from 'controls.html' import button, input, select %}
<label>Dzień {{ input('day', 'date', required=true) }}</label>
<label>Stan
  {% call select('state') %}
    <option value="active">Aktywny</option>
    <option value="cancelled">Odwołany</option>
  {% endcall %}
</label>
{{ button('Pokaż', 'primary', 'submit') }}
```

Wyróżnij jedno główne działanie formularza. Wyjaśnij skutek nad polami, a błędy przy polach. Odnośnik z Agendy tylko otwiera decyzję. Odróżnij pominięcie propozycji od potwierdzenia usunięcia. Grupa opcji pozostaje bez wstępnego wyboru. Przy poruszaniu się klawiaturą sprawdź także odrzucenie całej oferty oraz powrót do szkicu.

W widoku Decyzji przyklejony dolny pasek ogranicza widoczną część treści, także po powiększeniu gestem. Jeśli ręczne przewinięcie zasłoni etykietę skupionego przycisku decyzji, aplikacja blokuje wysłanie decyzji klawiszem Enter lub spacją i zachowuje pozycję czytania. Odsłonięcie etykiety ponownie umożliwia użycie klawisza.

Wspólny styl używa `data-control` i `data-intent` emitowanych przez makra. Jeśli pojawi się nowa potrzeba, rozszerz zamknięty kontrakt o konkretny, nazwany parametr i dopisz przypadek do [testów makr](../tests/test_material_controls.py).

```sh
.venv/bin/python -m unittest discover -s tests -p test_material_controls.py
```
