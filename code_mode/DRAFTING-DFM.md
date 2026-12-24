# CATIA 工程图、多视图回建与 DFM 自动复检

按 [CATIA-Conn](CATIA-CONN.md) 启动交互式 catia-v5 或直连 WebUI。更新后重启连接器，打开已保存的活动文档，展开「CATIA 模型检查」，点击「读取模型」。需要 Drafting、FT&A 和 SPA 对应的自动化接口。所有长度均为 mm。以下示例阈值仅用于验证流程。

## 三维出图与尺寸布局

在「工程图与二维回建」中按目标选择输出。勾选「自动排布尺寸链、孔径和深度」可生成原生尺寸，勾选 PDF 可同时导出。DFM 编号为静态摘录，长列表会截断。

| 操作 | 对应动作 | 结果 |
|---|---|---|
| 三视图与轴测图 | project | 四个关联视图按投影法和可用面积排入 A3。勾选尺寸时增加独立的 Dimensions 页，主视图平面选项只影响第一页 |
| 生成逆向三视图 | ortho | 新建独立 XY、XZ、YZ 三视图，保留隐藏线和 1∶1 比例。由 A3 逐级放大到 A0，必要时用自定义图幅 |
| 生成独立二维轮廓 | flatten | 在 A3 上创建一个独立 Profile 视图。用于较小的等厚件，按当前投影标注平面尺寸 |

轴向特征图将相同坐标的站位合并，生成横向和纵向尺寸链、外形尺寸、不同圆径及各标高至底面的距离。右侧表格给出孔位、直径及 Z 区间，轮毂另列轮缘内径和窗口顶点。直径引用视图圆，线性尺寸引用由投影生成的二维构造点。连接器移动数值并回读 CATIA 标注值和文字框，冲突时换位置。独立尺寸页不跟随模型改动，源件变更后应重新出图。请复核引线交叉、尺寸完整性、剖面、基准、公差、符号和企业图框。

三视图无法通过轴向求解时，带尺寸出图会尝试用临时 STEP 中的有效实体计算三向外形，输出 dimension_scope=envelope 和 limitation。临时文件在本机清理，需要 Python 3.11+、OCP 和 NumPy 可供后端或其基础解释器导入。外形尺寸不会用于代替缺失的逆向特征。曲面的显示范围可能大于实体。

CATIA 可按设置输出一个多页 PDF，或分别输出 -views.pdf 和 -dimensions.pdf。检查 pdfs 列表。已有文件不覆盖，失败时检查 CATIA 候选文档和磁盘输出后再决定下一步。

## 从二维几何回建原生零件

1. 在 CATIA 打开 CATDrawing 并激活独立视图所在的图纸页。双页工程图请选择 Dimensions。重新读取模型，点「列出当前图纸视图」。
2. 依次输入 XY、XZ、YZ 视图名，点击「解析三视图」。视图坐标系需共用原点、无旋转、比例 1∶1，基板由 Z=0 向上。图纸上的视图可以分开放置。隐藏线必须齐全。
3. 核对高度、孔位、半径、深度和预计体积。点击「多视图回建」。连接器重新读取独立线圆，用两个侧视图的竖线区间及各标高横线互相校验。多边形窗口另做闭合、嵌套、相交和轮缘检查。
4. 在新 CATPart 内使用草图、偏置平面、Pad 和 Pocket 建模。保存前用 SPA 核对构造体积。程序不修改原文件，无法恢复设计者原始建模顺序、特征 ID 或历史 PMI。
5. 只有一个视图时，必须已知厚度且内圆均贯穿，才可按「检查二维轮廓 → 新建等厚零件」操作。

支持直线多边形或圆形底板、轴向通孔、上下盲孔、同轴阶梯孔、逐级缩小的上凸台。另支持带同心轮缘、中心凸台、直线多边形贯穿窗口和轴向通孔的轮盘。三视图每视图最多 1500 个元素，单轮廓 300 个。投影冲突或缺线时停止回建。任意扫描图、PDF、剖切表达、曲面、横孔、局部圆弧及复杂倒角仍需额外约束或人工建模。投影与体积相符不能证明设计意图唯一。

## 全件扫描与原生批注

在模型检查中点「批注与 PMI → DFM」，展开全件扫描，填写至少一项下限，无需预选面。

