# 小红书助手 · M1 资料库版

当前版本：0.1.0。个人使用、单店铺、多赛道。先把资料管理流程做完整，再进入制作与发布。

## 可以使用

- 店铺名称维护，赛道创建和重命名；商品与参考笔记按当前赛道隔离。
- 商品 ID、名称、特征、规格和多图维护；图片增删、排序及放大预览。
- 商品 ID 文件夹导入预览，疑似错误 ID 提示；已有商品不自动覆盖。
- 飞书 XLSX＋附件 ZIP 或解压目录导入；按表头与附件列读取，原文件保持不动。
- 重复笔记跳过；原内容变化保留来源版本；缺正文、缺图片、重名附件提示。
- 列表搜索、笔记全文/话题/图片预览、历史来源版本查看。
- 关闭重开保留资料；完整备份与恢复到新目录；切换数据目录。

商品后台自动读取已按用户决定留到第 5B 阶段。本版不提供二创、制作计划、审核或发布。

## 开始使用

解压完整绿色包，双击“小红书助手.exe”。保留旁边的 `_internal` 文件夹。

首次建立赛道，再在“商品库”添加商品，或在“参考笔记库”导入飞书资料。具体操作见 [M1 试用指南](docs/M1-试用指南.md)。

默认数据保存在程序旁 `data`。在“数据与备份”可选择已有助手数据目录或空目录，选择保存在程序旁 `settings.json`，下一次启动仍使用该目录。不要直接编辑数据库。恢复使用新目录，不覆盖现有资料。

升级使用旧数据时，在新版中选择旧数据目录；M0 数据会自动备份后升级到 schema 2。旧版 M0 不能打开升级后的数据库，回退应使用迁移前备份。原 M0 程序和数据不会被本版打包覆盖。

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
