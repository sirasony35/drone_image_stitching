import os
import cv2
import tifffile as tiff  # <-- 새로운 라이브러리를 사용할 겁니다.

# --- 사용자가 직접 수정해야 할 부분 ---
# TODO: 오류가 발생하는 TIF 파일 하나의 '전체 절대 경로'를 입력하세요.
# 예시: "C:/Users/user/Desktop/data/GJR_03.../IMG_0000_1.tif"
single_image_path = "data/GJR_03_250808_M350_1구역/1구역/0000SET/000"
# -------------------------------------

print(f"테스트할 파일 경로: {single_image_path}")

# --- 진단 1: 파이썬이 파일을 실제로 찾을 수 있는가? ---
print("\n--- 진단 1: 경로 유효성 검사 ---")
if os.path.exists(single_image_path):
    print("✅ 성공: 파이썬이 해당 경로에서 파일을 찾았습니다.")
else:
    print("❌ 실패: 파이썬이 해당 경로에서 파일을 찾지 못했습니다. 경로를 다시 확인해주세요.")
    exit() # 경로가 틀리면 여기서 중단

# --- 진단 2: OpenCV로 파일을 읽을 수 있는가? ---
print("\n--- 진단 2: OpenCV로 이미지 로드 ---")
try:
    img_cv2 = cv2.imread(single_image_path)
    if img_cv2 is not None:
        print(f"✅ 성공: OpenCV가 이미지를 성공적으로 읽었습니다. 이미지 크기: {img_cv2.shape}")
    else:
        print("❌ 실패: OpenCV가 이미지를 읽지 못했습니다. (파일 형식 불일치 가능성 높음)")
except Exception as e:
    print(f"❌ 실패: OpenCV로 읽는 중 예외 발생: {e}")


# --- 진단 3 (해결책): tifffile 라이브러리로 파일을 읽을 수 있는가? ---
print("\n--- 진단 3: tifffile로 이미지 로드 ---")
print("이 라이브러리는 특수 TIF 파일을 읽는 데 더 강력합니다.")
try:
    # 먼저 라이브러리를 설치해야 합니다. 터미널에서: pip install tifffile
    img_tiff = tiff.imread(single_image_path)
    if img_tiff is not None:
        print(f"✅ 성공: tifffile이 이미지를 성공적으로 읽었습니다. 이미지 크기: {img_tiff.shape}")
    else:
        print("❌ 실패: tifffile도 이미지를 읽지 못했습니다.")
except ImportError:
    print("오류: 'tifffile' 라이브러리가 설치되지 않았습니다.")
    print("터미널에 'pip install tifffile imagecodecs'를 입력하여 설치해주세요.")
except Exception as e:
    print(f"❌ 실패: tifffile로 읽는 중 예외 발생: {e}")