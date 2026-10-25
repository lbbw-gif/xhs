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
DIRECTORY = ROOT/'dist/图文联合制作-BETA-0.9.18-beta.3-20261025-01/小红书助手'


def main():
    assert __version__ == '0.9.18-beta.3'
    prior = json.loads((ROOT/'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
    assert prior['version'] == '0.9.18-beta.2'
    previous_settings = Path(prior['executable']).parent/'settings.json'
    chosen = json.loads(previous_settings.read_text(encoding='utf-8-sig'))['data_dir']
    assert isinstance(chosen, str) and Path(chosen).is_absolute()
    tests = ElementTree.parse(ROOT/'artifacts/codex-beta3-regression-final.xml')
    cases = tests.findall('.//testcase')
    assert len(cases) == 104 and not any(tests.findall('.//'+name) for name in ('failure','error','skipped'))
    source = json.loads((ROOT/'artifacts/codex-beta3-source-check.json').read_text(encoding='utf-8'))
    startup = json.loads((ROOT/'artifacts/codex-beta3-packaged-startup/self-test.json').read_text(encoding='utf-8'))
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
    instructions = '''图文联合制作 BETA 0.9.18-beta.3

请正常关闭旧版窗口，保存修改后再打开本目录的小红书助手.exe。当前资料路径沿用旧程序选择，仅复制 data_dir；不复制凭据。
文案显示：初始单栏原文；有新的 AI 候选时双栏对比；确认采用后单栏最终文案。新生成候选会重新展开对比。
文案与全部当前图片仍需分别审核，才能进入去暗水印。文案版本与历史恢复保留。

顶部新增“沟通记录”：按轮次查看完整发送内容、附图清单、公开回复、错误、会话 ID 和 CLI 返回的 token / 缓存用量。
可刷新、导出聊天，技术详情可查看启动参数、原始 JSON 和事件日志；不会请求 AI。
这是软件保存的 CLI 公开记录，事件流可能不含内部工具调用详情；不等于 Codex 桌面侧边栏的完整聊天。

本次图片失败原因已核对：原生工具实际留下了一张图，但工具包装代码未把返回值正确显示给模型，最终 JSON 报失败、路径为空。
新版提示词修复工具返回的展示方式；若路径仍缺失，只从本轮同一会话中核验唯一新增图片。
必须通过任务身份、参考图哈希、生成时间、路径范围、图片解码及复制哈希检查，才保存为待审核候选；绝不自动采用。
有多张、不属于本会话、旧文件、未知工具、错误身份或损坏文件均拒绝。失败、停止、超时不自动重试。
原始 result.json 保留，校验与恢复结果另存 validated-result.json。旧失败轮次不自动改写。
图片失败会清空剩余队列并恢复按钮，不再残留“正在处理”。

用户这次实际生成的图片已单独核验并复制到工作区 artifacts/codex-beta3-recovered-image.png，未写入正式业务库或自动采用。
本次完整发送/公开回复已导出到 artifacts/本次Codex沟通记录-20261025.txt。
该图片轮次 CLI 报告输入102058、缓存命中36608、输出2217 token；这是该轮数据，不是每日成本估算。
目前没有改变跨任务会话或缓存复用策略。

验证：104项相关离线测试、99个应用模块打包源码一致、EXE隔离启动及子进程初始化、程序目录逐文件哈希检查。
开发者没有补发真实AI请求，没有改写正式业务数据库或原图。schema保持21；旧程序保留。只交付目录，不额外生成ZIP。
完整BETA试用通过后，再提醒合并到codex/caopansho。
'''
    (DIRECTORY/'BETA修复说明.txt').write_text(instructions, encoding='utf-8-sig')
    write_json(DIRECTORY/'settings.json', {'data_dir': chosen})
    manifest = {p.relative_to(DIRECTORY).as_posix(): sha(p) for p in sorted(DIRECTORY.rglob('*')) if p.is_file()}
    write_json(ROOT/'artifacts/codex-beta3-directory.files.json', manifest)
    assert all(sha(DIRECTORY/name) == digest for name,digest in manifest.items())
    report = dict(version=__version__,edition='standard',beta=True,branch='codex/caopansho-beta',
                  executable=str(DIRECTORY/'小红书助手.exe'),archive=None,delivery='program_directory',
                  file_count=len(manifest),sha256_each_passed=True,
                  file_manifest=str(ROOT/'artifacts/codex-beta3-directory.files.json'),
                  source_check=str(ROOT/'artifacts/codex-beta3-source-check.json'),
                  packaged_self_test=str(ROOT/'artifacts/codex-beta3-packaged-startup/self-test.json'),
                  offline_related_tests=len(cases),full_suite_rerun=False,
                  real_ai_requests_this_fix=0,browser_requests_this_fix=0,
                  inherited_data_dir=chosen,settings_inherited_fields=['data_dir'],
                  previous_executable=prior['executable'],automatic_model_change=False,automatic_retry=False)
    write_json(ROOT/'artifacts/codex-beta3-delivery.json',report)
    write_json(ROOT/'artifacts/latest-build.json',report)
    print(json.dumps(report,ensure_ascii=True))


if __name__ == '__main__':
    main()
