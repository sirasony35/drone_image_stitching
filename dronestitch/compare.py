"""우리 결과와 PIX4D 결과(같은 지수)를 같은 격자에서 비교한다.

- PIX4D 래스터를 우리 격자로 재투영(평균 리샘플)
- 위상상관(phase correlation)으로 두 영상의 평면 이동량(m) 추정 → RTK 단독측위 비행의 위치 오차 확인
- 이동 보정 후 평균차(bias), RMSE, 상관계수, 회귀식
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .indices import NODATA


def _read_on_grid(src_path, dst_profile, max_side=4000):
    import rasterio
    from rasterio.warp import reproject, Resampling
    from rasterio.transform import Affine

    h, w = dst_profile["height"], dst_profile["width"]
    f = max(1, int(np.ceil(max(h, w) / max_side)))
    t = dst_profile["transform"] * Affine.scale(f)
    oh, ow = int(np.ceil(h / f)), int(np.ceil(w / f))
    out = np.full((oh, ow), np.nan, np.float32)
    with rasterio.open(src_path) as src:
        reproject(rasterio.band(src, 1), out, src_nodata=src.nodata, dst_nodata=np.nan,
                  dst_transform=t, dst_crs=dst_profile["crs"], resampling=Resampling.average)
    return out, t


def estimate_shift(a: np.ndarray, b: np.ndarray, pixel_m: float):
    """b 를 a 에 맞추려면 이동해야 하는 양(m, 동/북)."""
    import cv2
    m = np.isfinite(a) & np.isfinite(b)
    if m.sum() < 1000:
        return None
    fa = np.where(m, a, np.nanmean(a[m])).astype(np.float32)
    fb = np.where(m, b, np.nanmean(b[m])).astype(np.float32)
    win = cv2.createHanningWindow(fa.shape[::-1], cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(fb, fa, win)
    return {"dx_px": dx, "dy_px": dy, "east_m": dx * pixel_m, "north_m": -dy * pixel_m, "response": resp}


def compare_rasters(ours: str | Path, reference: str | Path, max_side: int = 4000) -> dict:
    import rasterio
    from scipy.ndimage import shift as nd_shift

    with rasterio.open(ours) as ds:
        prof = ds.profile
    a, t = _read_on_grid(ours, prof, max_side)
    b, _ = _read_on_grid(reference, prof, max_side)
    a[a <= NODATA + 1] = np.nan
    b[b <= NODATA + 1] = np.nan
    px = abs(t.a)
    sh = estimate_shift(a, b, px)
    b2 = b
    if sh and sh["response"] > 0.05:
        ok = nd_shift(np.isfinite(b).astype(np.float32), (sh["dy_px"], sh["dx_px"]), order=1, cval=0)
        b2 = nd_shift(np.nan_to_num(b, nan=0.0), (sh["dy_px"], sh["dx_px"]), order=1, cval=0)
        b2[ok < 0.999] = np.nan
    res = {"grid_pixel_m": px, "shift": sh}
    for tag, bb in (("raw", b), ("shift_corrected", b2)):
        m = np.isfinite(a) & np.isfinite(bb)
        if m.sum() < 100:
            res[tag] = None
            continue
        x, y = bb[m], a[m]
        slope, inter = np.polyfit(x, y, 1)
        res[tag] = {
            "n": int(m.sum()), "ours_mean": float(y.mean()), "pix4d_mean": float(x.mean()),
            "bias": float((y - x).mean()), "rmse": float(np.sqrt(((y - x) ** 2).mean())),
            "r": float(np.corrcoef(x, y)[0, 1]), "fit": f"ours = {slope:.3f} * pix4d + {inter:.3f}",
        }
    return res


def _find(d: Path, name: str, prefix=None):
    """'<prefix>_<NAME>.tif' 또는 '..._<NAME>_xxx.tif'(legend 제외). NDVI 가 GNDVI 에 걸리지 않게 '_' 경계로 찾는다."""
    import re
    pat = re.compile(rf"(^|_){name}(_(?!legend)[^.]*)?\.tif$", re.I)
    c = [p for p in sorted(d.glob("*.tif")) if pat.search(p.name) and (not prefix or p.name.startswith(prefix))]
    return c[0] if c else None


def compare_folder(our_dir, ref_dir, indices, out_json=None, ours_prefix=None, ref_prefix=None) -> dict:
    our_dir, ref_dir = Path(our_dir), Path(ref_dir)
    report = {}
    for name in indices:
        o = _find(our_dir, name, ours_prefix)
        r = _find(ref_dir, name, ref_prefix)
        if not o or not r:
            report[name] = "파일 없음"
            continue
        report[name] = compare_rasters(o, r)
    if out_json:
        Path(out_json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def apply_shift(paths, east_m: float, north_m: float):
    """래스터 좌표만 평행이동(픽셀 값은 그대로). RTK 단독측위 비행을 기준영상에 맞출 때 사용."""
    import rasterio
    from rasterio.transform import Affine
    for p in paths:
        with rasterio.open(p, "r+") as ds:
            ds.transform = Affine.translation(east_m, north_m) * ds.transform
