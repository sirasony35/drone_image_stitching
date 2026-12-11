"""실행 예:
    python run_pipeline.py config.yaml                       # 전체
    python run_pipeline.py config.yaml --steps scan          # 원본 확인만
    python run_pipeline.py config.yaml --steps indices compare --ortho E:/.../odm_orthophoto.tif
"""
import argparse

from dronestitch.pipeline import Pipeline, load_config


def main():
    ap = argparse.ArgumentParser(description="DJI M3M 원본 → 정사영상 → 식생지수")
    ap.add_argument("config")
    ap.add_argument("--steps", nargs="+", choices=Pipeline.STEPS)
    ap.add_argument("--ortho", help="이미 만든 MS 정사영상 경로(odm_ms 생략 시)")
    ap.add_argument("--max-captures", type=int, help="표본 시험용 촬영 수 제한")
    ap.add_argument("--dry-run", action="store_true", help="ODM 명령만 출력")
    a = ap.parse_args()
    cfg = load_config(a.config)
    if a.ortho:
        cfg["ms_orthophoto"] = a.ortho
    if a.max_captures:
        cfg["max_captures"] = a.max_captures
    if a.dry_run:
        cfg.setdefault("odm", {})["dry_run"] = True
    Pipeline(cfg).run(a.steps)


if __name__ == "__main__":
    main()
