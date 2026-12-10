"""DJI M3M 원본 영상(XMP) 메타데이터 읽기와 촬영(capture) 단위 묶기.

M3M 멀티스펙트럼 파일명: DJI_<YYYYMMDDhhmmss>_<0001>_MS_<G|R|RE|NIR>.TIF
RGB 파일명:             DJI_<YYYYMMDDhhmmss>_<0001>_D.JPG
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

MS_BANDS = ("G", "R", "RE", "NIR")
_MS_RE = re.compile(r"^DJI_(\d{14})_(\d{4})_MS_(G|R|RE|NIR)\.TIF$", re.I)
_RGB_RE = re.compile(r"^DJI_(\d{14})_(\d{4})_D\.JPG$", re.I)
_ATTR_RE = re.compile(r'([\w-]+:\w+)="([^"]*)"')
_ELEM_RE = re.compile(r"<([\w-]+:\w+)>([^<]+)</\1>")
_SEQ_RE = re.compile(r"<([\w-]+:\w+)>\s*<rdf:Seq>(.*?)</rdf:Seq>\s*</\1>", re.S)
_LI_RE = re.compile(r"<rdf:li>([^<]*)</rdf:li>")

# RTK 상태 코드(DJI drone-dji:RtkFlag)
RTK_FLAG_NAMES = {0: "없음", 16: "단독측위(single)", 34: "float", 50: "fix"}


def read_xmp(path: str | Path, max_bytes: int = 400_000) -> dict[str, str]:
    """파일 앞부분에서 XMP 패킷을 찾아 {태그: 값} 사전으로 돌려준다(네임스페이스 접두어 제거)."""
    with open(path, "rb") as f:
        data = f.read(max_bytes)
    i, j = data.find(b"<x:xmpmeta"), data.find(b"</x:xmpmeta>")
    if i < 0 or j < 0:
        return {}
    x = data[i:j].decode("utf-8", "ignore")
    out: dict[str, str] = {}
    for k, v in _ATTR_RE.findall(x):
        out.setdefault(k.split(":", 1)[1], v)
    for k, body in _SEQ_RE.findall(x):
        out.setdefault(k.split(":", 1)[1], " ".join(s.strip() for s in _LI_RE.findall(body)))
    for k, v in _ELEM_RE.findall(x):
        out.setdefault(k.split(":", 1)[1], v.strip())
    return out


def _f(d: dict, key: str, default=None):
    try:
        return float(str(d[key]).replace("+", ""))
    except (KeyError, ValueError):
        return default


def _floats(s: str | None) -> list[float]:
    if not s:
        return []
    return [float(v) for v in re.split(r"[,\s]+", s.strip()) if v]


@dataclass
class BandImage:
    path: Path
    band: str
    capture_idx: int
    timestamp: str
    xmp: dict = field(repr=False, default_factory=dict)

    # --- 자주 쓰는 값 ---
    @property
    def black_level(self) -> float:
        return _f(self.xmp, "BlackLevel", _f(self.xmp, "BlackCurrent", 0.0))

    @property
    def sensor_gain(self) -> float:
        return _f(self.xmp, "SensorGain", 1.0)

    @property
    def exposure_us(self) -> float:
        """노출시간(µs). drone-dji:ExposureTime 은 µs 단위."""
        return _f(self.xmp, "ExposureTime", None)

    @property
    def sensor_gain_adjustment(self) -> float:
        return _f(self.xmp, "SensorGainAdjustment", 1.0)

    @property
    def irradiance(self) -> float | None:
        return _f(self.xmp, "Irradiance", None)

    @property
    def vignetting_poly(self) -> list[float]:
        return _floats(self.xmp.get("VignettingData")) or _floats(self.xmp.get("VignettingPolynomial"))

    @property
    def vignetting_center(self) -> tuple[float, float] | None:
        c = _floats(self.xmp.get("VignettingCenter"))
        if len(c) == 2:
            return c[0], c[1]
        cx, cy = _f(self.xmp, "CalibratedOpticalCenterX"), _f(self.xmp, "CalibratedOpticalCenterY")
        return (cx, cy) if cx is not None else None

    @property
    def dewarp(self) -> list[float]:
        """DewarpData = 'date;fx,fy,cx,cy,k1,k2,p1,p2,k3' (cx,cy 는 중심으로부터의 오프셋)."""
        s = self.xmp.get("DewarpData", "")
        return _floats(s.split(";", 1)[1]) if ";" in s else []

    @property
    def calibrated_h(self) -> list[float]:
        return _floats(self.xmp.get("CalibratedHMatrix"))

    @property
    def rtk_flag(self) -> int | None:
        v = _f(self.xmp, "RtkFlag")
        return int(v) if v is not None else None

    @property
    def lat(self):
        return _f(self.xmp, "GpsLatitude")

    @property
    def lon(self):
        return _f(self.xmp, "GpsLongitude")

    @property
    def rel_alt(self):
        return _f(self.xmp, "RelativeAltitude")


@dataclass
class Capture:
    """같은 순간 촬영된 4밴드 묶음."""
    key: tuple[str, int]
    bands: dict[str, BandImage] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return all(b in self.bands for b in MS_BANDS)


def scan_ms_folder(folders: list[str | Path], read_meta: bool = True) -> list[Capture]:
    """비행 폴더(들)에서 MS TIF 를 찾아 capture 단위로 묶는다."""
    caps: dict[tuple[str, int], Capture] = {}
    for folder in folders:
        folder = Path(folder)
        for p in sorted(folder.rglob("*")):
            m = _MS_RE.match(p.name)
            if not m:
                continue
            ts, idx, band = m.group(1), int(m.group(2)), m.group(3).upper()
            key = (str(p.parent), idx)
            cap = caps.setdefault(key, Capture(key))
            cap.bands[band] = BandImage(p, band, idx, ts, read_xmp(p) if read_meta else {})
    return [caps[k] for k in sorted(caps)]


def scan_rgb_folder(folders: list[str | Path]) -> list[Path]:
    out = []
    for folder in folders:
        out += [p for p in sorted(Path(folder).rglob("*")) if _RGB_RE.match(p.name)]
    return out


def summarize(captures: list[Capture]) -> dict:
    """비행 품질 요약: 촬영 수, 밴드 누락, RTK 상태 분포, 고도, 일사량 범위."""
    flags = Counter()
    alts, irr = [], defaultdict(list)
    incomplete = 0
    for c in captures:
        if not c.complete:
            incomplete += 1
        b = c.bands.get("NIR") or next(iter(c.bands.values()))
        flags[RTK_FLAG_NAMES.get(b.rtk_flag, str(b.rtk_flag))] += 1
        if b.rel_alt is not None:
            alts.append(b.rel_alt)
        for name, bi in c.bands.items():
            if bi.irradiance:
                irr[name].append(bi.irradiance)
    return {
        "captures": len(captures),
        "incomplete_captures": incomplete,
        "rtk_status": dict(flags),
        "rel_alt_m": (min(alts), sum(alts) / len(alts), max(alts)) if alts else None,
        "irradiance_range": {k: (min(v), max(v)) for k, v in irr.items()},
    }


# ---------------------------------------------------------------------------
# 지상해상도(GSD) 자동 계산
# ---------------------------------------------------------------------------
# 초점거리(px) 정보가 없을 때 쓰는 센서 폭(mm) 표: (기종, 영상 가로 px) → 센서 가로 mm
_SENSOR_WIDTH_MM = {
    ("M3M", 5280): 17.3,   # Mavic 3M RGB, 4/3" CMOS
    ("M3M", 2592): 5.04,   # Mavic 3M MS, 1/2.8" (추정값, XMP 에 CalibratedFocalLength 가 있어 보통 안 씀)
}


def _focal_px(path: Path, xmp: dict) -> float | None:
    """초점거리를 픽셀 단위로. 1) XMP CalibratedFocalLength(px) 2) EXIF 초점거리(mm)×(가로px/센서폭mm)."""
    f = _f(xmp, "CalibratedFocalLength")
    if f:
        return f
    try:
        from PIL import Image
        with Image.open(path) as im:
            w = im.width
            ex = im.getexif().get_ifd(0x8769)
            fmm = float(ex.get(0x920A) or 0)          # FocalLength
            fpx_res = ex.get(0xA20E)                   # FocalPlaneXResolution
            unit = ex.get(0xA210, 2)                   # 2=inch, 3=cm
        if fmm and fpx_res:
            per_mm = float(fpx_res) / (25.4 if unit == 2 else 10.0)
            return fmm * per_mm
        sw = _SENSOR_WIDTH_MM.get((str(xmp.get("Model", "")), w))
        if fmm and sw:
            return fmm * w / sw
    except Exception:
        pass
    return None


def estimate_gsd(paths: list[Path], sample: int = 30) -> dict | None:
    """원본 영상의 상대고도(m) / 초점거리(px) 로 GSD(m/px) 를 구한다(표본 중앙값).

    GSD = H / f_px.  예) M3M MS, 고도 97.8 m, f 2170 px → 4.5 cm,  고도 45 m → 2.1 cm
    상대고도는 이륙지점 기준이므로 평지(간척지)에서는 지면고도와 거의 같다. 경사지는 실제와 다를 수 있다.
    """
    if not paths:
        return None
    step = max(1, len(paths) // sample)
    vals, alts, fs = [], [], []
    for p in paths[::step]:
        x = read_xmp(p)
        h, f = _f(x, "RelativeAltitude"), _focal_px(Path(p), x)
        if h and f and h > 1:
            vals.append(h / f)
            alts.append(h)
            fs.append(f)
    if not vals:
        return None
    vals.sort()
    med = vals[len(vals) // 2]
    return {"gsd_m": med, "gsd_cm": round(med * 100, 2), "n": len(vals),
            "rel_alt_m": sorted(alts)[len(alts) // 2], "focal_px": sorted(fs)[len(fs) // 2]}


def exif_readable(path: Path) -> bool:
    """ODM 이 쓰는 exifread 로 EXIF(제조사 MakerNote 포함)를 읽을 수 있는지. 못 읽는 사진은 ODM 을 멈추게 한다."""
    try:
        import exifread
    except ImportError:
        return True
    try:
        with open(path, "rb") as f:
            exifread.process_file(f, details=True)
        return True
    except Exception:
        return False
