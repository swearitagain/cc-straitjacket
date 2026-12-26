# CC皮肤 · 制作与安装管理工具

《艾尔登法环 黑夜君临》基米整合包（`2.8.2 beta8` / `beta9`，支持 30 槽）的 **CC皮肤** 开源工具链与安装管理器源码。

> **合规声明**：本公开仓库及 Release **只包含原创代码和纯程序框架**，不含任何第三方角色模型、贴图、配音素材、游戏文件或签名私钥。

## 主要功能

- **一键图形安装器（`manager/`）**：自动识别基米目录与 30 个自制槽位，支持一键安装、原地升级、文件损坏修复、安全卸载、一键撤销备份，以及基米更新后一键恢复丢失的姿态登记（含启动守卫脚本）。
- **完整制作工具链**：涵盖模型封包、红宝石光晕独立开关、16 组动态表情（`expression/`）、独立远景压缩（`lod/`）、`NRVOICE1` 语音工具（`voice/`）与头像渲染（`portrait/`）。

## 玩家怎么用（使用打包好的管理器）

1. **彻底退出游戏和基米启动器**（含右下角托盘）。
2. 完整解压 `CC皮肤` 文件夹，双击打开 **`CC皮肤管理器.exe`**。
3. 选好基米整合包目录，点 **「一键安装」**；进游戏按 `F5` →「自制」即可穿戴。
4. 以后基米更新后如动作异常，退出启动器打开管理器点 **「修复」** 即可 1 秒恢复。

## 开发者目录结构

| 目录 | 用途 |
| --- | --- |
| `src/`、`tools/`、`checks/` | 模型构建、物理、红宝石光晕开关、FLVER/HKX 封包与测试 |
| [manager/](manager/README.md) | 图形安装管理器（C# WinForms + Python 后端 + 隔离导入） |
| [expression/](expression/README.md) | 16 组动态表情生成、闭眼修正与预览 |
| [lod/](lod/README.md) | 独立 `_l` 远景件压缩生成 |
| [voice/](voice/README.md) | `NRVOICE1` 语音包编解码与校验 |
| [portrait/](portrait/README.md) | 离线头像渲染与预览页组装 |

## 本地构建速查

环境要求：Windows、Python 3.11+、Blender 4.2 LTS、.NET Framework 4.8（需自备本地合法素材及兼容的 `SoulsFormats.dll` 到 `.local/bin/`）。

```powershell
# 构建模型与光晕开关
python -m pip install -r requirements.txt
.\tools\build.ps1
blender --background --factory-startup --python-exit-code 1 --python src/build_cc_straitjacket_master.py
python src/rebuild.py --package
python src/glow.py
python src/glow_switch.py

# 编译并测试安装管理器
.\manager\src\compile.ps1
.\manager\ui\build.ps1 -Output .\manager\dist\CC皮肤
python -B -X utf8 .\manager\src\pack.py
python -B -X utf8 .\manager\tests\test_manager.py
```

详细模块说明见各子目录 `README.md`。请妥善保管本地 `.local/pack-signing.xml` 签名私钥，切勿上传公开仓库。
