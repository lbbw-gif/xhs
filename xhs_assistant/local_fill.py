"""In-memory filling endpoint for GUI acceptance; no browser or network imports."""
from contextlib import contextmanager
import hashlib
from .browser_fill import FillError

SIMULATED_ACCOUNT = dict(base_url='http://127.0.0.1:54345', profile_id='local-simulation',
                         sequence='', account_id='local-simulation', account_name='本地模拟账号',
                         simulation=True)


class LocalFillAdapter:
    def __init__(self, stop, scenario='normal', delay=.45):
        self.stop, self.scenario, self.delay = stop, scenario, delay
        self.images = []; self.copy = {}; self.product = {}; self.checkpoint = lambda value: None

    @contextmanager
    def connect(self, account):
        if account != SIMULATED_ACCOUNT:
            raise FillError('本地模拟器不接受真实账号配置。')
        yield self

    def set_checkpoint(self, callback): self.checkpoint = callback

    def step(self, stage):
        self.stop.wait(self.delay)
        self.checkpoint(stage)

    def inspect(self):
        self.step('检查页面')
        return dict(account_id='local-simulation', empty=self.scenario != 'existing', ready=True)

    def upload(self, files):
        self.step('上传图片')
        if self.scenario == 'upload_failed': raise FillError('模拟图片上传失败；未继续填写文案。')
        self.images = [dict(name=f['name'], sha256=hashlib.sha256(f['buffer']).hexdigest()) for f in files]

    def fill_copy(self, text):
        self.step('填写文案'); self.copy = dict(text)

    def attach_product(self, product):
        self.step('挂载商品'); self.product = dict(product)

    def verify(self, snapshot):
        self.step('回读核对')
        verified = (self.copy == snapshot['copy'] and self.product == snapshot['product']
                    and [i['sha256'] for i in self.images] == [i['sha256'] for i in snapshot['images']])
        return dict(verified=verified, simulation=True, image_count=len(self.images),
                    product_id=self.product.get('external_id', ''))

    def preview(self):
        return ('【本地模拟结果 · 未发布】\n\n'
                + '图片顺序：' + ('、'.join(i['name'] for i in self.images) or '未填写')
                + '\n\n标题：' + self.copy.get('title', '')
                + '\n\n正文：\n' + self.copy.get('body', '')
                + '\n\n话题：' + self.copy.get('topics', '')
                + '\n商品 ID：' + self.product.get('external_id', ''))


class LocalPublicationAdapter(LocalFillAdapter):
    """Explicit offline injection only; never selected by a production setting."""
    publication_enabled=True
    expected_account=SIMULATED_ACCOUNT
    def __init__(self,stop,scenario='normal',delay=.05):
        super().__init__(stop,scenario,delay);self.clicks=0

    def prepare_submit(self):
        self.step('提交前核对')
        if self.clicks:raise FillError('模拟任务已提交，不能重复点击。')

    def submit(self):self.clicks+=1

    def wait_result(self):
        from .publication import PublicationResult
        if self.scenario=='uncertain':return PublicationResult('uncertain',message='模拟结果不明确，需核实。')
        if self.scenario=='publish_failed':return PublicationResult('failed',message='模拟平台拒绝发布。')
        return PublicationResult('succeeded','simulated-note-id',message='仅本地模拟，未连接平台。')

    def preview(self):
        return super().preview().replace('本地模拟结果 · 未发布','本地模拟发布流程 · 未连接平台')


class LocalPlanAdapter(LocalPublicationAdapter):
    """Explicit plan UI test injection; accepts only its synthetic window identity."""
    def __init__(self,stop,sequence,scenario='normal'):
        super().__init__(stop,scenario,delay=0)
        self.expected_account=dict(base_url='http://127.0.0.1:54345', sequence=sequence,
            profile_id=f'publication-simulation-{sequence}', identity_mode='window', simulation=True)

    @contextmanager
    def connect(self,account):
        if account!=self.expected_account:
            raise FillError('计划模拟器拒绝非合成窗口身份。')
        yield self
