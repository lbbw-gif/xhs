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
DIRECTORY = ROOT/'dist/图文联合制作-BETA-0.9.18-beta.11-20261025-03/小红书助手'


def main():
    assert __version__ == '0.9.18-beta.11'
    prior = json.loads((ROOT/'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
    assert prior['version'] == '0.9.18-beta.10'
    previous_settings = Path(prior['executable']).parent/'settings.json'
    chosen = json.loads(previous_settings.read_text(encoding='utf-8-sig'))['data_dir']
    assert isinstance(chosen, str) and Path(chosen).is_absolute()
    tests = ElementTree.parse(ROOT/'artifacts/codex-beta11-regression.xml')
    cases = tests.findall('.//testcase')
    assert len(cases) == 159 and not any(tests.findall('.//'+name) for name in ('failure','error','skipped'))
    source = json.loads((ROOT/'artifacts/codex-beta11-source-check.json').read_text(encoding='utf-8'))
    startup = json.loads((ROOT/'artifacts/codex-beta11-packaged-startup/self-test.json').read_text(encoding='utf-8'))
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
    instructions = '''图文联合制作 BETA 0.9.18-beta.11：程序化图片交接

正常关闭旧窗口并保存修改后，打开本目录的小红书助手.exe。当前资料路径沿用旧版，仅继承data_dir，不复制凭据。

图片交接改为：程序确认本轮实际文件 → 唯一归档到任务包output → 记录真实尺寸/格式/哈希 → 原子发布image-result.json → 正式服务复核接收。
模型提供的image_path只作为原始说明，不再作为文件事实来源。路径空、拼错或指向旧图，不会导致唯一有效的新图片被漏收。
任务身份不符、图片损坏、陈旧文件、越界或多图无法归属仍拒收；不会猜选，不会自动重新生成。
真实图片存在但模型自检不完整时，保留为待人工复核候选，缺失项明确提示；不冒充质量通过。
每篇每轮独立归属，五组共用会话、最初原图重做、文案和全部图片双审核保留。没有自动质量纠正或自动采用。

已生成图片但交接失败时：打开“沟通记录”，选择失败的NNNN-image轮次，点击“恢复本轮图片交接（不重新生成）”。
恢复成功后返回主界面检查候选，再审核。这个按钮不启动CLI，也不请求AI，不自动继续后续图片。
原失败状态、process.json和原始回复保留，恢复结果另记handoff-recovery.json；反复点击不会重复创建候选。
新的生成请求如发现已有待交接图片，会提示先恢复，避免再次消耗生成额度。
旧轮次恢复要求本机仍有唯一可核验的实际图片、正常结束事件、正确身份及未变化的素材/文案审核；不满足时保留错误，不绕过检查。

新文件：每轮image-checkpoint.json / image-receipt.json，批次image-result.json；原CLI result.json只读保留。
图片归档保留连续递增尝试序号，不覆盖已有图片。交接清单发布失败会保留归档回执，便于本地接收。
没有修改全局Skill或旧v1任务包协议，采用其文件交接原则接入现有正式服务；schema仍为21。

验证：159项相关离线回归及末次交接/五组核心复核通过，真实旧错字返回与PNG在隔离目录回放通过，没有真实新AI请求。
正式UI流程截图、102模块冻结源码一致、EXE隔离启动和子进程初始化、程序目录文件哈希通过。
开发者没有打开或改写正式业务数据库，没有自动恢复/采用你原来的失败图。请在新版按上述入口自行恢复并审核。
新在线请求的行为仍待正常使用验证，不能保证外部服务永不失败。
旧程序、原图和结果保留，只交付目录，不额外生成ZIP。完整BETA验收通过后再提醒合并到codex/caopansho。
'''
    (DIRECTORY/'BETA修复说明.txt').write_text(instructions, encoding='utf-8-sig')
    write_json(DIRECTORY/'settings.json', {'data_dir': chosen})
    manifest = {p.relative_to(DIRECTORY).as_posix(): sha(p) for p in sorted(DIRECTORY.rglob('*')) if p.is_file()}
    write_json(ROOT/'artifacts/codex-beta11-directory.files.json', manifest)
    assert all(sha(DIRECTORY/name) == digest for name,digest in manifest.items())
    report = dict(version=__version__,edition='standard',beta=True,branch='codex/caopansho-beta',
                  executable=str(DIRECTORY/'小红书助手.exe'),archive=None,delivery='program_directory',
                  file_count=len(manifest),sha256_each_passed=True,
                  file_manifest=str(ROOT/'artifacts/codex-beta11-directory.files.json'),
                  source_check=str(ROOT/'artifacts/codex-beta11-source-check.json'),
                  packaged_self_test=str(ROOT/'artifacts/codex-beta11-packaged-startup/self-test.json'),
                  offline_related_tests=len(cases),full_suite_rerun=False,
                  real_ai_requests_this_fix=0,browser_requests_this_fix=0,
                  inherited_data_dir=chosen,settings_inherited_fields=['data_dir'],
                  previous_executable=prior['executable'],automatic_model_change=False,automatic_retry=False)
    write_json(ROOT/'artifacts/codex-beta11-delivery.json',report)
    write_json(ROOT/'artifacts/latest-build.json',report)
    print(json.dumps(report,ensure_ascii=True))


if __name__ == '__main__':
    main()
