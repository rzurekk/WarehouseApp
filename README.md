# Magazyn – Aplikacja Magazynowa (Python + Flask-AppBuilder + PostgreSQL)

Lekka aplikacja magazynowa dla jednego magazynu z lokalizacjami typu **regał / półka / strefa**, systemem **rezerwacji materiałów pod inwestycje**, spersonalizowanymi widokami **PZ**, **WZ** i **ZW** (ścisła metoda **FIFO**), rolą **TylkoOdczyt**, automatycznym codziennym backupem bazy oraz remanentem, zbudowana na **Python 3.12**, **Flask-AppBuilder 5**, **Flask-Migrate (Alembic)** i **PostgreSQL 16**.

## Główne funkcje

- **Ciemny motyw w szarej kolorystyce (domyślny) + przełącznik Jasny / Ciemny** – przycisk przełączania w górnym pasku nawigacji, zapamiętywany w `localStorage`.
- **Katalog produktów i kody kreskowe** – produkty z kodami **SKU**, kodami kreskowymi (**EAN-13 / Code128** z podglądem i wydrukiem etykiety SVG), kategoriami, jednostkami miary oraz progiem stanu minimalnego (bez ręcznej ceny – wycena wynika wyłącznie z dokumentów `PZ`).
- **1 magazyn z lokalizacjami (Strefa / Regał / Półka)** – stany magazynowe prowadzone per lokalizacja z podziałem na **Stan fizyczny**, **Zarezerwowane**, **Stan wolny** oraz **Średnią ważoną cenę netto i wartość księgową z dokumentów**.
- **Osobne spersonalizowane dokumenty w formacie `TYP/numer/rok` (`PZ/0001/2026`, `WZ/0001/2026`, `ZW/0001/2026`) – ścisła metoda FIFO**:
  - **Przyjęcia (PZ)** – dedykowany widok z polami dostawcy (nazwa firmy, NIP, nr faktury) i obowiązkową **ceną jednostkową netto** na pozycjach; zatwierdzenie tworzy partie **FIFO** (`StockLot`) powiązane z dokumentem `PZ`,
  - **Wydania (WZ)** – dedykowany widok bez pól dostawcy i bez ręcznej ceny; wydanie ściśle rozlicza najstarsze partie `PZ` (z pełną historią alokacji `PZ → WZ`), posiada opcjonalną **Inwestycję**, **Przeznaczenie**, automatycznie zapisywaną **Osobę wydającą** (zalogowany użytkownik) oraz osobne pole **Osoba pobierająca**,
  - **Zwroty z produkcji (ZW)** – dedykowany widok powiązany z zatwierdzonym dokumentem źródłowym `WZ`; umożliwia pełny lub częściowy zwrot niewykorzystanych materiałów na pierwotne partie **FIFO** (`StockLot`), automatycznie koryguje koszt netto przypisanej inwestycji oraz posiada osobny szablon PDF (`ZWROT Z PRODUKCJI (ZW)`),
  - *(celowo zrezygnowano z dokumentów `MM`, ponieważ przy 1 magazynie małego kalibru przesunięcia międzymagazynowe nie mają uzasadnienia księgowego i niepotrzebnie komplikują interfejs)*.
  - obsługa statusów (`Szkic → Zatwierdzony → Anulowany/Storno`), transakcyjne blokady współbieżności (`SELECT ... FOR UPDATE`), atomowa numeracja (`document_sequences`), walidacja wolnych stanów i rejestr ruchów (`StockMovement`).
- **System rezerwacji materiałów pod inwestycje** – rezerwacja określonej ilości towaru w lokalizacji pod wybraną inwestycję **bez wydawania go z magazynu** (towar zostaje fizycznie na regale, ale jest zablokowany przed innymi wydaniami/rezerwacjami); jednym kliknięciem można rezerwację **zwolnić** albo **zrealizować (utworzyć i zatwierdzić WZ)**.
- **Inwestycje i raport wartości materiałów** – śledzenie wydań (`WZ`), zwrotów (`ZW`), kosztu netto (`WZ - ZW`), aktywnych rezerwacji i budżetu oraz raport z filtrowaniem i eksportem do Excela/CSV.
- **Role i uprawnienia (`Admin` + `TylkoOdczyt`)** – automatycznie synchronizowana rola **TylkoOdczyt** (podgląd list, szczegółów, raportów, wykresów, PDF/Excel/CSV bez możliwości dodawania, edycji, usuwania ani zatwierdzania dokumentów czy remanentów).
- **Remanent (Inwentaryzacja)** – arkusze `REM/0001/2026` dla całego magazynu, wybranej strefy lub lokalizacji; szybkie wpisywanie stanów z natury w jednej tabeli, podgląd nadwyżek/niedoborów i automatyczna korekta stanów przy zamknięciu.
- **Alerty niskiego stanu, Dashboard, Wykresy (FAB Charts) i Eksporty (PDF / Excel / CSV)** – generowanie oficjalnych wydruków PDF (z polskimi znakami, rozkładem FIFO i polami podpisów) dla dokumentów `PZ`, `WZ`, `ZW`, protokołów remanentowych oraz raportów inwestycji.
- **Automatyczny backup bazy PostgreSQL codziennie o 24:00 (00:00)** – dedykowany kontener `backup` zapisujący skompresowane kopie `.sql.gz` w katalogu `./backups/` (retencja 30 dni, strefa czasowa `Europe/Warsaw`), a port bazy danych ograniczony jest do `127.0.0.1:5432`.

## Szybkie uruchomienie (Docker Compose)

```bash
cp .env.example .env
docker compose up -d --build
```

Aplikacja dostępna jest pod adresem **http://localhost:2727**:
- konto administratora: `admin` / `admin`
- konto tylko do odczytu (rola `TylkoOdczyt`): `podglad` / `podglad`

## Migracje bazy danych (Alembic / Flask-Migrate)

```bash
docker compose exec web env FLASK_APP=app.wsgi:app flask db current
docker compose exec web env FLASK_APP=app.wsgi:app flask db migrate -m "opis zmiany"
docker compose exec web env FLASK_APP=app.wsgi:app flask db upgrade
```

## Ręczne uruchomienie backupu bazy danych

Automatyczny backup wykonuje się codziennie o północy (`0 0 * * *`, `Europe/Warsaw`) do katalogu `./backups/`. Kopię można też wykonać ręcznie w dowolnej chwili:

```bash
docker compose exec backup /scripts/backup.sh
```

## Testy automatyczne

```bash
docker compose exec web pytest -v
```
