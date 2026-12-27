# CC皮肤管理器 2.0.0

管理器支持按套选择、原槽更新、姿态登记修复、选择性卸载与单步撤销。玩家可从[项目首页](../README.md)获取含六套衣装的完整 ZIP。

## 单独使用管理器

完整解压 GitHub Release 中的工具 ZIP，将 2.0 的 `CC皮肤.ccpack` 放在 EXE 旁，或者启动后选择和拖入离线包。管理器无需联网，也不会自动下载衣装。工具版使用六枚矢量图标，随衣装安装包提供的界面使用衣装头像。

## 构建和测试

Windows x64，PowerShell，.NET Framework 4.8，开发测试使用 Python 3.11 或更新版。在仓库根目录运行以下命令。

```powershell
.\manager\ui\build.ps1 -ToolOnly
python -B -X utf8 -m unittest discover -s manager\tests -v
```

独立编译界面不需要模型和游戏文件。省略 -ToolOnly 时，编译器可以从本地 ui/looks 读取六张 PNG 和 ui/avatar.ico，缺图会自动使用内置图标。

完整构建另需在 manager/lab/beta8 与 manager/lab/beta9 下准备对应 Launcher/App 的开发副本，同时配置隔离的 lab/Game。先编译桥接组件，再从本地 64 位 CPython 3.14 目录复制运行环境，保留相应的许可文件。

```powershell
.\manager\src\compile.ps1
python -B -X utf8 .\manager\src\assets.py --python-home "$env:PYTHON314_HOME"
```

桥接组件验证配套离线包。首次开发构建会在本地 .local 中产生自己的签名身份。自行构建的身份对应自行签发的包，请勿混用正式版目录或将私钥提交到仓库。

### 隔离回归

[workshop_upgrade.py](tests/workshop_upgrade.py) 把测试用启动器复制到临时目录，从 ZIP 运行管理器，核对所有部件与表情、十位英雄的姿态编号及撤销后的文件。升级测试使用公开 1.1.1 的原安装包先生成真实单套安装记录。

```powershell
python -B -X utf8 manager\tests\workshop_upgrade.py --lab manager\lab --mode clean --beta 8 --package "$env:CC_PLAYER_ZIP"
python -B -X utf8 manager\tests\workshop_upgrade.py --lab manager\lab --mode upgrade --beta 9 --baseline "$env:CC_111_ZIP" --package "$env:CC_PLAYER_ZIP"
```

只测白衣时使用 --mode white。追加 --tool 指向独立工具 ZIP，可验证它加载外置 ccpack 的行为。

## 代码结构

- ui 下的窗口、衣装卡片、程序调用和内置图标分别维护。勾选衣装时只重算槽位。
- src/manager.py 负责读取已装状态与原工坊版单套收据。快速检测检查签名清单。完整校验和写入前验证全部载荷，提交前再核对目录状态。
- src/cc_stream.py 按需还原勾选的衣装，每套还原后核对原始 ZIP 摘要。
- src/archive.py、slices.py、pack.py、slot_tables.py 供制作端使用。新离线包采用 CCSkin.Pack.v4。已装的 1.1.1 由新版管理器直接识别，升级不需要载入旧离线包。
- src/versions.json 对应受测启动器和原版运行时。更新表格时应重新验证两个环境的导入结果、升级和撤销。
