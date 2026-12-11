"""멀티스펙트럼 원본 영상(XMP) 메타데이터 읽기와 촬영(capture) 단위 묶기.

밴드는 파일명이 아니라 XMP 의 밴드 이름(Camera:BandName)으로 판정하므로 센서가 바뀌어도 자동 인식된다.
  DJI Mavic 3M : DJI_<YYYYMMDDhhmmss>_<0001>_MS_<G|R|RE|NIR>.TIF   (G, R, RE, NIR)
  MicaSense    : IMG_<0001>_<밴드번호>.tif                          (Altum-PT: B, G, R, RE, NIR, LWIR, PAN)
RGB 파일명(DJI): DJI_<YYYYMMDDhhmmss>_<0001>_D.JPG
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

MS_BANDS = ("G", "R", "RE", "NIR")          # Mavic 3M 기본값(하위 호환용). 실제 밴드는 원본에서 자동 인식
BAND_ORDER = ("B", "G", "R", "RE", "NIR", "LWIR", "PAN")   # 표준 밴드 이름과 정렬 순서
DEFAULT_EXCLUDE_BANDS = ("LWIR", "PAN")     # 해상도가 다른 열화상·전정색 밴드는 기본으로 정합에서 뺀다
# XMP BandName → 표준 이름 (소문자, 공백·_·- 제거 후 비교)
BAND_NAME_ALIASES = {
    "B": ("b", "blue", "ms_b"),
    "G": ("g", "green", "ms_g"),
    "R": ("r", "red", "ms_r"),
    "RE": ("re", "rededge", "ms_re", "rededge1", "redege"),
    "NIR": ("nir", "nearinfrared", "ms_nir"),
    "LWIR": ("lwir", "thermal", "longwaveinfrared", "tir"),
    "PAN": ("pan", "panchro", "panchromatic"),
}
_ALIAS_LOOKUP = {a: k for k, names in BAND_NAME_ALIASES.items() for a in names}
_MS_RE = re.compile(r"^DJI_(\d{14})_(\d{4})_MS_(G|R|RE|NIR)\.TIF$", re.I)
_MICASENSE_RE = re.compile(r"^IMG_(\d{4})_(\d+)\.tiff?$", re.I)
_RGB_RE = re.compile(r"^DJI_(\d{14})_(\d{4})_D\.JPG$", re.I)
_ATTR_RE = re.compile(r'([\w-]+:\w+)="([^"]*)"')
_ELEM_RE = re.compile(r"<([\w-]+:\w+)>([^<]+)</\1>")
_SEQ_RE = re.compile(r"<([\w-]+:\w+)>\s*<rdf:Seq>(.*?)</rdf:Seq>\s*</\1>", re.S)
_LI_RE = re.compile(r"<rdf:li>([^<]*)</rdf:li>")

# RTK 상태 코드(DJI drone-dji:RtkFlag)
RTK_FLAG_NAMES = {0: "없음", 16: "단독측위(single)", 34: "float", 50: "fix"}


def normalize_band(name: str | None) -> str | None:
    """'Red edge', 'RedEdge', 'NIR', 'Panchro' 같은 밴드 이름을 표준 이름(B/G/R/RE/NIR/LWIR/PAN)으로."""
    if not name:
        return None
    k = re.sub(r"[\s_\-]", "", str(name)).lower()
    return _ALIAS_LOOKUP.get(k)


def read_xmp(path: str | Path, max_bytes: int = 400_000) -> dict[str, str]:
    """XMP 패킷을 찾아 {태그: 값} 사전으로 돌려준다(네임스페이스 접두어 제거).
    보통 파일 앞부분에 있지만, 없으면(일부 MicaSense TIF) 파일 전체에서 한 번 더 찾는다."""
    with open(path, "rb") as f:
        data = f.read(max_bytes)
        i, j = data.find(b"<x:xmpmeta"), data.find(b"</x:xmpmeta>")
        if (i < 0 or j < 0) and len(data) == max_bytes:
            data += f.read()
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
        return _f(self.xmp, "GpsLatitude")  # DJI XMP. MicaSense 는 EXIF GPS 에만 있음(ODM 은 EXIF 로 읽음)

    @property
    def lon(self):
        return _f(self.xmp, "GpsLongitude")

    @property
    def rel_alt(self):
        return _f(self.xmp, "RelativeAltitude")


@dataclass
class Capture:
    """같은 순간 촬영된 밴드 묶음(M3M 4밴드, Altum-PT 7밴드 등)."""
    key: tuple[str, int]
    bands: dict[str, BandImage] = field(default_factory=dict)
    expected: tuple[str, ...] = MS_BANDS

    @property
    def complete(self) -> bool:
        return all(b in self.bands for b in self.expected)

    @property
    def ref(self) -> BandImage:
        """위치·고도·GSD 계산에 쓰는 대표 밴드(NIR, 없으면 첫 밴드)."""
        return self.bands.get("NIR") or self.bands[sort_bands(self.bands)[0]]


def sort_bands(names) -> list[str]:
    return sorted(names, key=lambda b: (BAND_ORDER.index(b) if b in BAND_ORDER else 99, b))


def _classify(p: Path, read_meta: bool):
    """파일 하나 → (capture 키, 표준 밴드, 촬영번호, 시각, xmp). MS 원본이 아니면 None."""
    if p.suffix.lower() not in (".tif", ".tiff"):
        return None
    m = _MS_RE.match(p.name)
    if m:  # DJI: 파일명만으로 판정 가능(빠름)
        xmp = read_xmp(p) if read_meta else {}
        band = normalize_band(xmp.get("BandName")) or m.group(3).upper()
        return (str(p.parent), int(m.group(2))), band, int(m.group(2)), m.group(1), xmp
    xmp = read_xmp(p)
    band = normalize_band(xmp.get("BandName"))
    if not band:
        return None
    m = _MICASENSE_RE.match(p.name)
    idx = int(m.group(1)) if m else 0
    cid = xmp.get("CaptureId") or xmp.get("CaptureUUID")
    key = (str(p.parent), idx) if m else (cid or str(p), idx)
    ts = (xmp.get("DateTimeOriginal") or xmp.get("CreateDate") or "")[:19]
    return key, band, idx, ts, xmp


def detect_bands(captures: list[Capture], min_share: float = 0.5) -> tuple[str, ...]:
    """전체 촬영의 절반 이상에 있는 밴드 = 이 센서의 밴드 구성."""
    cnt = Counter(b for c in captures for b in c.bands)
    n = max(1, len(captures))
    return tuple(sort_bands(b for b, k in cnt.items() if k >= min_share * n))


def scan_ms_folder(folders: list[str | Path], read_meta: bool = True,
                   bands: list[str] | None = None,
                   exclude: list[str] | None = DEFAULT_EXCLUDE_BANDS) -> list[Capture]:
    """비행 폴더(들)에서 MS TIF 를 찾아 capture 단위로 묶는다.

    bands   : 쓸 밴드를 직접 지정(예: ["B","G","R","RE","NIR"]). None 이면 원본에서 자동 인식
    exclude : 자동 인식일 때 뺄 밴드(기본 LWIR, PAN — 해상도가 달라 MS 정합에 섞지 않음)
    """
    caps: dict[tuple, Capture] = {}
    for folder in folders:
        for p in sorted(Path(folder).rglob("*")):
            r = _classify(p, read_meta)
            if not r:
                continue
            key, band, idx, ts, xmp = r
            cap = caps.setdefault(key, Capture(key))
            cap.bands[band] = BandImage(p, band, idx, ts, xmp)
    out = [caps[k] for k in sorted(caps, key=lambda k: (str(k[0]), k[1]))]
    if bands:
        use = tuple(sort_bands(normalize_band(b) or b.upper() for b in bands))
    else:
        use = tuple(b for b in detect_bands(out) if b not in set(exclude or ()))
    for c in out:
        c.bands = {b: c.bands[b] for b in sort_bands(c.bands) if b in use}
        c.expected = use
    return out


def sensor_name(captures: list[Capture]) -> str:
    for c in captures[:5]:
        x = c.ref.xmp
        if x.get("Model") or x.get("Make"):
            return f"{x.get('Make', '')} {x.get('Model', '')}".strip()
    return "unknown"


def scan_rgb_folder(folders: list[str | Path]) -> list[Path]:
    out = []
    for folder in folders:
        out += [p for p in sorted(Path(folder).rglob("*")) if _RGB_RE.match(p.name)]
    return out


def gps_latlon(path: str | Path, xmp: dict | None = None) -> tuple[float, float] | None:
    """촬영 위치(위도, 경도). DJI 는 XMP, 그 밖의 센서는 EXIF GPS 에서 읽는다."""
    x = xmp if xmp is not None else read_xmp(path)
    lat, lon = _f(x, "GpsLatitude"), _f(x, "GpsLongitude")
    if lat and lon:
        return lat, lon
    try:
        from PIL import Image
        with Image.open(path) as im:
            g = im.getexif().get_ifd(0x8825)
        def dms(v):
            d, m, s = (float(t) for t in v)
            return d + m / 60 + s / 3600
        lat, lon = dms(g[2]), dms(g[4])
        if g.get(1, "N") in ("S", b"S"):
            lat = -lat
        if g.get(3, "E") in ("W", b"W"):
            lon = -lon
        return lat, lon
    except Exception:
        return None


def summarize(captures: list[Capture]) -> dict:
    """비행 품질 요약: 촬영 수, 밴드 누락, RTK 상태 분포, 고도, 일사량 범위."""
    flags = Counter()
    alts, irr = [], defaultdict(list)
    incomplete = 0
    for c in captures:
        if not c.complete:
            incomplete += 1
        if not c.bands:
            continue
        b = c.ref
        flags[RTK_FLAG_NAMES.get(b.rtk_flag, str(b.rtk_flag))] += 1
        if b.rel_alt is not None:
            alts.append(b.rel_alt)
        for name, bi in c.bands.items():
            if bi.irradiance:
                irr[name].append(bi.irradiance)
    return {
        "sensor": sensor_name([c for c in captures if c.bands]) if captures else "unknown",
        "bands": list(captures[0].expected) if captures else [],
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
