# drone_image_stitching

드론 원본 영상(DJI Mavic 3M 멀티스펙트럼 + RGB)을 정사영상(orthomosaic)으로 정합하고,
PIX4Dfields 정합영상 폴더와 **같은 형식의 식생지수 GeoTIFF**(NDVI·GNDVI·NDRE·LCI)를 만드는 파이프라인.
결과는 `agri_preproc/dronepre` 가 바로 읽을 수 있는 GeoTIFF 다.

```
원본 MS TIF(G/R/RE/NIR) ─ scan(XMP·RTK 점검) ─ ODM(반사율 보정+밴드정렬+정사모자이크)
   ─ indices(지수, nodata -10000, EPSG:32652, 해상도는 원본 고도로 자동) ─ compare(PIX4D 대비) ─ fields(필지별 자르기)
원본 RGB D.JPG ─ ODM ─ GCJ_<날짜>_RGB.tif (2.6 cm, 선택)
```

## 설치 (Windows, conda `python312`)
```bat
conda activate python312
pip install -r requirements.txt
```
정합 엔진은 [OpenDroneMap(ODM)](https://github.com/OpenDroneMap/ODM) 을 쓴다. 둘 중 하나가 필요하다.
- Docker Desktop 설치 후 `docker pull opendronemap/odm` (권장, `odm.engine: docker`)
- ODM Windows 설치본 (`odm.engine: native`, `odm.odm_path` 에 run.bat 폴더)

## 실행
```bat
copy config.example.yaml config_261022.yaml   & rem 경로·날짜 수정
python run_pipeline.py config_261022.yaml --steps scan                  & rem 원본 점검만
python run_pipeline.py config_261022.yaml --max-captures 40             & rem 표본 시험
python run_pipeline.py config_261022.yaml                               & rem 전체
python run_pipeline.py config_261022.yaml --steps indices compare --ortho <odm_orthophoto.tif>
```
산출물: `output_dir/GCJ_<YYMMDD>_{NDVI,GNDVI,NDRE,LCI}.tif`, `_legend.png`, (선택) `_RGB.tif`,
`필지별/<필지>/<필지>_<YYMMDD>_<지수>.tif`, 작업폴더에 `scan_summary.json`, `compare_pix4d.json`.

## 모듈
| 파일 | 역할 |
|---|---|
| `dronestitch/metadata.py` | XMP 읽기, 촬영(capture) 4밴드 묶기, RTK 상태·고도·일사량 요약 |
| `dronestitch/radiometry.py` | 영상 1장 DN→반사율(흑레벨·비네팅·게인/노출·SensorGainAdjustment·일사량), 왜곡보정, ECC 밴드정렬 (QA·외부도구용) |
| `dronestitch/odm_runner.py` | ODM 프로젝트 준비(하드링크/복사), docker·native 실행 |
| `dronestitch/indices.py` | 블록 단위 지수 계산·저장(PIX4D 형식), 범례 PNG |
| `dronestitch/compare.py` | PIX4D 대비 평면 이동량·bias·RMSE·상관, 좌표 평행이동 |
| `dronestitch/fields.py` | 필지 경계 zip 으로 필지별 자르기 |
| `dronestitch/pipeline.py`, `run_pipeline.py` | 설정 기반 전체 실행 |

자세한 내용과 10/22 표본 시험 결과: [docs/USAGE.md](docs/USAGE.md)

## 규칙
- 원본 데이터는 이 폴더로 복사하지 않는다. 경로는 설정 파일로 가리킨다(드라이브 문자는 PC마다 다름).
- 산출물·대용량 래스터는 git 에 올리지 않는다(.gitignore).
