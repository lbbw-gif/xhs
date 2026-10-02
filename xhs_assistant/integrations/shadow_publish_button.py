"""Observed creator footer: xhs-publish-btn with a closed shadow button.

Read the rendered node through CDP; click its checked screen position once.
No event injection, page patching, or changes to the platform component.
"""
from ..browser_fill import FillError


def publish_nodes(nodes):
    by_id = {n['nodeId']:n for n in nodes}
    hosts = [n for n in nodes if n.get('nodeName') == 'XHS-PUBLISH-BTN']
    if len(hosts) != 1: return []
    host = hosts[0]
    for root in host.get('shadowRoots', []):
        by_id[root['nodeId']] = {**root, 'parentId':host['nodeId']}
    result = []
    for node in nodes:
        attrs = dict(zip(node.get('attributes',[])[::2],node.get('attributes',[])[1::2]))
        if node.get('nodeName') != 'BUTTON' or 'bg-red' not in attrs.get('class','').split(): continue
        text = ''.join(n.get('nodeValue','') for n in nodes if n.get('parentId') == node['nodeId'] and n.get('nodeType') == 3).strip()
        if text != '发布': continue
        parent = node.get('parentId'); seen = set()
        while parent in by_id and parent not in seen:
            if parent == host['nodeId']:
                result.append(node);break
            seen.add(parent);parent = by_id[parent].get('parentId')
    return result


class ShadowPublishButton:
    def __init__(self,page):
        self.page=page
        self.session=page.context.new_cdp_session(page)
        self.session.send('DOM.enable')

    def nodes(self):
        return publish_nodes(self.session.send('DOM.getFlattenedDocument',{'depth':-1,'pierce':True})['nodes'])

    def count(self): return len(self.nodes())

    def state(self):
        nodes=self.nodes()
        if len(nodes)!=1:raise FillError('真实发布按钮不唯一，未点击。')
        obj=self.session.send('DOM.resolveNode',{'backendNodeId':nodes[0]['backendNodeId']})['object']['objectId']
        try:
            result=self.session.send('Runtime.callFunctionOn',{'objectId':obj,'returnByValue':True,
                'functionDeclaration':'''function(){
                  const r=this.getBoundingClientRect(),root=this.getRootNode(),host=root.host;
                  const x=r.x+r.width/2,y=r.y+r.height/2,hit=root.elementFromPoint(x,y);
                  return {text:this.innerText,disabled:this.disabled||this.getAttribute('aria-disabled')==='true',
                    busy:this.getAttribute('aria-busy')==='true',x,y,width:r.width,height:r.height,
                    hit:!!host&&document.elementFromPoint(x,y)===host&&(hit===this||this.contains(hit)),
                    visible:r.width>0&&r.height>0&&x>=0&&y>=0&&x<innerWidth&&y<innerHeight,
                    hostReady:!!host&&host.getAttribute('submit-text')==='发布'&&
                      host.getAttribute('submit-disabled')==='false'&&host.getAttribute('submit-loading')==='false'};
                }'''})
            if 'exceptionDetails' in result:raise FillError('发布控件状态无法读取，未点击。')
            return result['result']['value']
        finally:self.session.send('Runtime.releaseObject',{'objectId':obj})

    def is_visible(self):
        state=self.state();return state['visible'] and state['hit']

    def is_enabled(self):
        s=self.state();return not s['disabled'] and not s['busy'] and s['hostReady']

    def click(self,timeout=5000):
        s=self.state()
        if not(s['visible'] and s['hit'] and s['hostReady']) or s['disabled'] or s['busy'] or s['text'].strip()!='发布':
            raise FillError('发布按钮位置或状态变化，未点击。')
        self.page.mouse.click(s['x'],s['y'])

    def close(self):self.session.detach()
