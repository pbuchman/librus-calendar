# Architektura i przepływ danych

[Mapa projektu](README.md) · [Kontrakty](contracts.md) · [Decyzje](decisions.md)

Każda instancja prowadzi jedną agendę w SQLite i zarządza własnymi wpisami w jednym wskazanym Google Calendar. Na treść jednej sprawy mogą złożyć się trzy źródła. Jedno źródło może też dać kilka niezależnych działań. Planer interpretuje tekst w kontekście agendy. Aplikacja sprawdza dowody, rozstrzyga uprawnienia, zapisuje decyzje i wykonuje operacje.

```text
Librus → wersje źródeł w SQLite ───┐
                                    ├─→ spójny stan → projekcja → Responses API
Google Calendar → odczyt wpisów ───┘        │                           │
                                            │                     plan JSON
                ponowny odczyt i porównanie └──────────┬────────────────┘
                                                        ↓
panel rodzica ↔ decyzje i propozycje w SQLite ← walidacja planu
                          ↓
              dziennik operacji → zapis Google Calendar → potwierdzenie w SQLite
```

## Jeden przebieg synchronizacji

1. **Start i instancja.** Timer aplikacji lub żądanie ręczne uruchamia synchronizację. [CLI](../app/cli.py) i [fabryka instancji](../app/instance.py) wiążą profil, bazę i klientów. [SyncController.run](../app/sync.py) uzyskuje blokadę `sync.lock`, zapisuje próbę i prowadzi jej etapy. Panel jest osobnym procesem. Tylko wykonawca operacji zapisuje zmiany do Google.
2. **Pobranie.** [Klient HTTPS](../app/librus_client.py) i [kolektory](../app/source_collectors.py) pobierają listy, treści i metadane. Zwykłe wywołanie `collect_sources` ma okno 30 dni wstecz i 60 w przód. Listy wiadomości i ogłoszeń, profil ucznia oraz pierwsze otwarcie terminarza korzystają ze [wspólnej reguły ponowienia odczytu](contracts.md#źródła-i-checkpoint). Wiadomości mają własny kursor i mechanizm pobierania szczegółów. [Weryfikacja adresata](../app/source_audience.py), [zapis źródeł](../app/source_store.py) i [rejestr luk](../app/collection_gaps.py) pozwalają odróżnić brak danych od informacji o zmianie. Odczyt szczegółów może oznaczyć wiadomość jako przeczytaną.
3. **Stan Calendar.** [OAuth](../app/google_oauth.py), [powiązanie konta i kalendarza](../app/google_binding.py) i `BoundRuntime.probe` sprawdzają tożsamość oraz uprawnienia. Wykonawca najpierw próbuje rozliczyć operacje o nieznanym skutku przez odczyt. Brak odpowiedzi po wysłaniu żądania nie rozstrzyga, czy zmiana została zapisana.
4. **Planowanie.** [AgendaPlanner.run](../app/agenda.py) czyta Calendar i przez [assemble_incremental_snapshot](../app/agenda_incremental.py) buduje spójny obraz stanu oraz lokalne dane do sprawdzenia jego aktualności. Przy niezmienionych danych i zgodnym planerze zwykły przebieg pomija wywołanie modelu. Po zmianie powstaje jedno zadanie na cały zbiór, z ograniczoną obsługą błędów transportu.
5. **Zastosowanie.** Po odpowiedzi planera aplikacja ponownie czyta Calendar. `materialize_plan` sprawdza, czy stan lokalny i zewnętrzny nadal odpowiada wejściu. [AppStore](../app/core.py) utrwala zatwierdzony plan, skutki lokalne oraz dokładne obsłużone wersje w jednej transakcji. Zmiana w trakcie analizy unieważnia stary wynik. [Kontrakt planera](contracts.md#wejście-planera-i-zatwierdzenie-planu) rozróżnia ten test zgodności od pominięcia zbędnego wywołania.
6. **Wykonanie.** Z uprawnionych propozycji powstają trwałe operacje. [Harmonogram](../app/reminder_schedule.py) ustala alarmy. [GoogleCalendarWriter](../app/google_calendar.py) sprawdza aktualny cel i wykonuje warunkowe zapisy przez REST. Wynik wraca do dziennika. Transakcja SQLite nie obejmuje żądania sieciowego. Stąd potrzeba trwałego znacznika i [rozliczenia niepewnego zapisu](contracts.md#zapis-konflikty-i-odzyskiwanie).
7. **Wynik.** Przy błędzie logowania [diagnostyka źródeł](../app/source_incidents.py) identyfikuje operację i przyczynę. [SentryBox](../app/sentrybox.py) używa tych informacji do rozdzielania zgłoszeń. [Historia aktywności](../app/activity.py), [stan usługi](../app/health_state.py) i [eksport monitoringu](../app/monitoring.py) rozróżniają próbę, pełny sukces, częściowy postęp oraz problem do zbadania. Brak wywołania modelu nie zwalnia z kontroli stanu. [Diagnostyka](operations.md#diagnostyka-synchronizacji-i-sentrybox) prowadzi od alarmu do właściwego przebiegu.

## Gdzie zmienić interpretację wiadomości

Najpierw ustal, w którym miejscu pojawia się różnica. Dla informacji „zbiórka o 08:15, odjazd o 08:30” sprawdź po kolei dostępny tekst, wejście do modelu, zwrócone fakty, zakres wydarzenia i zapis Google. Jeśli model zwrócił obie godziny we właściwych polach, a wpis zaczyna się o 08:30, zacznij od logistyki i przeliczenia czasu.

| Odpowiedzialność | Kod i granica zmiany |
| --- | --- |
| Co model ma zrozumieć | [Instrukcja planera](../app/schemas/agenda_plan.md) określa znaczenie informacji, język i cel. Sama edycja instrukcji zmienia `approved_fingerprint`. Przed użyciem na instancji sprawdź [ponowne dopuszczenie planera](operations.md#dopuszczenie-planera-i-koszty). Uogólniaj regułę na inne rodziny i źródła. Nie dodawaj identyfikatorów przypadków, słowników słów kluczowych ani przykładów z prywatnej historii. |
| Co model może zobaczyć | `model_snapshot` w [agendzie](../app/agenda.py) wybiera dozwolone pola. [Projekcja](../app/planner_projection.py) maskuje znane dane i zastępuje odwołania. [Compact B](../app/agenda_compact.py) skraca reprezentację i tworzy indeks wybranych zakończonych spraw. Historia decyzji pozostaje w bazie. Sprawdź rzeczywiste serializowane żądanie w [teście prywatności](../tests/test_stage14_privacy.py). |
| Format i wysłanie | [Schemat odpowiedzi](../app/schemas/agenda_plan.json) i [adapter Responses](../app/responses_planner.py) określają strukturę, limity, obsługę kosztu zależną od profilu i obsługę błędów. Model pracuje bez narzędzi. Nie ma poświadczeń Calendar ani drogi do wykonania zmian. Zmiana kontraktu wymaga sprawdzenia [dopuszczenia planera](operations.md#dopuszczenie-planera-i-koszty). |
| Od faktu do lokalnego planu | [expand](../app/calendar_plan.py) odtwarza odwołania i przygotowuje plan. [Fakty](../app/calendar_facts.py) i [logistyka](../app/calendar_logistics.py) opisują czas i relacje. [Schemat wewnętrzny](../app/schemas/agenda_internal.json) oraz walidacja w agendzie obejmują więcej pól niż odpowiedź dostawcy. ID i uprawnienia do zapisu pochodzą z aplikacji. |
| Zapis, decyzja lub brak działania | [Kontrakty](contracts.md#czas-decyzje-i-oferty) i [przykłady](product.md) określają oczekiwany efekt. Sprawdź propozycję, wersję, zapis zgody i wynik operacji, zanim przypiszesz błąd interpretacji modelowi. |

Przykładem podziału odpowiedzialności jest [potwierdzenie wycieczki](contracts.md#czas-decyzje-i-oferty). Model rozpoznaje w tekście szkoły istotne potwierdzenie wcześniej niepewnego wyjazdu i wskazuje istniejącą sprawę. Dla chronionej sprawy może widzieć tylko odwołania. Dopiero kod weryfikuje ostatnią decyzję rodzica i ustala, czy wolno pokazać nową propozycję. Historia decyzji pozostaje w SQLite.

## Panel i granice danych

[FastAPI](../app/web.py) obsługuje trasy i formularze, a [szablony Jinja](../app/templates) i [zasoby statyczne](../app/static) tworzą polski interfejs [Material 3 Expressive](material.md). Cztery sekcje panelu używają dotychczasowych tras. Makra i style prezentacji współdzieli osobny lokalny podgląd ewaluacji. Prywatna Ewaluacja w panelu jest dostępna na DEV z przypisaną przestrzenią ewaluacji i prywatnym transportem.

[Widok agendy](../app/agenda_view.py) grupuje sprawy i z bieżącego obrazu SQLite wyznacza pełną kolejkę, licznik i jedną kartę priorytetową. Link do karty korzysta z jej pozycji w kolejce i stabilnej kotwicy. [Wspólna funkcja granicy czasu](../app/core.py) służy wyświetlaniu i sprawdzaniu ważności decyzji. [Formularze](../app/review_form.py) i [grupy ofert](../app/offer_groups.py) chronią rewizje i wybór. [Widok aktywności](../app/activity_view.py) wyjaśnia skutki synchronizacji. Zatwierdzenie formularza może zmienić stan lokalny i kolejkę. Samo w sobie nie uczy modelu ani nie uruchamia ponownej analizy historii.

- **Instancja prywatna.** Dostęp zależy od zaufanego lokalnego proxy Tailscale, hosta i tożsamości. Stan, cytaty źródeł, potwierdzenia, historia i kopie SQLite są prywatne. Do Google trafiają pola wpisu i dane techniczne potrzebne do jego obsługi. Przekazywana do modelu projekcja tekstów nadal może zawierać dane osobowe. Eksport Netdata zawiera techniczne miary i kody. [Kontrakt panelu](contracts.md#panel-podgląd-i-granice-danych) opisuje zabezpieczenia.
- **Podgląd rzeczywistej instancji.** Korzysta z zapisanych źródeł i bieżącego odczytu Google. Może wywołać planer. Zapisany podgląd ma własny czas i nie upoważnia do zastosowania go w późniejszym stanie.
- **Środowiska testowe.** [Demo](testing.md) korzysta z przygotowanej odpowiedzi i tymczasowej bazy. [Ewaluacja](evaluation.md) odtwarza zdarzenia w osobnym stanie. Kod dawnego wykonawcy i jego [instrukcja testowa](../tests/legacy_schemas/executor.md) służą regresji. [Historyczna instrukcja eksperymentu](../local_eval/agenda_plan_stage71.md) nie steruje bieżącą synchronizacją.
