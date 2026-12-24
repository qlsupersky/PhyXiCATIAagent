# CATIA-Conn · CATIA V5 本机 MCP 连接器

本分支从 GLM 直连版演进而来。启动 stdio 服务即可供支持 MCP 的客户端使用，模型由客户端选择。WebUI 也可独立读取同一工作目录中的检查记录。尺寸用 mm，角度用度，体积用 mm³。具名参数的值遵循 CATIA 原始参数的单位。

## 快速使用

Windows 上准备可运行的 CATIA V5、Python 3.12、Node.js 20 和[统一 catia-v5 后端](../docs/SECOND-MCP.md)。先按 [Code Mode 安装说明](README.md) 准备 backends.json，保留原工作目录与执行门。已有 Code Mode 配置时默认使用用户目录下的 .codex/phyxi-code-mode/backends.json。以下命令在仓库根目录执行。

~~~powershell
python -m pip install -r code_mode/requirements.txt
python -m pip install Pillow numpy cadquery-ocp
npm ci --ignore-scripts --prefix code_mode/runtime
python code_mode/conn_call.py health
python code_mode/conn_call.py context
~~~

几何分析和截面图使用第二行安装的依赖。health 列出后端工具数量，context 会连接或启动 CATIA。只想查看工具名可执行 `python code_mode/conn_call.py list`。指定其他位置时加 --backends、--node 或 --worker。若使用现有 QuickJS 运行时，可用 --worker 指向现有 worker.mjs 并跳过 npm 安装。

将以下配置中的路径替换为本机绝对路径。服务通过标准输入输出收发 MCP 消息，交互式命令行请用 conn_call.py。两个资源 catia://skill 与 catia://api 分别提供使用说明和实时工具目录。

~~~json
{
  "mcpServers": {
    "catia-conn": {
      "command": "C:/Python312/python.exe",
      "args": ["C:/src/PhyXiCATIAagent/code_mode/catia_conn.py",
               "--backends", "C:/work/backends.json", "--node", "C:/tools/node.exe"]
    }
  }
}
~~~

## 编排程序

默认运行隔离的 QuickJS。operation_script_exec 接收 request_id、code、args、language、wait_ms。代码可直接使用 args、v5、tools、assert、cad.near 和 connectorRequestId。连接器先查询执行门并连接 CATIA。以下程序读取活动零件并筛选特征。

~~~javascript
const doc = (await v5.catia_get_active_document_info({})).data;
assert(doc.type === 'CATPart');
const features = doc.bodies.flatMap(body => body.features);
return {path: doc.path, features: features.filter(name => name.includes(args.keyword))};
~~~

Python 脚本通过独立进程运行，拥有当前 Windows 用户权限。只为可信脚本在服务启动时添加 --trusted-python，并在请求里指定 language 为 python。浏览器对话使用 QuickJS。Python 中可以 import math、使用函数、循环、断言和关键字参数，最后给 result 赋 JSON 值。每个后端工具映射为 cad 上的函数，catia_ 前缀省略，modeling_ 前缀保留。完整签名可通过 ptc_catalog 按工具名查询。

~~~python
doc = cad.active_document()
cad.require_document(args["path"])
items = cad.get_parameters(filter=args["keyword"])
result = [p for p in items if p["name"].endswith(args["keyword"])]
~~~

新建可编辑圆环的完整样例会创建一个新零件，保留草图与拉伸特征。仅在希望新建时运行一次。另存为可用 cad.save_document(file_path=...)。已有零件编辑时先核对完整路径，将文档另存为副本，再对副本使用 cad.set_dimension(path, name, expected, value, tolerance) 进行旧值检查、修改和读回。cad.inspect(path) 可查询参数和惯性。

~~~powershell
python code_mode/conn_call.py operation_script_exec --trusted-python --request-id disk-example-001 --file code_mode/examples/conn_disk.py --args '{"radius_mm":36,"height_mm":12,"bore_diameter_mm":18}'
~~~

程序参数和包装代码共用 64 KiB 上限。最终返回值不超过 8192 字节，最多 100 次后端调用。Python 标准输出保留前 1024 个字符。单次工作进程应在约 10 秒内发起下一次 MCP 请求或返回，CAD 等待另计。运行中用 operation_status 及原 operation_id 查询进度。重复的同编号同内容请求返回记录，变更内容需新编号。状态不明时核对原执行结果，已经完成的 CAD 步骤可能保留。

