# SO-101 AI 控制台

输入想要的机械臂姿态，控制台读取六轴位置，把文字转换为受约束的关节目标，再显示本次动作的变化量和执行按钮。点击按钮后，系统重新核对起始位置、限位和使能状态，按限速轨迹执行。支持 DeepSeek 解析、无密钥仿真、自动估算幅度、实机串口、姿态预设、录制回放和双路摄像头预览。

## 10 分钟复现指南

验证环境为 Windows 11、64 位 Python 3.11、Edge 或 Chrome。仿真与自动测试无需摄像头、机械臂或 DeepSeek 密钥。

### 1. 获取代码和运行测试

打开 PowerShell。已在仓库目录时，从创建虚拟环境的命令开始。

```powershell
git clone https://github.com/3503799261-blip/so101-ai-contest.git
cd so101-ai-contest
py -3.11 -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
& '.\.venv\Scripts\python.exe' -B -X utf8 -m unittest discover -s tests -v
```

完整依赖见 [requirements.txt](requirements.txt)。测试包括模型响应转换、软件限位、串口协议、独立控制页、急停、心跳、动作录制和回放计划。

### 2. 打开仿真，验证动态按钮

双击 `start-demo.bat`，或运行下方命令，再打开[本机页面](http://127.0.0.1:8766)。

```powershell
& '.\.venv\Scripts\python.exe' -B main.py
```

1. 确认页脚设备显示「六轴仿真」。在文字框直接点击示例「夹爪张开一点」，再点「生成动作按钮」。
2. 检查预览显示夹爪约 +2°，其余轴没有变化。界面显示「本地规则」时使用固定语法解析，便于离线复现。
3. 勾选设备控制中的活动空间确认，点「启用动作」，再点本次生成的按钮。几秒后，夹爪读数到达目标。
4. 输入「肘部编码器减少 3 度」可验证明确角度，输入「移动到前探」可验证命名姿态。「动作录制与回放 → 仿真往返」可验证多点轨迹。
5. 点击「紧急卸力」后，状态切换到急停锁存。确认后可点击「急停复位」，再按正常流程使能。

### 3. 使用 DeepSeek 解析

在「设备控制 → DeepSeek 设置」填写自己的 API 密钥。也可在启动控制台的同一个 PowerShell 会话里设置环境变量，变量见 [.env.example](.env.example)。网页输入的密钥只在进程中保存。解析时发送指令、关节角度、限位和预设名称。仿真设备同样支持使用真实接口。 [DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)

## 服务器仿真演示

[1Panel 部署配置](deploy/README.md)提供 Docker Compose 和 OpenResty 反向代理流程。

## 实机复现

实机模式使用开过限位校准的 12V SO-101 从臂。依照所用套件的串口驱动指引安装驱动，核对从臂 COM 和 USB 序列号，确认设备处于位置模式。项目依次检查舵机身份、硬件限位、位置和力矩读回。 [SO-101 硬件与校准文档](https://huggingface.co/docs/lerobot/en/so101)

1. 从 [hardware.example.json](hardware.example.json) 复制出本机的 `hardware.local.json`。填写从臂的 `usb_serial`、六个舵机 `ids` 和六组已验证的 `limits` 原始编码器上下限。`port` 留为 `auto` 会按 USB 序列号唯一匹配，也可以填写具体 COM。六轴顺序为底座、肩部、肘部、腕俯仰、腕旋转、夹爪。本机配置由 Git 忽略。
2. 释放旧控制台占用的从臂串口。在参赛版目录运行下方命令。若仿真仍在默认端口运行，先关闭对应的 PowerShell 服务窗。
3. 点击「只读连接」。六轴读数和力矩状态确认后，优先试一条小幅度命令，先生成并查看变化量，再按页面上的流程使能和执行。
4. 对于「伸直」等与实机零位相关的目标，可先在现场确认姿态并保存「伸直」预设，再输入「把机械臂伸直」。

```powershell
& '.\.venv\Scripts\python.exe' -B main.py --hardware hardware.local.json --open-browser
```

软件急停依赖本机进程和串口。实机演示须确保急停、可靠支撑和断电方式触手可及，预先检查活动空间；示意图和关节限位用于辅助查看。 [机器人应用安全参考](https://www.osha.gov/otm/section-4-safety-hazards/chapter-4)

## 代码来源和提交记录

参赛实现从本仓库的 HTTP 骨架开始。控制状态机、机械臂示意、文本动作规划和界面在这个仓库中按模块开发。机械臂采用 SO-101 结构，串口实现依据 STS3215 的公开寄存器和数据帧文档，依赖 `pyserial`。DeepSeek 是可选联网服务。 [Waveshare ST3215 资料](https://docs.waveshare.com/ST3215_Servo)

```powershell
git log --reverse --oneline
```

- [motion.py](motion.py) 和 [simulator.py](simulator.py) 实现状态、限速和仿真。
- [intent.py](intent.py) 将文字解析为可验证目标，支持按限位估算度数。
- [feetech.py](feetech.py) 连接实机并读回硬件状态。
- [main.py](main.py) 提供本地接口和操作确认。
- [static](static/) 提供姿态预览、六轴读数、执行按钮和视频。
- [recordings.py](recordings.py) 实现手动示教的采样记录。
- [tests](tests/) 可重跑协议与动作链路的验证。
