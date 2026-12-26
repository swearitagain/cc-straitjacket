# CC皮肤 · 衣柜及语音头像

- 衣柜与安装管理器优先使用 [CC皮肤.png](dist/CC皮肤.png)，256 × 256 像素，RGB，深蓝灰背景。
- 语音图标优先使用 [CC皮肤-voice.png](dist/CC皮肤-voice.png)，256 × 256 像素，RGBA，透明背景。最终图标文件名由接收方应用按实际编号决定。
- 两组均有 64、128、160 和 512 像素的候选。[512 像素预览](dist/CC皮肤-512.png)

使用当前 C.C. 模型的头、身体和手臂网格、6 张同版材质贴图、面部 GLB 的 Irony、HalfSmile、Composed 三组形态键，直接在 1536 × 1536 采样网格上进行正交投影与深度栅格化。保留金眸、发夹和领章，面部采用克制的轻微讥诮。独立预览着色，未使用游戏截图。图标无文字和外框，便于不同界面裁切。

## 复现与校验

从本目录执行。沿用相邻表情项目的现成 Python 环境。需要 Python 3.14.3、NumPy 2.5.5、SciPy 1.18.1、Pillow 13.0.0。

~~~powershell
$python = '..\cc-expression\.venv\Scripts\python.exe'
& $python -B -X utf8 .\render.py
& $python -B -X utf8 .\verify.py
~~~

[校验清单](audit.json)记录输入和输出哈希、相机、形变权重与 PNG 格式。检查覆盖每个尺寸的圆形裁切安全区、色彩通道、透明度和文件一致性。尚未验收游戏内菜单的实际显示。此工程不改游戏和源项目，不执行安装或发布。

