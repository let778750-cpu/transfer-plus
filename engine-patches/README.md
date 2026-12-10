# BabelDOC 0.7.1 适配

以下 Python 适配位于 `server/rmb/engine_patch.py`。0.4.5 的生产路径另包含本文末尾的原生分批补丁。

- 普通 Times/Nimbus 等斜体中的变量基字在上游默认判断中可能被当作正文。适配将 italic/oblique 字体原字形纳入数学保护，其他字体仍使用原规则；明确传入字体模式，使 Rust 桥接调用 Python 判断入口。
- 0.7.1 的发行 wheel 未启用阶段捕获开关。清洁输出的 `MDocument.artifact()` 在 writer 完成后导出最终 IR，并用上游序列化器保存。质量检查绑定这个实际最终布局及交付候选 PDF 哈希，不把带调试标记的 PDF 当作交付结果。
- 调试解析提供源数学字形清单。跨两次解析使用稳定的原绘制顺序匹配段落；随机 debug ID 不作为跨次身份。
- 使用同步 `do_translate` 与 ProgressMonitor，规避异步完成通知与空队列等待的竞态。每个任务运行在独立子进程，取消时关闭所属 Windows Job Object。

公式检查涵盖字形、字码、字体、相对位置、相对字号和对象宽高。多行公式组、未完整保护的斜体片段、占位符损坏及安全排版失败会触发原段/整页回退。保护只能发现明确覆盖的错误，不能证明任意 PDF 全部正确。

`upstream/` 保存对应 v0.7.1 的源码片段用于审查，实际运行版本由 requirements.lock 固定。升级引擎时必须重新检查上述入口和真实数学版式。

## Windows 原生引擎

[分批及回填补丁](section-batches.patch)对应 BabelDOC 0.7.1 的提交 `d922e2b0c5a353bde8731921eb442c07ae75849d`。补丁保留原来的段落标识，结合文本结尾、跨栏几何和标题选择批次，混合短章节批次在每行提供局部标题，复杂公式和图注采用较小批量。对于跟随英文标识符的受保护大写后缀，回填阶段用原标记的实际内容检查中文领属短语是否把两者分开。该步骤沿用翻译后的中文措辞与原 PDF 的后缀对象。

0.4.5 对同一阅读区内的普通正文采用 900 个估算 token、16 段的分批阈值，遇到公式、表格或图注时沿用 360 个估算 token、8 段的阈值。段落标识用于匹配返回值，中文行数由排版器决定。

源码树仅保存通用补丁与构建脚本。构建运行包时，`scripts/build_runtime.py` 校验锁定的上游源码归档，应用补丁，再用 maturin 和 Rust 编译 Windows 扩展，将其装入锁定 wheel 的相应位置并更新 RECORD。需要 Git、maturin 1.15.0、Rust 和相应的 Windows 链接工具链。可通过 `--engine-source-zip` 使用事先下载的同一上游源码，或通过 `--engine-wheel` 安装已验收的 wheel。两条路径均会校验输入。

| 扩展 | SHA-256 |
|---|---|
| 官方 Windows wheel 中的扩展 | `1fdb6a254f7881ada4cca83d206f0e82f71526a24f22a449285237ca58ca7c1b` |
| 0.4.4 通过验收的扩展 | `ab207127c14fd9dbab265facc7ae2ee7c48345df40fe3f5c7d8a469f68001c5f` |
| 0.4.6 Windows 正式运行包中的扩展 | `9ed054ef5f242aadc930168e4cc5c0d9932b30e7fe5bed92674779632be3dd49` |
| 0.4.5 实机测试的扩展 | `e1cf9a31c37f7586907332293677dc7b86bec56f4c92e27e05f3a666bd5fb294` |
| 0.4.5 Windows 正式运行包中的扩展，由同一源码和补丁重建 | `9771d2140639f8c01466a0e4f7d0ff2fe39140b26f129a6f4241ebbfba7d3d4d` |

也可以独立重建 wheel。请取上游完整提交（含 Cargo.lock），将本仓库中的补丁应用到其根目录，再用 maturin 构建。Windows 环境需预先安装 Python、Rust 和与目标 ABI 匹配的原生编译工具。下面的 PowerShell 命令从本仓库根目录执行，使用单独的上游检出目录。

```powershell
$bibliographyPatch = (Resolve-Path 'engine-patches/bibliography.patch').Path
$figurePatch = (Resolve-Path 'engine-patches/figure-regions.patch').Path
$formPatch = (Resolve-Path 'engine-patches/form-order.patch').Path
$sectionPatch = (Resolve-Path 'engine-patches/section-batches.patch').Path
git clone https://github.com/funstory-ai/BabelDOC.git BabelDOC-build
git -C BabelDOC-build checkout d922e2b0c5a353bde8731921eb442c07ae75849d
git -C BabelDOC-build apply --check $sectionPatch
git -C BabelDOC-build apply $sectionPatch
git -C BabelDOC-build apply --check $formPatch
git -C BabelDOC-build apply $formPatch
git -C BabelDOC-build apply $figurePatch
git -C BabelDOC-build apply $bibliographyPatch
Push-Location BabelDOC-build
try {
    maturin build --locked --release -i python
} finally {
    Pop-Location
}
```

验收扩展使用 Rust 1.100.1、GNU Windows x86-64 目标、LLVM-MinGW 及 CPython 3.12，采用 PyO3 的 abi3 接口。工具链、链接器和工作目录可能改变重建产物的二进制哈希。发布打包默认校验上表中与源码版本对应的扩展哈希。独立构建如因工具链不同得到另一哈希，可以在验收该制品后向 `scripts/package_release.py` 传入 `--engine-sha256`，清单将记录该值。[上游完整源码](https://github.com/funstory-ai/BabelDOC/tree/d922e2b0c5a353bde8731921eb442c07ae75849d)

0.4.6 的 [Form 绘制顺序补丁](form-order.patch) 在解析器进入有效 Form XObject 前写出父内容流中已缓冲的字形。嵌套和多次调用同一 Form 的回归在 [原生顺序测试](../tests/test_form_order.py) 中。发布构建采用 Rust 1.100.1、maturin 1.15.0、LLVM-MinGW 20261202（clang 23.1.7）和 CPython 3.12.4。GNU 构建环境须能执行 `python3`，编译 freetype-sys 时需把锁定的 `libz-sys-1.1.31/src/zlib` 纳入 C 头文件搜索路径。

0.4.6 的 [配图保护补丁](figure-regions.patch)接收 Python 版面适配器依据图注、表题、图形及边界确认的图内区域。覆盖字形面积至少 90% 时，保护区域优先于正文与自动生成的备用文本行。表格、正式图注与独立排版的分图说明保持各自的布局。

[书目保护补丁](bibliography.patch)将原页和栏内位置确认的参考文献字形保留在原文层，跳过段落翻译。
