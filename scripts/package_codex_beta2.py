"""Index this fix build, inheriting only the previous executable's chosen data path."""
import json
from pathlib import Path
import sys
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xhs_assistant import __version__
from xhs_assistant.library import sha
from xhs_assistant.storage import write_json

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT/'dist/图文联合制作-BETA-0.9.18-beta.2-20261025-02/小红书助手'


def main():
    assert __version__ == '0.9.18-beta.2'
    prior = json.loads((ROOT/'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
    assert prior['version'] == '0.9.18-beta.1'
    previous_settings = Path(prior['executable']).parent/'settings.json'
    chosen = json.loads(previous_settings.read_text(encoding='utf-8-sig'))['data_dir']
    assert isinstance(chosen, str) and Path(chosen).is_absolute()
    tests = ElementTree.parse(ROOT/'artifacts/codex-beta2-regression-final.xml')
    cases = tests.findall('.//testcase')
    assert len(cases) == 98 and not any(tests.findall('.//'+name) for name in ('failure','error','skipped'))
    source = json.loads((ROOT/'artifacts/codex-beta2-source-check.json').read_text(encoding='utf-8'))
    startup = json.loads((ROOT/'artifacts/codex-beta2-packaged-startup/self-test.json').read_text(encoding='utf-8'))
    assert source['passed'] and Path(source['exe']) == DIRECTORY/'小红书助手.exe'
    assert source['sha256'] == sha(DIRECTORY/'小红书助手.exe')
    assert startup['passed'] and startup['version'] == __version__ and startup['health']['schema_version'] == 21
    assert startup['maximized'] and startup['ai_worker_ready'] and startup['media_worker_ready']
    private = {'settings.json','ai-settings.json','provenance-settings.json','component-updates.json',
               'github-settings.json','browser-settings.json','caopanshou-publish-settings.json'}
    for path in DIRECTORY.rglob('*'):
        if path.is_file():
            assert path.name not in private and path.suffix.lower() not in ('.db','.sqlite','.sqlite3','.log')
            if path.suffix.lower() == '.zip':
                assert path.relative_to(DIRECTORY).as_posix() == '_internal/base_library.zip'
    instructions = '''图文联合制作 BETA 0.9.18-beta.2 修复说明

请正常关闭旧版窗口，保存修改后再运行此目录的“小红书助手.exe”。
本版沿用旧版当前选中的资料目录，仅继承 data_dir；不复制 Key、Token、Codex 登录凭据或其他私人配置。
schema 仍为21，本次未改动正式数据库或原图；旧程序目录保留。

界面：商品缩略图按控件高度完整适配；移除红绿差异说明提示行；标题两栏不显示滚动箭头。
文案差异高亮与正文联动滚动、话题标签、图片按住对比继续保留。
文案与全部当前图片仍需分别审核确认后才能进入下一步。

此次生成文案失败的原因：服务端以 HTTP 400 / model_not_found 拒绝了 gpt-6.1-luna。
该轮没有生成文案候选；图片没有开始生成。旧失败日志不改写、不自动重试。
请在“Codex 设置”的模型下拉框选择 gpt-6.1-sol（此前本机真实 Demo 使用过），
或使用 Luna 的正确名称 gpt-6-luna。实际权限及可用性以当前账号为准。
官方模型说明：https://learn.chatgpt.com/docs/models
已保存的模型值不会被自动替换；请选择并保存后，手动点击“生成文案”。
新版会直接说明模型、登录、额度或连接错误，不再只显示笼统的异常退出。

验证：98项相关离线测试通过、98模块打包源码一致、EXE隔离启动及子进程初始化通过。
本次没有新增真实 AI 或浏览器请求，设置模型后的真实生成需要用户继续试用。
每轮仍按按钮发起，失败、停止和超时不自动重试。
分支 codex/caopansho-beta；完整 BETA 试用通过后再合并到 codex/caopansho。
'''
    (DIRECTORY/'BETA修复说明.txt').write_text(instructions, encoding='utf-8-sig')
    write_json(DIRECTORY/'settings.json', {'data_dir': chosen})
    manifest = {p.relative_to(DIRECTORY).as_posix(): sha(p) for p in sorted(DIRECTORY.rglob('*')) if p.is_file()}
    write_json(ROOT/'artifacts/codex-beta2-directory.files.json', manifest)
    assert all(sha(DIRECTORY/name) == digest for name,digest in manifest.items())
    report = dict(version=__version__,edition='standard',beta=True,branch='codex/caopansho-beta',
                  executable=str(DIRECTORY/'小红书助手.exe'),archive=None,delivery='program_directory',
                  file_count=len(manifest),sha256_each_passed=True,
                  file_manifest=str(ROOT/'artifacts/codex-beta2-directory.files.json'),
                  source_check=str(ROOT/'artifacts/codex-beta2-source-check.json'),
                  packaged_self_test=str(ROOT/'artifacts/codex-beta2-packaged-startup/self-test.json'),
                  offline_related_tests=len(cases),full_suite_rerun=False,
                  real_ai_requests_this_fix=0,browser_requests_this_fix=0,
                  inherited_data_dir=chosen,settings_inherited_fields=['data_dir'],
                  previous_executable=prior['executable'],automatic_model_change=False,automatic_retry=False)
    write_json(ROOT/'artifacts/codex-beta2-delivery.json',report)
    write_json(ROOT/'artifacts/latest-build.json',report)
    print(json.dumps(report,ensure_ascii=True))


if __name__ == '__main__':
    main()