## 25 项工具

| 工具 | 用途 |
|---|---|
| health、ptc_catalog | 检查单一 catia-v5 后端。交互适配器共 106 项工具 |
| drafting | [关联工程图、自动尺寸布局、独立三视图回建与 DFM 复检](DRAFTING-DFM.md) |
| native_pmi | [选中对象批注、原生尺寸与基准、PMI 读回、快捷菜单及自定义草图](PMI.md)，DFM 支持 dfm_check、dfm、dfm_list、dfm_scan 及 dfm_recheck |
| native_faces、pin_face、locate_face | 分页读取主实体原生面，验证并保存标签，再按文档和标签精确查找并高亮 |
| trace_face | 对比同一路径的两次 live_brep 快照，测量原有面的重合、分裂或合并区域 |
| operation_script_exec、operation_status | 运行脚本、轮询状态、获取执行反馈 |
| context、inspect_document、capture_view | 获取活动文档标识、特征与参数分页、惯性、视口 JPEG |
| live_state、events_since、trace_lineage | 采样模型、读取变更历史、按完整参数名或 Body/Feature 跟踪观察记录 |
| live_brep、find_faces | 导出 STEP，用 OpenCascade 检查实体、解析面和边，按曲面类型、法向、半径或质心筛选候选面 |
| stage_run | 将修改作为有编号和版本检查的阶段提交，记录执行结果 |
| review_note、delete_review_item、fta_query | 管理本地检查记录。fta_query 设置 source 为 native 或 dfm 可直接读取模型中的原生批注 |
| update_measurement_tolerance | 设置名义值和上下偏差幅值，在新快照中评估参数、面积或体积 |
| update_section_view、activate_section_view | 按绝对坐标定义 X、Y、Z 截面，导出新 STEP 并生成等比例 PNG |

### 既有零件的阶段修改

1. context 返回活动文档的 document_id。用原样路径调用 inspect_document，读取 revision、参数名和实际值。stage_run 要求已保存的文档。
2. 把 document_id、stage_id、expected_revision 和 steps 交给 stage_run。步骤使用底层工具全名。示例如下，使用前需替换文档、参数和版本号。
3. 第一次调用前复核模型快照版本。底层计划在同一执行锁内核对活动路径、执行 1 至 28 步并再次核对路径。相同阶段的重复请求读取历史结果。新增操作需新阶段编号及当前版本。执行失败可留下部分修改，重新检查模型后再决定修正方案。
4. 用 live_state 复核新值及测量状态。保存、重开或导出通过单独的脚本完成。revision 是连接器记录的快照版本，基于文档树、参数与惯性。外部手动编辑可能发生在采样和实际调用之间。

~~~json
{"document_id":"C:\\work\\Disk.CATPart","stage_id":"height-15","expected_revision":1,
 "steps":[{"id":"height","tool":"catia_set_parameter","arguments":{"name":"Part1\\PartBody\\Pad.1\\FirstLimit\\Length","value":15}},
          {"id":"volume","tool":"catia_get_inertia","expect":[{"path":"/volume_mm3","value":57255.5261,"tolerance":0.001}]}]}
~~~

### 视图、事件与工程检查

