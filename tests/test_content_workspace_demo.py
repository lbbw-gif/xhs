from pathlib import Path
import socket
from playwright.sync_api import sync_playwright
from offline_browser import launch_offline, OfflineBrowser


def test_content_workspace_demo_flow(offline_test_boundary,tmp_path):
    folder=Path('prototypes/content-workspace-demo')
    if (folder/'index.html').exists():
        source=(folder/'index.html').read_text(encoding='utf-8')
    else:
        # Clean checkouts must not depend on private demo materials.
        import base64,json
        from io import BytesIO
        from PIL import Image
        stream=BytesIO();Image.new('RGB',(80,100),'#d8ded7').save(stream,format='PNG')
        photo='data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode()
        source=(folder/'demo.template.html').read_text(encoding='utf-8').replace('__DEMO_ASSETS__',json.dumps({'product':[photo]*2,'notes':[[photo]*3,[photo]*4,[photo]*4]}))
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1',0))
        browser=launch_offline(pw,offline_test_boundary,Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),proxy.getsockname()[1])
        try:
            context=OfflineBrowser(browser).new_context();page=context.new_page();page.set_viewport_size({'width':1440,'height':980})
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.set_content(source,wait_until='load')
            assert page.locator('[data-note]').count()==3
            assert page.locator('#image-primary').inner_text()=='确认素材并准备任务'
            page.screenshot(path=str(tmp_path/'images.png'),full_page=True)
            page.locator('[data-tab=copy]').click();page.locator('#title').fill('我的标题');page.locator('#body-text').fill('保留当前输入的正文')
            page.locator('#save-copy').click();page.locator('[data-note="1"]').click();page.locator('[data-note="0"]').click()
            assert page.locator('#title').input_value()=='我的标题'
            page.screenshot(path=str(tmp_path/'copy.png'),full_page=True)
            page.locator('#ai-copy').click();page.locator('#generate-copy').click();page.locator('#adopt-copy').click()
            assert page.locator('#title').input_value()!='我的标题'
            page.locator('#copy-history').click();page.locator('[data-restore="0"]').click();assert page.locator('#title').input_value()=='我的标题'
            page.locator('#confirm-copy').click()
            assert 'completed' in page.locator('[data-tab=copy]').get_attribute('class')
            page.locator('[data-tab=copy]').click();page.locator('#title').fill('修改后的标题')
            assert 'completed' not in page.locator('[data-tab=copy]').get_attribute('class')
            page.locator('#confirm-copy').click()
            page.locator('[data-note="1"]').click()
            assert 'completed' not in page.locator('[data-tab=copy]').get_attribute('class')
            page.locator('[data-note="0"]').click()
            page.locator('#bulk-toggle').click();page.locator('[data-check="0"]').check();page.locator('[data-check="1"]').check()
            assert page.locator('#image-primary').count()==0
            page.screenshot(path=str(tmp_path/'batch.png'),full_page=True)
            page.locator('#batch-prepare').click();page.locator('#confirm-refs').click()
            assert page.locator('#batch-prepare').is_disabled()
            page.locator('#exit-batch').click();page.locator('[data-tab=images]').click()
            assert page.locator('#image-primary').inner_text()=='复制 Skill 指令'
            page.locator('#simulate').click();assert '采用 2 张' in page.locator('#image-primary').inner_text()
            page.screenshot(path=str(tmp_path/'review.png'),full_page=True)
            page.locator('#image-primary').click()
            assert page.evaluate('notes[0].adopted.size===2 && notes[0].done.size===0')
            page.locator('#clean-primary').click();page.wait_for_function("notes[0].done.size===2")
            page.locator('#back-images').click()
            page.locator('[data-photo="1"]').click();page.locator('#redo-image').click();page.locator('#redo-feedback').fill('缩小耳饰比例');page.locator('#confirm-redo').click()
            page.locator('#image-primary').click()
            assert 'completed' in page.locator('[data-tab=images]').get_attribute('class')
            assert 'completed' not in page.locator('[data-tab=clean]').get_attribute('class')
            page.screenshot(path=str(tmp_path/'clean.png'),full_page=True)
            page.locator('#clean-primary').click();page.wait_for_function("notes[0].done.size===3")
            page.locator('#clean-primary').click()
            assert 'completed' in page.locator('[data-tab=images]').get_attribute('class')
            page.locator('#confirm-review').click();assert page.evaluate('notes[0].queue')
            assert page.locator('.process-step.completed').count()==4
            page.screenshot(path=str(tmp_path/'completed.png'),full_page=True)
            page.locator('[data-tab=copy]').click();page.locator('#title').fill('重新修改文案')
            assert page.locator('.process-step.completed').count()==2
            page.locator('[data-tab=review]').click();assert page.locator('#confirm-review').is_disabled()
            page.locator('[data-tab=images]').click()
            page.locator('[data-note="1"]').click();assert page.locator('#image-primary').inner_text()=='复制 Skill 指令'
            for width in (1180,960,680):
                page.set_viewport_size({'width':width,'height':800})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
                page.screenshot(path=str(tmp_path/f'width-{width}.png'),full_page=True)
            assert not errors,errors
        finally:browser.close()
