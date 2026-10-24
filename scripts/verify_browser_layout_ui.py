"""Render the system setting using a fresh library; no AI or browser connection."""
import argparse
import json
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from PySide6.QtGui import QFont,QFontDatabase
from test_production_ui import APP,seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.publication_settings import load_config


def main():
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    output=parser.parse_args().output.resolve();output.mkdir(parents=True,exist_ok=False)
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    window=MainWindow(Runtime(output/'data'));host=window.library;paths=[]
    try:
        seed(host,output);settle(host);host.navigate('通用设置')
        for width,height in ((1920,1080),(1180,860)):
            window.showNormal();window.resize(width,height)
            for _ in range(6):APP.processEvents()
            widget=host.input_timing
            assert widget.browser_layout.isVisible() and widget.browser_layout.currentData()=='tile'
            path=output/f'settings-{width}.png';assert window.grab().save(str(path));paths.append(str(path))
        widget.browser_layout.setCurrentIndex(widget.browser_layout.findData('keep'))
        assert load_config(host.service.root)['browser_layout']=='keep'
        host.navigate('商品库');host.navigate('通用设置');APP.processEvents()
        assert widget.browser_layout.currentData()=='keep' and not host.production.browser.running
        report=dict(passed=True,scale=os.environ.get('QT_SCALE_FACTOR','1'),screenshots=paths,
                    location='系统设置/通用设置',autosaved=True,reloaded=True,no_browser=True)
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))
    finally:window.close();host.close_service()


if __name__=='__main__':main()
