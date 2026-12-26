# NRVOICE1 语音编解码工具

本目录提供与基米整合包兼容的 `NRVOICE1` 语音包通用编解码工具 [nrvoice.py](nrvoice.py)（48 kHz 单声道全频带 Opus，312 样本 pre-skip，每帧 960 样本，支持 18 类动作分组与头/条目 SHA-256 校验）。

本仓库仅发布编解码源码，不包含任何第三方配音或音频素材。制作个人语音包时，请仅使用你拥有合法使用权的音频文件，并在本地生成 `.nrvoice` 与对应图标后交由 [manager/](../manager/README.md) 打包与管理。
