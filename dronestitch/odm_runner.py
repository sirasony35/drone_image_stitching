"""OpenDroneMap(ODM) 실행 래퍼: 프로젝트 폴더 준비 → ODM 실행(docker 또는 Windows 네이티브) → 산출물 찾기."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_MS_OPTIONS = {
    "radiometric-calibration": "camera+sun",  # DN→반사율(일사센서 사용)
    "orthophoto-resolution": "auto",          # cm. auto = 원본 고도·초점거리로 계산한 GSD(98 m→약 4.5 cm)
    "fast-orthophoto": True,                  # 평지(간척지) 기준: 조밀 점군 생략으로 시간 단축
    "skip-3dmodel": True,
    "skip-report": True,
    "feature-quality": "medium",
    "primary-band": "auto",
}
DEFAULT_RGB_OPTIONS = {
    "orthophoto-resolution": "auto",          # auto = RGB 원본 GSD(98 m→약 2.6 cm)
    "fast-orthophoto": True,
    "skip-3dmodel": True,
    "skip-report": True,
    "feature-quality": "medium",
}


def prepare_project(project_dir: str | Path, images: list[Path], mode: str = "hardlink") -> Path:
    """ODM 프로젝트 폴더(<project>/images) 준비. 같은 드라이브면 하드링크(용량 0), 실패 시 복사."""
    img_dir = Path(project_dir) / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    from collections import Counter
    dup = {n for n, k in Counter(Path(x).name for x in images).items() if k > 1}
    for src in images:
        src = Path(src)
        # MicaSense 는 SET 폴더마다 IMG_0000 부터 다시 번호를 매긴다 → 이름이 겹치면 상위 폴더명을 붙인다
        name = f"{src.parent.parent.name}_{src.parent.name}_{src.name}" if src.name in dup else src.name
        dst = img_dir / name
        if dst.exists():
            continue
        if mode == "hardlink":
            try:
                os.link(src, dst)
                continue
            except OSError:
                pass  # exFAT·다른 드라이브 등 → 복사
        shutil.copy2(src, dst)
    return img_dir


def _opts_to_args(opts: dict) -> list[str]:
    args = []
    for k, v in opts.items():
        if v is False or v is None:
            continue
        args.append(f"--{k}")
        if v is not True:
            args.append(str(v))
    return args


def build_command(project_dir: str | Path, opts: dict, engine: str = "docker",
                  odm_path: str | None = None, image: str = "opendronemap/odm:latest",
                  gpu: bool = False, max_concurrency: int | None = None) -> list[str]:
    project_dir = Path(project_dir).resolve()
    parent, name = project_dir.parent, project_dir.name
    extra = _opts_to_args(opts)
    if max_concurrency:
        extra += ["--max-concurrency", str(max_concurrency)]
    if engine == "docker":
        cmd = ["docker", "run", "--rm"]
        if gpu:
            cmd += ["--gpus", "all"]
            image = image.replace("odm:latest", "odm:gpu")
        cmd += ["-v", f"{parent}:/datasets", image, "--project-path", "/datasets", name]
        return cmd + extra
    if engine == "native":
        # Windows ODM 설치본: <설치폴더>\run.bat --project-path <parent> <name>
        run = Path(odm_path or r"C:\ODM") / ("run.bat" if os.name == "nt" else "run.sh")
        return [str(run), "--project-path", str(parent), name] + extra
    raise ValueError(f"알 수 없는 engine: {engine}")


def run_odm(project_dir, opts, log_path=None, dry_run=False, **kw) -> Path | None:
    cmd = build_command(project_dir, opts, **kw)
    print("[ODM]", " ".join(cmd))
    if dry_run:
        return None
    log = open(log_path, "w", encoding="utf-8") if log_path else None
    try:
        p = subprocess.run(cmd, stdout=log or None, stderr=subprocess.STDOUT)
    finally:
        if log:
            log.close()
    if p.returncode != 0:
        raise RuntimeError(f"ODM 실패(code {p.returncode}). 로그: {log_path}")
    return find_orthophoto(project_dir)


def find_orthophoto(project_dir) -> Path | None:
    p = Path(project_dir) / "odm_orthophoto" / "odm_orthophoto.tif"
    return p if p.exists() else None
