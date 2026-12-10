"""DJI M3M 원본 DN → 반사율 변환(영상 1장 단위).

정사모자이크 자체는 ODM 이 자체 보정(--radiometric-calibration camera+sun)을 수행한다.
이 모듈은 (1) ODM 보정 결과의 검증, (2) 영상별 일사량·노출 QA, (3) Metashape 등
외부 도구에 넣을 반사율 영상 내보내기에 쓴다.

보정식 (DJI Mavic 3M Image Processing Guide 의 흐름을 따름, ODM opendm/multispectral.py 와 동일 구조):
    I_norm  = (DN - BlackLevel) / 65536
    I_vig   = I_norm * V(r),  V(r) = 1 + k0*r + k1*r^2 + ... + k5*r^6   (r: VignettingCenter 로부터 거리, px)
    I_cam   = I_vig / (SensorGain * ExposureTime[s]) * SensorGainAdjustment
    ρ       = I_cam / Irradiance * scale
- scale 은 밴드 공통 상수(기본 1). 밴드 공통 상수는 NDVI 등 정규화 지수에 영향이 없다.
- 반사판(패널)을 촬영했다면 panel_factors 로 밴드별 보정계수를 곱한다.
[추정] DJI 가이드의 정확한 상수(예: 65536 정규화, π 포함 여부)는 원문 대조가 필요하다.
       지수 계산에는 밴드 공통 상수가 상쇄되므로 결과에 영향이 없다.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from .metadata import BandImage


@lru_cache(maxsize=16)
def _vignette_map(shape: tuple[int, int], center: tuple[float, float], poly: tuple[float, ...]) -> np.ndarray:
    h, w = shape
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.hypot(x - center[0], y - center[1])
    v = np.ones_like(r)
    rp = np.ones_like(r)
    for k in poly:
        rp *= r
        v += k * rp
    return v.astype(np.float32)


def vignette_map(img: BandImage, shape: tuple[int, int]) -> np.ndarray | None:
    poly, c = img.vignetting_poly, img.vignetting_center
    if not poly or c is None:
        return None
    return _vignette_map(tuple(shape), (float(c[0]), float(c[1])), tuple(poly))


def dn_to_reflectance(img: BandImage, dn: np.ndarray, scale: float = 1.0,
                      panel_factor: float = 1.0, use_irradiance: bool = True) -> np.ndarray:
    a = dn.astype(np.float32) - np.float32(img.black_level)
    np.maximum(a, 0, out=a)
    a /= 65536.0
    v = vignette_map(img, a.shape)
    if v is not None:
        a *= v
    exp_s = (img.exposure_us or 0) / 1e6
    if exp_s > 0:
        a /= (img.sensor_gain * exp_s)
    a *= img.sensor_gain_adjustment
    if use_irradiance and img.irradiance:
        a /= img.irradiance
    a *= scale * panel_factor
    return a


def undistort(img: BandImage, arr: np.ndarray) -> np.ndarray:
    """DewarpData(fx,fy,cx_off,cy_off,k1,k2,p1,p2,k3)로 렌즈 왜곡 보정."""
    import cv2
    d = img.dewarp
    if len(d) < 9:
        return arr
    h, w = arr.shape
    fx, fy, dcx, dcy, k1, k2, p1, p2, k3 = d[:9]
    K = np.array([[fx, 0, w / 2 + dcx], [0, fy, h / 2 + dcy], [0, 0, 1]], np.float64)
    dist = np.array([k1, k2, p1, p2, k3], np.float64)
    return cv2.undistort(arr, K, dist)


def align_to(ref: np.ndarray, mov: np.ndarray, iterations: int = 100) -> np.ndarray:
    """ECC(homography)로 mov 밴드를 ref 밴드에 정렬. 밴드 간 시차 보정용."""
    import cv2

    def prep(a):
        a = a.astype(np.float32)
        lo, hi = np.percentile(a, (1, 99))
        a = np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1)
        gx = cv2.Sobel(a, cv2.CV_32F, 1, 0)
        gy = cv2.Sobel(a, cv2.CV_32F, 0, 1)
        return cv2.magnitude(gx, gy)

    small = 0.5
    r = cv2.resize(prep(ref), None, fx=small, fy=small)
    m = cv2.resize(prep(mov), None, fx=small, fy=small)
    H = np.eye(3, dtype=np.float32)
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, iterations, 1e-6)
    try:
        _, H = cv2.findTransformECC(r, m, H, cv2.MOTION_HOMOGRAPHY, crit, None, 5)
    except cv2.error:
        return mov
    S = np.diag([small, small, 1]).astype(np.float32)
    H = np.linalg.inv(S) @ H @ S
    h, w = ref.shape
    return cv2.warpPerspective(mov, H, (w, h), flags=cv2.INTER_LINEAR + cv2.WARP_INVERSE_MAP)
