"""Existing environments only. Transport must be explicitly injected.

Wire fields: E02 bit_api openBrowser/_getBrowserDict, E03 checkBrowserAlive.
Selection pagination, strict response validation and limits are host adaptations.
No create/update/delete/close endpoints, credential handling or default session.
"""


class BitAPI:
    def __init__(self, *, post, sleep, randint, page_size=100, max_pages=100):
        self.post, self.sleep, self.randint = post, sleep, randint
        self.page_size, self.max_pages = page_size, max_pages

    def lookup(self, sequence):
        if type(sequence) is not int or sequence <= 0:
            raise ValueError('无效窗口编号')
        # Host lookup of an explicitly selected sequence, no implicit first item.
        found = []
        seen = set()
        for page in range(self.max_pages):
            response = self.post('/browser/list', {'page': page, 'pageSize': self.page_size})
            if response.get('success') is not True:
                raise RuntimeError('比特窗口列表请求失败')
            rows = response['data']['list']
            for row in rows:
                profile = row['id']
                if not isinstance(profile, str) or not profile or profile in seen:
                    raise RuntimeError('比特窗口列表存在重复或无效环境')
                seen.add(profile)
                if row['seq'] == sequence:
                    found.append(profile)
            if len(rows) < self.page_size:
                if len(found) != 1:
                    raise ValueError('窗口编号不存在或不唯一')
                return found[0]
        raise RuntimeError('比特窗口列表超出分页上限')

    def open(self, profile_id, arguments):
        self._profile(profile_id)
        payload = {'id': profile_id, 'queue': True}
        if arguments:
            payload['args'] = list(arguments)
        response = self.post('/browser/open', payload)
        response['id'] = profile_id
        return response

    def alive(self, profile_id):
        self._profile(profile_id)
        for attempt in range(5):
            try:
                response = self.post('/browser/pids', {'ids': [profile_id]})
                if response['success']:
                    return profile_id in response['data']
                raise RuntimeError('比特窗口状态请求失败')
            except Exception:
                if attempt == 4:
                    raise
                self.sleep(self.randint(500, 1000) / 1000)

    @staticmethod
    def _profile(profile_id):
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise ValueError('必须提供已选择的比特环境 ID')
