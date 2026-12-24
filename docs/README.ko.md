# Toris Asset Doctor

게임·앱 출시 전에 PNG 에셋의 기본적인 크기·경로 문제를 확인하는 오프라인 Rust CLI입니다. 원본 이미지를 변경하지 않으며 계정·API 키·업로드가 필요 없습니다.

[English](../README.md) · 한국어 · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · [Français](README.fr.md)

## 1. 예제부터 실행하기

[Rust와 Cargo](https://rustup.rs/) 1.85 이상 및 네이티브 링커가 필요합니다. 소스의 `Cargo.toml`이 있는 폴더에서 터미널을 열고 다음 명령을 실행하세요.

```sh
cargo run --locked --offline -- scan examples/demo/clean
cargo run --locked --offline -- scan examples/demo/oversized
```

첫 번째 폴더의 정상 예제 PNG 두 장은 종료 코드 0, 두 번째 폴더의 4097 × 8 PNG는 크기 경고와 종료 코드 1이 나와야 합니다.

## 2. 설치하고 내 프로젝트 확인하기

```sh
cargo install --path . --locked --offline
toris-asset-doctor --version
toris-asset-doctor scan examples/demo/clean
toris-asset-doctor scan "My Game/Assets"
toris-asset-doctor scan "My Game/Assets" --json
```

`"My Game/Assets"`를 실제 에셋 폴더로 바꾸세요. 현재 소스 설치 방법을 제공합니다.

다른 프로젝트라면 실제 절대 경로를 지정하거나 해당 프로젝트에서 터미널을 열고 `./Assets`를 검사하세요. 지정 경로의 `..` 및 심볼릭 링크나 리파스 포인트가 포함된 루트 경로는 거부합니다.

## 3. 무엇을 확인하나요?

PNG 시그니처·IHDR 헤더, 가로·세로 중 4096px 초과, 파일 크기 8MiB 초과, ASCII 대소문자만 다른 동일 상대 경로를 확인합니다. 종료 코드 0은 발견 사항 없음, 1은 발견 사항 있음, 2는 검사 미완료 또는 잘못된 사용입니다.

기본값이자 최대 제한은 항목 20,000개와 깊이 32이며 정적인 심볼릭 링크/리파스 포인트를 따라가지 않습니다. 전체 픽셀·CRC 검증, 픽셀 기반 중복 이미지 판별, 타 형식 및 스토어 심사 기준 검증은 하지 않습니다. 신뢰할 수 있고 검사 중 변경되지 않는 폴더에서 사용하세요.

## 선택 기능: 바이트가 동일한 PNG 찾기

```sh
cargo run --locked --offline -- scan examples/duplicates --duplicates
```

기본 검사에서는 중복을 찾지 않습니다. 이 예제의 PNG 세 장은 모두 180바이트로 크기와 화면에 표시되는 픽셀이 같지만, 두 파일만 바이트가 완전히 동일합니다. 나머지 한 장은 PNG 텍스트 메타데이터만 다릅니다. 따라서 그룹 하나와 종료 코드 1이 예상됩니다. 이 기능은 이미지 유사도 검색이나 자동 삭제 기능이 아니며 실제 절약 가능한 용량을 의미하지 않습니다.

비교 양쪽에서 읽는 파일 데이터 합계는 최대 64MiB, 비교 횟수는 최대 16,384쌍입니다. 검사 미완료 시 그룹 결과는 비워지고 종료 코드 2를 반환합니다. `--duplicates --json`은 스키마 2와 `duplicate_scan`을 제공하며, 일반 JSON의 스키마 1은 그대로입니다. 자세한 설명은 [영문 가이드](../README.md)를 확인하세요.

자세한 옵션·판정 기준은 [영문 가이드](../README.md)를 확인하세요. [기여 안내](../CONTRIBUTING.md) · [MIT 라이선스](../LICENSE)
