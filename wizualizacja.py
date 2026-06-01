import os
import io
import glob
import zipfile
import requests
import argparse
from datetime import datetime
import xml.etree.ElementTree as ET

import numpy as np
import geopandas as gpd
import rasterio
from rasterio.merge import merge
from rasterio.mask import mask
import laspy
from scipy.spatial import Delaunay
from shapely.geometry import Point, Polygon, MultiPolygon


# =====================================================================
# ETAP 1: WYSZUKIWANIE I POBIERANIE DANYCH Z GUGIK
# =====================================================================

def get_bbox_from_gpkg(filepath):
    """Wczytuje plik GPKG i zwraca BBOX obszaru (minx, miny, maxx, maxy)."""
    return gpd.read_file(filepath).total_bounds

def get_download_urls_from_wfs(wfs_url, layer_prefix, bbox_2180, check_evrf=True):
    current_year = datetime.now().year
    minx, miny, maxx, maxy = bbox_2180
    bbox_str = f"{miny},{minx},{maxy},{maxx},EPSG:2180"

    print(f"Przeszukiwanie roczników (od {current_year} w dół)...")
    for year in range(current_year, 2010, -1):
        layer_name = f"{layer_prefix}{year}" 
        params = {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": layer_name,
            "bbox": bbox_str
        }
        
        response = requests.get(wfs_url, params=params)
        
        if response.status_code == 200:
            try:
                it = ET.iterparse(io.BytesIO(response.content))
                for _, el in it:
                    _, _, el.tag = el.tag.rpartition('}') 
                root = it.root
            except ET.ParseError:
                continue

            members = root.findall('.//member')
            if members:
                valid_urls = []
                for member in members:
                    url_elem = member.find('.//url_do_pobrania')
                    if url_elem is None: url_elem = member.find('.//url')
                        
                    if url_elem is not None and url_elem.text:
                        if not check_evrf:
                            valid_urls.append(url_elem.text)
                            continue
                        
                        wys_elem = member.find('.//uklad_h')
                        if wys_elem is None: wys_elem = member.find('.//uklad_wys')
                        wsp_elem = member.find('.//uklad_xy')
                        if wsp_elem is None: wsp_elem = member.find('.//uklad_wsp')
                        
                        wys_text = wys_elem.text if wys_elem is not None else ""
                        wsp_text = wsp_elem.text if wsp_elem is not None else ""
                        
                        if "EVRF2007" in wys_text and "1992" in wsp_text:
                            valid_urls.append(url_elem.text)
                
                if valid_urls:
                    unikalne = list(set(valid_urls))
                    print(f" >>> SUKCES: Wyfiltrowano {len(unikalne)} plików z {year} roku.")
                    return unikalne
                    
    print(" >>> BRAK DANYCH: Nie znaleziono odpowiednich plików w żadnym roczniku.")
    return []

def get_bdot_download_urls(wfs_url, bbox_2180):
    minx, miny, maxx, maxy = bbox_2180
    bbox_str = f"{miny},{minx},{maxy},{maxx},EPSG:2180"
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "ms:BDOT10k_powiaty",
        "bbox": bbox_str
    }
    
    print("Odpytywanie bazy BDOT10k...")
    response = requests.get(wfs_url, params=params)
    
    if response.status_code == 200:
        try:
            it = ET.iterparse(io.BytesIO(response.content))
            for _, el in it:
                _, _, el.tag = el.tag.rpartition('}') 
            root = it.root
        except ET.ParseError:
            return []

        members = root.findall('.//member')
        if members:
            valid_urls = []
            for member in members:
                url_elem = member.find('.//URL_GML')
                if url_elem is not None and url_elem.text:
                    valid_urls.append(url_elem.text)
            
            if valid_urls:
                unikalne_linki = list(set(valid_urls))
                print(f" >>> SUKCES: Znaleziono {len(unikalne_linki)} paczek BDOT do pobrania.")
                return unikalne_linki
                
    print(" >>> BRAK DANYCH dla obszaru BDOT.")
    return []

