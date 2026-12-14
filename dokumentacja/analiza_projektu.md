# Analiza projektu Magazyn dla średniej firmy produkcyjnej (1 magazyn materiałów)

Poniższa ocena obejmuje architekturę, model danych, ergonomię pracy (UX), logikę księgowo-magazynową oraz gotowość produkcyjną obecnej wersji aplikacji dla **średniej firmy z jednym magazynem materiałów wydawanych na produkcję / inwestycje**.

---

## 1. Mocne strony obecnego projektu

| Obszar | Co działa bardzo dobrze | Gdzie w kodzie |
|---|---|---|
| **Ścisła księgowość FIFO** | Każda `PZ` tworzy warstwę `StockLot` z ceną zakupu i datą, a `WZ` rozlicza najstarsze partie (`FifoAllocation`). Koszt każdej inwestycji/zlecenia ma 100% pokrycie w konkretnych fakturach `PZ`. | [models.py](../app/models.py), [inventory.py](../app/services/inventory.py) |
| **Brak sztucznej ceny na produkcie** | Cena netto trafia do systemu wyłącznie przez `PZ`, dzięki czemu nie ma rozjazdu między „ceną katalogową” a faktycznymi fakturami zakupu. | [catalog.py](../app/views/catalog.py), [inventory.py](../app/services/inventory.py) |
| **Spersonalizowane procesy `PZ` i `WZ`** | Osobne widoki i formularze bez zbędnych pól, usunięcie niepotrzebnego `MM` dla 1 magazynu, automatyczna **Osoba wydająca** oraz osobne pola **Przeznaczenie** i **Osoba pobierająca**. | [documents.py](../app/views/documents.py) |
| **System rezerwacji z ochroną wolnego stanu** | Produkcja/planowanie może zablokować materiał pod inwestycję bez zdejmowania go ze stanu fizycznego; system pilnuje stanu wolnego i pozwala zrealizować rezerwację 1 kliknięciem do `WZ`. | [reservations.py](../app/services/reservations.py) |
| **Remanent spięty z FIFO** | Szybki formularz spisu z natury w jednej tabeli, podgląd nadwyżek/niedoborów oraz korekty zgodne z kolejką FIFO. | [stocktake.py](../app/services/stocktake.py), [stocktake_summary.html](../app/templates/stocktake_summary.html) |
| **Wydruki, kody i eksporty** | Natywne PDF (z polskimi znakami, rozkładem FIFO i podpisami), Excel `.xlsx`, CSV, etykiety kodów kreskowych SVG oraz wykresy FAB Charts. | [pdf.py](../app/services/pdf.py), [exports.py](../app/services/exports.py) |
| **Czysta separacja warstw i testy** | Logika biznesowa jest oddzielona od widoków FAB (`app/services/`), a kluczowe ścieżki (FIFO, storno, rezerwacje, remanent, PDF, sortowanie) pokrywa 9 testów automatycznych. | [test_inventory.py](../tests/test_inventory.py) |

---

## 2. Słabości i ryzyka (perspektywa średniej firmy produkcyjnej)

### A. Krytyczne – niezawodność, współbieżność i bezpieczeństwo danych

1. **Brak blokad transakcyjnych (`SELECT ... FOR UPDATE`) przy pracy wielu osób naraz**
   - W średniej firmie równolegle pracuje 2–5 osób (magazynierzy, planiści, biuro), a serwer działa na 2 workerach × 4 wątkach (`gunicorn`).
   - W [inventory.py](../app/services/inventory.py) równoczesne zatwierdzenie dwóch `WZ` na ten sam materiał może pobrać tę samą partię `StockLot` (wyścig danych / race condition), a równoczesne tworzenie dokumentów może wygenerować ten sam numer `WZ/0015/2026`.
2. **Brak systemu migracji bazy danych (Alembic / Flask-Migrate)**
   - Obecnie schemat aktualizowany jest przez `create_all()` oraz ręczne `ALTER TABLE` w [init_db.py](../app/init_db.py). Przy działającej bazie produkcyjnej każda rozbudowa modelu bez wersjonowanych migracji niesie ryzyko błędów schematu.
