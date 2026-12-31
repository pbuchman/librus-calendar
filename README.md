# Librus Calendar

## Jaki problem pomogła mi rozwiązać ta aplikacja?

Żeby zaplanować tydzień dziecka, musiałem zebrać informacje z wiadomości, ogłoszeń i terminarza w Librusie. Nawet przy jednej wycieczce sprawdzałem kilka miejsc, ręcznie przepisywałem terminy do kalendarza i pilnowałem, czy szkoła czegoś nie zmieniła.

**Teraz w Kalendarzu Google widzę, do kiedy oddać zgodę, o której jest zbiórka i kiedy dziecko wróci.** Librus Calendar co godzinę sprawdza, co zmieniło się w systemie Librus Synergia. Model AI rozpoznaje w tekście terminy i obowiązki, a aplikacja tworzy lub aktualizuje wydarzenia i przypomnienia.

**[Dokumentacja](docs/README.md)** · [Przykłady dla rodziców](docs/product.md) · [Praca nad kodem](docs/development.md) · [Material 3 Expressive](docs/material.md) · [Testy i demo](docs/testing.md) · [Uruchomienie aplikacji](docs/operations.md)

## Jak wygląda taki tydzień?

Lokalne demo pokazuje na fikcyjnych danych, jak wyglądałby tydzień po synchronizacji. Nie łączy się z Librusem, Kalendarzem Google ani modelem AI.

- **Czwartek, 7 marca.** Do 18:00 trzeba oddać podpisaną zgodę na wyjście. Przypomnienie wypada w środę wieczorem.
- **Piątek, 8 marca.** Wiadomość, ogłoszenie i terminarz opisują to samo wyjście do planetarium. W kalendarzu mam jeden wpis od zbiórki o 8:30 do powrotu o 12:00.

Jeśli szkoła przesunie zbiórkę na 8:15, aplikacja poprawi godzinę w tym samym wpisie. Gdy źródła podają sprzeczne godziny i nie wiadomo, która jest aktualna, model ma wybrać wcześniejszą, oznaczyć wpis `[Do sprawdzenia]` i pokazać obie godziny w opisie.

## Co wymaga mojej decyzji?

Jeśli wcześniej sam poprawiłem godzinę w kalendarzu, aplikacja poprosi mnie o zgodę na jej zmianę. W panelu mogę też sprawdzić, skąd wziął się termin i czy synchronizacja się udała. Nadal sam odpowiadam szkole i zapisuję dziecko na zajęcia.

Panel otwiera się na **Agendzie**. W demo wyróżnia szkolenie z pierwszej pomocy, ponieważ jego pierwsza dostępna opcja wygaśnie najwcześniej. **Jeszcze 3** prowadzi do pełnej listy. Pozostałe decyzje dotyczą warsztatów robotyki i dwóch spotkań teatralnych. Licznik przy **Decyzjach** obejmuje wszystkie cztery. Niżej w agendzie wyjście do planetarium ma status **W kalendarzu**. Na [przykładzie z telefonu](docs/assets/agenda-priority.png) widać, jak wygląda przesunięcie spotkania z 16:00 na 17:00 przy trzech oczekujących decyzjach.

![Agenda na danych fikcyjnych z wyróżnionym wyborem terminu szkolenia i najbliższymi wpisami](docs/assets/agenda.png)

[Zobacz na zrzutach ekranu, jak wiadomość z Librusa trafia do kalendarza](docs/testing.md#demo-na-ekranach).

## Uruchom demo lokalnie

Potrzebujesz Pythona 3.12. W katalogu głównym repozytorium wykonaj poniższe polecenia. Jeśli używasz macOS lub polecenie `python3.12` jest niedostępne, zacznij od [przygotowania środowiska](docs/development.md#środowisko-lokalne).

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install \
  -r requirements.lock
.venv/bin/python scripts/ui_fixture.py
```

Otwórz [panel demo](http://127.0.0.1:8795). Nie potrzebujesz kont ani kluczy API. Zegar wskazuje 6 marca 2030 r. Naciśnij `Ctrl+C` w terminalu, aby zatrzymać serwer i usunąć tymczasową bazę danych.

## Zanim podłączysz prawdziwe konta

Librus Calendar to nieoficjalny projekt. Korzysta z nieudokumentowanych interfejsów Librusa. Czyta tekst, pomija załączniki i nie otwiera odnośników. Synchronizacja może oznaczyć wiadomości jako przeczytane.

**Nawet sam podgląd na prawdziwym koncie może odczytać Kalendarz Google, przesłać treść szkolnych wiadomości do dostawcy modelu AI i wygenerować koszty.**

Dane logowania, pliki bazy i prawdziwe wiadomości przechowuj poza repozytorium. Przed podłączeniem kont przeczytaj [opis przepływu danych i zasad prywatności](docs/architecture.md) oraz [instrukcję obsługi](docs/operations.md).

[Instrukcje dla agentów](AGENTS.md) · [Licencja MIT](LICENSE)
