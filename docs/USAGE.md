# 파이프라인 상세와 표본 시험 결과

## 1. 기준이 된 PIX4D 정합영상 구조 (간척지 261022 확인)
| 항목 | 값 |
|---|---|
| 파일 | `GCJ_<YYMMDD>_{NDVI,GNDVI,NDRE,LCI}.tif` + `_legend.png`, `GCJ_<YYMMDD>_RGB.tif` |
| 지수 래스터 | float32 1밴드, nodata −10000, LZW, 256 타일, EPSG:32652, 0.04445 m |
| RGB | uint8 RGBA, 0.0265 m |
| 반사율 보정 | `sky_sensor_without_angle`(일사센서, 각도보정 없음), Pix4Dfields 2.13.5 |
| 범위 | 한 일자 3개 비행 합본(약 1.5 × 1.8 km) |

LCI 는 Pix4Dfields 정의 `(NIR−RE)/(NIR+R)` 로 계산한다.

## 2. 원본 점검에서 확인한 것
- 비행 1회 = 4밴드 TIF(2592×1944, 16bit) 약 130~690촬영, 고도 약 98 m.
- **RTK 상태가 일정하지 않다.** 260910·261001_002 등 일부만 fix(50)이고 다수 비행은 단독측위(16, 표준편차 약 3 m).
  단독측위 비행은 절대위치가 수 m 어긋날 수 있다. `compare` 단계가 PIX4D 대비 평면 이동량을 알려주고,
  `align_to_reference: true` 로 결과를 PIX4D 좌표에 맞출 수 있다. 근본 해결은 기준국 RINEX 로 PPK 처리(폴더의 PPKRAW/OBS/NAV + MRK).
- XMP 에 BlackLevel, VignettingData/Center, SensorGain, ExposureTime(µs), SensorGainAdjustment, Irradiance, DewarpData 가 있어 반사율 보정이 가능하다.

## 3. 반사율 보정
ODM `--radiometric-calibration camera+sun` 사용. 식(ODM `opendm/multispectral.py`):
`ρ = (DN−black)/65536 · V(r) / (gain·exposure) · SensorGainAdjustment · π / Irradiance`
절대 반사율 크기는 실제보다 작게 나온다(밴드 공통 상수, ODM 포럼에도 보고됨). 정규화 지수(NDVI 등)는
밴드 공통 상수가 상쇄되므로 영향이 없다. 절대 반사율이 필요하면 반사판 촬영 후 밴드별 계수를 적용한다
(`radiometry.dn_to_reflectance(..., panel_factor=)`). [추정] DJI 가이드 원문 상수와의 일치 여부는 미확인.

## 4. 표본 시험 (2026-10-22, 비행 004 의 0021~0060, 40촬영×4밴드)
클라우드(4코어, 15 GB)에서 ODM 3.x docker, `--fast-orthophoto`, 약 5분.
- 산출: 7737×14134 px, 0.044 m, EPSG:32652, 밴드 Red/Green/NIR/RedEdge + alpha
- PIX4D 대비 평면 이동량: 동 +0.5 m, 북 +0.85 m (두 결과 모두 단독측위 GPS 기반)

| 지수 | 0.18 m 격자 r | 이동 보정 후 r | 평균(ODM / PIX4D) | RMSE |
|---|---|---|---|---|
| NDVI | 0.890 | 0.925 | 0.491 / 0.494 | 0.109 |
| GNDVI | 0.906 | 0.929 | 0.469 / 0.469 | 0.101 |
| NDRE | 0.783 | 0.828 | 0.154 / 0.171 | 0.074 |
| LCI | 0.810 | 0.849 | 0.209 / 0.226 | 0.088 |

집계 격자를 키우면 NDVI r = 0.951(1.9 m), 0.968(4.8 m), NDRE r = 0.907(1.9 m), 0.929(4.8 m).
NDRE·LCI 는 ODM 이 약 0.017 낮다(밴드별 보정·각도보정 차이로 추정).

## 5. 해상도 자동 설정
`orthophoto-resolution: auto`(기본값)면 원본 XMP 의 상대고도(H)와 초점거리(f, px)로 GSD = H / f 를 계산해 쓴다(표본 30장 중앙값).
- M3M MS: f = 2170 px → 98 m 에서 4.51 cm(PIX4D 4.45 cm), 45 m 에서 약 2.1 cm
- RGB: XMP 초점거리(px)가 없으면 EXIF 초점거리(mm)와 센서 폭(4/3", 17.3 mm)으로 계산. [미검증] 표본 RGB 로는 아직 시험 안 함
- 숫자(cm)를 직접 넣으면 그 값이 우선, `resolution_factor` 로 배수 조정 가능. 사용한 값은 작업폴더 `gsd.json` 에 남는다.
- 상대고도는 이륙지점 기준이라 평지가 아니면 실제 GSD 와 다를 수 있다.

## 6. 센서 밴드 자동 인식

- 밴드는 파일명이 아니라 각 TIF 의 XMP 밴드 이름(`Camera:BandName`)으로 판정한다. 같은 촬영은 DJI 는 파일명의 번호, MicaSense 는 `IMG_<번호>_<밴드>.tif` 의 번호로 묶는다.
- 전체 촬영의 절반 이상에 있는 밴드를 그 센서의 밴드 구성으로 보고, 그 밴드가 모두 있는 촬영만 정합에 쓴다.
- 해상도가 다른 LWIR(열화상)·PAN(전정색) 밴드는 기본으로 뺀다(`exclude_bands`). ODM 이 Altum-PT 의 PAN 밴드를 MS 와 함께 처리하는지는 실데이터로 확인 전(추정).
- `ms_bands` 로 직접 지정하면 자동 인식보다 우선한다.
- MicaSense 처럼 XMP 에 상대고도가 없으면 해상도 auto 는 ODM 자체 GSD 추정값을 쓴다. 처리 범위 제한은 EXIF GPS 로 만든다.
- Blue 밴드가 있으면 BNDVI 를 쓸 수 있다. EVI·OSAVI 는 상수항이 있어 반사율 절대값이 맞아야 하므로 검증 후 사용.
- 실데이터 확인: Mavic 3M 은 확인, Altum-PT 는 가상 파일로 읽기 로직만 확인(2026-12-11).

## 7. 전체 일자 처리 시 참고
- 한 일자 약 1,300촬영×4밴드(약 5,200장, 50 GB). ODM 메모리 요구가 크다(대략 32 GB 이상 권장, 추정).
  메모리가 부족하면 비행별로 나눠 처리하거나 `ms_options` 에 `split: 400`, `split-overlap: 50` 을 시험.
- 평지이므로 `fast-orthophoto` 기본값. 둑·수로 경계가 흐리면 `fast-orthophoto: false`.
- `link_mode: hardlink` 는 NTFS 같은 드라이브에서만 용량 없이 동작. exFAT SSD 면 자동으로 복사(용량 2배 필요).