3. **Brak kopii zapasowych i konfiguracja typowo deweloperska w Dockerze**
   - W [docker-compose.yml](../docker-compose.yml) kontener bazy wystawia port `5432` na hosta, ma domyślne hasła w fallbacku, kod jest montowany wolumenem `.:/app`, brakuje automatycznego backupu (`pg_dump`) oraz reverse proxy z **HTTPS**.

### B. Wysokie – braki procesowe w magazynie obsługującym produkcję

4. **Brak dokumentu Zwrotu z produkcji (`ZW`)**
   - Na produkcji bardzo często pobiera się zapas (np. 100 mb przewodu lub 30 szt. złączek), zużywa 75 mb, a **25 mb wraca na magazyn**.
   - Obecnie można jedynie zrobić **storno całej `WZ`** (co nie działa przy zwrocie częściowym) albo wystawić sztuczne `PZ` (co zaburza raporty zakupów i nie obniża kosztu inwestycji/zlecenia).
5. **Zbyt wolny, wieloklikowy formularz wystawiania `PZ` i `WZ`**
   - Standardowy CRUD Flask-AppBuilder wymaga: utworzenia nagłówka → wejścia w podgląd → dodawania każdej pozycji w osobnym formularzu → powrotu → uruchomienia akcji „Zatwierdź”.
   - Przy 10–15 pozycjach na jednej fakturze `PZ` lub porannym wydaniu `WZ` dla kilku brygad produkcyjnych to główne wąskie gardło pracy magazyniera.
6. **Brak obsługi skanera kodów kreskowych (USB / kolektor) w procesie `WZ` i remanentu**
   - Aplikacja generuje etykiety kodów kreskowych, ale nie wykorzystuje ich operacyjnie – brakuje szybkiego pola „Zeskanuj kod kreskowy”, które od razu dodaje pozycję do `WZ` lub zwiększa ilość w arkuszu remanentowym.
7. **Brak ról i uprawnień biznesowych (RBAC)**
   - W [init_db.py](../app/init_db.py) tworzona jest tylko rola `Admin`. W średniej firmie magazynier nie powinien móc kasować historii, stornić zeszłomiesięcznych dokumentów ani zarządzać użytkownikami, a księgowość i planowanie potrzebują bezpiecznego trybu odczytu / rezerwacji.
8. **Brak lekkiego przenoszenia partii między półkami**
   - Usunięcie ciężkiego `MM` jest słuszne, ale przy 1 magazynie nadal zdarza się przeniesienie pozostałości partii z palety na inny regał lub konsolidacja półek – obecnie brakuje prostej akcji zmiany lokalizacji partii z wpisem w historii ruchów.
9. **Problem wydajności N+1 przy większej skali (1 000+ SKU)**
   - W [models.py](../app/models.py) właściwości wyliczane w Pythonie (`total_stock`, `total_reserved`, `total_value`, `reserved_quantity`, `total_material_value`) ładują powiązane kolekcje wiersz po wierszu. Przy kilku tysiącach produktów i kilkunastu tysiącach dokumentów listy FAB wyraźnie zwolnią.

### C. Średnie – specyfika produkcji i kontroli kosztów

10. **Wygasające rezerwacje (`expires_at`) nie zwalniają się automatycznie**
    - Pole `expires_at` na [MaterialReservation](../app/models.py) jest dziś wyłącznie informacyjne – przeterminowana rezerwacja wciąż blokuje wolny stan.
11. **Brak szablonów wydań / zestawów materiałowych (BOM)**
    - Jeśli produkcja wytwarza powtarzalne wyroby lub etapy, ręczne wpisywanie tych samych 15 komponentów na każdą `WZ` generuje pomyłki i nie daje szybkiej odpowiedzi na pytanie: *„Czy mamy komplet materiałów na wyprodukowanie 5 sztuk wyrobu X?”*.
12. **Brak obsługi dat ważności (FEFO) / numerów partii producenta i atestów**
    - Dla chemii budowlanej, klejów, żywic, farb czy materiałów z wymaganym atestem (np. stal, przewody) istotna jest data ważności oraz numer partii producenta na `StockLot`.
