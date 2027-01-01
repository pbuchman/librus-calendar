# Od czystego repozytorium do sprawdzonej zmiany

[Mapa projektu](README.md) · [Zasady dla agentów](../AGENTS.md) · [Testy i demo](testing.md)

## Środowisko lokalne

Uruchamiaj polecenia z katalogu głównego projektu w powłoce Bash lub Zsh. Potrzebujesz Git, Pythona 3.12 z `venv` i `pip`, dostępu do pakietów przy instalacji oraz lokalnego portu do demo. [Metadane pakietu](../pyproject.toml) dopuszczają Python od 3.12. CI używa 3.12 na Ubuntu 24.04. Zacznij od tej samej wersji i pełnego [zestawu zależności](../requirements.lock).

Na macOS przykłady zakładają zainstalowany [Homebrew](https://brew.sh/). W nowym środowisku zainstaluj brakujące narzędzia przez `brew install python@3.12 coreutils`. Dla Pythona zarządzanego przez uv możesz użyć `uv python install 3.12`. Wybierz dostępny interpreter i utwórz środowisko w nowym klonie.

```sh
PYTHON=python3.12
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  PYTHON="$(uv python find 3.12)"
fi
"$PYTHON" --version
"$PYTHON" -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip check
```

Na macOS wykonaj dodatkowo w każdej powłoce testowej poniższe polecenia. Testy ścieżek do stanu odrzucają dowiązania, m.in. `/var` i `/tmp`. Testy instalatorów korzystają z linuksowego `stat -c`. Przy innym sposobie instalacji podaj odpowiedni katalog z GNU `stat` pod tą nazwą.

```sh
if [ "$(uname -s)" = Darwin ]; then
  export TMPDIR="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
  export PATH="$(brew --prefix coreutils)/libexec/gnubin:$PATH"
  stat --version
fi
export PYTHONDONTWRITEBYTECODE=1
.venv/bin/python -m unittest discover -s tests -p 'test_direct_worker.py' -v
.venv/bin/python scripts/ui_fixture.py --scenario default
```

Po przejściu krótkiego testu otwórz [panel demo](http://127.0.0.1:8795). Zatrzymaj go przez Ctrl+C. [Scenariusze testowe](testing.md) opisują pozostałe widoki, ręczne sprawdzenia, opcjonalne Node.js i Playwright oraz diagnostykę. Do uruchomienia demo i [odtworzenia fikcyjnej historii](evaluation.md#testy-offline) wystarczy to samo środowisko. Nie potrzeba konfiguracji instancji, kont, sekretów ani prywatnych danych.

Listę poleceń sprawdzisz offline przez `.venv/bin/python -m app.cli --help`. Pomoc oznacza wycofane polecenia `reanalyze` i `source-activate` jako `Retired`. Przed rzeczywistym `sync`, `sync --dry-run` lub `agenda-preview` sprawdź [warunki i skutki](operations.md#pierwsze-uruchomienie-i-zmiany-powiązania-oauth). Nawet podgląd może wywołać płatny model.

W testach CLI stosuj [izolację konfiguracji instancji](testing.md#testy-jednostkowe-i-integracyjne) również przy uruchamianiu pojedynczego testu. Samo przekazanie fikcyjnego `AppConfig` lub ścieżki `--state` pozostawia domyślną lokalizację plików Google i SentryBox.

## Praca nad zmianą

1. Sprawdź repozytorium, gałąź i lokalny stan. Uszanuj cudze zmiany. Ustal oczekiwany efekt według [produktu](product.md) i [decyzji](decisions.md). Wskaż bieżący wynik, potrzebne dowody i rozdziały, które mogą się zmienić.
2. Przy usterce odtwórz problem na możliwie małym, fikcyjnym przykładzie. Sprawdź istniejące testy. Popraw je albo dodaj brakujący przypadek, potwierdź przyczynę i wynik po zmianie. Rozdziel błędną interpretację tekstu od wadliwego zapisu poprawnego planu.
3. Przy delegowaniu stosuj [reguły wyboru agenta](../AGENTS.md). Przekaż cel, ograniczenia, odpowiedzialność za pliki, testy i dokumentację. Oddziel pliki równoległych zmian. Agent prowadzący rozstrzyga rozbieżności i sprawdza całość.
4. Uzupełnij obowiązujący opis w tej samej zmianie. Przy zmianie sposobu pracy popraw też instrukcje i skille. Nie zapisuj rozmowy jako nowej specyfikacji. Uzasadnienie istotnej decyzji i jej poprzedniczkę wpisz do rejestru.
5. Uruchom testy celowane, następnie pełne kontrole. Obejrzyj także nowe pliki poza indeksem Git. Przy istotnej zmianie poproś innego agenta o przegląd rzeczywistego diffu, testów i dokumentacji. Po poprawkach ponów właściwe kontrole i sprawdzenie końcowej rewizji.

## Interfejs

[Przewodnik Material 3 Expressive](material.md) obejmuje panel, prywatny DEV i lokalną ewaluację. Testy Pythona sprawdzają rejestr z kodem, a krok Chrome w CI bada syntetyczne stany bez kont. Przed zmianą wspólnej roli odtwórz też wszystkich jej odbiorców w pełnym audycie lokalnym.

## Jak dobrać dowód

| Zadanie | Zacznij w | Co wykazać |
| --- | --- | --- |
| Brak źródła lub błędna klasa | [Kolektory](../app/source_collectors.py), [odbiorcy](../app/source_audience.py) | [Test odbiorców](../tests/test_source_audience.py) odróżnia brak dowodu od prawidłowej klasy. Zweryfikuj wpływ luki na plan. |
| Model myli obowiązek z ofertą | [Instrukcja](../app/schemas/agenda_plan.md), [ścieżka planera](architecture.md#gdzie-zmienić-interpretację-wiadomości) | [Test planu](../tests/test_calendar_first_agenda.py) oraz [ocena od tekstu do wpisów](evaluation.md). Sam test podstawionej odpowiedzi nie dowodzi poprawy rozumienia. |
| Zapis zmienia ręcznie poprawioną godzinę | [Agenda](../app/agenda.py), [stan i operacje](../app/core.py), [adapter Google](../app/google_calendar.py) | [Test edycji](../tests/test_calendar_edits.py), ochrona przy zmianie wersji wpisu i [odczyt po niepewnym zapisie](../tests/test_timeout_retry.py). |
| Problem z dniem wpisu lub alarmem | [Logistyka](../app/calendar_logistics.py), [harmonogram](../app/reminder_schedule.py) | [Data i czas](../tests/test_calendar_timing.py), [chwila alarmu](../tests/test_reminder_schedule.py) i wynikowy zapis po obu stronach granicy czasowej. |
| Panel decyzji | [Widok](../app/agenda_view.py), [formularz](../app/review_form.py), [szablony](../app/templates) | [Testy ofert](../tests/test_offer_web.py), demo i przeglądarka. Sprawdź dostępność, zapis po kliknięciu i stan po odświeżeniu. |
| Alarm operatora lub wdrożenie | [Monitoring](../app/monitoring.py), [wdrożenie](../scripts/deploy.py) | [Testy monitoringu](../tests/test_monitoring.py) i [instalacji](../tests/test_deployment.py). Weryfikacja działającego środowiska wymaga właściwego zakresu [operacji](operations.md). |

## Kontrola dokumentacji

[Skrypt](../scripts/check_docs.py) korzysta z biblioteki standardowej Pythona. Zwykłe uruchomienie sprawdza strukturę, lokalne odsyłacze i kotwice Markdown, osiągalność rozdziałów z indeksu, wycofane ścieżki i mapę obszarów. Dla kontroli wpływu wybierz aktualną bazę PR. W przykładach jest nią lokalna referencja `origin/main`.

```sh
.venv/bin/python scripts/check_docs.py
.venv/bin/python scripts/check_docs.py --base origin/main --working-tree
.venv/bin/python scripts/check_docs.py --base origin/main
```

Druga komenda obejmuje zmiany względem wspólnego przodka, w tym indeks, katalog roboczy i nowe pliki projektu. Git pomija ignorowane pliki spoza indeksu. Kontrola omija też nieśledzone katalogi ukryte w katalogu głównym poza `.agents` i `.github`. Dla plików włączonych do Git to wyłączenie nie działa. Trzecia sprawdza zmiany w commitach do `HEAD`. Uruchamiaj ją na sprawdzanej rewizji. Aby odtworzyć kontrolę opisu, dodaj `--pr-body "$PLIK_PR"` do polecenia z bazą. Ustaw `PLIK_PR` na ścieżkę do lokalnego pliku UTF-8 z treścią PR.

Mapa `AREAS` w [skrypcie kontroli](../scripts/check_docs.py) przypisuje pliki do obszarów i wskazuje rozdziały uwzględniane przez automat. Dla każdego dotkniętego obszaru potrzebna jest zmiana właściwego dokumentu lub konkretne uzasadnienie braku wpływu. Dla plików planera użyj `planner`, panelu `ui`, pozostałego kodu aplikacji `runtime`, integracji i wdrożeń `operations`, ewaluacji `evaluation`, testów i narzędzi demo `tests`, narzędzi projektu i CI `tooling`, a dla instrukcji agentów `skills`. Dla planera skrypt uwzględnia m.in. opis ewaluacji, a dla panelu również opis scenariuszy testowych. Przy nakładających się zakresach obowiązuje pierwsze dopasowanie w skrypcie. Nowe pliki źródłowe poza mapą wymagają przypisania. Przy zmianie ścieżek sprawdź ich klasyfikację i [testy kontroli](../tests/test_check_docs.py). Automat potrafi wykryć zmianę jednego pasującego pliku. Agent i recenzent odpowiadają za **wszystkie** rozdziały, których treść się zmienia.

W [szablonie PR](../.github/pull_request_template.md) uzupełnij sekcję o dokładnym nagłówku pokazanym poniżej. Wskaż zmienione dokumenty. Dla każdego obszaru bez zmiany dokumentacji dodaj oddzielny wiersz z nazwą obszaru, rzeczywiście zmienionym plikiem i uzasadnieniem w co najmniej pięciu słowach. Przykład dla zmiany panelu oraz porządkowania testu w tym samym PR.

```md
## Wpływ na dokumentację

W `docs/product.md` opisano nową etykietę przycisku decyzji.
- `tests` — `tests/test_core.py` — Zmieniono tylko nazwę zmiennej lokalnej w istniejącym teście.
```

Pusty komentarz, samo zaznaczenie pola ani „brak wpływu” nie wystarczą. O tym, czy uzasadnienie jest prawdziwe, decyduje review. Dla dokumentacji przygotowanej lokalnie opisz ten sam wpływ w raporcie.

## Pełna kontrola i publikacja

```sh
git diff --check
git diff --cached --check
bash -n scripts/install_linux.sh
bash -n deploy/install-librus-monitor.sh
.venv/bin/python scripts/check_docs.py --base origin/main --working-tree
.venv/bin/python scripts/run_tests.py
.venv/bin/python scripts/check_public_tree.py --working-tree --all-history --check-commit-identity
```

Jeżeli uzasadniasz brak zmiany dokumentacji, użyj przy tej kontroli również `--pr-body`. Przy zmianie interfejsu przejdź odpowiednie [testy przeglądarkowe](testing.md#playwright-i-zrzuty-ekranu).

- **Publiczne źródła.** [Skaner](../scripts/check_public_tree.py) obejmuje pliki robocze, indeks i całą lokalnie osiągalną historię. Sprawdź też ręcznie treść, metadane i piksele obrazów. Prywatną listę dodatkowych wzorców można podać przez `--denylist` z pliku poza repozytorium. Wyjaśnij każdy alarm, także na innej gałęzi. Czysty klon z pełną historią publiczną i nałożoną zmianą pomaga ustalić zakres. Nie wyłączaj kontroli, nie publikuj prywatnej gałęzi ani nie przepisuj historii w celu przejścia testu.
- **Tożsamość.** Przed operacją zweryfikuj docelowe repozytorium i konto. Dla tego projektu na maszynie właściciela to `pbuchman/librus-calendar` i konto `pbuchman`. Dla uwierzytelnionych operacji `gh` sprawdzaj rzeczywiste konto w środowisku danego procesu. Osobno sprawdzaj tożsamość transportu Git. Przed commitem zweryfikuj lokalnie nazwę i adres autora oraz zatwierdzającego, także przy scalaniu. Dla nowych commitów projekt wymaga adresu `PROJECT_COMMIT_EMAIL` z kodu skanera. W tagu z adnotacją skaner dopuszcza ten sam adres wyłącznie w polu e-mail nagłówka `tagger`. Nazwa autora, treść adnotacji i pozostałe metadane podlegają pełnej kontroli. Nie wklejaj poświadczeń ani prywatnych danych do opisu PR, logów lub komend.
- **CI.** [Testy i prywatność](../.github/workflows/ci.yml) weryfikują źródła, historię, tożsamości i instalatory. Po testach powstaje wheel dla konkretnego SHA. [Dokumentacja](../.github/workflows/docs.yml) działa osobno na PR, także po edycji opisu. Na `main` i przy ręcznym uruchomieniu sprawdza strukturę.
- **Scalanie.** Oprzyj PR na aktualnym `main`. Przed scaleniem rozwiąż wszystkie wątki recenzji i potwierdź sukces zadań `validate` oraz `Sprawdź dokumentację` dla tego samego aktualnego SHA gałęzi PR. Akceptacja drugiej osoby na GitHub jest opcjonalna. Jeśli masz autoryzację i reguły ochrony gałęzi na to pozwalają, preferuj zwykły push fast-forward zrecenzowanego i sprawdzonego SHA na `main`. Zachowuje to tożsamość autora i zatwierdzającego wymaganą przez [skaner źródeł](../scripts/check_public_tree.py) i umożliwia [ponowne użycie wheel](../scripts/ci_artifact.py) dla tej rewizji.
- **Zakończenie.** Przy zleconej publikacji potwierdź, że GitHub oznaczył PR jako scalony, a `main` wskazuje oczekiwany SHA. Sprawdź oba zadania CI dla tego SHA na `main`. Wskaż zmienione rozdziały, wyniki, ograniczenia i czynności wymagające odrębnej zgody. Zakres wdrożenia wynika z polecenia właściciela i [procedury wydania](operations.md#rutynowe-wydanie-dev-i-prod).

## Wersja pakietu i GitHub Release

Przy zleceniu wersjonowanego wydania sprawdź bieżące tagi i publikacje. W PR ustaw nowy numer w [metadanych pakietu](../pyproject.toml). Dla nowej funkcji zwiększ drugą liczbę i wyzeruj trzecią, dla poprawki zwiększ trzecią. Użyj wolnego numeru. Nie przesuwaj opublikowanych tagów.

1. Po scaleniu i zielonym CI dla końcowego SHA na `main` zweryfikuj [archiwum z CI](../scripts/ci_artifact.py), nazwę, wersję w metadanych wheel, listę zasobów i SHA-256 samego pliku wheel. Suma archiwum pobranego z Actions i suma pliku wewnątrz dotyczą dwóch różnych obiektów.
2. Utwórz tag `vX.Y.Z` na tym samym SHA i opublikuj GitHub Release z opisem dla użytkownika, odnośnikiem do PR i zweryfikowanym pakietem. Przed publikacją sprawdź treść, metadane i pliki pod kątem prywatności. Nie publikuj danych instalacji ani prywatnych raportów.
3. Odczytaj z GitHuba cel tagu, status i adres wydania. Sprawdź nazwę oraz sumę kontrolną udostępnionego pakietu względem CI. Po niepewnym wyniku najpierw sprawdź, co już istnieje. Poprawkę wydanego kodu opublikuj pod nowym numerem.

[Instalacja na serwerze](operations.md#rutynowe-wydanie-dev-i-prod) nadal korzysta z kontrolowanego przez CI pakietu dla pełnego SHA. Odbiór wdrożenia zapisz oddzielnie od potwierdzenia publikacji.
