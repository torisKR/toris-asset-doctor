# Toris Asset Doctor

ゲームやアプリのリリース前に、PNG 素材のサイズやパスに関する基本的な問題を見つけるオフラインの Rust CLI です。画像を書き換えず、アカウントや API キー、アップロードも不要です。

[English](../README.md) · [한국어](README.ko.md) · 日本語 · [简体中文](README.zh-CN.md) · [Français](README.fr.md)

## 1. サンプルで試す

[Rust と Cargo](https://rustup.rs/) 1.85 以上、およびネイティブリンカーが必要です。ソースの `Cargo.toml` があるディレクトリでターミナルを開き、次を実行します。

```sh
cargo run --locked --offline -- scan examples/demo/clean
cargo run --locked --offline -- scan examples/demo/oversized
```

最初のフォルダーにある正常な PNG 2 枚は終了コード 0、次のフォルダーの 4097 × 8 PNG はサイズの警告と終了コード 1 を返します。

## 2. インストールして自分の素材を確認する

```sh
cargo install --path . --locked --offline
toris-asset-doctor --version
toris-asset-doctor scan examples/demo/clean
toris-asset-doctor scan "My Game/Assets"
toris-asset-doctor scan "My Game/Assets" --json
```

`"My Game/Assets"` を実際の素材フォルダーのパスに置き換えてください。ここではソースからのインストール方法を案内しています。

別のプロジェクトの場合は実際の絶対パスを指定するか、そのプロジェクトでターミナルを開いて `./Assets` をスキャンしてください。指定パスに `..` やシンボリックリンク、リパースポイントが含まれる場合は拒否されます。

## 3. 何を確認するか

PNG シグネチャ・IHDR ヘッダー、縦横いずれかが 4096px 超、ファイルサイズが 8MiB 超、ASCII の大文字・小文字の違いだけで一致する相対パスを確認します。終了コード 0 は指摘なし、1 は指摘あり、2 はスキャン未完了または使い方の誤りです。

Windows で使用できない、または別の名前に解決される可能性のある PNG 相対パス（予約文字・デバイス名、先頭・末尾の ASCII 空白、末尾のピリオド）も警告します。Unix で読み取れる PNG は一覧に残し、末尾を取り除いた場合にのみ `.png` になる名前は警告のみでヘッダーを読み取りません。Windows で安全に解決できない名前はスキップし、スキャンを未完了にします。

既定値かつ最大の上限は 20,000 項目、深さ 32 です。静的なシンボリックリンクやリパースポイントはたどりません。全ピクセルのデコードや CRC の検証、重複画像の判定、ストア審査基準の検証は行いません。信頼でき、スキャン中に変更されないフォルダーで利用してください。

`--jpeg` を指定すると、PNG スキャンに JPEG のフレームヘッダーと符号化寸法の確認が追加されます（EXIF による回転や完全なデコードは対象外）。既定の PNG 出力は変わらず、このモードの JSON はスキーマ 3 になります。[JPEG 検査ガイド（英語）](JPEG.md)を参照してください。別途 `--webp` を指定すると静止 WebP のメタデータも検査し、JSON スキーマ 4 を使用します。アニメーション WebP や SVG などは対象外です。[WebP 検査ガイド（英語）](WEBP.md)を参照してください。

オプションや判定基準の詳細は[英語版ガイド](../README.md)を参照してください。[コントリビューション](../CONTRIBUTING.md) · [MIT ライセンス](../LICENSE)
