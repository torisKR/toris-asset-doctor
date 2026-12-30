# Toris Asset Doctor

게임·앱 출시 전에 PNG 에셋의 기본적인 크기·경로 문제를 확인하는 오프라인 Rust CLI입니다. 원본 이미지를 변경하지 않으며 계정·API 키·업로드가 필요 없습니다.

[English](../README.md) · 한국어 · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · [Français](README.fr.md)

## 1. 모바일 텍스처 크기 문제를 예제로 확인하기

[Godot 공식 문서](https://docs.godotengine.org/en/stable/tutorials/3d/3d_rendering_limitations.html#texture-size-limits)는 일반적인 모바일 환경의 텍스처 한계로 4,096px을 안내합니다. 실제 타깃의 기준을 선택하세요. 이 합성 예제는 한 변이 설정한 기준보다 1px 큰 PNG를 찾는 로컬 메타데이터 검사이며, 엔진 임포트나 플랫폼 호환성을 판정하는 도구는 아닙니다.

Git, [Rust와 Cargo](https://rustup.rs/) 1.85 이상 및 네이티브 링커가 필요합니다. Bash 터미널(Windows는 Git Bash, 실행 파일에는 `.exe` 확장자)에서 실행하세요.

```sh
git clone https://github.com/torisKR/toris-asset-doctor.git
cd toris-asset-doctor
cargo build --release --locked --offline
./target/release/toris-asset-doctor scan examples/demo/clean --require-assets
```

정상 PNG 두 장의 메타데이터에서 발견 항목 없음, 종료 코드 **0**이 나옵니다. 다음 명령을 별도로 실행하세요.

```sh
./target/release/toris-asset-doctor scan examples/demo/oversized --max-edge-pixels 4096 --require-assets --html > asset-report.html
```

`banner.png`(4097 × 8px)에 `PNG_DIMENSION_LARGE` 경고가 1건 발생하여 종료 코드 **1**입니다. 의도된 예제 실패이며 `asset-report.html`이 생성됩니다. 로컬 브라우저에서 파일을 열어 확인하세요.

![실제 합성 HTML 보고서에서 banner.png의 크기 초과 경고를 보여 주는 Findings 영역](mobile-texture-findings.png)

[복사 가능한 GitHub Actions 예제](../README.md#put-this-check-on-pull-requests)는 PR에서 동일한 기준을 검사하고 실패 상태를 유지하면서 선택적으로 HTML 보고서만 저장합니다. 실제 보고서의 상대 파일명과 메타데이터를 볼 수 있는 권한 범위를 확인한 뒤 아티팩트 저장을 사용하세요.

남은 이미지가 크기 검사를 통과해도 필수 스프라이트가 누락될 수 있으므로, [검토한 에셋 기준본으로 누락을 검사하는 방법(영문)](SPRITE_BASELINE.md)을 확인하세요.

## PNG + JSON 아틀라스 쌍 검사하기

PNG 파일이 크기 검사를 통과하더라도 JSON 프레임이 이미지 밖으로 벗어날 수 있습니다. 단일 페이지, 회전 없음, 배율 1의 TexturePacker JSON Hash에 대해 Python 3.9 이상(표준 라이브러리만 필요)으로 실행하세요. Windows에서는 필요시 `python`을 사용합니다.

```sh
python3 -B examples/ci/verify_atlas_pair.py examples/atlas-pair/atlas.png examples/atlas-pair/valid.json
python3 -B examples/ci/verify_atlas_pair.py examples/atlas-pair/atlas.png examples/atlas-pair/out-of-bounds.json
```

같은 원본 합성 PNG를 사용하며 첫 검사는 종료 코드 **0**, 두 번째는 오른쪽 경계 65가 실제 폭 64를 초과하여 종료 코드 **1**입니다. 픽셀 디코딩·패킹·엔진 동작 검증이 아닙니다. [지원 범위와 결과·제한·대안 안내(영문)](ATLAS_PAIR.md)를 확인하세요.

## 2. 설치하고 내 프로젝트 확인하기

```sh
cargo install --path . --locked --offline
toris-asset-doctor --version
toris-asset-doctor scan examples/demo/clean --require-assets
```

`"My Game/Assets"`를 실제 에셋 폴더로 바꾸세요. 현재 소스 설치 방법을 제공합니다. 검사할 형식에 맞게 아래 명령 중 하나를 선택하세요. 기본 검사는 PNG만 확인합니다.

PNG만 검사하는 경우:

```sh
toris-asset-doctor scan "My Game/Assets" --require-assets
```

JPEG 또는 정적 WebP도 검사하려면 필요한 형식의 옵션을 추가하세요. 아래는 세 형식을 모두 검사하는 예입니다.

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --require-assets
```

`--require-assets`는 검사가 완료됐는데 선택한 형식에서 읽어 낸 메타데이터가 한 건도 없으면 종료 코드 **1**을 반환합니다. 선택한 모든 형식의 존재를 각각 보장하지는 않습니다. 빈 목록이 의도된 경우에만 생략하세요. 출력된 메타데이터 수를 확인하고, 파일별 상세 정보가 필요하면 선택한 명령에 `--json`을 추가하세요.

다른 프로젝트라면 실제 절대 경로를 지정하거나 해당 프로젝트에서 터미널을 열고 `./Assets`를 검사하세요. 지정 경로의 `..` 및 심볼릭 링크나 리파스 포인트가 포함된 루트 경로는 거부합니다.

## 3. 무엇을 확인하나요?

PNG 시그니처·IHDR 헤더, 가로·세로 중 4096px 초과, 파일 크기 8MiB 초과, ASCII 대소문자만 다른 동일 상대 경로를 확인합니다. 종료 코드 0은 발견 사항 없음, 1은 발견 사항 있음, 2는 검사 미완료 또는 잘못된 사용입니다.

Windows에서 이름이 달라지거나 사용할 수 없는 PNG 상대 경로(예약 문자·장치 이름, 앞뒤 ASCII 공백, 끝 마침표)도 경고합니다. Unix에서 읽을 수 있는 PNG는 목록에 그대로 남기며, 이름 끝의 공백이나 마침표를 제거해야 `.png`가 되는 파일은 경고만 표시하고 헤더는 읽지 않습니다. Windows에서는 위험한 경로 이름을 건너뛰고 미완료로 표시합니다.

기본값이자 최대 제한은 항목 20,000개와 깊이 32이며 정적인 심볼릭 링크/리파스 포인트를 따라가지 않습니다. 전체 픽셀·CRC 검증, 중복 이미지 판별, 스토어 심사 기준 검증은 하지 않습니다. 신뢰할 수 있고 검사 중 변경되지 않는 폴더에서 사용하세요.

`--jpeg`를 지정하면 PNG 검사에 JPEG 프레임 헤더와 인코딩된 가로·세로 크기 확인이 추가됩니다(EXIF 방향 보정·전체 디코딩 제외). 기본 PNG 출력은 그대로이며 이 모드의 JSON은 스키마 3입니다. [JPEG 검사 안내(영문)](JPEG.md)를 확인하세요. `--webp`를 별도로 지정하면 정적 WebP 메타데이터도 검사하며 JSON 스키마 4가 사용됩니다. 애니메이션 WebP, SVG 등의 형식은 지원하지 않습니다. [WebP 검사 안내(영문)](WEBP.md)를 확인하세요.

자세한 옵션·판정 기준은 [영문 가이드](../README.md)를 확인하세요. [기여 안내](../CONTRIBUTING.md) · [MIT 라이선스](../LICENSE)
