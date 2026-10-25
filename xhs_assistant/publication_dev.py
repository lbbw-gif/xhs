"""Explicit offline data initializer. Never reads remembered application settings."""
import argparse
import json
from pathlib import Path

from .storage import Runtime


def initialize(path):
    requested = Path(path)
    base = Path(__file__).resolve().parents[1] / 'artifacts' / 'publication-plans-dev'
    target = requested.resolve()
    if (not requested.is_absolute() or base.resolve() != base
            or target == base or not target.is_relative_to(base)):
        raise ValueError('必须显式指定 artifacts/publication-plans-dev 内尚不存在的绝对路径。')
    # Reserve the empty directory atomically; existing data is never opened.
    target.mkdir(parents=True, exist_ok=False)
    runtime = Runtime(target)
    try:
        runtime.db.set('publication_development_mode', 'offline-simulation-only')
        return dict(mode='offline-simulation-only', data_dir=str(target), **runtime.db.health().result())
    finally:
        runtime.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', required=True)
    parser.add_argument('--gui', action='store_true', help='新建合成资料并打开原生计划验收页面')
    args = parser.parse_args()
    report=initialize(args.data_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.gui:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QTimer
        from .app import MainWindow
        app=QApplication.instance() or QApplication([])
        runtime=Runtime(Path(report['data_dir']));runtime.publication_simulation=True
        try:
            track,_=seed(runtime)
            window=MainWindow(runtime);window.setWindowTitle('多窗口发布 · 隔离原生验收（合成资料，不连接平台）')
            window.showMaximized()
            def open_page():
                if window.library.future is not None:QTimer.singleShot(100,open_page)
                elif window.library.current_track()!=track:
                    window.library.refresh_all(track);QTimer.singleShot(100,open_page)
                else:window.library.navigate('发布计划')
            QTimer.singleShot(100,open_page)
            app.exec();window.library.close_service()
        finally:runtime.close()


def seed(runtime):
    """Create synthetic approved drafts through production/review and a fake image runner."""
    from PIL import Image, ImageDraw
    from .library import Library
    from .production import Production
    from .importers import Candidate, ImageInput
    from .image_processing import ImageProcessing, default_settings
    from .review import Review
    from .publication_plan import PublicationPlan
    if not getattr(runtime,'publication_simulation',False) or runtime.db.get('publication_development_mode')!='offline-simulation-only':
        raise ValueError('仅允许显式隔离开发模式生成合成资料。')
    lib=Library(runtime)
    if lib.query('SELECT 1 FROM tracks'):raise ValueError('示例生成只接受空资料库。')
    track=lib.save_track('耳饰 · 合成示例');lib.save_track('家居 · 空赛道')
    image=runtime.root/'cache'/'synthetic.png';picture=Image.new('RGB',(360,480),'#E8EEF6')
    drawing=ImageDraw.Draw(picture);drawing.ellipse((70,100,150,300),outline='#657FA3',width=12)
    drawing.ellipse((210,100,290,300),outline='#657FA3',width=12);picture.save(image)
    product=lib.save_product(track,'SYNTHETIC-001',name='示例耳饰',images=[ImageInput(str(image))])
    lib.import_items(track,[Candidate('note','synthetic','耳饰搭配示例','这是一篇本地合成的验收成稿，不用于真实发布。',
        images=[ImageInput(str(image))],source_key='synthetic',fingerprint='1')])
    lib.bind_track_browsers(track,[1,2,3,4]);production=Production(lib);processor=ImageProcessing(lib)
    stub=runtime.root/'cache'/'offline-engine.exe';stub.write_bytes(b'not executable; explicit fake runner only')
    settings={**default_settings(),'executable':str(stub)}
    def runner(executable,requests,directory,event,**kwargs):
        for request in requests:
            output=Path(request['output_dir'])/'synthetic.png';output.parent.mkdir(parents=True,exist_ok=True)
            picture.save(output)
            event(dict(event='complete',task_id=request['task_id'],result=dict(task_status='succeeded',mode='ctrlregen',output_path=str(output))))
    keys=[]
    for index in range(12):
        key=production.create_plan(production.preview(track,product,'boost',None,1))[0];keys.append(key)
        detail=production.detail(track,key)
        production.import_images(track,key,detail['draft']['revision'],[ImageInput(str(image))],[detail['slots'][0]['id']])
        detail=production.detail(track,key)
        from .content_progress import ContentProgress
        progress=ContentProgress(lib)
        progress.confirm(track,key,'copy',lib.query('SELECT revision FROM copy_drafts WHERE draft_id=?',(key,))[0]['revision'])
        progress.confirm(track,key,'image',detail['draft']['revision'])
        jobs=processor.submit(track,key,detail['draft']['revision'],[detail['slots'][0]['id']],settings)
        processor.run(jobs,settings,runner=runner)
        from .content_progress import ContentProgress
        progress=ContentProgress(lib)
        current=lib.query('SELECT revision FROM copy_drafts WHERE draft_id=?',(key,))[0]
        progress.confirm(track,key,'copy',current['revision'])
        progress.confirm(track,key,'image',production.detail(track,key)['draft']['revision'])
        review=Review(lib);review.approve(track,key,review.preview(track,key)['snapshot'])
    PublicationPlan(lib).add(track,keys)
    return track,keys


if __name__ == '__main__':
    main()
