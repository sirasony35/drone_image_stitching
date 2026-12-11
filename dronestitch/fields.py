"""필지 경계(Shapefile zip)로 지수 래스터를 잘라 필지별영상 폴더 구조로 저장.

입력: Shapefile/GCJ-1-1_Boundary.zip ...   출력: <out>/GCJ1-1/GCJ1-1_<YYMMDD>_<INDEX>.tif
"""
from __future__ import annotations

import re
from pathlib import Path

from .indices import NODATA


def field_name_from_zip(p: Path) -> str:
    # 'GCJ-1-1_Boundary.zip' → 'GCJ1-1' (기존 필지별영상 폴더명 규칙)
    stem = p.stem.replace("_Boundary", "")
    return re.sub(r"^([A-Za-z]+)-", r"\1", stem)


def load_fields(shp_dir: str | Path, pattern: str = "*_Boundary.zip"):
    import geopandas as gpd
    out = {}
    for z in sorted(Path(shp_dir).glob(pattern)):
        gdf = gpd.read_file(f"zip://{z}")
        out[field_name_from_zip(z)] = gdf
    return out


def clip_to_fields(rasters: dict[str, Path], fields: dict, out_root: str | Path, date: str,
                   buffer_m: float = 2.0, min_valid: float = 0.05) -> list[Path]:
    import rasterio
    from rasterio.mask import mask

    written = []
    for idx_name, rpath in rasters.items():
        with rasterio.open(rpath) as src:
            for fname, gdf in fields.items():
                geoms = gdf.to_crs(src.crs).buffer(buffer_m).geometry.tolist()
                try:
                    arr, tr = mask(src, geoms, crop=True, nodata=NODATA)
                except ValueError:
                    continue  # 영상 범위 밖
                if (arr != NODATA).mean() < min_valid:
                    continue  # 필지 대부분이 영상 밖(빈 영상 저장 안 함)
                prof = src.profile | dict(height=arr.shape[1], width=arr.shape[2], transform=tr,
                                          nodata=NODATA, compress="LZW", tiled=True,
                                          blockxsize=256, blockysize=256)
                d = Path(out_root) / fname
                d.mkdir(parents=True, exist_ok=True)
                p = d / f"{fname}_{date}_{idx_name}.tif"
                with rasterio.open(p, "w", **prof) as dst:
                    dst.write(arr)
                written.append(p)
    return written
