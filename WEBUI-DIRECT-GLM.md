# WebUI 直连 GLM 和 CATIA

直连入口为 `direct_web.py`。浏览器继续使用项目 WebUI，Python 连接器直接请求 GLM API，解析模型返回的编排动作，再把 JavaScript 交给本地 Code Mode。Code Mode 在 QuickJS 中运行程序，通过统一的 `catia-v5` MCP 操作 CATIA。本入口无需安装或运行 OpenCode。

## 启动

准备 Python 3.12、Node.js、CATIA V5 与[统一 MCP 配置](docs/SECOND-MCP.md)。后端配置使用 Code Mode 已支持的 JSON，建模和几何操作共用同一个 CATIA 工作目录和执行门。若已安装 Code Mode，可以通过 `--worker` 使用其现有 QuickJS 运行时。

```powershell
python -m pip install -r code_mode/requirements.txt Pillow
python direct_web.py --project "C:/work/catia-direct" --backends "C:/work/backends.json" --node "C:/tools/node.exe" --worker "C:/tools/CodeMode/code_mode/runtime/worker.mjs"
```

也可以在源码的 `code_mode/runtime` 下执行 `npm ci --ignore-scripts`，使用该运行时时可省略 `--worker`。

默认模型是 `glm-5.3-flash`。连接器可以读取本机 CCSwitch 里的 `phyxi-catia-micu-glm-5-3-flash`，或从启动进程读取 `PHYXI_GLM_BASE_URL` 和 `PHYXI_GLM_API_KEY`。地址填写 API 根路径。默认对米醋使用 Responses，其他服务使用 Chat Completions。可用 `--protocol responses`、`--protocol chat` 或 `--model` 指定已配置的接口及模型。API Key 不写入会话库。

网页打开后，点击“连接 CATIA”，再提交任务。首次操作可输入“读取当前文档和执行门状态”。建模指令可同时指定尺寸、输出路径和验证要求。支持多轮对话、多步骤任务、PNG/JPEG 和 UTF-8 文本附件。右侧显示实际提交的程序、请求编号和执行结果。文本上下文取最近八轮，图片只随上传当轮发送。原生执行器留存的绑定截图可送回模型，图片理解取决于实际 API。会话和执行摘要保存在项目目录的 SQLite 中。

## 执行与恢复

模型可查询工具目录、提交 JavaScript 或直接回复。连接器分配外层请求 ID，执行前读取共享执行门，运行中用同一 ID 查询。模型可用程序内的 `connectorRequestId` 派生内层计划 ID。重复提交相同任务返回记录。遇到失败或状态不明时，连接器保留结果并停止当前轮后续 CAD 操作。“停止后续编排”在当前操作结束后生效。服务中断后使用“刷新已有结果”读回已记录的 PTC 状态。

## 2026 年 12 月 2 日验证

WebUI 的 HTTP 入口使用本地模拟的 Responses API，连到真实 Code Mode 和 CATIA。验证了 PNG 字节传递、多轮文本上下文、模型动作驱动建模、原生零件保存重开、结果及绑定 JPEG 回传，以及同一任务重复提交不再次派发。新建的测试件为 44 × 26 × 9 mm 原生拉伸零件，重开读回体积为 10,296 mm³。

已配置的 GLM 服务对 Responses 和 Chat Completions 均返回 HTTP 403。真实 GLM 编排与识图仍待可用服务联调。现有零件编辑工具可由同一 Code Mode 调用，本次真实 CAD 验证覆盖新建及重开核验。
