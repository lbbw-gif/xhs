(() => {
  if (window !== window.top || window.__xhsFeaturedReader) return;
  window.__xhsFeaturedReader = true;
  const drawerSelector = '.note-material-relate-drawer';
  const rowSelector = '.note-list tbody.d-table__body tr';
  const id = value => typeof value === 'string' && /^[0-9a-f]{24}$/i.test(value) ? value.toLowerCase() : '';
  const tableRevisions = new WeakMap();
  let nextRevision = 0;

  document.addEventListener('xhs-featured-inspect', () => {
    if (location.pathname !== '/app-item/material/management') return;
    const drawer = [...document.querySelectorAll(drawerSelector)].find(node => node.getClientRects().length);
    const mount = document.getElementById('ark-app-itemark-mount-container');
    const result = {productId: '', rows: [], selected: [], notes: [], loading: null};
    if (!drawer || !mount?._vnode) return;
    const domRows = new Map([...drawer.querySelectorAll(rowSelector)].map((row, index) => [row, index]));
    const rightRows = new Map([...drawer.querySelectorAll('.selected-list-item')].map((row, index) => [row, index]));
    const seen = new Set();

    function walk(vnode, owner = '') {
      if (!vnode || typeof vnode !== 'object' || seen.has(vnode)) return;
      seen.add(vnode);
      const component = vnode.component;
      if (component) {
        const name = component.type?.name || component.type?.__name;
        const props = component.props || {};
        const node = component.subTree?.el;
        if (name === 'NoteRelateDrawer' && props.visible) owner = id(props.itemId);
        if (owner && node?.nodeType === 1 && drawer.contains(node)) {
          result.productId = owner;
          if (name === 'BaseTable' && node.matches('.note-list .sort-table-list') && Array.isArray(props.dataSource)) {
            result.loading = Boolean(props.loading);
            result.notes = props.dataSource.map(note => id(note?.noteId));
            if (!tableRevisions.has(props.dataSource)) tableRevisions.set(props.dataSource, ++nextRevision);
            result.revision = tableRevisions.get(props.dataSource);
          }
          if (name === 'Tr' && domRows.has(node)) {
            result.rows[domRows.get(node)] = id(props.rowData?.noteId);
          }
          if (name === 'NoteItem') {
            const right = node.closest('.selected-list-item');
            if (rightRows.has(right)) result.selected[rightRows.get(right)] = id(props.noteInfo?.noteId);
          }
        }
        walk(component.subTree, owner);
      }
      if (Array.isArray(vnode.children)) vnode.children.forEach(child => walk(child, owner));
      walk(vnode.suspense?.activeBranch, owner);
    }

    walk(mount._vnode);
    document.dispatchEvent(new CustomEvent('xhs-featured-state', {detail: JSON.stringify(result)}));
  });
})();
