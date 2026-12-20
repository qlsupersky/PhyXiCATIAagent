# CATIA-Conn · 对象批注、原生 PMI 与自定义草图

## 三步标注

1. 在 CATIA V5 中打开一个已保存的 CATPart。启动直连 WebUI，展开右侧“CATIA 模型检查”。本地操作无需向大模型提交图片或指令。WebUI 启动仍沿用直连版的配置。
2. 在 CATIA 中选中面、边、顶点或特征。返回 WebUI，点击“批注与 PMI”。窗口打开时会读取选择，修改选择后点“读取 CATIA 选择”。也可展开“按几何类型查找”列举并高亮，该操作会替换 CATIA 当前选择集。Ctrl 支持多选，最多 8 个。主实体的边列表可能同时包含草图曲线。
3. 选择批注、基准或尺寸，填写所需项后写入。可指定标注在当前标注视图中的 X 和 Y。点击“读取原生标注”核对。原生操作可能直接修改活动文件，请在 CATIA 中自行保存。失败后先检查标注树和列表，部分修改可能已生效，避免重复写入。

| 需求 | 入口与限制 |
|---|---|
| 任意可引用选择的设计评论 | “保存本地批注”。保存在连接器 SQLite 中，与文档完整路径、选择顺序、对象类型及标签关联。按原顺序重新选择后可读回。发给他人 CATPart 时不会附带。改名、替换文档、同名对象、几何重建或选择顺序改变可能使关联失效或歧义。 |
| 可随 CATPart 交付的文字 | “写入三维批注”。调用 UserSurfaces 与 AnnotationFactory.CreateText。面、实体边、草图曲线、顶点和 Pad 已实测。整张草图请选择本地批注，CATIA 拒绝将其作为文字支撑。无法提供引用的对象暂不支持。 |
| 基准 | 选一个对象，填写 1–3 位大写字母。实测为平面基准 A。 |
| 直径与半径 | 选圆柱面或圆边。“仅测量”调用 SPAWorkbench。写入默认调用 CreateNonSemanticDimension，勾选语义尺寸后调用 CreateSemanticDimension。支持选填正数对称公差，公差单位 mm。 |
| 两对象距离 | 选中两个几何元素。仅测量返回最小距离。原生尺寸通过两个独立支撑和 MakeUserSurfaceNode 创建。受标注平面影响，投影尺寸与最短距离可能不同。实测一对顶点。 |

新建标注时没有标注集则创建 ISO 集，没有视图则使用 XY 视图。多个标注集暂不自动选择。原生 FT&A 功能受到 CATIA 授权、对象和标注平面限制。已验证的尺寸组合不代表所有几何类型、语义公差、GD&T 或标注排布均已验证。暂不支持 CATProduct 和 CATDrawing。独立审阅检查项仍通过 fta_query 查询。

## 与 SW-Conn 相同的按住手势

选择一种启动方式。CATIA 自身不会加载外部快捷菜单。

- 独立模式运行仓库根目录的 [launch-shortcuts.cmd](../launch-shortcuts.cmd)，可最小化控制窗口。需要同一套 Code Mode 运行时、backends.json 和 pywin32，无需浏览器、OpenCode 或模型 API。控制窗口的四个按钮可直接进入对应功能。
- 直连 WebUI 在“CATIA 模型检查”中勾选“启用 CATIA 快捷菜单”。命令行加 `--radial` 可在服务启动时自动启用。关闭服务后监听停止。第二个监听器会提示已有菜单运行，不会重复执行。

切回 CATIA 主窗口。标注前在已保存的 CATPart 中选中对应对象。**短按并松开 Alt+Q**，按键盘方向键，再按 Enter 确认方向，或直接点击扇区。输入框出现后填写内容，再按 Enter 提交。Esc 取消菜单或关闭输入框。菜单 15 秒后自行关闭。

