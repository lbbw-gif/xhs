(() => {
  const shelf = '/app-item/list/shelf';
  const api = '/api/edith/product/search_item_v2';
  const channel = 'xhs-assistant-shelf-products';

  function listing(url) {
    try {
      const address = new URL(url, location.href);
      return location.pathname === shelf && address.origin === location.origin && address.pathname === api;
    } catch {
      return false;
    }
  }

  function report(payload) {
    if (location.pathname !== shelf || !Array.isArray(payload?.data?.items)) return;
    const items = payload.data.items.slice(0, 200).map(item => ({
      id: item?.item_id,
      name: item?.item_name,
      images: Array.isArray(item?.images) ? item.images.slice(0, 51).map(image => {
        const material = image?.material_id;
        return image?.link?.split('?')[0] === 'https://qimg.xiaohongshu.com/material_space/' + material ? material : null;
      }) : []
    }));
    document.dispatchEvent(new CustomEvent(channel, {detail: JSON.stringify(items)}));
  }

  const originalFetch = window.fetch;
  window.fetch = function (...args) {
    const request = originalFetch.apply(this, args);
    if (listing(args[0]?.url ?? args[0])) {
      void request.then(response => {
        if (response.ok && listing(response.url)) void response.clone().json().then(report).catch(() => {});
      }).catch(() => {});
    }
    return request;
  };

  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    if (location.pathname === shelf) {
      this.addEventListener('load', () => {
        if (!listing(this.responseURL) || this.status !== 200) return;
        try {
          if (this.responseType === 'json') report(this.response);
          if (this.responseType === '' || this.responseType === 'text') report(JSON.parse(this.responseText));
        } catch {}
      }, {once: true});
    }
    return originalSend.apply(this, args);
  };
})();
