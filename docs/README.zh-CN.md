# Toris Asset Doctor

这是一个离线 Rust 命令行工具，用于在游戏或应用发布前检查 PNG 资源的基本尺寸和路径问题。不会改动原始图片，也不需要账号、API 密钥或上传文件。

[English](../README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · 简体中文 · [Français](README.fr.md)

## 1. 先运行示例

需要 [Rust 和 Cargo](https://rustup.rs/) 1.85 或更高版本，以及可用的本地链接器。在源码中包含 `Cargo.toml` 的目录打开终端并执行：

```sh
cargo run --locked --offline -- scan examples/demo/clean
cargo run --locked --offline -- scan examples/demo/oversized
```

第一个目录包含两张正常的 PNG 示例，退出码应为 0。第二个目录包含一张 4097 × 8 的 PNG，将产生尺寸警告并返回退出码 1。

## 2. 安装并检查自己的资源

```sh
cargo install --path . --locked --offline
toris-asset-doctor --version
toris-asset-doctor scan examples/demo/clean --require-assets
```

将 `"My Game/Assets"` 替换为实际的资源目录。这里提供从源码安装的方法。请根据需要检查的格式选用以下命令，默认仅检查 PNG。

仅检查 PNG：

```sh
toris-asset-doctor scan "My Game/Assets" --require-assets
```

如需检查 JPEG 或静态 WebP，请添加所需格式的选项。以下示例检查全部三种格式：

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --require-assets
```

指定 `--require-assets` 后，如果扫描已完成但未成功读取任何所选格式的元数据，则退出码为 **1**。此选项不要求每种所选格式都必须存在。仅在有意允许清单为空时省略该选项。请查看输出的元数据数量；如需逐文件详细信息，可在所选命令中添加 `--json`。

如果资源位于另一个项目，请指定实际绝对路径，或者在该项目中打开终端并扫描 `./Assets`。根路径中包含 `..`、符号链接或重解析点时会被拒绝。

## 3. 检查范围

检查 PNG 文件签名和 IHDR 头部、任一尺寸超过 4096px、文件大小超过 8MiB，以及仅 ASCII 字母大小写不同的相同相对路径。退出码 0 表示无发现，1 表示有发现，2 表示扫描不完整或用法错误。

也会警告 Windows 普通路径不兼容的 PNG 相对路径（保留字符、设备名称、开头或结尾的 ASCII 空格、结尾的句点）。Unix 上可读取的 PNG 仍保留在清单中；只有去掉结尾空格或句点才以 `.png` 结尾的名称仅警告，不读取头部。Windows 上不安全的路径名称会被跳过，并将扫描标记为不完整。

默认及最大上限为 20,000 个目录项、深度 32。不会跟随静态符号链接或重解析点。不对完整像素进行解码或 CRC 验证，不判断重复图片，也不验证应用商店审核标准。请仅用于可信且扫描期间不会发生变化的目录。

使用 `--jpeg` 可在 PNG 扫描中增加 JPEG 帧头及编码尺寸检查（不进行 EXIF 方向校正或完整解码）。默认 PNG 输出保持不变，此模式的 JSON 使用版本 3。请参阅 [JPEG 检查指南（英文）](JPEG.md)。另行指定 `--webp` 可检查静态 WebP 元数据，并使用 JSON 模式 4。动画 WebP、SVG 等格式不受支持。请参阅 [WebP 检查指南（英文）](WEBP.md)。

更多选项和检查规则请参阅[英文指南](../README.md)。[贡献指南](../CONTRIBUTING.md) · [MIT 许可证](../LICENSE)
