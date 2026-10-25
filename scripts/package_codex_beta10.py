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
DIRECTORY = ROOT/'dist/图文联合制作-BETA-0.9.18-beta.10-20261025-02/小红书助手'


def main():
    assert __version__ == '0.9.18-beta.10'
    prior = json.loads((ROOT/'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
    assert prior['version'] == '0.9.18-beta.9'
    previous_settings = Path(prior['executable']).parent/'settings.json'
    chosen = json.loads(previous_settings.read_text(encoding='utf-8-sig'))['data_dir']
    assert isinstance(chosen, str) and Path(chosen).is_absolute()
    tests = ElementTree.parse(ROOT/'artifacts/codex-beta10-regression-final.xml')
    cases = tests.findall('.//testcase')
    assert len(cases) == 143 and not any(tests.findall('.//'+name) for name in ('failure','error','skipped'))
    source = json.loads((ROOT/'artifacts/codex-beta10-source-check.json').read_text(encoding='utf-8'))
    startup = json.loads((ROOT/'artifacts/codex-beta10-packaged-startup/self-test.json').read_text(encoding='utf-8'))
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
    instructions = '''图文联合制作 BETA 0.9.18-beta.10：五组任务共用会话

正常关闭旧窗口并保存修改后，再打开本目录的小红书助手.exe。当前资料路径沿用旧程序选择，仅复制 data_dir，不复制凭据。

新任务按五篇笔记共用一个 Codex CLI 会话，不限制同一商品。一组按一篇笔记的 draft ID 计数。
首次请求时分配名额；反馈重写、图片重做、重开、重新准备同篇任务包不额外计数。
第六篇首次请求时新建会话；前五篇回头修改仍接续原会话。重启后保持编号。
顶部显示“共用会话第 n/5 组”；沟通记录会显示本轮通用规则是发送还是沿用。
旧版本已经创建的独立会话保持原状，不强行拼接；新建笔记从本版开始按五组共用。

通用要求在共用会话成功首轮发送，后续只发送本篇及本轮必要输入，商品和目标图仍带齐。
每篇素材、任务包、候选、轮次身份、哈希、原图来源和双审核独立保存；返回身份错配拒收。
模型、CLI、推理设置或共用要求不同不混入同一会话；共用要求以准备任务包时的版本为准。
运行中改变模型等配置会要求重新准备任务包；相同配置下同篇重新准备不会重复占名额。
本版按固定五篇试用，没有按上下文百分比提前轮换。CLI 自动压缩或真实超限行为仍可能出现；超时、停止或失败不自动重试。
每轮仍由用户按钮发起，不会自动连续请求五篇。

会话映射保存在现有数据库 app_meta；schema 保持21。完整业务备份包含映射，但本机Codex会话历史及登录凭据不包含在业务备份中。
验证：143项相关离线测试、模拟六篇轮换及跨商品/反馈/重启/图片归属、两缩放三尺寸合成截图、101模块冻结源码一致、EXE隔离启动及子进程初始化通过。
未新增真实AI/图片引擎/浏览器请求，没有打开或改写正式业务数据库。本版真实跨任务接续、上下文占用和缓存效果待用户正常试用；不承诺节省比例。
旧程序、素材、结果保留。仅程序目录交付，不额外生成ZIP。完整BETA试用通过后，再提醒合并到codex/caopansho。
'''
    (DIRECTORY/'BETA修复说明.txt').write_text(instructions, encoding='utf-8-sig')
    write_json(DIRECTORY/'settings.json', {'data_dir': chosen})
    manifest = {p.relative_to(DIRECTORY).as_posix(): sha(p) for p in sorted(DIRECTORY.rglob('*')) if p.is_file()}
    write_json(ROOT/'artifacts/codex-beta10-directory.files.json', manifest)
    assert all(sha(DIRECTORY/name) == digest for name,digest in manifest.items())
    report = dict(version=__version__,edition='standard',beta=True,branch='codex/caopansho-beta',
                  executable=str(DIRECTORY/'小红书助手.exe'),archive=None,delivery='program_directory',
                  file_count=len(manifest),sha256_each_passed=True,
                  file_manifest=str(ROOT/'artifacts/codex-beta10-directory.files.json'),
                  source_check=str(ROOT/'artifacts/codex-beta10-source-check.json'),
                  packaged_self_test=str(ROOT/'artifacts/codex-beta10-packaged-startup/self-test.json'),
                  offline_related_tests=len(cases),full_suite_rerun=False,
                  real_ai_requests_this_fix=0,browser_requests_this_fix=0,
                  inherited_data_dir=chosen,settings_inherited_fields=['data_dir'],
                  previous_executable=prior['executable'],automatic_model_change=False,automatic_retry=False)
    write_json(ROOT/'artifacts/codex-beta10-delivery.json',report)
    write_json(ROOT/'artifacts/latest-build.json',report)
    print(json.dumps(report,ensure_ascii=True))


if __name__ == '__main__':
    main()