def download_standard_files(url_list, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    for url in url_list:
        filename = url.split('/')[-1]
        filepath = os.path.join(output_dir, filename)
        if not os.path.exists(filepath):
            print(f" Pobieranie: {filename}...")
            response = requests.get(url, stream=True)
            with open(filepath, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
        else:
            print(f" Plik {filename} już istnieje (pomijam).")

def download_and_extract_bdot(url_list, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    for url in url_list:
        print(" Pobieranie i rozpakowywanie paczki BDOT...")
        response = requests.get(url)
        try:
            with zipfile.ZipFile(io.BytesIO(response.content)) as z:
                znaleziono = False
                for file_info in z.infolist():
                    nazwa_pliku = file_info.filename.upper()
                    if "BUBD_A" in nazwa_pliku and (nazwa_pliku.endswith(".GML") or nazwa_pliku.endswith(".XML")):
                        z.extract(file_info, output_dir)
                        print(f" >>> Wypakowano budynki: {file_info.filename}")
                        znaleziono = True
                        break 
                if not znaleziono:
                    print(f" UWAGA: W paczce nie było pliku BUBD_A!")
        except zipfile.BadZipFile:
            print(" Błąd: Pobrany plik BDOT nie jest poprawnym archiwum ZIP.")


# =====================================================================
# ETAP 2: ŁĄCZENIE I PRZYCINANIE DANYCH (RASTRY, WEKTORY, CHMURY)
# =====================================================================

def process_rasters(input_folder, output_folder, output_filename, bounding_poly_gdf):
    search_path = os.path.join(input_folder, '*.asc')
    raster_files = glob.glob(search_path)
    
    if not raster_files:
        print(f"Brak plików .asc w folderze {input_folder}. Pomijam.")
        return False
        
    print(f"\nPrzetwarzanie {len(raster_files)} rastrów ({os.path.basename(input_folder)})...")
    
    src_files_to_mosaic = [rasterio.open(fp) for fp in raster_files]
    mosaic, out_trans = merge(src_files_to_mosaic)
    out_meta = src_files_to_mosaic[0].meta.copy()
    
    out_meta.update({"driver": "GTiff", "height": mosaic.shape[1], "width": mosaic.shape[2], "transform": out_trans})
    
    for src in src_files_to_mosaic:
        src.close()
        
    temp_filepath = os.path.join(output_folder, f"temp_{output_filename}")
    with rasterio.open(temp_filepath, "w", **out_meta) as dest:
        dest.write(mosaic)
        
    shapes = [geom for geom in bounding_poly_gdf.geometry]
    
    with rasterio.open(temp_filepath) as src:
        out_image, out_transform = mask(src, shapes, crop=True)
        out_meta = src.meta
        
    out_meta.update({"driver": "GTiff", "height": out_image.shape[1], "width": out_image.shape[2], "transform": out_transform})
    
    final_filepath = os.path.join(output_folder, output_filename)
    with rasterio.open(final_filepath, "w", **out_meta) as dest:
        dest.write(out_image)
        
    os.remove(temp_filepath)
    print(f" >>> Zapisano docięty raster: {final_filepath}")
    return True

def process_bdot(input_folder, output_folder, output_filename, bounding_poly_gdf):
    search_xml = os.path.join(input_folder, '**', '*.xml')
    search_gml = os.path.join(input_folder, '**', '*.gml')
    bdot_files = glob.glob(search_xml, recursive=True) + glob.glob(search_gml, recursive=True)
    
    if not bdot_files:
        print(f"Brak plików BDOT w folderze {input_folder}.")
        return False
        
    bdot_filepath = bdot_files[0]
    print(f"\nPrzetwarzanie BDOT: {os.path.basename(bdot_filepath)}...")
    
    bdot_gdf = gpd.read_file(bdot_filepath)
    if bdot_gdf.crs != bounding_poly_gdf.crs:
        bdot_gdf = bdot_gdf.to_crs(bounding_poly_gdf.crs)
        
    clipped_bdot = gpd.clip(bdot_gdf, bounding_poly_gdf)
    out_path = os.path.join(output_folder, output_filename)
    clipped_bdot.to_file(out_path, driver="GPKG")
    print(f" >>> Zapisano przycięte budynki: {out_path}")
    return True

def process_lidar(input_folder, output_folder, output_filename, bounding_poly_gdf):
    las_files = glob.glob(os.path.join(input_folder, '*.laz'))
    if not las_files:
        print(f"Brak plików .laz w folderze {input_folder}.")
        return False
        
    print(f"\nPrzetwarzanie {len(las_files)} chmur punktów LIDAR...")
    minx, miny, maxx, maxy = bounding_poly_gdf.total_bounds
    out_path = os.path.join(output_folder, output_filename)
    
    with laspy.open(las_files[0]) as first_las:
        header = first_las.header
        header.point_format = first_las.header.point_format 
        
    with laspy.open(out_path, mode="w", header=header) as writer:
        for f in las_files:
            with laspy.open(f) as las_file:
                las_data = las_file.read()
                x, y = las_data.x, las_data.y
                mask_points = (x >= minx) & (x <= maxx) & (y >= miny) & (y <= maxy)
                writer.write_points(las_data.points[mask_points])
                
    print(f" >>> Zapisano połączoną i przyciętą chmurę: {out_path}")
    return True


# =====================================================================
# ETAP 3: GENEROWANIE MODELI 3D (DRZEWA, GRUNT, BUDYNKI)
# =====================================================================

def generuj_drzewa(input_las_path, output_las_path):
    print("\n=== GENEROWANIE DRZEW ===")
    las = laspy.read(input_las_path)
    maska_drzew = (las.classification == 5)
    drzewa_punkty = las.points[maska_drzew]
    
    ile_drzew = len(drzewa_punkty)
    if ile_drzew == 0:
        print("Uwaga: Brak punktów wysokiej roślinności w tym obszarze!")
        return False
        
    nowy_naglowek = laspy.LasHeader(point_format=3, version="1.2")
    nowy_naglowek.offsets = las.header.offsets
    nowy_naglowek.scales = las.header.scales
    
    drzewa_las = laspy.LasData(nowy_naglowek)
    drzewa_las.x, drzewa_las.y, drzewa_las.z = drzewa_punkty.x, drzewa_punkty.y, drzewa_punkty.z
    drzewa_las.classification = drzewa_punkty.classification
    
    drzewa_las.red = np.zeros(ile_drzew, dtype=np.uint16)
    drzewa_las.green = np.full(ile_drzew, 65535, dtype=np.uint16)
    drzewa_las.blue = np.zeros(ile_drzew, dtype=np.uint16)
    
    drzewa_las.write(output_las_path)
    print(f" >>> Zapisano {ile_drzew} drzew do: {output_las_path}")
    return True

def generuj_grunt(input_las_path, output_obj_path):
    print("\n=== GENEROWANIE GRUNTU (TIN) ===")
    las = laspy.read(input_las_path)
    maska_gruntu = (las.classification == 2)
    grunt_punkty = las.points[maska_gruntu]
    ile_punktow = len(grunt_punkty)
    
    if ile_punktow == 0:
        print("Uwaga: Brak punktów gruntu w tym obszarze!")
        return False
        
    limit_punktow = 100000 
    skok = max(1, int(ile_punktow / limit_punktow)) if ile_punktow > limit_punktow else 1
        
    x, y, z = grunt_punkty.x[::skok], grunt_punkty.y[::skok], grunt_punkty.z[::skok]
    ile_po_decymacji = len(x)
    print(f"Decymacja (skok={skok}): zredukowano do {ile_po_decymacji} punktów. Triangulacja...")
    
    tri = Delaunay(np.vstack((x, y)).T)
    
    output_mtl_path = output_obj_path.replace('.obj', '.mtl')
    nazwa_mtl = os.path.basename(output_mtl_path)
    
    with open(output_mtl_path, 'w') as f_mtl:
        f_mtl.write("newmtl brazowy_grunt\n")
        f_mtl.write("Kd 0.545 0.271 0.075\n") 
        
    with open(output_obj_path, 'w') as f:
        f.write(f"mtllib {nazwa_mtl}\nusemtl brazowy_grunt\n")
        for i in range(ile_po_decymacji):
            f.write(f"v {x[i]:.3f} {y[i]:.3f} {z[i]:.3f}\n")
        for trojkat in tri.simplices:
            f.write(f"f {trojkat[0]+1} {trojkat[1]+1} {trojkat[2]+1}\n")
            
    print(f" >>> Zapisano model gruntu (OBJ+MTL) do: {output_obj_path}")
    return True

def generuj_budynki_lod1(bdot_path, nmt_path, nmpt_path, output_obj_path):
    print("\n=== GENEROWANIE BUDYNKÓW (LOD-1 Hybryda) ===")
    budynki_gdf = gpd.read_file(bdot_path)
    if budynki_gdf.empty:
        print("Brak budynków w wczytanej warstwie BDOT.")
        return False
        
    f_obj = open(output_obj_path, 'w')
    nazwa_mtl = os.path.basename(output_obj_path).replace('.obj', '.mtl')
    f_obj.write(f"mtllib {nazwa_mtl}\nusemtl czerwone_budynki\n")
    
    v_index = 1 
    udane_budynki = 0
    
    with rasterio.open(nmt_path) as nmt_src, rasterio.open(nmpt_path) as nmpt_src:
        for _, row in budynki_gdf.iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty: continue
                
            poligony = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
            
            for poly in poligony:
                rep_point = poly.representative_point()
                bounds = nmt_src.bounds
                if not (bounds.left <= rep_point.x <= bounds.right and bounds.bottom <= rep_point.y <= bounds.top):
                    continue
                    
                coord = [(rep_point.x, rep_point.y)]
                try:
                    z_min = list(nmt_src.sample(coord))[0][0]
                    z_max = list(nmpt_src.sample(coord))[0][0]
                    if np.isnan(z_min) or np.isnan(z_max) or z_min < -100: continue
                    height = z_max - z_min
                    if height <= 0.5: continue
                except Exception:
                    continue
                    
                exterior_coords = list(poly.exterior.coords)[:-1]
                liczba_punktow = len(exterior_coords)
                if liczba_punktow < 3: continue
                    
                for pt in exterior_coords: f_obj.write(f"v {pt[0]:.3f} {pt[1]:.3f} {z_min:.3f}\n")
                for pt in exterior_coords: f_obj.write(f"v {pt[0]:.3f} {pt[1]:.3f} {z_max:.3f}\n")
                    
                idx_podstawa_start = v_index
                idx_dach_start = v_index + liczba_punktow
                
                for i in range(liczba_punktow):
                    nastepny = (i + 1) % liczba_punktow
                    p1, p2 = idx_podstawa_start + i, idx_podstawa_start + nastepny
                    p3, p4 = idx_dach_start + nastepny, idx_dach_start + i
                    f_obj.write(f"f {p1} {p2} {p3}\nf {p1} {p3} {p4}\n")
                    
                try:
                    tri = Delaunay(np.array(exterior_coords))
                    for trojkat in tri.simplices:
                        p_a, p_b, p_c = exterior_coords[trojkat[0]], exterior_coords[trojkat[1]], exterior_coords[trojkat[2]]
                        cx, cy = (p_a[0]+p_b[0]+p_c[0])/3, (p_a[1]+p_b[1]+p_c[1])/3
                        if poly.contains(Point(cx, cy)):
                            f_obj.write(f"f {idx_dach_start + trojkat[0]} {idx_dach_start + trojkat[1]} {idx_dach_start + trojkat[2]}\n")
                except Exception:
                    pass 
                    
                v_index += liczba_punktow * 2
                udane_budynki += 1

    f_obj.close()
    
    mtl_path = output_obj_path.replace('.obj', '.mtl')
    with open(mtl_path, 'w') as f_mtl:
        f_mtl.write("newmtl czerwone_budynki\n")
        f_mtl.write(f"Kd {200/255:.3f} {50/255:.3f} {50/255:.3f}\n")
        
    print(f" >>> Zapisano {udane_budynki} modeli budynków do: {output_obj_path}")
    return True


# =====================================================================
# GŁÓWNY BLOK WYKONAWCZY Z PARSEREM (CLI)
# =====================================================================
if __name__ == "__main__":
    # Inicjalizacja parsera
    parser = argparse.ArgumentParser(
        description="Generator Makiet 3D (LOD-1) z Danych GUGIK",
        epilog="Przykład użycia: python skrypt.py C:\\Sciezka\\ograniczenie.gpkg"
    )
    
    # Definiowanie argumentów
    parser.add_argument(
        "input", 
        type=str, 
        help="Ścieżka do pliku GPKG z poligonem ograniczającym opracowanie"
    )
    parser.add_argument(
        "-d", "--dane", 
        type=str, 
        default="Dane", 
        help="Ścieżka do folderu na surowe dane (domyślnie: folder 'Dane' w miejscu uruchomienia)"
    )
    parser.add_argument(
        "-g", "--gotowe", 
        type=str, 
        default="Gotowe", 
        help="Ścieżka do folderu na wyniki (domyślnie: folder 'Gotowe' w miejscu uruchomienia)"
    )

    # Odczytanie argumentów podanych w konsoli
    args = parser.parse_args()

    # -------------------------------------
    # ŚCIEŻKI KONFIGURACYJNE
    # -------------------------------------
    sciezka_gpkg   = args.input
    katalog_danych = args.dane
    katalog_gotowe = args.gotowe
    
    # Zabezpieczenie: sprawdzenie czy podany plik wejściowy w ogóle istnieje
    if not os.path.isfile(sciezka_gpkg):
        print(f"\n[BŁĄD] Nie znaleziono pliku wejściowego: {sciezka_gpkg}")
        print("Upewnij się, że podałeś poprawną ścieżkę do pliku .gpkg.")
        exit(1)
        
    os.makedirs(katalog_danych, exist_ok=True)
    os.makedirs(katalog_gotowe, exist_ok=True)

    # -------------------------------------
    # URUCHOMIENIE SKRYPTU
    # -------------------------------------
    print("\n" + "="*50)
    print(f" ROZPOCZYNAM GENEROWANIE MAKIETY 3D")
    print(f" Plik wejściowy: {sciezka_gpkg}")
    print("="*50)

    # Wczytanie granic opracowania
    bbox = get_bbox_from_gpkg(sciezka_gpkg)
    obszar_gdf = gpd.read_file(sciezka_gpkg)

    # --- ETAP 1: POBIERANIE ---
    print("\n[ETAP 1] POBIERANIE LINKÓW WFS")
    lidar_url = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/DanePomiaroweLidarEVRF2007/WFS/Skorowidze"
    nmt_url   = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/NumerycznyModelTerenuEVRF2007/WFS/Skorowidze"
    nmpt_url  = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/NumerycznyModelPokryciaTerenuEVRF2007/WFS/Skorowidze"
    bdot_url  = "http://mapy.geoportal.gov.pl/wss/service/PZGIK/BDOT/WFS/PobieranieBDOT10k"

    print("\n LIDAR:")
    linki_lidar = get_download_urls_from_wfs(lidar_url, "gugik:SkorowidzDanychPomiarowychLIDAR", bbox)
    print("\n NMT:")
    linki_nmt = get_download_urls_from_wfs(nmt_url, "gugik:SkorowidzNMT", bbox)
    print("\n NMPT:")
    linki_nmpt = get_download_urls_from_wfs(nmpt_url, "gugik:SkorowidzNMPT", bbox)
    print("\n BDOT:")
    linki_bdot = get_bdot_download_urls(bdot_url, bbox)

    print("\n[ETAP 1] ZAPISYWANIE PLIKÓW NA DYSK")
    if linki_lidar: download_standard_files(linki_lidar, os.path.join(katalog_danych, 'LIDAR'))
    if linki_nmt:   download_standard_files(linki_nmt,   os.path.join(katalog_danych, 'NMT'))
    if linki_nmpt:  download_standard_files(linki_nmpt,  os.path.join(katalog_danych, 'NMPT'))
    if linki_bdot:  download_and_extract_bdot(linki_bdot, os.path.join(katalog_danych, 'BDOT'))

    # --- ETAP 2: PRZYCINANIE ---
    print("\n[ETAP 2] ŁĄCZENIE I PRZYCINANIE DANYCH")
    process_rasters(os.path.join(katalog_danych, 'NMT'), katalog_gotowe, "NMT_przyciety.tif", obszar_gdf)
    process_rasters(os.path.join(katalog_danych, 'NMPT'), katalog_gotowe, "NMPT_przyciety.tif", obszar_gdf)
    process_bdot(os.path.join(katalog_danych, 'BDOT'), katalog_gotowe, "BDOT_przyciety.gpkg", obszar_gdf)
    process_lidar(os.path.join(katalog_danych, 'LIDAR'), katalog_gotowe, "LIDAR_przyciety.las", obszar_gdf)

    # --- ETAP 3: MODELOWANIE 3D ---
    print("\n[ETAP 3] TWORZENIE SCENY 3D")
    plik_wejsciowy_lidar = os.path.join(katalog_gotowe, "LIDAR_przyciety.las")
    sciezka_bdot_gotowe  = os.path.join(katalog_gotowe, "BDOT_przyciety.gpkg")
    sciezka_nmt_gotowe   = os.path.join(katalog_gotowe, "NMT_przyciety.tif")
    sciezka_nmpt_gotowe  = os.path.join(katalog_gotowe, "NMPT_przyciety.tif")
    
    plik_wyjsciowy_drzewa  = os.path.join(katalog_gotowe, "Drzewa_model.las")
    plik_wyjsciowy_grunt   = os.path.join(katalog_gotowe, "Grunt_model.obj")
    plik_wyjsciowy_budynki = os.path.join(katalog_gotowe, "Budynki_model.obj")

    generuj_drzewa(plik_wejsciowy_lidar, plik_wyjsciowy_drzewa)
    generuj_grunt(plik_wejsciowy_lidar, plik_wyjsciowy_grunt)
    generuj_budynki_lod1(sciezka_bdot_gotowe, sciezka_nmt_gotowe, sciezka_nmpt_gotowe, plik_wyjsciowy_budynki)
    
    print("\n" + "="*50)
    print(f" GOTOWE! Możesz przenieść pliki z folderu '{katalog_gotowe}' do CloudCompare.")
    print("="*50 + "\n")