13. **Brak załączników do dokumentów (np. skan/PDF faktury do `PZ`)** oraz **brak pełnego dziennika audytu zmian** (kto zmienił stan minimalny, usunął szkic, zmienił budżet inwestycji).

---

## 3. Proponowana mapa rozwoju (do wspólnego wyboru)

Poniżej zestaw konkretnych rozwiązań pogrupowanych wg wartości biznesowej dla średniej firmy produkcyjnej. **Żadne z nich nie zostało jeszcze wprowadzone w kodzie.**

### Etap 1 – Największy zwrot w codziennej pracy (Quick Wins + Fundament)
1. **Szybki kreator `PZ` i `WZ` na jednym ekranie + obsługa skanera kodów kreskowych**
   - Jeden widok: nagłówek + dynamiczna tabela pozycji (dodawanie wierszy bez przeładowania, skanowanie EAN/SKU, podgląd bieżącego stanu wolnego i szacowanej wartości FIFO na żywo, przycisk „Zapisz i zatwierdź”).
2. **Dokument Zwrotu z produkcji (`ZW`)**
   - Wybór oryginalnego dokumentu `WZ` → wskazanie zwracanych ilości → towar wraca dokładnie na oryginalne partie FIFO i automatycznie obniża koszt przypisanej inwestycji/zlecenia.
3. **Gotowe role uprawnień (RBAC)**
   - Automatycznie tworzone role: `Magazynier`, `Produkcja / Planista`, `Księgowość (tylko odczyt)`, `Kierownik / Admin` z precyzyjnym podziałem uprawnień.
4. **Bezpieczeństwo współbieżności, migracje Alembic i backup**
   - Blokady `FOR UPDATE` przy pobieraniu partii FIFO, bezpieczna sekwencja numeracji dokumentów w PostgreSQL, wprowadzenie **Flask-Migrate (Alembic)** oraz skrypt automatycznego codziennego backupu `pg_dump`.

### Etap 2 – Ergonomia i niezawodność operacyjna
5. **1-klikowa akcja „Przenieś na inną półkę/regał” na partii FIFO**
   - Proste okno na widoku `Partie magazynowe (FIFO / PZ)`: wybór ilości i docelowej lokalizacji – zachowuje numer `PZ`, datę i cenę FIFO, zapisuje ślad w historii ruchów (bez tworzenia dokumentów `MM`).
6. **Automatyczna obsługa przeterminowanych rezerwacji + alerty na dashboardzie**
   - Wyróżnianie wygasłych rezerwacji i opcja ich automatycznego zwalniania po `expires_at` (lub jednym kliknięciem na dashboardzie).
7. **Optymalizacja zapytań SQL (likwidacja N+1)**
   - Przeniesienie agregacji stanów, rezerwacji i wartości na zapytania SQL / podzapytania lub zmaterializowane kolumny pomocnicze, żeby aplikacja płynnie obsługiwała 10 000+ pozycji.
8. **Załączniki PDF/JPG do `PZ`**
   - Możliwość podpięcia skanu faktury zakupu lub WZ dostawcy bezpośrednio pod dokument `PZ`.

### Etap 3 – Zaawansowane wsparcie produkcji i księgowości
9. **Szablony wydań / BOM (Zestawy produkcyjne) + sprawdzanie kompletacji**
   - Definiowanie receptur materiałowych (np. *Zestaw A = X + Y + Z*), sprawdzanie braków przed uruchomieniem zlecenia oraz generowanie rezerwacji lub `WZ` jednym kliknięciem dla N kompletów.
10. **Daty ważności (FEFO) i numery partii / atesty producenta na `StockLot`**
    - Alerty zbliżającego się terminu przydatności (np. 30 dni przed końcem) i opcjonalny wybór trybu FIFO vs FEFO per kategoria.
11. **Eksport księgowy / import `PZ` (CSV / KSeF XML) i REST API**
    - Import pozycji `PZ` bezpośrednio z faktury (oszczędność czasu przy fakturach z 50 pozycjami) oraz udostępnienie API dla programu księgowego/ERP.
