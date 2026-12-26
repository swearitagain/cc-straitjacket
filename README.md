# CC皮肤 · 全套制作、校验与安装管理工具链

《艾尔登法环 黑夜君临》基米整合包（`2.8.2 beta8` / `2.8.2 beta9`，启动器 `1.3.3` / `1.3.4`）的 **CC皮肤** 完整构建与管理源码仓库。覆盖角色模型与物理构建、红宝石光晕独立开关、16 组动态面部表情、独立远景贴图压缩、`NRVOICE1` 语音编解码、正交渲染头像以及离线签名安装管理器。

> **合规与素材声明**：本仓库及公开 Release **仅发布原创源码与不含第三方素材的纯程序框架**。原始角色模型、贴图、配音素材、游戏本体与整合包运行库、个人存档、以及本地 RSA 签名私钥（`.local/pack-signing.xml`）均受 `.gitignore` 忽略，需在本地自行准备合法授权素材后构建。

## 仓库结构

| 目录 | 职责 |
| --- | --- |
| `src/`、`tools/`、`checks/` | Blender 母版构建、蒙皮与 280 骨/129 物理骨次级运动、红宝石自发光与衣柜可拆开关（`glow_switch.py`）、FLVER/HKX 封包与几何回读单元测试 |
| [expression/](expression/README.md) | 16 组面部形变键（含闭眼不露白几何修正 `refine.py` 与多角度深度校验 `depth.py`）、`face.glb` 导出与网格预览 |
| [lod/](lod/README.md) | 基于 BC7 mip 裁切生成独立 `_l.partsbnd.dcx` 远景件（保持拓扑、蒙皮、挂点与表情顶点序不变，远景体积缩减约 75%） |
| [voice/](voice/README.md) | 通用 `NRVOICE1` 48 kHz 单声道 Opus 语音包编解码与逐条目校验库 |
| [portrait/](portrait/README.md) | 离线正交投影头像渲染器（生成 64～512 像素深底/透明头像，供管理器与语音列表使用）与试听预览页组装脚本 |
| [manager/](manager/README.md) | **CC皮肤安装管理器**（C# WinForms 高 DPI 界面 + Python 3.14 后端 + `.NET` 隔离导入桥接），支持 RSA-3072 签名 `.ccpack` 离线更新、启动器/运行库解耦校验、全 30 槽位适配、单文件损坏修复、共享材质保留卸载与防漂移备份撤销 |

## 核心特性（v1.0.0）

- **全口径统一为「CC皮肤」**：外观显示名、语音包头、渲染头像、安装管理器、试听页与文档全面统一，便于后续继续扩展多套服装；自动识别历史旧名（`CC_Straitjacket` / `CC拘束服` / `C.C.·日语`）并沿用原槽位原地升级。
- **红宝石光晕独立开关**：将发夹与领章红宝石拆至独立可切换层，保留原版手臂与袖子；衣柜开关重启持久保留。
- **动态表情与闭眼精修**：16 组形变键、14 类动作情景及自动眨眼，姿态配置内建 `"facial": {"enabled": true}` 原生开关，经多角度深度与实机验证无外眼角露白。
- **独立远景优化**：自动生成压缩 `_l` 远景件（约 12.1 MiB），近景四件与所有骨架/表情顶点序保持原样。
- **离线签名安装管理（`manager/`）**：
  - 逐项核对 `.ccpack` RSA-3072 签名与载荷哈希、启动器（`1.3.3` / `1.3.4`）与整合包运行时（`beta8` / `beta9`）核心 DLL 哈希、8 个部件、表情文件、姿态配置与 `config.toml`、语音包及图标；
  - 写入前自动备份至游戏 `Data` 目录外，写后逐字节复核；外部变更后自动锁定撤销防覆盖其他模组；
  - 完整 14 项隔离自动化测试（覆盖全新安装、旧版原地升级、启动器 1.3.4 + beta8 混合环境、30 槽与满槽拦截、离线升级/禁降级/4 类篡改拒签、4 类损坏修复、语音补装与冲突拦截、穿戴卸载拦截、共享材质保留及 C# 界面联调）。

## 模型与光晕构建

在 Windows 上使用 Python 3.11+、Blender 4.2 LTS 与 .NET Framework 4.8。编译本地 FLVER 工具前，请将兼容的 `SoulsFormats.dll` 及其依赖放到 `.local/bin/`，并按 [paths.py](src/paths.py) 配置工具路径。

```powershell
python -m pip install -r requirements.txt
.\tools\build.ps1
blender --background --factory-startup --python-exit-code 1 --python src/build_cc_straitjacket_master.py
python src/rebuild.py --package
python src/glow.py
python src/glow_switch.py
python -m unittest discover -s checks -p "test_*.py" -v
```

其余子模块构建与复现步骤见各自目录文档：[expression/README.md](expression/README.md)、[lod/README.md](lod/README.md)、[portrait/README.md](portrait/README.md)、[manager/README.md](manager/README.md)。

## 管理器本地打包与测试

```powershell
# 1. 编译 Bridge.exe（自动在 .local/pack-signing.xml 生成本机 RSA-3072 密钥）与 Import8/9.dll
.\manager\src\compile.ps1

# 2. 编译高 DPI 图形界面（可选 -Portrait 指定本地 256x256 渲染头像）
.\manager\ui\build.ps1 -Output .\manager\dist\CC皮肤

# 3. 签发本地离线包 .ccpack 并运行全套隔离测试
python -B -X utf8 .\manager\src\pack.py
python -B -X utf8 .\manager\tests\test_manager.py
```

请务必妥善保管本地 `.local/pack-signing.xml` 私钥，切勿上传至任何公开仓库或分发包。
