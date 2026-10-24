"""Windows visibility gate. Importing this module never inspects the desktop."""
import time


class WindowForegroundError(RuntimeError):
    pass


class NativeWindows:
    def __init__(self):
        import win32api
        import win32con
        import win32gui
        import win32process
        self.api,self.con,self.gui,self.process=win32api,win32con,win32gui,win32process

    def windows(self,pid):
        result=[]
        def visit(hwnd,_):
            if (self.gui.IsWindowVisible(hwnd) and self.process.GetWindowThreadProcessId(hwnd)[1]==pid
                    and self.gui.GetClassName(hwnd)=='Chrome_WidgetWin_1'
                    and not self.gui.GetWindow(hwnd,self.con.GW_OWNER)):
                result.append(hwnd)
        self.gui.EnumWindows(visit,None)
        return result

    def valid(self,hwnd,pid):
        return bool(self.gui.IsWindow(hwnd) and self.process.GetWindowThreadProcessId(hwnd)[1]==pid)

    def rect(self,hwnd):
        return self.gui.GetWindowPlacement(hwnd)[4] if self.gui.IsIconic(hwnd) else self.gui.GetWindowRect(hwnd)

    def foreground(self,hwnd):
        active=self.gui.GetForegroundWindow()
        return bool(active and (active==hwnd or self.gui.GetAncestor(active,self.con.GA_ROOTOWNER)==hwnd))

    def visible(self,hwnd):return bool(self.gui.IsWindowVisible(hwnd) and not self.gui.IsIconic(hwnd))

    def show(self,hwnd):
        if self.gui.IsIconic(hwnd):self.gui.ShowWindow(hwnd,self.con.SW_RESTORE)
        elif not self.gui.IsWindowVisible(hwnd):self.gui.ShowWindow(hwnd,self.con.SW_SHOW)

    def bring(self,hwnd):
        def activate():
            for operation in (self.gui.BringWindowToTop,self.gui.SetForegroundWindow):
                try:operation(hwnd)
                except Exception:pass
        activate()
        if self.foreground(hwnd):return
        current=self.api.GetCurrentThreadId();active=self.gui.GetForegroundWindow()
        threads={self.process.GetWindowThreadProcessId(hwnd)[0]}
        if active:threads.add(self.process.GetWindowThreadProcessId(active)[0])
        attached=[];detach_failed=False
        try:
            for thread in sorted(threads-{0,current}):
                self.process.AttachThreadInput(current,thread,True);attached.append(thread)
            activate()
        finally:
            for thread in reversed(attached):
                try:self.process.AttachThreadInput(current,thread,False)
                except Exception:detach_failed=True
            if detach_failed:raise WindowForegroundError('窗口激活后的输入线程未能完整分离')


class ForegroundController:
    def __init__(self,backend=None,*,sleep=time.sleep):
        self.backend=backend;self.sleep=sleep

    def __call__(self,page):
        try:
            if self.backend is None:self.backend=NativeWindows()
            api=self.backend
            pid=page.browser.process_id
            if type(pid) is not int or pid<=0:raise WindowForegroundError('无法核对指定浏览器进程')
            candidates=api.windows(pid)
            if len(candidates)!=1:
                bounds=page._run_cdp('Browser.getWindowForTarget')['bounds']
                expected=(bounds['left'],bounds['top'],bounds['left']+bounds['width'],bounds['top']+bounds['height'])
                candidates=[h for h in candidates if all(abs(a-b)<=24 for a,b in zip(api.rect(h),expected))]
            if len(candidates)!=1:raise WindowForegroundError('无法唯一核对指定浏览器窗口')
            hwnd=candidates[0]
            if not api.valid(hwnd,pid):raise WindowForegroundError('指定浏览器窗口已变化')
            if api.visible(hwnd) and api.foreground(hwnd):return
            api.show(hwnd);api.bring(hwnd)
            for _ in range(10):
                if api.valid(hwnd,pid) and api.visible(hwnd) and api.foreground(hwnd):return
                self.sleep(.05)
            raise WindowForegroundError('指定窗口未能恢复到前台')
        except WindowForegroundError:raise
        except Exception as exc:
            raise WindowForegroundError('指定窗口未能恢复到前台') from exc