- 「扫描全件」遍历 Part.Bodies 中有 Shapes 的容器，按需查询 CGMFace、CGMEdge，SPA 读取几何和数值。直径检查圆柱面，包含孔和外凸圆柱。半径分别检查圆边和圆柱，不合并同一孔上的不同几何。面间距枚举所有面组合，零距离接触单列。N 个面需要 N(N−1)/2 次测量，大件可先关闭面间距规则。
- 「扫描并批注」把异常写入 CATPart 的原生 FT&A 文字。默认每次最多新增 12 条，按实际值与下限的比值排序，重复扫描跳过已有项。更改扫描阈值不会改写旧批注的原始工艺条件。测量覆盖不完整时停止新增。写入多个标注时没有跨项事务，出现错误先检查原生标注列表。
- 「复检并更新」按编号、规则、原始下限、原生支撑数量和几何引用摘要复测。通过和未通过都更新原文字，保留编号与建议。旧版无键文字、缺失引用、重复编号或支撑数变化列为待核对。不要手改机器记录段或人工重接支持后依赖旧摘要判断。拓扑变化后请核对支撑并重新全扫，新特征不属于历史复检范围。
- 「跟随当前零件复检并更新 DFM 批注」仅绑定当前文件。窗口可见、模型检查展开、批注对话框关闭且连接器空闲时，根据事件和 30 秒间隔读取。切换路径时取消绑定。版本指纹基于文档摘要、参数和惯性数据，指纹不变的局部修改可能漏检，可手动复检。新提交的 stage_run 成功后主动复检，重复提交不再次修改。外部脚本可显式调用 dfm_recheck。
- 单项检查仍支持手选对象、读取选择令牌和 dfm_check。手工意见可直接用 dfm。FT&A 文字只写入打开的模型，请在 CATIA 核对后自行保存。面间距不能代替壁厚、刀具可达性、拔模或制造过程验证。

## 接口

外层 drafting 和 native_pmi 将选项放在 options 中，出图及回建可自动分配 conn-assets 下的新路径。底层 catia_drafting 和 catia_pmi 将参数平铺，出图及回建需要新的绝对输出路径。以下片段用于连接器的 operation_script_exec，输入应来自已确认的活动文档。一次仅执行对应操作，文档切换后重新读取路径。

~~~javascript
const d = (await v5.catia_drafting({action:"ortho", document_id:args.document_id,
  output_path:args.new_drawing, dimensions:true, pdf:true, dfm_index:true})).data;
return {drawing:d.document_id, count:d.measurements.length, scope:d.dimension_scope,
        limitation:d.limitation, pdfs:d.pdfs};
~~~

~~~javascript
const d = (await v5.catia_drafting({action:"analyze",document_id:args.document_id,
  view_names:["XY","XZ","YZ"]})).data;
return {holes:d.hole_count,windows:d.window_count||0,base:d.base_mm,volume:d.expected_mm3};
~~~

~~~javascript
const r = (await v5.catia_pmi({action:"dfm_scan",document_id:args.document_id,
  rules:args.rules,write:false,limit:10})).data;
return {count:r.count,coverage:r.coverage,tested:r.tested,complete:r.complete,issues:r.items};
~~~

dfm_scan 和 dfm_recheck 默认只读，write=true 才写入。max_notes 取 1 到 100，offset 与 limit 控制返回列表。选择 dfm_list 或 fta_query 的 dfm 来源读取已有批注。live_state 可传 auto_dfm=true。二维图使用 Drafting，建模使用 ShapeFactory，测量使用 SPA，三维批注使用 FT&A。连接器事件、快照和本地评论单独保存。

## B33 实测

| 样件 | 原生尺寸 | 回建检查 |
|---|---:|---|
| 带阶梯孔和底面盲孔的凸台板 | 21 | 7 个孔位，6 个实体特征，双向 STEP 差均为零 |
| 双级凸台法兰 | 24 | 8 个安装孔和 1 个中心阶梯孔，双向 STEP 差均为零 |
| 带窗口轮毂 | 21 | 16 个窗口和 6 个孔位，双向 STEP 差均为零 |
| 曲面顶盖 | 3 | 只标注 STEP 外形，约 1200 × 1000 × 89.245 mm，不回建自由曲面 |

轮毂回建件扫描 77 个面、284 条边和 2926 对面间距。试件按直径 9 和间距 6 的测试下限新增 5 条 FT&A 文字。将受检深度从 5 调到 6.5，原间距记录转为通过，保存重开后保留。再调回 5，WebUI 跟随复检将同一条改回未通过。一个没有几何摘要的旧编号保持待核对。以上结果只涵盖本次几何、规则及连接器流程。