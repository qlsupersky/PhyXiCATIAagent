# 统一 CATIA MCP · catia-v5

在 OpenCode 中只注册 `catia-v5`。原生建模直接使用适配器进程内的 NativeService，几何操作走原 CATIA STA。两者共享工作目录、任务记录与互斥数据库。无需再启动 `native-modeling` 进程。

## 部署

1. 按 [上游说明](https://github.com/daiemon12/catia-v5-mcp-server) 安装 Python 3.12 虚拟环境和依赖。本分支验证的上游提交为 `ae47bbf6353cf16bda78e23640db6012de890471`，依赖包括 pywin32、jsonschema 和 MCP SDK。独立部署上游源码。原生建模还使用 Windows .NET Framework 64 位编译器和本项目的 `bridge/NativeModeling.cs`。
2. 将[单服务配置示例](../examples/opencode-mcp.example.json)中路径换成本机绝对路径。使用上游环境的 Python 运行本仓库的 `catia_adapter.py --upstream <上游源码目录> --interactive`。保留原工作目录和执行门路径，历史任务仍在原工作目录的 `native-modeling/jobs`。
3. 旧操作结束后，用该项替换原两个本地 MCP 注册，保留其他 MCP 和模型配置。重启客户端或重新连接。直接 MCP 客户端用 `tools/list` 查看目录。PTC 用户按[安装说明](../code_mode/README.md)更新配置，用 `python code_mode/conn_call.py health` 检查后端。外层 `catia-code` 仍只提供程序提交、状态和目录三个入口。
4. 交互模式应返回 `{"catia-v5":106}`。包括 98 个上游工具、3 个计划工具、2 个原生建模工具和 3 个交互工具。关闭交互模式时不加载 `catia_review`、`catia_pmi` 和 `catia_drafting`，剩 103 个。注册重名会中止启动。

## 调用对照

| 旧调用 | 新调用 | 参数 |
| --- | --- | --- |
| native-modeling.modeling_execute | catia-v5.modeling_execute | 新任务传 request_id、requirement、macro_ascii、checks，可选 summary |
| native-modeling.modeling_run | catia-v5.modeling_execute | 已准备并预留的任务只传 job_id 和原始 macro_ascii |
| native-modeling.modeling_status | catia-v5.modeling_status | 空对象查询执行门，传 job_id 读取原生建模记录 |
| catia-v5.catia_plan_status | 保持原名 | 按 request_id 查询几何操作计划 |
| catia-v5 其他工具 | 保持原名 | 使用实时目录中的参数 |

两种执行参数互斥。原生建模不能嵌套在 `catia_plan_run` 中，需在同一个 PTC 程序内按顺序调用。旧 QuickJS 脚本的 `tools.native_modeling` 由新版 worker 兼容转发。直接 MCP 客户端需要按表修改工具名。旧版独立启动脚本仅用于兼容历史环境。

```javascript
const v5 = tools.catia_v5;
const state = (await v5.modeling_status({})).data;
if (state.gate.status !== 'IDLE') return {gate: state.gate.status};
await v5.catia_connect({});
const doc = (await v5.catia_get_active_document_info({})).data;
return {name: doc.name, path: doc.path};
```

[法兰示例](../code_mode/examples/flange.js)演示新零件建模与重开读回。每个新设计使用新的外层和内层请求 ID。失败时先检查原始记录，未知状态不重发。

## 本机验证范围

通过真实 stdio 读取工具清单，确认名称唯一且目录一致。PTC 查询了既有任务和活动文档。随后在新零件中建模外径 48、内径 18、厚 7 mm 的圆环，保存重开后读到两个草图、一个拉伸和一个切除，体积 10885.618545 mm³，与理论值相符。验证后恢复原活动文档。已准备任务分支通过模拟派发测试，未对所有工具逐项做几何验收。
