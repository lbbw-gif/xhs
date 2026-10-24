"""Small background controllers for component updates and version-bound checks."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QCheckBox, QLineEdit, QSpinBox, QFormLayout, QGroupBox, QMessageBox)
from .provenance import Provenance, matching, summary, details
from .component_updates import ComponentUpdates, GitHubSettings, identify, update_text, REPOSITORY
from .media_network import run_network


class MediaServices(QWidget):
    def __init__(self, production):
        super().__init__(production)
        self.ui = production
        self.checks = Provenance(production.host.service)
        self.updates = ComponentUpdates(production.host.service.root)
        self.github = GitHubSettings(production.host.service.root)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='media-services')
        self.cancel = Event()
        self.update_cancel = Event()
        self.future = self.update_future = None
        self.closed = False
        self.records = []
        self.signature = None
        try:
            self.pause = json.loads(self.checks.db.get('provenance_pause','null'))
            if not isinstance(self.pause,dict): self.pause=None
        except ValueError: self.pause=None
        self.started = None
        self.started_key = None
        self.started_limit = 90
        self.identity = {'known':False,'message':'组件版本待核对'}
        self.update_message = ''
        self.manual_update = False
        self.component_path = None
        self.generation = 0
        layout = QVBoxLayout(self); layout.setContentsMargins(0,0,0,0); layout.setSpacing(3)
        bar = self.actions = QHBoxLayout(); layout.addLayout(bar)
        self.current = QPushButton('检测当前图'); self.current.clicked.connect(lambda:self.detect(False))
        self.batch = QPushButton('检测本篇未检测图片'); self.batch.clicked.connect(lambda:self.detect(True))
        self.stop = QPushButton('停止检测'); self.stop.clicked.connect(self.stop_checks)
        self.resume = QPushButton('继续检测队列'); self.resume.clicked.connect(self.resume_checks)
        for button in (self.current,self.batch,self.stop,self.resume): bar.addWidget(button)
        bar.addStretch()
        self.status = QLabel('检测未配置；结果供人工判断，不影响成稿。')
        self.status.setWordWrap(True); self.status.setTextFormat(Qt.PlainText); layout.addWidget(self.status)
        self.timer = QTimer(self); self.timer.setInterval(500); self.timer.timeout.connect(self.poll); self.timer.start()
        self.update_timer = QTimer(self); self.update_timer.setInterval(3600000)
        self.update_timer.timeout.connect(self.automatic_update); self.update_timer.start()
        QTimer.singleShot(2000,self.automatic_update)

    def automatic_update(self):
        if not self.closed and os.environ.get('XHS_OFFLINE_SERVICES') != '1' and self.updates.due():
            self.check_updates()

    def select_component(self, executable):
        identity=identify(executable)
        if executable != self.component_path or identity != self.identity:
            self.generation += 1
            self.update_cancel.set()
            self.manual_update=False
            self.component_path=executable;self.identity=identity
            cached=self.updates.load()
            self.update_message=update_text(identity,cached.get('result') if cached.get('identity')==identity else None)
            if self.updates.cooldown_text(): self.update_message += '\n'+self.updates.cooldown_text()

    def switch_library(self, library):
        # Stop and join old workers before the old runtime/SQLite owner is closed.
        self.shutdown()
        self.checks=Provenance(library);self.updates=ComponentUpdates(library.root)
        self.github=GitHubSettings(library.root)
        self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='media-services')
        self.cancel=Event();self.update_cancel=Event();self.future=self.update_future=None
        self.records=[];self.signature=None;self.started=self.started_key=None
        try:
            self.pause=json.loads(self.checks.db.get('provenance_pause','null'))
            if not isinstance(self.pause,dict):self.pause=None
        except ValueError:self.pause=None
        self.identity={'known':False,'message':'组件版本待核对'}
        self.component_path=None;self.generation += 1
        self.update_message='';self.manual_update=False;self.closed=False
        self.status.setText('已切换资料目录，检测记录与配置按当前目录读取。')
        self.timer.start();self.update_timer.start();QTimer.singleShot(2000,self.automatic_update)

    def check_updates(self, manual=False, executable=None):
        if self.update_future is not None or self.closed: return
        selected = executable if executable is not None else self.ui.processing.service.settings()['executable']
        self.select_component(selected)
        if self.updates.cooldown():
            if manual:self.show_update()
            return
        try: token = self.github.load()
        except ValueError as exc:
            self.update_message=str(exc)
            if manual:self.show_update()
            return
        self.manual_update = manual
        generation=self.generation
        include_source=manual
        self.update_cancel.clear()
        self.update_message = '正在核对组件并检查上游更新（总上限 20 秒）…'
        try:self.updates.mark_attempt()
        except Exception:
            self.update_message='无法保存更新检查记录，请核对资料目录是否可写。'
            if manual:self.show_update()
            return
        def work():
            identity = identify(selected)
            if not identity['known']: return generation,identity,None,''
            try:
                result = run_network('updates',{'identity':identity,'cached':self.updates.cached(),'token':token,
                                                'include_source':include_source},20,self.update_cancel)
                return generation,identity,result,''
            except Exception as exc:
                return generation,identity,None,{'message':str(exc),'kind':getattr(exc,'kind','network'),
                                                'retry_after':getattr(exc,'retry_after',0)}
        self.update_future = self.pool.submit(work)

    def refresh_records(self):
        detail = getattr(self.ui,'detail',None)
        records = self.checks.records(detail['draft']['id']) if detail else []
        signature = (detail['draft']['id'] if detail else None,[(r['id'],r['state'],r['updated']) for r in records])
        changed = signature != self.signature
        self.signature = signature; self.records = records
        return changed

    def text_for(self, slot):
        return summary(matching(self.records,slot))

    def details_for(self, slot):
        return details(matching(self.records,slot))

    def detect(self, all_images=False, asset=None, version=None):
        if not self.ui.detail or self.closed: return
        if self.pause and self.pause.get('until',0) > time.time():
            self.status.setText('限流等待中，请在提示时间后手动继续。'); return
        detail = self.ui.detail
        try:
            selected = self.ui.selected_slot()
            slots = self.ui.active_slots() if all_images else [selected] if selected else []
            if asset is not None:
                self.checks.enqueue(detail['draft']['track_id'],detail['draft']['id'],asset,version,retry=True)
            else:
                for slot in slots:
                    selected_version = slot['adopted_version_id']
                    selected_asset = (self.checks.library.query('SELECT asset_id FROM image_versions WHERE id=?',(selected_version,))[0]['asset_id']
                                      if selected_version else slot['source_asset_id'])
                    self.checks.enqueue(detail['draft']['track_id'],detail['draft']['id'],selected_asset,selected_version,retry=True)
            self.resume_checks()
            self.refresh_records()
            if hasattr(self.ui,'content_flow'): self.ui.content_flow.schedule_refresh()
        except Exception as exc:
            self.status.setText('未开始检测：'+str(exc))

    def stop_checks(self):
        self.cancel.set()
        self.checks.stop_pending()
        until = self.pause.get('until',0) if self.pause else 0
        self.pause = {'message':'用户停止；需要时请手动补检测。','until':until}
        self.persist_pause()
        self.refresh_records()

    def persist_pause(self):
        self.checks.db.set('provenance_pause',json.dumps(self.pause,ensure_ascii=False))

    def resume_checks(self):
        if self.future is not None and self.cancel.is_set():
            self.status.setText('正在停止当前请求，请结束后再继续。'); return
        if self.pause and self.pause.get('until',0) > time.time(): return
        self.pause = None
        self.persist_pause()
        self.cancel.clear()

    def poll(self):
        if self.closed: return
        changed = False
        if self.update_future is not None and self.update_future.done():
            future = self.update_future; self.update_future = None
            try:
                generation,identity,result,error = future.result()
                if generation==self.generation:
                    self.identity = identity
                    cached=self.updates.load()
                    prior=cached.get('result') if cached.get('identity')==identity else None
                    self.update_message = update_text(identity,result or prior)
                    if error:
                        self.updates.failure(error)
                        self.update_message += '\n'+(self.updates.cooldown_text() if error['kind']=='rate_limit' else error['message'])
                    if result is not None and self.updates.accept(identity,result) and not self.manual_update:
                        self.show_update()
            except Exception as exc:
                self.update_message = '暂时无法检查：'+str(exc)
            if self.manual_update:
                self.manual_update = False
                self.show_update()
        if self.future is not None and self.future.done():
            future = self.future; self.future = None; self.started = None
            try:
                pause = future.result()
                if pause:
                    self.pause = {**pause,'until':time.time()+pause['retry_after']}
                    self.persist_pause()
            except Exception as exc:
                self.pause = {'message':'检测状态保存未完成（'+type(exc).__name__+'），请重启后核对；未重发。','until':0}
                self.persist_pause()
            changed = True
        if self.future is None and not self.pause and not self.cancel.is_set():
            pending = self.checks.pending()
            if pending:
                self.started = time.monotonic(); self.started_key = pending[0]['id']
                try:self.started_limit=self.checks.settings.load(decrypt=False)['timeout']
                except Exception:self.started_limit=90
                self.future = self.pool.submit(self.checks.run_one,self.started_key,self.cancel)
                changed = True
        changed = self.refresh_records() or changed
        slots = self.ui.active_slots() if getattr(self.ui,'detail',None) else []
        if self.pause:
            suffix = ''
            if self.pause.get('until',0) > time.time():
                from datetime import datetime
                try:suffix = ' · 可手动继续时间：'+datetime.fromtimestamp(self.pause['until']).strftime('%m-%d %H:%M:%S')
                except (ValueError,OverflowError,OSError):suffix=' · 服务端要求较长等待，请核对接口限额。'
            self.status.setText(self.pause['message']+suffix)
        elif self.future is not None:
            elapsed = int(time.monotonic()-self.started)
            total = self.checks.library.query("SELECT count(*) AS n FROM provenance_checks WHERE state IN ('queued','running')")[0]['n']
            self.status.setText(f'检测中 · 当前已等待 {elapsed} 秒 / 总上限 {self.started_limit} 秒 · 队列剩余 {total} 张；可停止。')
        else:
            try:
                config = self.checks.settings.load(decrypt=False)
                configured = config.get('configured',False)
            except Exception: configured = False
            self.status.setText(('结果供人工判断；未检出不代表所有水印均已去除。' if configured else '检测未配置；请在处理设置填写官方 API Key。'))
        self.current.setEnabled(bool(slots))
        self.batch.setEnabled(bool(slots))
        self.stop.setVisible(self.future is not None or bool(self.checks.pending()))
        self.resume.setVisible(bool(self.pause))
        self.resume.setEnabled(bool(self.pause) and self.future is None and self.pause.get('until',0) <= time.time())
        if changed and hasattr(self.ui,'content_flow'): self.ui.content_flow.schedule_refresh()

    def show_update(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle('图片处理组件版本检查')
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(self.update_message or update_text(self.identity,self.updates.cached() or None))
        dialog.setInformativeText('仅发现更高的正式发布版本时自动提醒。源码提交仅供参考，不代表已有可替换的新版工具。')
        open_button = dialog.addButton('打开上游项目',QMessageBox.ActionRole)
        dialog.addButton('关闭',QMessageBox.RejectRole)
        open_button.clicked.connect(lambda:QDesktopServices.openUrl(QUrl(REPOSITORY)))
        dialog.exec()

    def settings_fields(self, layout):
        config_error=''
        try:settings = self.checks.settings.load()
        except Exception:
            from .provenance import DEFAULTS
            settings=dict(DEFAULTS);config_error='检测配置无法读取，请在当前 Windows 用户下重新填写并保存。'
        box = QGroupBox('OpenAI 官方图片检测'); form = QFormLayout(box); layout.addWidget(box)
        notice = QLabel('所检图片将发送至 OpenAI 官方 API；两项结果供人工判断，不拦截成稿。')
        notice.setWordWrap(True); form.addRow(notice)
        enabled = QCheckBox('处理完成后自动检测新结果'); enabled.setChecked(settings['enabled']); form.addRow(enabled)
        key = QLineEdit(settings['api_key']); key.setEchoMode(QLineEdit.Password)
        key.setAccessibleName('OpenAI 官方检测 API Key'); form.addRow('官方 API Key',key)
        timeout = QSpinBox(); timeout.setRange(10,300); timeout.setValue(settings['timeout']); timeout.setSuffix(' 秒')
        form.addRow('单张总超时（10～300 秒）',timeout)
        save_detection = QPushButton('保存检测配置');form.addRow(save_detection)
        config_status = QLabel(config_error);config_status.setWordWrap(True);form.addRow(config_status)
        def save_config():
            try:
                self.checks.settings.save({'enabled':enabled.isChecked(),'api_key':key.text(),'timeout':timeout.value()})
                config_status.setText('检测配置已保存；现有失败任务不会自动重发。')
            except Exception as exc: config_status.setText(str(exc))
        save_detection.clicked.connect(save_config)
        update_box = QGroupBox('组件版本与更新'); update_layout = QVBoxLayout(update_box); layout.addWidget(update_box)
        github_error=''
        try: original_token=self.github.load()
        except ValueError as exc: original_token=None;github_error=str(exc)
        token_form=QFormLayout();update_layout.addLayout(token_form)
        token=QLineEdit(original_token or '');token.setEchoMode(QLineEdit.Password)
        token.setAccessibleName('GitHub Token（可选）');token_form.addRow('GitHub Token（可选）',token)
        token.setPlaceholderText('留空使用匿名检查；仅需公开仓库只读访问')
        token_notice=QLabel('仅用于 GitHub 更新检查，加密保存在当前资料目录；与 OpenAI Key 独立。保存不会发起请求。')
        token_notice.setWordWrap(True);token_notice.setTextFormat(Qt.PlainText);update_layout.addWidget(token_notice)
        token_bar=QHBoxLayout();update_layout.addLayout(token_bar)
        save_token_button=QPushButton('保存 GitHub Token');token_bar.addWidget(save_token_button)
        clear_token_button=QPushButton('清除已保存 Token');token_bar.addWidget(clear_token_button);token_bar.addStretch()
        token_status=QLabel(github_error or ('已配置 Token。' if original_token else '未配置 Token，使用匿名检查。'))
        token_status.setWordWrap(True);token_status.setTextFormat(Qt.PlainText);update_layout.addWidget(token_status)
        def save_token():
            nonlocal original_token
            try:
                value=self.github.validate(token.text())
                if value!=original_token:
                    self.github.save(value)
                    self.generation+=1;self.update_cancel.set();self.manual_update=False
                    self.updates.credential_changed(value)
                    cached=self.updates.load()
                    self.update_message=update_text(self.identity,cached.get('result') if cached.get('identity')==self.identity else None)
                    if self.updates.cooldown_text():self.update_message+='\n'+self.updates.cooldown_text()
                    original_token=value
                token.setText(value)
                token_status.setText('GitHub Token 已保存；点击「立即检查」验证。' if value else 'GitHub Token 已清除，后续使用匿名检查。')
                return True
            except Exception:
                token_status.setText('GitHub Token 未保存：请核对令牌格式及当前 Windows 用户／资料目录权限。')
                return False
        save_token_button.clicked.connect(save_token)
        def clear_token():
            token.clear();save_token()
        clear_token_button.clicked.connect(clear_token)
        update_label = QLabel(); update_label.setTextFormat(Qt.PlainText); update_label.setWordWrap(True); update_layout.addWidget(update_label)
        bar = QHBoxLayout(); update_layout.addLayout(bar)
        check = QPushButton('立即检查'); bar.addWidget(check)
        details = QPushButton('检查详情'); bar.addWidget(details); details.clicked.connect(self.show_update)
        timer = QTimer(box); timer.setInterval(500)
        def refresh():
            update_label.setText(self.update_message or '组件版本待核对；选择处理程序后点击立即检查。')
            remaining=self.updates.cooldown()
            check.setEnabled(self.update_future is None and not remaining)
            check.setText(f'限流等待（{remaining} 秒）' if remaining else '立即检查')
        timer.timeout.connect(refresh); timer.start(); refresh()
        return (enabled,key,timeout,check,save_token)

    def shutdown(self):
        if self.closed: return
        self.closed = True; self.timer.stop(); self.update_timer.stop()
        self.cancel.set(); self.update_cancel.set()
        self.checks.stop_pending()
        self.pool.shutdown(wait=True,cancel_futures=True)
