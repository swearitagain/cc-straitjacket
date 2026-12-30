# CC皮肤管理器 2.1.2

管理器支持按套选择、原槽更新、姿态登记修复、选择性卸载与单步撤销。玩家可从[项目首页](../README.md)获取含六套衣装的完整 ZIP。

## 单独使用管理器

完整解压 GitHub Release 中的工具 ZIP，将正式签名的 `CC皮肤.ccpack` 放在 EXE 旁，或者启动后选择和拖入离线包。管理器无需联网，也不会自动下载衣装。工具版使用六枚矢量图标，随衣装安装包提供的界面使用衣装头像。

## 运行库与修复

已核验的运行库仍校验其摘要；已知启动器选择对应导入器。基米或启动器未在记录内时，改为先尝试最新已提供的原生导入适配器，不再以版本号拒绝新装或损坏重建。实际调用在隔离临时目录执行；模型、表情、材质、槽位元数据必须与签名表一致，成功后才提交事务。缺少组件、已知组件被修改、真实导入失败和产物不符仍会停止。beta14 与启动器 1.3.9 已通过真实原生事务回归。

旧版外观仍在但姿态登记被清空时，可先选择“修复”补回已装的登记。管理器核对磁盘姿态和原有安装记录，只改缺失的登记项。选择“安装 / 更新”才会导入新版部件。

### 支持的皮肤版本

以[发布记录](https://github.com/swearitagain/cc-straitjacket/releases)和实际交付的皮肤包为准。1.0.0、1.1.0、1.1.1 是白衣单套，2.0.0、2.1.0 和 2.1.1 公开交付的是六套衣装版。1.1.0 只留存了发行 ZIP 的摘要，作为升级来源时需要原单套收据和匹配的白衣模型标识。

跨版本更新和补登只处理可识别的正式安装。相同版本修复要使用原包，包内容不同会停止写入。只有名字相同、没有来源凭据的不同外观不会被接管。

## 构建和测试

Windows x64，PowerShell，.NET Framework 4.8，开发测试使用 Python 3.11 或更新版。在仓库根目录运行以下命令。

```powershell
.\manager\ui\build.ps1 -ToolOnly
python -B -X utf8 -m unittest discover -s manager\tests -v
```

独立编译界面不需要模型和游戏文件。省略 -ToolOnly 时，编译器可以从本地 ui/looks 读取六张 PNG 和 ui/avatar.ico，缺图会自动使用内置图标。

完整构建需为 manager/lab 下的 beta8、beta9、beta11 准备 Launcher/App 编译引用，同时配置隔离的 lab/Game。可用 -ReferenceRoot 指定既有引用目录，用 -Beta11App 直接读取 1.3.5 启动器目录。生成槽位表时也可指定 --beta11-app。签包前要求三套导入器对同一外观的 30 个槽位产生一致文件。先编译桥接组件，再从本地 64 位 CPython 3.14 目录复制运行环境，保留相应的许可文件。

```powershell
.\manager\src\compile.ps1
python -B -X utf8 .\manager\src\assets.py --python-home "$env:PYTHON314_HOME"
```

桥接组件验证配套离线包。首次开发构建会在本地 .local 中产生自己的签名身份。自行构建的身份对应自行签发的包，请勿混用正式版目录或将私钥提交到仓库。

### 隔离回归

[workshop_upgrade.py](tests/workshop_upgrade.py) 把测试用启动器复制到临时目录，从 ZIP 运行管理器，核对所有部件与表情、十位英雄的姿态编号及撤销后的文件。升级测试先用公开 1.1.1 原安装包生成单套安装记录，再核对公开 2.1.1 衣装包的 SHA-256。

```powershell
python -B -X utf8 manager\tests\workshop_upgrade.py --lab manager\lab --mode clean --beta 8 --package "$env:CC_PLAYER_ZIP"
python -B -X utf8 manager\tests\workshop_upgrade.py --lab manager\lab --mode clean --beta 13 --package "$env:CC_PLAYER_ZIP"
python -B -X utf8 manager\tests\workshop_upgrade.py --lab manager\lab --mode upgrade --beta 9 --baseline "$env:CC_111_ZIP" --package "$env:CC_PLAYER_ZIP"
```

只测白衣时使用 --mode white。追加 --tool 指向独立工具 ZIP，可验证它加载外置 ccpack 的行为。

在 beta13 上，完整包已验证六套同时安装到第 25 至 30 格、38 个近远景部件、表情与姿态、原槽升级和撤销。工具版另测了第 30 格的头部近景、远景和表情同时损坏后的重建。2.1.0 与 2.1.1 使用相同的衣装资源，更新收据时不会重复导入校验完好的模型。

## 送审文件

[本版校验清单](contents-v2.1.2.json)记录完整安装包和 26 个送审文件的摘要。除 13 个 EXE、DLL 外，还包括 manager.py、cc_stream.py、启动脚本和 10 个 Python 扩展模块。程序文件均来自完整下载包。同名版本的 GitHub 独立工具使用内置图标，其窗口程序与完整安装包存在图标差别。

## 代码结构

- ui 下的窗口、衣装卡片、程序调用和内置图标分别维护。勾选衣装时只重算槽位。
- src/manager.py 负责读取已装状态与原工坊版单套收据。快速检测检查签名清单。完整校验和写入前验证全部载荷，提交前再核对目录状态。
- src/cc_stream.py 按需还原勾选的衣装，每套还原后核对原始 ZIP 摘要。
- src/archive.py、slices.py、pack.py、slot_tables.py 供制作端使用。新离线包采用 CCSkin.Pack.v4。已装的 1.1.1 由新版管理器直接识别，升级不需要载入旧离线包。
- src/versions.json 对应受测启动器和原版运行时。更新表格时应重新验证各个环境的导入结果、升级和撤销。


## 2.1.2 回归
33 项两套管理器单测通过；本套在 beta14 验证六套全新安装、25–30 槽、逐套损坏重建、姿态登记恢复、升级、卸载与撤销。测试只复制最小运行组件，不建立完整游戏副本。原生导入失败、生成部件哈希不符、伪造签名均不能写入。重建时官方槽位导入时间会刷新，除该时间戳外元数据与资源字节一致；撤销恢复操作前的原字节。
