# 2.1.1 衣装制作

本版沿用 2.1.0 的六套衣装和槽位表。beta13 配合启动器 1.3.7 使用已验证的 Import11.dll，签名包增加 beta13 的运行时校验信息。

本目录存放可复用的融合、校验和离线包构建代码。模型输入放在本地 models，输出写入 artifacts，和管理器源码分开。请在仓库根目录运行各阶段。

## 装配顺序

1. 在 models/core 准备角色骨骼、表情、共用几何和材料。在 models/motion/collection.json 列出衣装，在 models/motion/outfits 下维护每套的网格、部件清单、装备属性、物理参数、远景与头像。models/library 仅存放本地共享输入。
2. 编译 NativeParts 与 Cut。-Bin 指向本地制作依赖目录，需提供相容的 SoulsFormats、编码组件及其依赖、制作所用原版压缩库和 Loom.exe.config。安装管理器与隔离测试目录参见[管理器说明](../manager/README.md)。
3. 构建后，五套衣装将鞋腿并入主体，觉醒魔女预留独立头纱部件。头部与身体均不作为可隐藏件。装配时统一登记骨骼顺序，同时保留每套实际部件的骨架表。
4. 对 motion 衣装，构建过程调用 [long_hair.py](src/long_hair.py)，根据服装轮廓调整两束前发和七条后发骨链，再把骨架同步写入各近远景部件。保留原始装配结果，调整后的输出写入 artifacts/long-hair。需要 NumPy 和 SciPy，版本见根目录 requirements.txt。
5. 在 beta8、beta9 和 beta11 的参考组件上逐槽导入，再按部件边界和贴图层级合并重复数据。签名前会核对每套衣装的导入表与源文件指纹。

```powershell
.\workshop\scripts\compile.ps1 -Bin "$env:CC_BUILD_LIBS"
python -B -X utf8 workshop\release.py list
python -B -X utf8 workshop\release.py build --jobs 2
python -B -X utf8 workshop\release.py tables --jobs 3
python -B -X utf8 workshop\release.py compress --jobs 3
python -B -X utf8 workshop\release.py sign
```

默认构建衣装版，默认目录为 manager/dist/CC皮肤 和 manager/lab，可用 --kit 和 --lab 指向独立目录。适配作者自有的本地签名工具链时可用 --key 和 --out 指定签发身份与新文件路径。同名包不会被覆盖。

生成的离线包与玩家安装 ZIP 是两层文件。用于玩家的目录需包含管理器、离线包、桥接与导入组件、运行库、使用说明和启动脚本。不要将 lab、开发素材、测试数据和签发凭据混入交付目录。
