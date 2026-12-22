# CATIA 工程图、等厚回建与 DFM 批注

在 Windows 上按 [CATIA-Conn](CATIA-CONN.md) 配置交互式 catia-v5，更新代码后重新启动连接器或直连 WebUI。使用已保存的活动文档，操作期间保持该文档处于前台。投影、标注和测量分别需要可用的 Drafting、FT&A、SPA 自动化接口。所有长度用 mm。

## 从零件出图

1. 在 CATIA 打开 CATPart，保存要引用的版本。直连 WebUI 展开「CATIA 模型检查」，点击「读取模型」。
2. 在「工程图与二维回建」中选择正视平面 XY、YZ 或 ZX。勾选 PDF 可额外生成一份同名 PDF。勾选 DFM 编号可在图框写入问题编号快照，长列表会截断，更新模型后需重新生成。
3. 「三视图与轴测图」在新 A3 横向 CATDrawing 创建四个关联视图，依据投影法和各视图尺寸安排位置和比例。移动源 CATPart 可能断开关联。适合设计评审，工艺尺寸、公差、剖视、投影方向和图框仍需制图人员复核。
4. 「生成独立二维轮廓」在另一份新图纸中隔离正视图 Profile，保留 1∶1。只对新视图执行 Isolate。可选参考尺寸，从支持的轮廓按不同长度和直径取最多 8 个原生尺寸。重复直径仅标一次，不生成孔位尺寸链。尺寸位置由 CATIA 选择，需检查重叠。

## 从图纸回建

1. 打开 CATDrawing 并重新读取。点击「列出当前图纸视图」，输入活动图纸上独立视图的准确名称，在「检查二维轮廓」中核对净面积和孔数。
2. 仅当零件确实为等厚件且内圆均应贯穿时，输入厚度并选「新建等厚零件」。程序读取该视图的 GeometricElements，按端点接续线段，检查闭合、自交、边界间距与孔间干涉。重建使用视图坐标映射到新零件 XY 平面，沿 +Z 拉伸。原图纸及来源模型保持不变。新零件不会继承来源模型的特征历史、PMI 或空间姿态。
3. 支持单个直线多边形或完整外圆，内部可有多个完整圆孔。忽略点、坐标轴和受支持线圆中的构造元素。拒绝关联视图、非 1∶1 视图、开链、多外轮廓、相切或相交孔、圆弧、样条和未识别元素，最多检查 300 个几何元素。单视图无法判断盲孔、台阶、沉孔或背面特征。此功能不从 PDF、扫描图片、任意多视图恢复复杂曲面。
4. 保存前用 CATIA 实测实体体积与轮廓净面积乘厚度比较。体积检查不能证明特征位置完全正确。操作中断可能留下未保存的候选文档或已保存的图纸。先核查 CATIA 和目标文件，避免重复执行。

## 在模型中做 DFM

1. 打开已保存的 CATPart，选中圆边或圆柱面，也可选择两个待测对象。点击「批注与 PMI → 读取 CATIA 选择 → DFM」。按几何类型检索会替换选择集。
2. 选择最小直径、最小半径或两对象最小距离，填写工艺下限。「仅检查」不写模型。下限由设计或工艺人员提供。两对象的最短距离不能直接代表全件最小壁厚。
3. 填入唯一编号、等级与建议，点击「写入 DFM 批注」。规则通过时跳过，未通过则记录实测值和下限。选择「手动工艺意见」可直接记录建议。写入前会复核选择，多个标注集时拒绝猜测目标。编号为 1–28 位英文字母、数字、短横线或下划线。保留前缀 [DFM:编号:等级] 供识别。
4. 在 CATIA 中检查标注集并保存 CATPart。首次创建的标注视图使用 XY 平面，可切换正视图并适合窗口。重开后可在「读取 DFM」查看。文字具有几何支撑，记录的是当时的数值。修改模型后需重新检查，不能用旧文字判断当前合规性。

## 接口与原生能力边界

| 功能 | 实现 | 写入位置 |
|---|---|---|
| 三维文字、基准、尺寸、公差 | FT&A AnnotationSets、UserSurfaces、AnnotationFactory，尺寸可按接口选择语义或非语义 | CATPart，手动保存 |
| DFM 检查与批注 | SPAWorkbench 测量，连接器比较下限，FT&A CreateText 生成非语义文字 | CATPart，手动保存 |
| 二维视图、图框、尺寸、出图 | Drafting GenerativeBehavior、Factory2D、Dimensions、ExportData | 新 CATDrawing，可附 PDF |
| 三维回建 | Sketches、Factory2D、ShapeFactory Pad 和 Pocket | 新 CATPart |
| 视口、选择、颜色 | Viewer、Selection、VisProperties | 视图或显示属性 |
| 本地评论、事件、公差监控、STEP 分析与截面 | 连接器存储及 OpenCascade | 本机工作目录，不写入原生标注集 |

外层 MCP 的 drafting 接收 document_id、action、options。project / flatten 可传 plane、pdf、dfm_index，只有 flatten 支持 dimensions。inspect 列出视图，profile 读取 view_name，rebuild 还需 thickness_mm。未传 output_path 时在 conn-assets 内生成唯一名称。底层 PTC 的 catia_drafting 将 options 展开，写操作需显式传入不存在的绝对路径。以下例子在 operation_script_exec 内使用，输入来自已核对的活动文档路径。

~~~javascript
const result = await v5.catia_drafting({
  action: "project", document_id: args.document_id,
  output_path: args.new_drawing, plane: "xy", pdf: true, dfm_index: true
});
return { drawing: result.data.document_id, pdf: result.data.pdf, scale: result.data.scale };
~~~

外层 native_pmi 的 selection 返回 token，dfm_check、dfm 和 dfm_list 对应检查、写入和读取。底层用 catia_pmi。fta_query 的 source 取 native 时读取模型所有 FT&A，取 dfm 时仅读取带编号的 DFM 文字，支持 offset 和 limit。默认 local 保留历史本地查询行为，配合 live_state 使用。review_note 和 delete_review_item 只管理本地记录。

~~~javascript
const document_id = args.document_id;
const {token} = (await v5.catia_pmi({action:"selection", document_id})).data;
return (await v5.catia_pmi({action:"dfm_check", document_id, token,
  rule:"diameter", minimum_mm:args.process_limit_mm})).data;
~~~

## 实测范围

- 轮毂以 1∶5、五孔板以 1∶1 生成四个关联视图，导出 PDF。独立五孔板轮廓的四个参考尺寸回读为 Ø24、Ø6、100、60。
- 五孔板的独立二维视图含 4 条直线和 5 个圆。给定 8 mm 厚度回建，源件及回建件分别导出 STEP，OpenCascade 读取各一个有效实体，体积均约 43,476.1066 mm³，孔心、半径和各 667 个实体内外采样符合该样例的预期。
- 直径 6 mm 对示例下限 5 mm 跳过写入，对 8 mm 写入一条 DFM 文字并在重开后读回。半径 3 mm 和板面间距 8 mm 分别测试了仅检查。上述示例阈值不代表生产要求。
- 以上为连接器和直连 WebUI 的实机验证，不含大模型自然语言准确率、全量工具逐项验收或制造认证。