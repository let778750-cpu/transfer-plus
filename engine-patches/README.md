# BabelDOC 0.7.1 适配

以下 Python 适配位于 `server/rmb/engine_patch.py`。0.4.4 的生产路径另包含本文末尾的原生分批补丁。

- 普通 Times/Nimbus 等斜体中的变量基字在上游默认判断中可能被当作正文。适配将 italic/oblique 字体原字形纳入数学保护，其他字体仍使用原规则；明确传入字体模式，使 Rust 桥接调用 Python 判断入口。
- 0.7.1 的发行 wheel 未启用阶段捕获开关。清洁输出的 `MDocument.artifact()` 在 writer 完成后导出最终 IR，并用上游序列化器保存。质量检查绑定这个实际最终布局及交付候选 PDF 哈希，不把带调试标记的 PDF 当作交付结果。
- 调试解析提供源数学字形清单。跨两次解析使用稳定的原绘制顺序匹配段落；随机 debug ID 不作为跨次身份。
- 使用同步 `do_translate` 与 ProgressMonitor，规避异步完成通知与空队列等待的竞态。每个任务运行在独立子进程，取消时关闭所属 Windows Job Object。

公式检查涵盖字形、字码、字体、相对位置、相对字号和对象宽高。多行公式组、未完整保护的斜体片段、占位符损坏及安全排版失败会触发原段/整页回退。保护只能发现明确覆盖的错误，不能证明任意 PDF 全部正确。

`upstream/` 保存对应 v0.7.1 的源码用于审查，实际运行版本由 requirements.lock 固定。升级引擎时必须重新检查上述入口和真实数学版式。

## 0.4.4 的 Windows 原生引擎

[分批及回填补丁](section-batches.patch)对应 BabelDOC 0.7.1 的提交 `d922e2b0c5a353bde8731921eb442c07ae75849d`。补丁保留原来的段落标识，结合文本结尾、跨栏几何和标题选择批次，混合短章节批次在每行提供局部标题，复杂公式和图注采用较小批量。对于跟随英文标识符的受保护大写后缀，回填阶段用原标记的实际内容检查中文领属短语是否把两者分开。该步骤沿用翻译后的中文措辞与原 PDF 的后缀对象。

`windows/section-engine.pyd.gz` 是验收用 64 位 Windows 原生扩展的 gzip 压缩包。`scripts/build_runtime.py` 安装锁定的官方 wheel 后，检查其原生扩展 SHA-256，再将此文件解压到独立运行包，更新 wheel 的 RECORD。`scripts/package_release.py` 同样验证最终扩展的哈希。源码、原生扩展和对应许可证随源码包一并交付。

| 扩展 | SHA-256 |
|---|---|
| 官方 Windows wheel 中的扩展 | `1fdb6a254f7881ada4cca83d206f0e82f71526a24f22a449285237ca58ca7c1b` |
| 0.4.4 通过验收的扩展 | `ab207127c14fd9dbab265facc7ae2ee7c48345df40fe3f5c7d8a469f68001c5f` |

要从源码重建，请取上游完整提交（含 Cargo.lock），将本仓库中的补丁应用到其根目录，再用 maturin 构建。Windows 环境需预先安装 Python、Rust 和与目标 ABI 匹配的原生编译工具。下面的 PowerShell 命令从本仓库根目录执行，使用单独的上游检出目录。

```powershell
$sectionPatch = (Resolve-Path 'engine-patches/section-batches.patch').Path
git clone https://github.com/funstory-ai/BabelDOC.git BabelDOC-build
git -C BabelDOC-build checkout d922e2b0c5a353bde8731921eb442c07ae75849d
git -C BabelDOC-build apply --check $sectionPatch
git -C BabelDOC-build apply $sectionPatch
Push-Location BabelDOC-build
try {
    maturin build --locked --release -i python
} finally {
    Pop-Location
}
```

验收扩展使用 Rust 1.100.1、GNU Windows x86-64 目标、LLVM-MinGW 及 CPython 3.12，采用 PyO3 的 abi3 接口。工具链、链接器和工作目录可能改变重建产物的二进制哈希。发布包中固定使用上表的验收文件。[上游完整源码](https://github.com/funstory-ai/BabelDOC/tree/d922e2b0c5a353bde8731921eb442c07ae75849d)
