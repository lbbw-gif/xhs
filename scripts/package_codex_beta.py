"""Verify and index the BETA directory; never creates an archive or opens user data."""
import json
from pathlib import Path
from xml.etree import ElementTree
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant import __version__
from xhs_assistant.library import sha
from xhs_assistant.storage import write_json

ROOT=Path(__file__).resolve().parents[1]
DIRECTORY=ROOT/'dist/图文联合制作-BETA-0.9.18-beta.1-20261025-02/小红书助手'


def main():
    tree=ElementTree.parse(ROOT/'artifacts/codex-formal-full-final.xml')
    cases=tree.findall('.//testcase')
    assert cases and not tree.findall('.//failure') and not tree.findall('.//error') and not tree.findall('.//skipped')
    focused=ElementTree.parse(ROOT/'artifacts/codex-formal-final-ui.xml')
    assert not focused.findall('.//failure') and not focused.findall('.//error')
    source=json.loads((ROOT/'artifacts/codex-formal-source-check.json').read_text(encoding='utf-8'))
    startup=json.loads((ROOT/'artifacts/codex-formal-packaged-startup-02/self-test.json').read_text(encoding='utf-8'))
    assert source['passed'] and Path(source['exe'])==DIRECTORY/'小红书助手.exe'
    assert source['sha256']==sha(DIRECTORY/'小红书助手.exe')
    assert startup['passed'] and startup['version']==__version__ and startup['health']['schema_version']==21
    assert startup['ai_worker_ready'] and startup['media_worker_ready']
    trial=json.loads((ROOT/'artifacts/codex-beta-trial.json').read_text(encoding='utf-8'))
    settings=dict(data_dir=trial['data_dir'])
    assert set(settings)=={'data_dir'} and Path(settings['data_dir']).is_absolute()
    assert (Path(settings['data_dir'])/'xhs.sqlite3').is_file() and trial['ai_requests']==0 and trial['credential_files_copied']==0
    private={'settings.json','ai-settings.json','provenance-settings.json','component-updates.json','github-settings.json','browser-settings.json','caopanshou-publish-settings.json'}
    for path in DIRECTORY.rglob('*'):
        if path.is_file():
            assert path.name not in private and path.suffix.lower() not in ('.db','.sqlite','.sqlite3','.log')
            if path.suffix.lower()=='.zip':assert path.relative_to(DIRECTORY).as_posix()=='_internal/base_library.zip'
    instructions='''图文联合制作 BETA 0.9.18-beta.1

入口：小红书助手.exe → 内容制作。
默认打开独立的 BETA 试用资料目录：BETA试用资料/图文联合制作-20261025-01。
这里仅放入此前已获授权样本的商品资料、两张主图、文案和第一张目标原图；不自动请求 AI，不改动正式资料库。
样本商品 ID 为本地占位，仅用于图文流程试用，不用于真实发布；旧版接口及图片引擎配置也未复制。
生成文案 → 填写反馈并重写 → 确认文案并生成图片 → 审核采用全部图片。
只有当前文案和全部当前图片均审核确认后，才能进入去暗水印；全部当前版本处理完成后才能查看成稿。
话题显示为标签；文案左右差异对照；大图按住鼠标或空格查看原图，松开恢复。缩略图长按拖动或右键可排序。
更多处理方式保留文字 API、旧图片任务包、仅确认当前文案及导入/旧包图片的审核。

Codex 使用本机已安装并登录 ChatGPT 的 CLI，可在“Codex 设置”选择 codex.exe、模型、推理强度和超时。
默认每轮文案180秒，每张图片600秒；图片按顺序处理，失败、停止或超时均不自动重试。
每篇任务包、会话 ID、每轮输入/事件/结果/图片哈希保存在当前资料目录的 codex-jobs 下，可从界面打开。
业务备份会包含这些任务记录；它不包含 Codex 的本机会话存储和登录凭据，换电脑后不能保证继续旧会话，需要重新准备任务包。

试用目录不复制 Key、Token 或 Codex 登录凭据。
如果在软件中切换到现有资料库，会迁移到 schema 21，并在该目录 backups 中创建迁移前数据库备份。
旧原图、素材和历史结果保留。旧的流程标记不作为新双审核的依据，需要重新确认；旧程序不能直接读取迁移后的数据库。

本次正式接入经过隔离/模拟测试及 EXE 启动检查，没有追加真实 AI 请求，没有验证真实发布页面。
此前三轮同会话文案/反馈/图片 Demo 的真实证据保留；它不能代替本版完整的真实业务验收。
当前分支 codex/caopansho-beta。请先试用；BETA 完整验收后再合并到 codex/caopansho，原型或 Demo 通过不算合并条件。
'''
    (DIRECTORY/'BETA使用说明.txt').write_text(instructions,encoding='utf-8-sig')
    write_json(DIRECTORY/'settings.json',settings)
    manifest={p.relative_to(DIRECTORY).as_posix():sha(p) for p in sorted(DIRECTORY.rglob('*')) if p.is_file()}
    write_json(ROOT/'artifacts/codex-formal-directory.files.json',manifest)
    assert all(sha(DIRECTORY/name)==digest for name,digest in manifest.items())
    report=dict(version=__version__,edition='standard',beta=True,branch='codex/caopansho-beta',
        executable=str(DIRECTORY/'小红书助手.exe'),archive=None,delivery='program_directory',file_count=len(manifest),
        sha256_each_passed=True,file_manifest=str(ROOT/'artifacts/codex-formal-directory.files.json'),
        source_check=str(ROOT/'artifacts/codex-formal-source-check.json'),packaged_self_test=str(ROOT/'artifacts/codex-formal-packaged-startup-02/self-test.json'),
        offline_tests=len(cases),focused_tests=len(focused.findall('.//testcase')),real_ai_requests_this_implementation=0,trial_data_dir=settings['data_dir'])
    write_json(ROOT/'artifacts/codex-formal-delivery.json',report)
    write_json(ROOT/'artifacts/latest-build.json',report)
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
