"""설정 파일(YAML) 기반 전체 파이프라인.

단계: scan → odm_ms → indices → odm_rgb → compare → fields
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import yaml

from . import metadata, odm_runner, indices as idx_mod


def _count_ms_captures(d: Path) -> int:
    """폴더 안 MS 촬영 수(빠른 추정). DJI 는 *_MS_NIR.TIF, MicaSense 는 IMG_xxxx_1.tif(하위 SET 폴더 포함)."""
    n = len(list(d.glob("*_MS_NIR.TIF")))
    if n:
        return n
    return len([p for p in d.rglob("IMG_*_1.tif*") if p.suffix.lower() in (".tif", ".tiff")])


def find_flight_folders(date_dir: str | Path, min_captures: int = 20) -> tuple[list[Path], list[Path]]:
    """원본영상/<YYMMDD> 아래에서 MS 비행 폴더와 RGB 폴더를 찾는다(촬영 수가 적은 시험비행 제외)."""
    ms, rgb = [], []
    for d in sorted(p for p in Path(date_dir).iterdir() if p.is_dir()):
        n_ms = _count_ms_captures(d)
        n_rgb = len(list(d.glob("*_D.JPG")))
        if n_ms >= min_captures:
            ms.append(d)
        elif n_rgb >= min_captures and n_ms == 0:
            rgb.append(d)
    return ms, rgb


class Pipeline:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.site = cfg.get("site", "GCJ")
        self.date = str(cfg["date"])
        self.work = Path(cfg["work_dir"]) / f"{self.site}_{self.date}"
        self.out = Path(cfg["output_dir"])
        self.work.mkdir(parents=True, exist_ok=True)
        self.out.mkdir(parents=True, exist_ok=True)
        self.prefix = f"{self.site}_{self.date}"
        ms = cfg.get("ms_folders")
        rgb = cfg.get("rgb_folders")
        if (not ms or rgb is None) and cfg.get("raw_date_dir"):
            f_ms, f_rgb = find_flight_folders(cfg["raw_date_dir"])
            ms = ms or [str(p) for p in f_ms]
            rgb = rgb if rgb is not None else [str(p) for p in f_rgb]
        self.ms_folders = [Path(p) for p in ms or []]
        self.rgb_folders = [Path(p) for p in rgb or []]

    def log(self, *a):
        print(time.strftime("[%H:%M:%S]"), *a, flush=True)

    # 1) 원본 확인 --------------------------------------------------------
    def scan(self):
        excl = self.cfg.get("exclude_bands", list(metadata.DEFAULT_EXCLUDE_BANDS))
        caps = metadata.scan_ms_folder(self.ms_folders, bands=self.cfg.get("ms_bands"), exclude=excl)
        limit = self.cfg.get("max_captures")  # 표본 시험용
        if limit:
            caps = caps[: int(limit)]
        s = metadata.summarize(caps)
        s["ms_folders"] = [str(p) for p in self.ms_folders]
        s["rgb_folders"] = [str(p) for p in self.rgb_folders]
        (self.work / "scan_summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), "utf-8")
        self.log("센서", s["sensor"], "| 사용 밴드", ",".join(s["bands"]),
                 "(설정 ms_bands 로 지정)" if self.cfg.get("ms_bands") else f"(자동 인식, 제외 {excl})")
        self.bands = tuple(s["bands"])
        self.log("촬영 수", s["captures"], "| RTK", s["rtk_status"], "| 밴드누락", s["incomplete_captures"])
        if s["rtk_status"].get("fix", 0) < 0.8 * max(1, s["captures"]):
            self.log("주의: RTK fix 비율이 낮음 → 절대위치 수 m 오차 가능. compare 단계의 shift 값을 확인하세요.")
        self.captures = [c for c in caps if c.complete]
        return s

    def _resolve_resolution(self, opts: dict, paths, label: str) -> dict:
        """orthophoto-resolution 이 'auto'(또는 비어 있음)면 원본 GSD 로 채운다. 숫자를 넣으면 그 값 우선."""
        key = "orthophoto-resolution"
        v = opts.get(key)
        if v not in (None, "auto", "AUTO", "Auto"):
            self.log(f"{label} 해상도(설정값): {v} cm")
            return opts
        g = metadata.estimate_gsd(list(paths))
        if not g:
            # 상대고도·초점거리 XMP 가 없는 센서(예: MicaSense). ODM 은 해상도를 자체 GSD 추정값보다
            # 세밀하게 만들지 않으므로(--ignore-gsd 가 없을 때) 작은 값을 주면 ODM 추정 GSD 가 쓰인다.
            self.log(f"{label} 원본 XMP 로 GSD 를 계산하지 못함 → ODM 자체 GSD 추정값 사용. "
                     f"원하는 값이 있으면 설정에 {key} 를 숫자(cm)로 넣으세요.")
            return opts | {key: 0.1}
        factor = float(self.cfg.get("resolution_factor", 1.0))
        cm = round(g["gsd_cm"] * factor, 2)
        self.log(f"{label} 해상도(자동): {cm} cm  (상대고도 {g['rel_alt_m']:.1f} m, 초점거리 {g['focal_px']:.0f} px, 표본 {g['n']}장)")
        self.gsd = getattr(self, "gsd", {}) | {label: g | {"used_cm": cm}}
        (self.work / "gsd.json").write_text(json.dumps(self.gsd, ensure_ascii=False, indent=2), "utf-8")
        return opts | {key: cm}

    def _boundary(self, opts: dict, paths, proj: Path, label: str) -> dict:
        """촬영 위치(GPS)의 볼록껍질 + 여유(m)로 처리 범위를 제한한다.
        희소 점군의 엉터리 점 때문에 정사영상 범위가 수 km 로 부풀어 메모리가 터지는 것을 막는다."""
        if not self.cfg.get("auto_boundary", True) or "boundary" in opts:
            return opts
        import geopandas as gpd
        from shapely.geometry import MultiPoint
        pts = []
        for p in list(paths)[:: max(1, len(paths) // 400)]:
            ll = metadata.gps_latlon(p)
            if ll:
                pts.append((ll[1], ll[0]))
        if len(pts) < 3:
            return opts
        g = gpd.GeoSeries([MultiPoint(pts).convex_hull], crs=4326)
        utm = g.estimate_utm_crs()
        buf = float(self.cfg.get("boundary_buffer_m", 60))
        g = g.to_crs(utm).buffer(buf).to_crs(4326)
        f = proj / "boundary.geojson"
        f.write_text(g.to_json(), "utf-8")
        o = self.cfg.get("odm", {})
        path = f"/datasets/{proj.name}/boundary.geojson" if o.get("engine", "docker") == "docker" else str(f)
        self.log(f"{label} 처리 범위 제한: 촬영 위치 + {buf:.0f} m ({f.name})")
        return opts | {"boundary": path}

    # 2) 정사모자이크(멀티스펙트럼) ------------------------------------------
    def odm_ms(self):
        o = self.cfg.get("odm", {})
        proj = self.work / "odm_ms"
        imgs = [b.path for c in self.captures for b in c.bands.values()]
        odm_runner.prepare_project(proj, imgs, o.get("link_mode", "hardlink"))
        opts = odm_runner.DEFAULT_MS_OPTIONS | o.get("ms_options", {})
        opts = self._resolve_resolution(opts, [c.ref.path for c in self.captures], "MS")
        opts = self._boundary(opts, [c.ref.path for c in self.captures], proj, "MS")
        self.ortho_ms = odm_runner.run_odm(
            proj, opts, log_path=self.work / "odm_ms.log", dry_run=o.get("dry_run", False),
            engine=o.get("engine", "docker"), odm_path=o.get("odm_path"), gpu=o.get("gpu", False),
            max_concurrency=o.get("max_concurrency"))
        self.log("MS 정사영상:", self.ortho_ms)

    # 3) 식생지수 ----------------------------------------------------------
    def indices(self):
        ortho = Path(self.cfg.get("ms_orthophoto") or getattr(self, "ortho_ms", None)
                     or odm_runner.find_orthophoto(self.work / "odm_ms"))
        names = self.cfg.get("indices", ["NDVI", "GNDVI", "NDRE", "LCI"])
        self.index_paths = idx_mod.write_indices(ortho, self.out, self.prefix, names,
                                                 band_order=self.cfg.get("band_order") or getattr(self, "bands", None))
        self.log("지수 저장:", ", ".join(p.name for p in self.index_paths.values()))

    # 4) RGB 정사영상(선택) --------------------------------------------------
    def odm_rgb(self):
        if not self.rgb_folders:
            self.log("RGB 폴더 없음 → 건너뜀")
            return
        o = self.cfg.get("odm", {})
        proj = self.work / "odm_rgb"
        imgs = metadata.scan_rgb_folder(self.rgb_folders)
        bad = [p for p in imgs if not metadata.exif_readable(p)]
        if bad:
            self.log(f"EXIF 를 읽을 수 없는 RGB 사진 {len(bad)}장 제외:", ", ".join(p.name for p in bad[:10]))
            (self.work / "rgb_excluded.txt").write_text("\n".join(map(str, bad)), "utf-8")
            imgs = [p for p in imgs if p not in set(bad)]
        odm_runner.prepare_project(proj, imgs, o.get("link_mode", "hardlink"))
        opts = odm_runner.DEFAULT_RGB_OPTIONS | o.get("rgb_options", {})
        opts = self._resolve_resolution(opts, imgs, "RGB")
        opts = self._boundary(opts, imgs, proj, "RGB")
        p = odm_runner.run_odm(proj, opts, log_path=self.work / "odm_rgb.log", dry_run=o.get("dry_run", False),
                               engine=o.get("engine", "docker"), odm_path=o.get("odm_path"),
                               gpu=o.get("gpu", False), max_concurrency=o.get("max_concurrency"))
        if p:
            import shutil
            shutil.copy2(p, self.out / f"{self.prefix}_RGB.tif")

    # 5) PIX4D 비교 ---------------------------------------------------------
    def compare(self):
        ref = self.cfg.get("reference_dir")
        if not ref:
            return
        from .compare import compare_folder, apply_shift
        names = self.cfg.get("indices", ["NDVI", "GNDVI", "NDRE", "LCI"])
        rep = compare_folder(self.out, ref, names, self.work / "compare_pix4d.json", ours_prefix=self.prefix)
        for k, v in rep.items():
            if isinstance(v, dict):
                sh, sc = v.get("shift") or {}, v.get("shift_corrected") or {}
                self.log(f"{k}: 이동 E{sh.get('east_m', 0):+.2f} m N{sh.get('north_m', 0):+.2f} m | "
                         f"bias {sc.get('bias', float('nan')):+.3f} RMSE {sc.get('rmse', float('nan')):.3f} r {sc.get('r', float('nan')):.3f}")
        if self.cfg.get("align_to_reference"):
            sh = rep.get(names[0], {}).get("shift")
            if sh and sh["response"] > 0.05:
                apply_shift(list(self.out.glob(f"{self.prefix}_*.tif")), -sh["east_m"], -sh["north_m"])
                self.log("기준영상 위치로 평행이동 적용")

    # 6) 필지별 자르기 -------------------------------------------------------
    def fields(self):
        shp = self.cfg.get("fields_dir")
        if not shp:
            return
        from .fields import load_fields, clip_to_fields
        rasters = {n: p for n, p in (getattr(self, "index_paths", None) or {
            n: self.out / f"{self.prefix}_{n}.tif" for n in self.cfg.get("indices", ["NDVI", "GNDVI", "NDRE", "LCI"])}).items()
            if Path(p).exists()}
        out = clip_to_fields(rasters, load_fields(shp), self.cfg.get("fields_output_dir", self.out / "필지별"), self.date)
        self.log("필지별 저장", len(out), "개")

    STEPS = ("scan", "odm_ms", "indices", "odm_rgb", "compare", "fields")

    def run(self, steps=None):
        steps = steps or self.cfg.get("steps") or self.STEPS
        if "scan" not in steps and "odm_ms" in steps:
            steps = ["scan", *steps]
        optional = {"odm_rgb", "compare", "fields"}
        failed = []
        for s in steps:
            self.log("==>", s)
            try:
                getattr(self, s)()
            except Exception as e:
                if s not in optional:
                    raise
                failed.append(s)
                self.log(f"[실패] {s}: {e}  → 다음 단계로 계속")
        if failed:
            self.log("실패한 선택 단계:", ", ".join(failed), "(--steps 로 해당 단계만 다시 실행 가능)")


def load_config(path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)
