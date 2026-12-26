# C.C. 白色拘束服

《艾尔登法环 黑夜君临》基米整合包的单套皮肤构建源码，适配 2.8.2 测试版 8。项目覆盖 Blender 整理、服饰与头发蒙皮、次级运动、材质贴图、四件封包和回读检查。

本仓库仅发布代码。原始角色资源、游戏与模组文件、参考材质、个人存档、实机截图及第三方程序均需自行在本地准备。请只使用有权使用的素材。

## 衣柜光晕

在白衣版的发夹与领章上使用工坊支持的自发光材质。只拆出饰件图集里红宝石所在的 60 和 76 个三角面，沿用原贴图。脸、眼睛、头发、皮肤和衣料继续使用原有着色器。手、腿的封包和姿态模板无需更换版本。

先完成下文的基线构建和检查，再把工坊的 [make_matbin.py](https://github.com/aa903061825/NightreignModSource/blob/d191fb9f131056ea28b892f8f62c20821ed12426/workshop/tools/make_matbin.py) 原文件保存至 `.local/bin/make_matbin.py`。请保留原始换行，生成前会核对脚本 SHA-256。

```powershell
python src/glow.py
python checks/verify_glow.py
python -m unittest discover -s checks -p "test_*.py" -v
```

使用 **`dist/glow/CC_Straitjacket.zip`** 导入，配套模板在同一目录。该包有四个部件及一份 `material/CCS3_CrimsonGlow.matbin`。默认自发光强度 0.055、光晕 0.36，可用 `--strength` 和 `--halo` 调整构建参数。材质的四个采样器与 FLVER 都引用同一张饰件图集的对应通道。

在「自制」中穿上白衣版，打开「调整」，将列表向上滚到「光照」。保持亮度不变，依次检查光晕 0%、原样和 200%。[工坊制作说明](https://github.com/aa903061825/NightreignModSource/blob/d191fb9f131056ea28b892f8f62c20821ed12426/workshop/README.md) 说明了材质文件的布局。

### 区分导入、控件和渲染

1. 查看启动器导入的记录是否自动出现 `glow = true`，核实 `USER_MATERIALS` 已就绪。不要手改登记表。
2. 在同一角色、同一镜头下调整滑条，观察发夹与领章。姿态日志中的 `SKIN_LIGHT_LOOK` 会给出衣柜传入的倍率。
3. 可用 `python checks/light_log.py <日志路径> --model 7906` 查看倍率和绘制计数。换成自己的实际型号。各档建议保持超过两次统计间隔。`lit_draws` 是整进程累计值，需与同一时段截图一起核实。若出现 `SKIN_LIGHT_HEAP_OFF reason=top_in_use` 且 `no_heap` 递增、`lit_draws` 不动，说明渲染环节没有应用光照，单凭滑条和登记不能判断画面已改变。

## 项目结构

| 位置 | 用途 |
| --- | --- |
| `src/build_cc_straitjacket_master.py` | 在 Blender 中生成白衣母版，烘焙 AO 并准备贴图 |
| `src/rebuild.py` | 从母版复建动作修订版，用 `--package` 输出四件和姿态模板 |
| `src/tailor.py`、`retouch.py`、`finish.py`、`soft_hair.py` | 高领、袖口、胸带、后发分层和蒙皮 |
| `tools/` | FLVER 写入与读取、挂点检查、Windows 编译脚本 |
| `checks/` | 骨架一致性、前倾、衣领、头发和四肢的几何检查 |

## 本地准备

在 Windows 上使用 Python 3.11 或更高版本、Blender 4.2 LTS 和 .NET Framework 4.8。主构建脚本使用 NumPy 和 SciPy。编译时将兼容的 SoulsFormats 及其依赖放到 `.local/bin/`，包括 System.Numerics.Vectors、System.Text.Encoding.CodePages、System.Buffers、System.Memory 和 System.Runtime.CompilerServices.Unsafe。

以下路径均相对于仓库根目录，`.local/` 和 `build/` 受 Git 忽略。

- 将同版本参考的 `Hiro-7800.json` 放入 `.local/refs/`。放入从合法本地参考包解出的四个 `{hd,bd,am,lg}_m_7800-partsbnd-dcx/` 目录，保留各自的 FLVER 和 BD 内层的 `BD_M_7800-anibnd-wanibnd/skeleton.hkx`。
- 工具路径见 [paths.py](src/paths.py)。可用环境变量或 `.local/paths.json` 指定 `CC_TEXCONV`、`CC_WITCHY`、`CC_HAVOK`、`CC_PYTHON` 和 `CC_SKIN_TOOL`。分别指向 DirectXTex、WitchyBND、HavokToolset、Python 和 hajimi-skin-maker 的 `skin_tool.py`。未配置时在 `.local/bin/` 查找。
- 从头制作时需要 `.local/model/player_354_3_c.dae` 及 `.local/inputs/` 中准备好的 PNG。身体使用 `qm3_body_{d,m,n,na,ns}_2x.png`，头发使用 `qm_hair_{d,n,ns,mask}_2x.png`，眼睛、脸、皮肤使用 `qm_eye_do_4x.png`、`qm_face_d_4x.png` 和 `qm_skin_d_4x.png`。

## 构建与核验

在项目根目录运行。已有 248 骨母版导出、DDS 缓存、回读记录及 `.local/seed/CC_Straitjacket.json` 时可跳过 Blender 那一行。母版与修订版分开保存。重建会刷新对应输出目录。

```powershell
python -m pip install -r requirements.txt
.\tools\build.ps1
blender --background --factory-startup --python-exit-code 1 --python src/build_cc_straitjacket_master.py
python src/rebuild.py --package
python checks/verify_build.py
python checks/pose_test.py .local/seed/CC_Straitjacket.json dist/CC_Straitjacket.json --require-improvement
python checks/intersection.py build/revised/export --profile dist/CC_Straitjacket.json
python checks/collar_test.py build/revised/export --profile dist/CC_Straitjacket.json --stress
python checks/limb_test.py build/revised/export --profile dist/CC_Straitjacket.json
```

`dist/CC_Straitjacket.zip` 为启动器四件包，源型号 7163。`dist/CC_Straitjacket.json` 为单独的姿态模板，导入后按实际分配的型号登记。不要将别人的本机槽号或配置表复制到自己的安装目录。

当前基线为 280 骨、35 条物理链、129 个物理节点、35 个胶囊碰撞体和 44 个装备挂点。将已知可用的 ZIP 与模板放到 `.local/verification/` 后，运行 `python checks/verify_build.py --compare .local/verification` 可比较每件内容及模板，忽略 ZIP 日期。

几何检查使用绑定姿势或指定的游戏矩阵快照。它不能证明所有动作无穿模。建议在训练场复测执行者腰侧武器、隐士领口、铁眼拉弓、转身和落地动作。