- live_brep 初次调用导出新的 STEP。分页时传原 snapshot_id，edges=true 可获取曲线类型、边长和相邻面。find_faces 只在对应快照内筛选，先检查 matched 和 count。面签名是几何摘要，不能用作原生 Face.N。孔壁可能分成多个圆柱面。
- update_measurement_tolerance 的 target 可用 volume_mm3、area_mm2 或完整参数名。两项公差都填非负幅值。查询 fta_query 前用 live_state 刷新，无法解析的测量标为 unresolved。
- 本地检查记录按文档路径存储。另存为的文件采用新标识。未保存零件的名称可能被重用，正式跟踪前请先保存。对同一路径替换文件或重命名特征时需要重新核对引用。
- 在 [GLM 直连 WebUI](../WEBUI-DIRECT-GLM.md) 右侧展开“CATIA 模型检查”，点击“读取模型”。勾选“跟随模型变化”后，连接器在程序结束时发出 cad_activity 提示，WebUI 还会监听单个 CATIA 主窗口线程的 Windows 名称变化事件，比较窗口标题后发送 catia_window。窗口事件中不保存标题。刷新后用 live_delta 判断实际变化。原生手动编辑可能不改变标题，每 30 秒补采样。页面隐藏、面板折叠或对话繁忙时暂停自动采样。
- 本机 WebUI 使用 Bearer 认证访问 GET /api/events?since_seq=0，可用 Last-Event-ID 续读。watch=1 启用独立窗口监听线程，首次连接 tail=1 从最新记录开始。取消勾选停止页面订阅，监听线程随 WebUI 服务退出。多个 CATIA 实例可能无法可靠识别窗口。窗口通知只触发刷新，不能代替读回。单独使用 MCP 时用 events_since 不带文档过滤读取全局活动，调用 live_state 采样当前模型。
- 工作目录下 code-mode 的 catia-conn.sqlite 保存快照、事件与检查项，conn-assets 保存截图和 STEP 分析文件。各次采样的 PTC 证据也存放在该工作目录，持续监视会占用磁盘。

### 原生审阅与面追踪

直连 WebUI 和 catia_conn.py 检测到以 catia_adapter.py 启动的标准后端时，在内存中启用本分支的 --interactive 适配器。原配置文件和其他客户端保持原样。需要 pywin32、上游 catia_mcp 和可用的 CATIA V5 Automation。自定义后端请先用 ptc_catalog 检查 catia_review。

1. 已保存的 CATPart 可使用“读取原生面”。此操作替换并清空 CATIA 当前选择集。使用主实体的 Topology.CGMFace，列表按 20 条分页。序号只在当前列表中有效。点击“高亮”确认目标，随后可以写入面颜色或三维文字。写入后在 CATIA 中检查并保存。颜色写入采用非继承模式。标注依赖 FT&A 能力，首次会创建 ISO 标注集与 XY 视图，默认位置固定，多个标注可能重叠。中途失败可能保留部分修改。
2. 点击“视口裁剪”，拖动滑块并松开，CATIA 将沿视线调整近裁剪距离。点击“恢复裁剪”还原该页面保存的原始设置，切换页面或关闭前请恢复。该操作不切除材料。精确坐标截面仍使用 update_section_view 与 activate_section_view。
3. 程序内可使用 `await v5.catia_review({action:'selection',document_id:args.path})`。其他动作包括 faces、highlight、clear、color、read_color、annotate、annotations、clip、activate 和 geoset_visibility。通过原生面 label 或唯一特征名 feature 指定对象，标注仅接受面。读取 faces 建议在程序内过滤后返回短摘要。
4. 在外层 MCP 用 native_faces 获取 label，pin_face 保存到指定 item_id，locate_face 在当前主实体中重新枚举并高亮唯一精确匹配。原生标签可能因重建而失效。同路径替换文件、拓扑语义改变后仍须人工确认，不能保证标签一直表示原来的设计意图。
5. trace_face 使用 document_id、before、after、face_id。before 与 after 分别为两次 live_brep 的 snapshot_id，face_id 为原快照的 f 编号。验证文件 SHA-256 后，OpenCascade 计算世界坐标下的公共面积，报告 coincident、partial_overlap、split、merged、split_with_loss 或 merged_with_gain。无重合、候选冲突时返回 unresolved 或 ambiguous。每份快照最多 512 个面，面积阈值 0.00001 mm²。旧快照缺少摘要时需重新采集。位置改变、非重合曲面和含独立辅助曲面的 STEP 可能无法匹配，几何证据不会触发自动重绑定或写入。

### 汽车零件验证

2026 年 12 月 18 日在 CATIA V5 B33 通过 stdio MCP 实测。使用本次编写的 JavaScript 编排程序，分别在新零件中建模。GLM 服务请求返回 HTTP 403，尚未验证从自然语言开始的独立 GLM 对话。每个模型保存、重开，导出后均得到一个有效实体。下表为最终状态。

