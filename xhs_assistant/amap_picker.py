"""A short-lived loopback map picker. Only the Amap JS API Key is sent to the page."""
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from queue import Full, Queue
import re
from secrets import token_urlsafe
from threading import Lock, Thread
from urllib.parse import parse_qsl, urlsplit

import requests

from .photo_location import PhotoLocation, coordinates, find_address, resolve_address


PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>设置照片位置 · 小红书助手</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f7f9;color:#182941;font:15px "Microsoft YaHei",sans-serif}
main{display:flex;flex-direction:column;height:100dvh;padding:10px;gap:10px}
form,footer{display:flex;align-items:center;gap:10px}form label{white-space:nowrap}
input,select,button{font:inherit;border:1px solid #c4cfdc;border-radius:6px;padding:9px 12px;background:white;color:#182941}
input{flex:1;min-width:0}button{cursor:pointer;white-space:nowrap}button:disabled{opacity:.55;cursor:default}
button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid #245dc1;outline-offset:2px}
#map{flex:1;min-height:0;border:1px solid #c4cfdc;border-radius:8px;background:#e9eef3}
footer{justify-content:space-between}#status{margin:0}#confirm{background:#246e60;color:white;border-color:#246e60}
#map-error{margin:0;color:#8b382a}
</style></head><body><main>
<form id="search"><label for="query">搜索地址</label><input id="query" placeholder="输入城市、街道或地点" maxlength="180" required>
<button>搜索</button></form><select id="results" aria-label="搜索结果" hidden></select>
<div id="map" aria-label="高德地图，点击地图选点"></div>
<p id="map-error" role="status" hidden>地图加载失败，仍可搜索地址。</p>
<footer><p id="status" role="status">正在加载地图…</p><button id="confirm" disabled>使用此位置</button></footer>
</main>
<script>
const config=__CONFIG__;
window._AMapSecurityConfig={serviceHost:location.origin+'/_AMapService'};
const mapNode=document.getElementById('map'), mapError=document.getElementById('map-error'), statusLine=document.getElementById('status');
const form=document.getElementById('search'), results=document.getElementById('results'), confirmButton=document.getElementById('confirm');
let map,marker,selected,lastPoint=config.anchor,options=[],revision=0;
function status(value){statusLine.textContent=value}
async function api(name,data){
  const response=await fetch(config.prefix+'/'+name,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result=await response.json();if(!response.ok)throw new Error(result.error);return result;
}
function showPoint(point,zoom=false){
  lastPoint=point;
  if(!map)return;
  const position=[point.lng,point.lat];
  try{
    if(zoom)map.setZoomAndCenter(15,position);
    if(!marker)marker=new AMap.Marker({position,map});else marker.setPosition(position);
  }catch{mapUnavailable();}
}
async function selectPoint(lng,lat,zoom=false){
  const ticket=++revision;selected=null;confirmButton.disabled=true;showPoint({lng,lat},zoom);status('正在查询此位置的地址…');
  try{const point=await api('address',{lng,lat});if(ticket!==revision)return;selected=point;status(point.address);confirmButton.disabled=false;}
  catch(error){if(ticket===revision)status(error.message);}
}
function mapUnavailable(){
  mapError.hidden=false;
  if(!selected&&revision===0)status('请搜索地址来选点。');
}
function initMap(){
  try{
    const center=lastPoint?[lastPoint.lng,lastPoint.lat]:[105,35];
    map=new AMap.Map(mapNode,{zoom:lastPoint?15:5,center,viewMode:'2D'});
    map.on('click',event=>selectPoint(event.lnglat.getLng(),event.lnglat.getLat()));
    map.on('complete',()=>{
      mapError.hidden=true;
      if(!selected&&revision===0)status('点击地图或搜索地址来选点。');
    });
    map.on('error',mapUnavailable);
    if(lastPoint)showPoint(lastPoint);
  }catch{map=null;mapUnavailable();}
}
if(config.anchor){selected=config.anchor;status((config.suggested?'建议位置：':'')+selected.address);confirmButton.disabled=false;}
function chooseResult(point){selectPoint(point.lng,point.lat,true);}
form.addEventListener('submit',async event=>{
  event.preventDefault();const button=form.querySelector('button');button.disabled=true;
  results.hidden=true;const ticket=++revision;selected=null;confirmButton.disabled=true;status('正在搜索地址…');
  try{
    const matches=await api('search',{address:document.getElementById('query').value.trim()});if(ticket!==revision)return;
    options=matches;results.replaceChildren();
    if(!options.length){status('未找到地址，请补充城市或街道。');return;}
    options.forEach((point,index)=>results.add(new Option(point.address,index)));results.hidden=false;chooseResult(options[0]);
  }catch(error){if(ticket===revision)status(error.message);}finally{button.disabled=false;}
});
results.addEventListener('change',()=>chooseResult(options[Number(results.value)]));
confirmButton.addEventListener('click',async()=>{
  if(!selected)return;confirmButton.disabled=true;
  try{await api('confirm',{lng:selected.lng,lat:selected.lat});status('正在保存位置…');}
  catch(error){status(error.message);confirmButton.disabled=false;}
});
const mapScript=document.createElement('script');
mapScript.onload=initMap;
mapScript.onerror=mapUnavailable;
mapScript.src='https://webapi.amap.com/maps?v=2.0&key=__JS_KEY__';
document.head.append(mapScript);
</script></body></html>'''


class MapPicker:
    def __init__(self, keys, anchor, *, suggested=False):
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            raise ValueError('当前为离线模式，无法打开在线地图。')
        self.prefix = '/' + token_urlsafe(24)
        self.result = Queue(maxsize=1)
        previews = {(anchor['lng'], anchor['lat']): PhotoLocation(**anchor)} if anchor else {}
        previews_lock = Lock()
        picker = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send_data(self, status, payload, content_type='application/json; charset=utf-8'):
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'strict-origin')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(payload)

            def valid_host(self):
                return self.headers.get('Host') == picker.host

            def do_GET(self):
                if not self.valid_host():
                    self.send_error(403)
                    return
                url = urlsplit(self.path)
                if url.path == picker.prefix + '/':
                    payload = json.dumps({'anchor': anchor, 'suggested': suggested, 'prefix': picker.prefix},
                                         ensure_ascii=False).replace('<', '\\u003c')
                    page = PAGE.replace('__CONFIG__', payload).replace('__JS_KEY__', keys['js_key'])
                    self.send_data(200, page.encode('utf-8'), 'text/html; charset=utf-8')
                    return
                # The Amap SDK requires /_AMapService at the origin root.
                prefix = '/_AMapService'
                path = url.path.removeprefix(prefix)
                if (not url.path.startswith(prefix + '/') or not re.fullmatch(r'/v[34]/[A-Za-z0-9_/.-]+', path)
                        or any(part in ('.', '..') for part in path.split('/'))):
                    self.send_error(404)
                    return
                if self.headers.get('Sec-Fetch-Site') != 'same-origin':
                    self.send_error(403)
                    return
                upstream = 'https://webapi.amap.com' if path == '/v4/map/styles' else 'https://restapi.amap.com'
                try:
                    params = [(key, value) for key, value in parse_qsl(url.query, max_num_fields=128)
                              if key not in ('jscode', 'key')]
                    response = requests.get(upstream + path, allow_redirects=False, timeout=(4, 8),
                                            params=[*params, ('key', keys['js_key']), ('jscode', keys['js_secret'])],
                                            headers={'Referer': picker.origin + '/'})
                    self.send_data(response.status_code, response.content,
                                   response.headers.get('Content-Type', 'application/json'))
                except requests.RequestException:
                    self.send_error(502)
                except ValueError:
                    self.send_error(400)

            def do_POST(self):
                if not self.valid_host() or self.headers.get('Origin') != picker.origin:
                    self.send_error(403)
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 4096:
                        raise ValueError('请求格式无效。')
                    data = json.loads(self.rfile.read(length))
                    if not isinstance(data, dict):
                        raise ValueError('请求格式无效。')
                    if self.path == picker.prefix + '/address':
                        point = resolve_address(data.get('lng'), data.get('lat'), keys['web_key'])
                        with previews_lock:
                            if len(previews) >= 32:
                                previews.pop(next(iter(previews)))
                            previews[(point.lng, point.lat)] = point
                        result = asdict(point)
                    elif self.path == picker.prefix + '/search':
                        address = data.get('address')
                        if not isinstance(address, str) or not 0 < len(address) <= 180:
                            raise ValueError('请输入有效的搜索地址。')
                        result = find_address(address, keys['web_key'])
                    elif self.path == picker.prefix + '/confirm':
                        pair = coordinates(data.get('lng'), data.get('lat'))
                        with previews_lock:
                            point = previews.get(pair)
                        if point is None:
                            raise ValueError('位置已变更，请重新选点。')
                        try:
                            picker.result.put_nowait(point)
                        except Full:
                            message = {'error': '已有选点正在保存。'}
                            self.send_data(409, json.dumps(message, ensure_ascii=False).encode('utf-8'))
                            return
                        self.send_data(202, b'{}')
                        return
                    else:
                        self.send_error(404)
                        return
                    self.send_data(200, json.dumps(result, ensure_ascii=False).encode('utf-8'))
                except json.JSONDecodeError:
                    self.send_data(400, b'{"error":"Invalid JSON"}')
                except ValueError as exc:
                    self.send_data(400, json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8'))

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.host = f'127.0.0.1:{self.server.server_port}'
        self.origin = 'http://' + self.host
        self.url = self.origin + self.prefix + '/'
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
