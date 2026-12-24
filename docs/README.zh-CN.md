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
toris-asset-doctor scan examples/demo/clean
toris-asset-doctor scan "My Game/Assets"
toris-asset-doctor scan "My Game/Assets" --json
```

将 `"My Game/Assets"` 替换为实际的资源目录。这里提供从源码安装的方法。

如果资源位于另一个项目，请指定实际绝对路径，或者在该项目中打开终端并扫描 `./Assets`。根路径中包含 `..`、符号链接或重解析点时会被拒绝。

## 3. 检查范围

检查 PNG 文件签名和 IHDR 头部、任一尺寸超过 4096px、文件大小超过 8MiB，以及仅 ASCII 字母大小写不同的相同相对路径。退出码 0 表示无发现，1 表示有发现，2 表示扫描不完整或用法错误。

默认及最大上限为 20,000 个目录项、深度 32。不会跟随静态符号链接或重解析点。不对完整像素进行解码或 CRC 验证，不根据像素判断重复图片，也不验证其他格式或应用商店审核标准。请仅用于可信且扫描期间不会发生变化的目录。

## 可选：查找字节完全相同的 PNG

```sh
cargo run --locked --offline -- scan examples/duplicates --duplicates
```

普通扫描不检查重复文件。三个示例 PNG 的大小均为 180 字节，解码后的像素也相同，但只有其中两个文件的所有字节完全一致。另一个文件仅 PNG 文本元数据不同。因此应报告一个重复组，退出码为 1。这不属于图片相似度搜索，也不会自动删除文件或估算可释放的磁盘空间。

比较双方累计读取的文件数据最多为 64 MiB，最多比较 16,384 对。扫描未完成时，重复组为空并返回退出码 2。`--duplicates --json` 提供版本 2 的结构和 `duplicate_scan` 字段；普通 JSON 仍为版本 1。详情请参阅[英文指南](../README.md)。

更多选项和检查规则请参阅[英文指南](../README.md)。[贡献指南](../CONTRIBUTING.md) · [MIT 许可证](../LICENSE)