| 样件 | 核心操作 | CATIA 体积 mm³ | STEP 体积 mm³ | 抽样射线 |
|---|---|---:|---:|---:|
| 轮毂 | 16 个窗口、5 个安装孔、中心孔、Hub 高度 65 → 70 mm | 4,835,323.4319 | 4,835,323.4321 | 134/134 |
| 顶盖 | 49 点、7 样条、2 mm 加厚、540 × 330 mm 天窗、4 孔 | 2,279,441.3692 | 2,277,771.0960 | 77/77 |
| 翼子板 | 49 点、7 样条、2 mm 加厚、R330 轮拱、4 孔 | 1,028,105.8860 | 1,032,553.3234 | 86/86 |

顶盖与翼子板体积差异约为 −0.073% 和 +0.433%，原因尚未确定。射线检查覆盖指定位置的材料与通空情况，未验证整车装配、完整孔拓扑、A级曲面连续性或制造质量。

- [轮毂程序](examples/conn-wheel.js) 使用 args.spokes 指定 8 到 24 辐，实测 16 辐。原生宏创建 6 个特征并校验解析体积。阶段修改及审阅是独立测试。轮毂主实体返回 77 个 CATIA 原生面，STEP 为 86 面，不能按编号互换。Hub 原生端面在改高和重开后按 label 找回，RGB 读回为 22、180、244。另一个面创建了三维文字，重开后标注集计数为 1。
- [曲面程序](examples/conn-panel.js) 使用 args.kind 选择 roof 或 fender，args.dest 必须是一个未占用的绝对 CATPart 路径。测试时构造几何集在重开后单独隐藏并保存，样例已整合此步骤。使用 conn_call.py operation_script_exec 的 --file、--args 及独立 --request-id 提交。保存操作可能弹出同名文件提示，请只指定全新路径。
- 对 live_brep 返回的 file 执行 `python code_mode/examples/check_conn_parts.py wheel "D:\example\wheel.stp"`，另两项将 wheel 换为 roof 或 fender 并指向对应文件。该脚本只验证上述样件的设计位置。
- 在单独的 100 × 60 mm 测试板上加入贯穿顶面的加强筋，原 6,000 mm² 的平面分裂成两个 2,700 mm² 的面，记录覆盖 600 mm²。删除测试筋后观察到两个面合并并恢复 600 mm²。轮毂中心孔壁增高的快照对比返回 partial_overlap。

## 与 SW-Conn 的对应关系及验证

参照 [SW-Conn 330cf55](https://github.com/PhySpace/SW-Conn/tree/330cf55ed42891faff5d6e6107105e084e15a534) 的 Bridge 工具表、Addin 操作队列、Python worker、增量阶段和 Live Twin 设计。该快照注册了 13 个外层工具。CATIA 版覆盖同名入口，使用已有的 Automation 后端，具体参数和返回结构按本项目定义。

| SW-Conn 机制 | CATIA 实现及差异 |
|---|---|
| C# Add-in 主线程、命名管道、独立 Python worker | stdio MCP、独立 Python 或 QuickJS 工作进程、持久化 Code Mode 代理与统一 catia-v5 后端，沿用共享执行门 |
| 几何语义选择、持久实体引用 | STEP 面筛选、原生选择集、精确标签复查及公共面积追踪。缺少任意拓扑重建后的语义重绑定 |
| Stage Ledger | 版本核对、路径断言、重复阶段去重、状态查询。跨阶段命名输出依赖和任意回滚仍有缺口 |
| Live Twin、原生 FT&A、WebView2 | WebUI 事件刷新、原生文字、基准、尺寸及对称公差、四向菜单、染色、高亮、裁剪与独立检查记录。完整 GD&T、窗口内三轴操纵器和完整文档事件仍有缺口 |
| SW 运动研究、专用特征和脚本重建 | 工程图、装配、参数和 GSD 通过原有工具调用。SW 运动研究和任意模型反推建模程序未移植 |

2026 年 12 月 18 日在 CATIA V5 中通过 stdio 测试。Python 创建外径 72、内径 18、高度 12 mm 的圆环。CATIA 读回 45,804.4209 mm³，独立 STEP 检查得到 1 个有效实体、6 个面和 12 条边。Z=6 mm 截面成功返回 PNG。阶段修改将高度调到 15 mm，另存重开得到 57,255.5261 mm³。确认了重复请求去重、旧版本拒绝、参数历史以及原体积检查转为超差。该测试使用明确编写的脚本，未评测模型自主推理或全部后端工具。

离线测试运行 `python -m unittest discover -s code_mode`。真实 CATIA 验证请使用独立零件副本。
