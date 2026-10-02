"""Observed creator success-page and submission-response contract."""
import re
from urllib.parse import urlsplit
from .publication import PublicationResult


def classify_receipt(text, links, responses=(), page_url=''):
    """Conservative observed UI/response classification; a banner alone is uncertain."""
    if re.search(r'发布成功|笔记发布成功', text):
        identities = set()
        current=urlsplit(page_url)
        if current.scheme=='https' and current.hostname=='creator.xiaohongshu.com' and current.path=='/publish/success':
            for response in responses:
                fields=response.get('receipt_fields',{})
                note_id=fields.get('data',{}).get('id','') if isinstance(fields.get('data'),dict) else ''
                if (response.get('origin')=='https://edith.xiaohongshu.com' and response.get('path')=='/web_api/sns/v2/note'
                    and response.get('http_status')==200 and fields.get('success') is True
                    and isinstance(note_id,str) and re.fullmatch(r'[0-9a-f]{24}',note_id)):
                    identities.add((note_id,f'https://www.xiaohongshu.com/explore/{note_id}'))
        for href in links:
            url = urlsplit(href)
            if url.hostname not in ('www.xiaohongshu.com', 'xiaohongshu.com'):
                continue
            match = re.fullmatch(r'/(?:explore|discovery/item)/([0-9a-f]{24})/?', url.path)
            if match: identities.add((match[1], f'https://www.xiaohongshu.com/explore/{match[1]}'))
        if len(identities) == 1:
            note_id, url = next(iter(identities))
            return PublicationResult('succeeded', note_id, url, '页面显示发布成功，并取得唯一笔记标识；审核和公开可见性需单独核对。')
        return PublicationResult('uncertain', message='页面显示发布成功，但尚未取得唯一笔记标识；请核实，不重发。')
    failures = [line.strip() for line in text.splitlines() if re.match(r'^(?:笔记)?发布失败(?:[：:，,。！!\s]|$)', line.strip())]
    if failures:
        return PublicationResult('failed', message='；'.join(failures)[:500])
    if re.search(r'安全验证|请完成验证|操作频繁|账号异常|违规提醒', text):
        return PublicationResult('uncertain', message='页面出现验证、频率或账号提示，保留现场，未重试。')
    return None
