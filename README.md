# 小红书助手 · M0 开发基线

本仓库是独立新项目。已有程序和正式资料保持原样。不创建 AGENTS.md。

## 当前能力

- 中文基础窗口、独立数据目录和单实例锁。
- SQLite 单写入线程、事务、版本检查与启动记录。
- 本地日志、隔离自检、测试与绿色版构建。
- 开发用比特浏览器只读验证脚本；界面不会自动连接外部服务。

资料库、二创、审核和发布业务尚未实现，不能把本版当成运营成品。

## 开发环境

Python 3.12 x64。当前验证解释器为 3.12.14；SQLite 为 3.53.1。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-lock.txt
powershell -ExecutionPolicy Bypass -File scripts/run.ps1
powershell -ExecutionPolicy Bypass -File scripts/test.ps1
powershell -ExecutionPolicy Bypass -File scripts/build.ps1
```

直接依赖见 requirements.txt / requirements-dev.txt；requirements-lock.txt 固定本次全部依赖。

数据默认在程序旁 data；源码和 EXE 各有自己的默认目录。可用 `--data-dir "绝对路径"` 指定独立目录。M0 暂不提供图形化目录迁移。不要让旧程序共用此目录。

```powershell
.venv/Scripts/python.exe main.py --data-dir "F:/AI exe/小红书助手/artifacts/manual-data"
.venv/Scripts/python.exe main.py --self-test "F:/AI exe/小红书助手/artifacts/new-smoke"
```

自检目录必须不存在。自检生成日志、数据库、截图和 JSON 报告，不调用 AI，不操作浏览器。

## 外部验证

```powershell
.venv/Scripts/python.exe scripts/probe_bitbrowser.py --output artifacts/bit-list.json
# 以下命令会打开指定窗口，须已获得用户的窗口选择；仅读取当前标题与来源，不导航、填写或发布。
.venv/Scripts/python.exe scripts/probe_bitbrowser.py --sequence 1 --output artifacts/bit-1.json
```

窗口只读验证后保持打开，不擅自关闭用户窗口。诊断文件不提交 Git。

## 文档

以根目录三份设计文档为依据。当前进度和验证边界见 `开发进度.md`；旧项目复用与验证记录见 `docs/`。
