# Generator Makiet 3D (LOD-1) z Danych GUGIK 🇵🇱

Automatyczny skrypt w języku Python do pobierania, przetwarzania i generowania trójwymiarowych makiet przestrzennych z otwartych danych Głównego Urzędu Geodezji i Kartografii (GUGIK). Skrypt integruje dane wektorowe, rastrowe oraz chmury punktów LiDAR.

## 🚀 Możliwości Skryptu

Projekt wykonuje w pełni automatyczny ciąg technologiczny:
1. **Pobieranie danych:** Odpytuje usługi WFS Geoportalu i pobiera odpowiednie arkusze NMT, NMPT, BDOT10k oraz chmury punktów LiDAR (`.laz`) dla zadanego obszaru (BBOX).
2. **Przetwarzanie (Clipping):** Łączy kafelki rastrowe w mozaiki i precyzyjnie przycina wszystkie zbiory danych (rastry, wektory i chmury) do kształtu poligonu wejściowego.
3. **Generowanie 3D:**
   * **Drzewa:** Ekstrakcja wysokiej roślinności z LiDAR i kolorowanie punktów na zielono (`.las`).
   * **Grunt (TIN):** Automatyczna decymacja i triangulacja (Delaunay) punktów gruntu do lekkiej, brązowej siatki trójkątów (`.obj`).
   * **Budynki (LOD-1):** Wytłaczanie (extrusion) obrysów budynków 2D do przestrzennych brył na podstawie wysokości z NMT (podstawa) i NMPT (płaski dach), z zapisem do formatu `.obj` (kolor czerwony).

## ⚠️ Ważne informacje o danych

Aby skrypt zadziałał poprawnie i wydajnie, miej na uwadze poniższe założenia:
* **Układ odniesienia i układ wysokościowy:** Twój wejściowy poligon ograniczający (plik `.gpkg`) musi być zapisany w płaskim układzie współrzędnych **EPSG:2180 (PUWG 1992)**. Skrypt automatycznie filtruje usługi WFS i pobiera wyłącznie dane opierające się o układ wysokościowy **EVRF-2007**.
* **Optymalna wielkość obszaru:** Zaleca się generowanie makiet dla obszarów wielkości **małego miasta, dzielnicy lub osiedla** (najlepiej takich, które pokrywają się z maksymalnie kilkoma sekcjami danych GUGIK). Podanie zbyt dużego poligonu może sprawić, że pobieranie plików potrwa bardzo długo, a etap triangulacji chmury punktów wyczerpie pamięć RAM.

## 🛠️ Wymagania i Instalacja

Skrypt do poprawnego działania wymaga środowiska Python 3.8+ oraz bibliotek przestrzennych (testowany na Pythonie 3.13.3).

1. Sklonuj repozytorium na swój dysk.

```bash
git clone https://github.com/Szczoopak/gugik-3d-generator.git
```

2. Zaleca się utworzenie wirtualnego środowiska (`.venv`).
3. Zainstaluj wymagane pakiety uruchamiając komendę w terminalu:

```bash
pip install -r requirements.txt
```

> **Uwaga:** Pakiet `laspy` instalowany jest z rozszerzeniem `lazrs`, które jest niezbędne do dekompresji skompresowanych chmur punktów wydawanych przez GUGIK.

## ⚙️ Jak używać? (Uruchamianie)

Skrypt działa jako narzędzie wiersza poleceń (CLI). Nie musisz edytować kodu, aby go użyć – wszystkie parametry przekazujesz w terminalu. Został on przygotowany tak, by można było go od razu przetestować na dołączonych danych.

### Szybki start (Dane testowe)

W folderze `data/` repozytorium znajduje się przykładowy plik z poligonem. Aby przetestować działanie skryptu "prosto z pudełka", uruchom:

```bash
python wizualizacja.py "data/poligon_ograniczajacy_kowalewo.gpkg"
```

*(Domyślnie skrypt utworzy w miejscu uruchomienia foldery `Dane/` na pliki surowe oraz `Gotowe/` na wygenerowane modele).*

### Podstawowe uruchomienie (Własny plik)

Aby wygenerować model dla własnego obszaru, podaj ścieżkę do swojego pliku `.gpkg`:

```bash
python wizualizacja.py "C:\Sciezka\Do\Pliku\twoj_poligon.gpkg"
```

### Zaawansowane uruchomienie (Własne foldery)

Jeśli chcesz, aby surowe dane oraz gotowe modele zapisały się w innych, konkretnych folderach (np. na innym dysku), użyj flag `-d` (dane) oraz `-g` (gotowe):

```bash
python wizualizacja.py "data/poligon_ograniczajacy_kowalewo.gpkg" -d "D:\MojeDane" -g "D:\MojeModele3D"
```

### Menu pomocy

Aby wyświetlić wszystkie dostępne opcje i pełną instrukcję w terminalu, wpisz:

```bash
python wizualizacja.py -h
```

## 📁 Struktura Wyników

Po udanym wykonaniu skryptu, we wskazanym folderze wynikowym (domyślnie `Gotowe/`) znajdziesz m.in.:

- `Drzewa_model.las` (chmura punktów drzew)
- `Grunt_model.obj` oraz `Grunt_model.mtl` (siatka terenu z zapisanym brązowym materiałem)
- `Budynki_model.obj` oraz `Budynki_model.mtl` (bryły budynków 3D w kolorze czerwonym)

## 👁️ Wizualizacja

Aby obejrzeć efekt końcowy:

1. Pobierz i zainstaluj darmowy program otwartego oprogramowania [CloudCompare](https://www.cloudcompare.org/).
2. Przejdź do folderu wynikowego (np. `Gotowe/`).
3. Zaznacz pliki `Drzewa_model.las`, `Grunt_model.obj` oraz `Budynki_model.obj`.
4. Przeciągnij i upuść (Drag & Drop) wszystkie 3 pliki jednocześnie do okna programu CloudCompare.

> **Ważne:** Gdy program zapyta o "Global Shift" (Przesunięcie globalne) ze względu na duże wartości współrzędnych PUWG 1992, koniecznie kliknij **Yes / Apply All**, aby modele poprawnie nałożyły się na siebie w przestrzeni.