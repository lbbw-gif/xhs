# 小红书助手 · 2B 图文编排版

当前版本：0.3.3（图片局部刷新）。个人使用、单店铺、多赛道。M1、2A 已获用户验收，2B 第一批用户已验收，第二批同页工作台待用户试用。

## 可以使用

- 店铺名称维护，赛道创建和重命名；商品与参考笔记按当前赛道隔离。
- 商品 ID、名称、特征、规格和多图维护；图片增删、排序及放大预览。
- 商品 ID 文件夹导入预览，疑似错误 ID 提示；已有商品不自动覆盖。
- 飞书 XLSX＋附件 ZIP 或解压目录导入；按表头与附件列读取，原文件保持不动。
- 重复笔记跳过；原内容变化保留来源版本；缺正文、缺图片、重名附件提示。
- 列表搜索、笔记全文/话题/图片预览、历史来源版本查看。
- 关闭重开保留资料；完整备份与恢复到新目录；切换数据目录。

- 选择商品创建铺品或怼款计划；历史成功发布数手动录入，未知不当作零；制作数量不受当天发布容量限制。
- 创建前逐篇随机选取当前赛道参考组，可更换、删除参考图、排序和指定首图。
- 导入外部 GPT 成品，绑定具体任务；按顺序替换或追加，单张替换保留旧版本。
- 图片版本预览和采用、移除与恢复、顺序及来源记录均持久保存；图片操作只更新当前图片区及对应任务行，保留文案和候选。

- 制作页同时显示下方任务清单、左侧大图和缩略图、右侧可编辑文案与候选；随机只处理勾选项，同一次取自一篇参考；预览确认后采用，来源分别保存。
- OpenAI 兼容 Chat Completions：按勾选字段分别改写，使用最新草稿；当前文案与候选两栏对照，显式采用；参考原文单独查看。
- 500ms 自动保存及失败提示；网络期间可编辑、切任务；旧结果不会自动覆盖；中断不自动重发。
- 日常设置以分字段提示词为主；“展开接口配置”按钮与填写状态分别显示，支持地址、模型、Windows 加密密钥及旧编排台配置导入。兼容参数由内部保留。

去暗水印、审核和发布仍未实现；图片与文案完成仍是制作中。商品后台自动读取留到第 5B 阶段。

## 开始使用

解压完整绿色包，双击“小红书助手.exe”。保留旁边的 `_internal` 文件夹。

首次建立赛道，再在“商品库”添加商品，或在“参考笔记库”导入飞书资料。资料操作见 [M1 试用指南](docs/M1-试用指南.md)，制作任务见 [2A 试用指南](docs/2A-试用指南.md)，本次新增文案流程见 [2B 试用指南](docs/2B-试用指南.md)。

默认数据保存在程序旁 `data`。在“数据与备份”可选择已有助手数据目录或空目录，选择保存在程序旁 `settings.json`，下一次启动仍使用该目录。不要直接编辑数据库。恢复使用新目录，不覆盖现有资料。

升级使用旧数据时，在新版中选择旧数据目录；M0/M1/2A 数据会自动备份数据库后升级到 schema 4。旧版不能打开升级后的数据库。升级前建议用旧版创建完整 ZIP 备份，回退时用旧版恢复该 ZIP 到新目录。本版可恢复 M1、2A 的完整备份后升级。旧程序目录保留，其中可能存放当前资料，不能删除。

API 配置保存在当前数据目录的 ai-settings.json，密钥绑定当前 Windows 用户加密；完整资料 ZIP 不包含该配置文件，恢复后需重新填写或导入 API 配置。文案规则、草稿、来源、候选和请求记录在数据库内，随完整备份保存。本次没有发送真实付费请求，需用户在设置中点击连接测试验证所选服务。

## 开发与验证

Python 3.12 x64，依赖版本见 requirements-lock.txt。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-lock.txt
powershell -ExecutionPolicy Bypass -File scripts/run.ps1
powershell -ExecutionPolicy Bypass -File scripts/test.ps1
powershell -ExecutionPolicy Bypass -File scripts/build.ps1
```

显式测试目录和启动自检：

```powershell
.venv/Scripts/python.exe main.py --data-dir "F:/AI exe/小红书助手/artifacts/manual-data"
.venv/Scripts/python.exe main.py --self-test "F:/AI exe/小红书助手/artifacts/new-smoke"
.venv/Scripts/python.exe scripts/verify_library_samples.py --samples samples/private --output artifacts/new-sample-check
```

自检和样本验收输出目录必须不存在。测试不调用 AI 或发布笔记。样本、运行数据、日志、构建目录与个人设置不进入 Git。

保留 M0 外部连接探针：`scripts/probe_bitbrowser.py` 和 `scripts/probe_cleaner.py`，它们不是当前资料库界面的操作入口。比特探针仅在用户指定序号时打开窗口做只读验证。

项目不创建 AGENTS.md。业务与技术依据为根目录三份设计文档，当前实施记录见 [开发进度](开发进度.md)。
