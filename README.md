# MinimalIME · 极简输入法

一款主打**纯白基底 (`#FFFFFF`) + 灰色描边 (`#D4D4D8`)** 极简美学的 Windows 10/11 原生输入法（**TSF COM 架构**），内置本地 **Qwen3-0.6B-Base (Q4_K_M)** 毫秒级拼音语境预测、**100 万条开源中文词库（雾凇拼音 + 萌娘百科 + 网络热词）**、**个人词频记忆**，并支持切换自定义外部 API。

## 核心特性

- **原生 Windows TSF 输入法（`Win + Space` 切换）**
  - C++ 实现 `ITfTextInputProcessorEx`、`ITfKeyEventSink`、`ITfCompositionSink`（提供 x64 与 x86 双架构 DLL），通过低权限兼容命名管道（支持 Win11 记事本 / Edge / Chrome / VS Code / 微信 / Office）与本地引擎通信，单键 IPC 往返 `< 2ms`。
- **极简纯白灰边候选窗 + 精准光标跟随**
  - 原生 Win32 + GDI+ 抗锯齿圆角分层窗口（`WS_EX_NOACTIVATE`，绝不抢占输入焦点）；
  - 通过 TSF `ITfContextView::GetTextExt` 获取精确输入框光标位置，自动显示在输入文字**下方留白处**，不遮挡正在打的字，触底自动向上翻转；
  - 完整适配 Per-Monitor DPI（100% / 125% / 150% / 175% / 200%）及自定义缩放倍率（`85%–150%`）。
- **20–45ms 拼音精准预测 + 永不空选兜底**
  - 采用无 GBNF 开销的 **Top-1024 前缀缓存束搜索 + 上屏预判**，常见词组 20–45ms（预判命中 `< 1ms`）；
  - 支持全拼、简拼（如 `wmtqgs → 我明天去公司`）、混拼与切分歧义消歧（`fangan → 方案/反感`，`xian → 西安/先`）；
  - 超长拼音串自动通过原生词库 DP 组句，打错字母自动容错并支持逐词部分上屏；
  - 标点智能断句：逗号后保留语境，句号/问号/感叹号后自动开启新语境；
  - 本地 `user_memory.sqlite` 持续记忆你的常用词与前后词习惯。
- **三模式自由切换 + 低内存占用**
  - **本地 Qwen3 + 100 万词库**：`Q4_K_M` + `-lm none` + `-c 512`（总物理内存约 650 MB）；
  - **纯词库极速模式**：0 显存占用，约 90 MB 内存，`< 1ms` 出词；
  - **自定义 API 模式**：支持任意 OpenAI 兼容或 `llama.cpp` `/completion` 接口。

## 目录结构

```text
minimal-ime/
├── tsf_ime/                # 原生 Windows C++ TSF COM DLL (x64 & x86) 及编译/注册脚本
│   ├── MinimalIME_TSF.cpp
│   ├── MinimalIME_TSF.def
│   ├── build_tsf.ps1
│   ├── register_tsf.ps1
│   └── unregister_tsf.ps1
├── ime_app/                # 桌面主程序、GDI+ 候选窗、个人记忆、命名管道服务、控制台 UI
│   ├── main.py
│   ├── engine.py
│   ├── ui_candidate.py
│   ├── ime_hook.py
│   ├── tsf_bridge.py
│   ├── tray_settings.py
│   └── user_memory.py
├── server/                 # 拼音切分引擎、SQLite 词库编译器、Web 原型后端与基准脚本
│   ├── pinyin_engine.py
│   ├── word_dict.py
│   ├── app.py
│   └── bench.py
├── web/                    # 纯白灰边 Web 交互测试原型
├── dicts/hot_slang.dict.yaml # 可自由编辑的现代流行语/热词表
├── setup_assets.ps1        # 一键下载模型、llama.cpp 与开源词库
├── build_all.ps1           # 一键打包 MinimalIME.exe 与 TSF DLL
├── install.ps1             # 创建桌面与开始菜单快捷方式
└── uninstall.ps1           # 一键注销 TSF 并清理安装
```

## 快速构建与安装（Windows 10 / 11）

> 前置要求：Python 3.12+ / `uv`、Visual Studio 2022 C++ Build Tools（用于编译 TSF DLL）、NVIDIA GPU（或切纯词库/自定义 API 模式）。

```powershell
# 1. 下载模型、llama.cpp CUDA 与雾凇/萌娘词库并构建索引
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup_assets.ps1

# 2. 编译 MinimalIME.exe 与 x64/x86 原生 TSF DLL
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1

# 3. 注册进 Windows 系统输入法列表（需要管理员 UAC 授权）
powershell -NoProfile -ExecutionPolicy Bypass -File .\tsf_ime\register_tsf.ps1

# 4. 创建快捷方式并启动控制面板
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

安装完成后，按 `Win + Space` 选择 **「极简输入法」** 即可使用。

## 致谢

- 语言模型：[Qwen3-0.6B-Base](https://huggingface.co/Qwen/Qwen3-0.6B-Base) / [llama.cpp](https://github.com/ggml-org/llama.cpp)
- 开源词库：[雾凇拼音 rime-ice](https://github.com/iDvel/rime-ice)、[萌娘百科词库 mw2fcitx](https://github.com/outloudvi/mw2fcitx)
