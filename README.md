# 小红书助手

Windows 桌面工具，用于管理商品与参考笔记、制作图文、分发手机实况及准备发布。当前进展和验证结果见 [开发进度](docs/开发进度.md)，接手开发见 [开发交接](docs/开发交接说明.md)。

## 开始使用

1. 在完整程序目录里打开「小红书助手.exe」，保留同目录的 `_internal`。
2. 本机升级会直接沿用原有资料。「系统设置 → 数据与备份」可查看当前目录、创建完整备份或恢复到新目录。
3. 从「资料管理」选择赛道、维护商品和参考笔记，再到「内容制作」创建笔记。

内容制作依次经过图文制作、去暗水印、本地 Live 和成稿预览。成稿确认后可分发到手机，或从成稿预览加入网页版发布清单。手机分发支持扫码领取和同步目录，按所选手机的 Live 格式准备文件。

扫码领取可由助手后台启停 NATAPP。首次在领取窗口选择已配置的 `natapp.exe`，其同目录应有 NATAPP 的 `config.ini`。本地端口与 Web 隧道保持一致，默认 `18765`。免费隧道公网地址会在启动后自动获取，自定义域名可在窗口中填写。退出领取窗口时，助手会停止由它启动的 NATAPP。若使用已经运行的 NATAPP，可留空客户端路径并填写 `Forwarding` 左侧的地址。

### 从千帆推送商品入库

在 Edge 扩展管理页加载程序目录下的 `_internal/edge-qianfan`，使用原扩展时先重新加载扩展并刷新千帆。首次使用或更换程序目录后，在助手的千帆设置中核对 Edge 扩展 ID、绑定码和店铺，以便注册本机消息桥。

打开助手，在千帆「售卖中商品」的商品视图勾选一件，点击「推送到小红书助手」。页面显示「已推送，商品已入库」后，可到助手的「资料管理 → 商品库」查看。空白资料库会自动创建默认赛道，已有商品沿用原赛道，主图只下载缺失的素材。需要制作笔记时，可在「内容制作」手动创建任务。首次运行 Codex 制作并缺少参考记录时，助手会先选取并保存商品及佩戴参考，再继续制作。

当前数据库版本为 schema 25。需要升级时程序会先备份旧数据库。升级后的数据库需用支持该版本的程序打开。

## 开发与验证

使用 Windows、Python 3.12 x64 和 `requirements-lock.txt`。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-lock.txt
powershell -ExecutionPolicy Bypass -File scripts/run.ps1
powershell -ExecutionPolicy Bypass -File scripts/test.ps1
powershell -ExecutionPolicy Bypass -File scripts/build.ps1
```

启动时可用 `--data-dir` 指定资料目录，或用 `--self-test` 指定全新目录做隔离启动检查。相关规则集中在 [开发隔离与测试规范](docs/开发隔离与测试规范.md)。

本机升级交付使用 `scripts/build.ps1`，打包时会沿用上一次交付的资料目录，双击新版即可继续使用原有资料。交付临时构建时，也要核验新版 EXE 同目录的 `settings.json` 指向原资料库，再更新 `artifacts/latest-build.json`。

## 文档

当前开发文档和早期设计见 [文档目录](docs/README.md)。
