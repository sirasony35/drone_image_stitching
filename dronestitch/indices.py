"""반사율 정사영상 → 식생지수(PIX4Dfields 정합영상과 같은 형식)로 저장.

PIX4Dfields 산출물 형식(간척지 정합영상 확인 결과):
  GCJ_<YYMMDD>_<INDEX>.tif : float32 1밴드, nodata=-10000, LZW, 256x256 타일, EPSG:32652, 약 4.4 cm
  GCJ_<YYMMDD>_<INDEX>_legend.png, GCJ_<YYMMDD>_RGB.tif(uint8 RGBA, 약 2.6 cm)
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

NODATA = -10000.0

# 지수 정의: (분자 양수항, 분자 음수항, 분모 항1, 분모 항2)  → (a-b)/(c+d)
INDEX_DEFS = {
    "NDVI": ("NIR", "R", "NIR", "R"),
    "GNDVI": ("NIR", "G", "NIR", "G"),
    "NDRE": ("NIR", "RE", "NIR", "RE"),
    "LCI": ("NIR", "RE", "NIR", "R"),   # Pix4Dfields LCI = (NIR-RE)/(NIR+R)
}
EXTRA_DEFS = {
    # 필요시 추가 지수: 함수(dict[band->array]) -> array
    "OSAVI": lambda b: 1.16 * (b["NIR"] - b["R"]) / (b["NIR"] + b["R"] + 0.16),
}

BAND_ALIASES = {
    "G": ("g", "green", "ms_g"), "R": ("r", "red", "ms_r"),
    "RE": ("re", "rededge", "red edge", "ms_re"), "NIR": ("nir", "ms_nir"),
}


def band_map_from_raster(src, fallback_order=("G", "R", "RE", "NIR")) -> dict[str, int]:
    """래스터 밴드 설명(description)으로 밴드 번호를 찾는다. 없으면 fallback_order 사용."""
    found = {}
    for i, desc in enumerate(src.descriptions, start=1):
        if not desc:
            continue
        d = desc.strip().lower()
        for key, names in BAND_ALIASES.items():
            if d in names or d == key.lower():
                found[key] = i
    if len(found) == 4:
        return found
    return {b: i + 1 for i, b in enumerate(fallback_order)}


def compute_index(name: str, b: dict[str, np.ndarray]) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        if name in INDEX_DEFS:
            p, n, d1, d2 = INDEX_DEFS[name]
            out = (b[p] - b[n]) / (b[d1] + b[d2])
        else:
            out = EXTRA_DEFS[name](b)
    return out.astype(np.float32)


def write_indices(ortho_path: str | Path, out_dir: str | Path, prefix: str,
                  indices=("NDVI", "GNDVI", "NDRE", "LCI"), band_order=None,
                  block: int = 2048, legends: bool = True) -> dict[str, Path]:
    """다중밴드 반사율 정사영상에서 지수 GeoTIFF 를 블록 단위로 만든다(대용량 대응)."""
    import rasterio
    from rasterio.windows import Window

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    outs = {}
    with rasterio.open(ortho_path) as src:
        bmap = band_map_from_raster(src, band_order or ("G", "R", "RE", "NIR"))
        alpha = None
        if src.count >= 5:
            alpha = src.count  # ODM: 마지막 밴드가 alpha
        prof = dict(driver="GTiff", dtype="float32", count=1, width=src.width, height=src.height,
                    crs=src.crs, transform=src.transform, nodata=NODATA, compress="LZW",
                    tiled=True, blockxsize=256, blockysize=256, BIGTIFF="IF_SAFER", predictor=3)
        dsts = {}
        for name in indices:
            p = out_dir / f"{prefix}_{name}.tif"
            dsts[name] = rasterio.open(p, "w", **prof)
            dsts[name].set_band_description(1, name)
            outs[name] = p
        stats = {n: [] for n in indices}
        try:
            for row in range(0, src.height, block):
                for col in range(0, src.width, block):
                    w = Window(col, row, min(block, src.width - col), min(block, src.height - row))
                    b = {k: src.read(i, window=w).astype(np.float32) for k, i in bmap.items()}
                    valid = np.ones(b["NIR"].shape, bool)
                    if alpha:
                        valid &= src.read(alpha, window=w) > 0
                    if src.nodata is not None:
                        for a in b.values():
                            valid &= a != src.nodata
                    valid &= (b["NIR"] > 0)
                    for name, dst in dsts.items():
                        v = compute_index(name, b)
                        ok = valid & np.isfinite(v)
                        v = np.where(ok, np.clip(v, -1, 1) if name in INDEX_DEFS else v, NODATA).astype(np.float32)
                        dst.write(v, 1, window=w)
                        if ok.any():
                            stats[name].append(v[ok][:: max(1, ok.sum() // 5000)])
        finally:
            for d in dsts.values():
                d.close()
    for name, p in outs.items():
        _build_overviews(p)
        if legends and stats[name]:
            vals = np.concatenate(stats[name])
            write_legend(out_dir / f"{prefix}_{name}_legend.png", name,
                         float(np.percentile(vals, 2)), float(np.percentile(vals, 98)))
    return outs


def _build_overviews(path: Path):
    import rasterio
    from rasterio.enums import Resampling
    with rasterio.open(path, "r+") as ds:
        f = [2, 4, 8, 16, 32]
        ds.build_overviews([x for x in f if min(ds.width, ds.height) // x > 256], Resampling.average)


def write_legend(path: Path, name: str, vmin: float, vmax: float, cmap: str = "RdYlGn"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(1.6, 4), dpi=100)
    norm = matplotlib.colors.Normalize(vmin=vmin, vmax=vmax)
    cb = fig.colorbar(matplotlib.cm.ScalarMappable(norm=norm, cmap=cmap), cax=ax)
    cb.set_label(name)
    fig.subplots_adjust(left=0.1, right=0.4, top=0.95, bottom=0.05)
    fig.savefig(path, transparent=True)
    plt.close(fig)
