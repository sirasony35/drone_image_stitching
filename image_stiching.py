import cv2
import numpy as np
import os
import glob


def correct_reflectance(image):
    """
    이미지의 반사율을 보정하는 함수입니다. (Empirical Line Correction)

    Args:
        image (np.ndarray): BGR 포맷의 원본 이미지

    Returns:
        np.ndarray: 반사율이 보정된 이미지
    """
    # --- 사용자가 직접 수정해야 할 부분 ---
    # TODO 1: 이미지 내 보정 타겟의 좌표를 지정합니다. (x, y, width, height)
    # 예시: 좌상단 (100, 150) 지점에서 50x50 크기의 타겟
    target_roi = (100, 150, 50, 50)

    # TODO 2: 보정 타겟의 채널별 실제 반사율 값을 지정합니다. (0~1 사이 값)
    # 예시: 회색 타겟 (BGR 순서로)
    known_reflectance = {'B': 0.5, 'G': 0.5, 'R': 0.5}

    # -------------------------------------

    # 1. 이미지에서 타겟 영역(ROI)을 추출합니다.
    x, y, w, h = target_roi
    target_area = image[y:y + h, x:x + w]

    if target_area.size == 0:
        print("Warning: 보정 타겟 영역이 이미지 크기를 벗어났습니다. 보정을 건너뜁니다.")
        return image

    # 2. 타겟 영역의 채널별 평균 DN(Digital Number) 값을 계산합니다.
    # 이미지 픽셀 값은 보통 0-255 범위의 DN 값입니다.
    mean_dn = cv2.mean(target_area)
    mean_dn_b, mean_dn_g, mean_dn_r = mean_dn[0], mean_dn[1], mean_dn[2]

    # 3. 보정 계수(Correction Factor)를 계산합니다.
    # 이상적으로, 반사율 = DN * 계수 입니다. 따라서, 계수 = 반사율 / DN 입니다.
    # 0으로 나누는 것을 방지하기 위해 작은 값을 더합니다.
    factor_b = known_reflectance['B'] / (mean_dn_b / 255.0 + 1e-6)
    factor_g = known_reflectance['G'] / (mean_dn_g / 255.0 + 1e-6)
    factor_r = known_reflectance['R'] / (mean_dn_r / 255.0 + 1e-6)

    # 4. 이미지 전체에 보정 계수를 적용합니다.
    # 먼저 이미지의 픽셀 값을 0-1 범위로 정규화합니다.
    corrected_image_float = image.astype(np.float32) / 255.0

    # 각 채널에 보정 계수를 곱합니다.
    b, g, r = cv2.split(corrected_image_float)
    b *= factor_b
    g *= factor_g
    r *= factor_r

    # 5. 값을 다시 0-255 범위로 변환하여 최종 이미지를 생성합니다.
    # 1.0을 초과하는 값은 1.0으로 제한(clip)합니다.
    corrected_image_merged = cv2.merge([b, g, r])
    corrected_image_clipped = np.clip(corrected_image_merged, 0, 1.0)
    corrected_image_uint8 = (corrected_image_clipped * 255).astype(np.uint8)

    return corrected_image_uint8


if __name__ == "__main__":
    # --- 사용자가 직접 수정해야 할 부분 ---
    # TODO 3: 드론 이미지가 저장된 폴더 경로를 지정하세요.
    # 예시: "C:/Users/YourUser/Desktop/drone_pics"
    image_folder = "./drone_images"
    # -------------------------------------

    # 1. 폴더에서 모든 이미지 파일 경로를 불러옵니다.
    image_extensions = ('*.jpg', '*.jpeg', '*.png', '*.tif', '*.tiff')
    image_paths = []
    for ext in image_extensions:
        image_paths.extend(glob.glob(os.path.join(image_folder, ext)))

    print(f"총 {len(image_paths)}개의 이미지를 찾았습니다.")

    if len(image_paths) < 2:
        print("정합을 위해 최소 2개 이상의 이미지가 필요합니다.")
    else:
        # 2. 모든 이미지를 불러와 반사율 보정을 적용합니다.
        corrected_images = []
        for path in image_paths:
            print(f"처리 중: {os.path.basename(path)}")
            img = cv2.imread(path)
            if img is not None:
                # 반사율 보정 함수 호출
                corrected_img = correct_reflectance(img)
                corrected_images.append(corrected_img)

        # 3. 보정된 이미지들을 정합합니다.
        print("\n이미지 정합을 시작합니다...")
        stitcher = cv2.Stitcher_create()
        status, stitched_image = stitcher.stitch(corrected_images)

        # 4. 결과 확인 및 저장
        if status == cv2.Stitcher_OK:
            output_filename = os.path.join(image_folder, "stitched_result.png")
            cv2.imwrite(output_filename, stitched_image)
            print(f"\n✅ 정합 성공! 결과가 '{output_filename}'에 저장되었습니다.")
            # 결과 미리보기 (창이 너무 크면 주석 처리)
            # cv2.imshow("Stitched Result", stitched_image)
            # cv2.waitKey(0)
            # cv2.destroyAllWindows()
        else:
            print(f"\n❌ 정합 실패. 에러 코드: {status}")
            print("- 이미지 간의 중복 영역이 충분한지 확인하세요.")
            print("- 조명 조건이 일정한지 확인하세요.")