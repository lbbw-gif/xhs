(() => {
  if (window !== window.top) return;
  const shelf = '/app-item/list/shelf';
  const products = new Map();
  let pushing = false;
  let scheduled = false;
  const panel = document.createElement('span');
  const button = document.createElement('button');
  const status = document.createElement('span');
  panel.style.cssText = 'display:inline-flex;align-items:center;gap:8px;margin-inline-start:8px';
  status.setAttribute('role', 'status');
  status.style.cssText = 'font-size:12px;max-width:240px;white-space:normal';
  button.type = 'button';
  button.textContent = '推送到小红书助手';
  panel.append(button, status);

  document.addEventListener('xhs-assistant-shelf-products', event => {
    if (location.pathname !== shelf || typeof event.detail !== 'string' || event.detail.length > 600000) return;
    try {
      const incoming = JSON.parse(event.detail);
      for (const item of incoming) {
        if (typeof item.id === 'string' && /^[a-f0-9]{24}$/.test(item.id)) products.set(item.id, item);
      }
    } catch {}
  });

  function selected() {
    const selectionCount = document.body?.innerText.match(/已选\s*(\d+)\s*项/)?.[1];
    if (selectionCount !== undefined && Number(selectionCount) !== 1) return [];
    return [...document.querySelectorAll('tr')].filter(row =>
      row.querySelector('.product-info-cell') &&
      row.querySelector('input[type="checkbox"]:checked'));
  }

  function update() {
    scheduled = false;
    const anchor = location.pathname === shelf && [...document.querySelectorAll('button')].find(
      element => element.textContent.trim() === '导出查询结果' && element.getClientRects().length);
    if (!anchor) {
      panel.remove();
      return;
    }
    if (panel.previousElementSibling !== anchor) {
      button.className = anchor.className;
      anchor.after(panel);
    }
    const rows = selected();
    button.disabled = pushing || rows.length !== 1;
    button.title = rows.length !== 1 ? '请选择 1 个商品' : '';
  }

  function schedule() {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(update);
    }
  }

  function hasStore(name) {
    const navigation = document.getElementById('datacenter-navigation-entry');
    if (!name || !navigation) return false;
    const labels = 'span,div,button,[role="button"]';
    const visibleText = (root, value) => [...root.querySelectorAll(labels)].filter(element =>
      element.innerText?.trim() === value && element.getClientRects().length &&
      ![...element.children].some(child => child.innerText?.trim() === value));
    for (let header = navigation.parentElement; header && !header.contains(panel); header = header.parentElement) {
      const scores = visibleText(header, '店铺分');
      if (scores.length !== 1) continue;
      return visibleText(header, name).some(element =>
        scores[0].compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING);
    }
    return false;
  }

  button.addEventListener('click', async event => {
    if (!event.isTrusted) return;
    const rows = selected();
    if (pushing || rows.length !== 1 || location.pathname !== shelf) return;
    const row = rows[0];
    const productID = row.innerText.match(/商品ID\s*[:：]\s*([a-f0-9]{24})/)?.[1];
    const product = products.get(productID);
    if (!product?.images?.length || product.images.includes(null)) {
      status.textContent = '请点击「搜索」，再勾选该商品。';
      return;
    }
    pushing = true;
    status.textContent = '正在推送…';
    update();
    try {
      const target = await chrome.runtime.sendMessage({method: 'push_store'});
      if (target?.state !== 'ready') throw Error(target?.error || '请打开新版助手。');
      if (!hasStore(target.store)) throw Error('当前千帆店铺与助手绑定的店铺不一致。');
      const retryKey = `qianfan-push:${target.store}:${productID}`;
      const saved = await chrome.storage.local.get(retryKey);
      const id = saved[retryKey] || crypto.randomUUID().replaceAll('-', '');
      if (!saved[retryKey]) await chrome.storage.local.set({[retryKey]: id});
      let result = await chrome.runtime.sendMessage({method: 'push_product', id, store: target.store, product});
      for (let attempt = 0; result?.state === 'queued' && attempt < 180; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        result = await chrome.runtime.sendMessage({method: 'push_status', id});
      }
      if (result?.state === 'done') {
        await chrome.storage.local.remove(retryKey);
        status.textContent = '已推送，商品已入库';
      } else {
        if (result?.state === 'failed') await chrome.storage.local.remove(retryKey);
        throw Error(result?.error || '助手仍在处理，再次推送可检查结果。');
      }
    } catch (error) {
      status.textContent = error.message || '推送失败，请再次尝试。';
    } finally {
      pushing = false;
      update();
    }
  });
  document.addEventListener('click', schedule, true);
  document.addEventListener('change', schedule);
  new MutationObserver(schedule).observe(document, {childList: true, subtree: true});
  schedule();
})();