也可**按住 Alt+Q 或 Alt+鼠标中键**，移动鼠标至少 31 像素后松开。中键在中心松开或长按 Alt+Q 在中心松开取消。短按 Alt+Q 在中心松开进入键盘模式。剖切直接切换视口，无须输入数值。

| 方向 | 操作 |
|---|---|
| 上 | 原生三维批注或本地评论，输入文字按 Enter |
| 右 | 原生基准，输入代号按 Enter |
| 下 | 尺寸或测量，可选填对称公差，按 Enter |
| 左 | 切换当前视口近裁剪与关闭裁剪，沿视线裁剪，不切除材料 |

与 [SW-Conn 四向菜单](https://github.com/PhySpace/SW-Conn/blob/330cf55/src/SwMcp.Addin/UI/RadialMenuForm.cs) 的方向一致。CATIA 版为外部浮动菜单，仅当 CATIA 主窗口在前台时通过 Windows RegisterHotKey 注册 Alt+Q，鼠标中键通过按住检测。切换应用后释放注册，不安装全局键鼠钩子。应用本身仍可能响应 Alt 或中键。多显示器、缩放、输入法和原生手势冲突需要在目标电脑上复核。

## 自定义绘制

点击“自定义草图”，选择 XY、YZ 或 ZX 平面。鼠标拖动可画线段、矩形和圆，点击可画点。精确输入采用局部草图坐标 mm，矩形和线段为 x1,y1,x2,y2，圆为 cx,cy,r，点为 x,y。每格 10 mm，鼠标取整到 1 mm。坐标输入可用小数。预览窗口显示横向 ±100 mm、纵向 ±75 mm，超出画布的输入仍会写入。撤销和清空仅影响草稿。最多 100 个图形，提交后创建一个新的可编辑草图，不自动添加约束、拉伸、保存或验证闭合性。

## 编程入口

连接器 MCP 提供 native_pmi(document_id, action, options)。action 为 selection、comment、note、datum、diameter、radius、distance、measure、list、browse、pick 或 sketch。除本地 comment 外，PTC 可通过 catia_pmi 使用同一组动作。用 ptc_catalog 的 catia-v5 查询完整参数。以下代码用于 operation_script_exec，在当前选择的一个对象上写入原生文字。写入前核对 args.path 和操作者意图。

~~~javascript
const document_id = args.path;
const selection = (await v5.catia_pmi({document_id,action:"selection"})).data;
assert(selection.count===1,"Select one support");
return (await v5.catia_pmi({document_id,action:"note",token:selection.token,
  text:"复核加工余量",x:90,y:60})).data;
~~~

## B33 验证记录 · 2026 年 12 月 20 日

独立轮毂副本初始 1 条原生文字、6 张草图。保存重开后为 11 条原生标注、8 张草图，体积 4,835,323.4319 mm³ 保持不变。新建的 10 项包括 5 条文字、基准 A、语义与非语义 Ø66 各一条、R33 ±0.05，以及双顶点距离 50.275844 mm。两个尺寸示例故意指向同一孔以比较接口，未经出图排版。WebUI 实际写入实体边中文批注及 YZ 矩形加圆草图，整张草图绑定的两条本地评论重新选择后可读回。快捷菜单已做模拟按键、方向、取消、弹窗与退出测试，未做真实物理键鼠全流程验收。本轮未调用大模型。


## 快捷菜单复核

用 Windows 快捷键通知和 Tk 模拟输入检查短按、方向键、Enter、Esc、中键取消和重复启动。真实 CATIA B33 新建 Ø64 × 10 mm 圆盘副本，菜单通过 PTC 读回文字、基准 A 和直径 64 ±0.05 mm，视口裁剪实测从 0 切换到 1 后恢复为 0。前台状态与按键由测试夹具模拟，物理键鼠、输入法抢占及多屏仍需实机验证。控制窗口可直接点击功能按钮以区分快捷键与 CAD 操作问题。
