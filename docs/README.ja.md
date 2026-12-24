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

既定値かつ最大の上限は 20,000 項目、深さ 32 です。静的なシンボリックリンクやリパースポイントはたどりません。全ピクセルのデコードや CRC の検証、ピクセルに基づく重複画像の判定、他の画像形式やストア審査基準の検証は行いません。信頼でき、スキャン中に変更されないフォルダーで利用してください。

## オプション：バイト単位で同一の PNG を見つける

```sh
cargo run --locked --offline -- scan examples/duplicates --duplicates
```

通常のスキャンでは重複を調べません。このサンプルの PNG 3 枚はすべて 180 バイトで、デコード後のピクセルも同じですが、ファイルの全バイトが一致するのは 2 枚だけです。残りの 1 枚は PNG のテキストメタデータだけが異なります。したがって、重複グループは 1 つで終了コードは 1 です。画像の類似検索や自動削除は行わず、削減できる容量も示しません。

比較の両側から読み込むデータの合計は最大 64 MiB、比較回数は最大 16,384 組です。未完了の場合、グループは空になり終了コード 2 を返します。`--duplicates --json` はスキーマ 2 と `duplicate_scan` を提供し、通常の JSON はスキーマ 1 のままです。詳しくは[英語版ガイド](../README.md)をご確認ください。

オプションや判定基準の詳細は[英語版ガイド](../README.md)を参照してください。[コントリビューション](../CONTRIBUTING.md) · [MIT ライセンス](../LICENSE)
