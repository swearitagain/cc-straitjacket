# C.C. 白色拘束服 · 远景贴图

目标环境是 Windows x64 的基米 2.8.2 beta8。这里的两个成品是互斥的外观候选，供总装和隔离验收。它们都没有替用户安装或改写游戏。

| 输入 | 成品 | 用途 |
| --- | --- | --- |
| `input/glow-switch/CC_Straitjacket.zip` | `dist/glow-switch/CC_Straitjacket.zip` | 保留“红宝石光晕”开关。袖子属于身体，手臂件只控制饰品覆盖层 |
| `input/CC_Straitjacket.zip` | `dist/glow/CC_Straitjacket.zip` | 沿用标准发夹与领章原位发光 |

每个 ZIP 含四个近景件、四个远景件和原有的附属资源。两份 ZIP 与各自的输入相比，除新增或替换 `_l.partsbnd.dcx` 外，所有 ZIP 成员的解压字节均保持一致。旁边同名的 `.json` 是原姿态模板，须由集成安装流程按实际槽位绑定。不要拿 `.lod.json` 当姿态文件。

## 实际数据

| 基线 | 包内主件 → 远景件 | 启动器隔离导入后主件 → 远景件 |
| --- | --- | --- |
| 可开关 | 46.764 → 11.160 MiB | 47.846 → 12.074 MiB |
| 标准 | 46.768 → 11.164 MiB | 48.203 → 12.431 MiB |

这里是四个 DCX 的文件体积之和。启动器重编号后会重新封包。按两份隔离目录的实测结果，远景件约为主件的四分之一。独立远景资源会让下载 ZIP 比单纯四件包略大。没有测量 FPS 或游戏显存，不能把压缩体积当作渲染性能。

- 57 个 DDS 条目中有 41 个裁掉一至两级原有 mip，脸和头发最高 1024，其它最高 512，16 像素占位图保持原样。BC7 线性或 sRGB、贴图名、纹理通道和 mip 剩余字节全部保留。DDS 合计从 122.68 降至 18.68 MiB，按文件内条目计，含跨部件重复。
- 每件 FLVER、ANIBND 和嵌入骨架均与对应主件按字节核对。每件 280 骨，身体件 44 个挂点。标准版共 87,136 顶点、112 个贴图引用，可开关版共 87,268 顶点、84 个贴图引用，均无悬空引用。远景不减面，不重做蒙皮和骨架，保留表情与饰品对应的顶点顺序。
- `checks/installed-glow-switch.lod.json`、`checks/installed-glow.lod.json` 是对两份 7906 隔离导入副本的回读。正式验收仍需看游戏远近视角切换、骑马和过场，尤其检查发梢透明边缘、眼睑与眼睛、领章开关、近景是否误用远景贴图。

### 表情合并复验

2026-12-26 12:36 追加检查了两个含表情的隔离合并包，标准版 ZIP 的 SHA-256 前缀为 8e33497390ac，可开关版为 41569ac47c3b。在 7900、7906、7910、7929 各自导入后，8 组四对部件均通过清单哈希、贴图、骨架及材质引用回读。见 `checks/integrated-*.json`。文件名中的 0、6、10、29 是从零开始计数的槽位。合包重新导出后需对新文件复测；这次回读不能确认表情或光晕在屏幕上的实际效果。

## 本地构建

使用 Python 3.11 以上版本、Windows .NET Framework 4.8 和现有的 SoulsFormats 及其依赖。工具只依赖本机的 Oodle，游戏文件及构建依赖不要打进皮肤包或公开仓库。

在当前目录的普通 PowerShell 中执行，已备妥 `.local/bin/MipTail.exe` 时可省略第一条。依赖默认取自旁边的 `cc-straitjacket/.local/bin` 及本机游戏目录，换机器请向 `setup.ps1` 传入 `-SourceBin` 和 `-GameDir`。

```powershell
.\setup.ps1
python -B build_lod.py --input input\glow-switch\CC_Straitjacket.zip --output dist\glow-switch\CC_Straitjacket.zip
python -B build_lod.py --input input\CC_Straitjacket.zip --output dist\glow\CC_Straitjacket.zip
python -B -m unittest discover -s tests -v
```

如果新的表情或材质版本改变了头、身或其它部件，请对**最终版** ZIP 重新运行第二条，将输入和输出改为不同路径。工具按新主件重建全部远景件，保留附属资源和目录结构，包括新加的 `skin.json`、`face.glb` 等。它只验证这些附属条目的字节不变，表情能否触发要在总装环节验证。输入须为同一编号四件，贴图须为单层、二维、完整 mip 的 BC7 DX10 格式。不符合这些条件时会报错，避免默默丢失数据。

- `--verify-only` 只验 ZIP 和成员，仍会写审计报告。
- `--report <路径>` 自定审计报告路径，默认与输出 ZIP 同名但扩展名为 `.lod.json`。
- `--face-hair-max 512 --other-max 512` 可测试更小的纹理档，仅作备用。
- 每次生成 ZIP 都会从成品中再取出四件 HD 和对应远景件解包比对，若 FLVER 字节未变但第三方库无法解析新版本布局，会单独输出警告，详见报告的 `geometry_decoder_error`。
- 同名姿态模板存在时复制至输出目录，目标已有异版模板则停止。

## 实装副本只读检查

```powershell
python -B verify_install.py --parts "<副本>\Data\Skins\_user\content\parts" --model 7906 --reference dist\glow-switch\CC_Straitjacket.lod.json --report-name installed-glow-switch.lod.json
```

按实际型号替换 7906，若是融合表情或其他材质后的包，改用对应的 `.lod.json`。检查器会校验四对主件和远景件、声明的 SHA-256 及大小、各级贴图字节和模型骨架。报告只写入本项目的 `checks`。

