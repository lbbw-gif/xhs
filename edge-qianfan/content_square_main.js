(() => {
  if (window !== window.top || window.__xhsAssistantContentSquareMainInstalled) return;
  window.__xhsAssistantContentSquareMainInstalled = true;

  // Read only the card props already rendered by the promotion page.
  document.addEventListener('xhs-assistant-square-read', () => {
    if (location.pathname.replace(/\/$/, '') !== '/microapp/creativity/inspire') return;
    const notes = document.querySelector('.square__notes');
    const root = document.getElementById('app-creativity-center');
    if (!notes || !root) return;
    const items = [];
    const seen = new Set();

    function walk(vnode) {
      if (!vnode || typeof vnode !== 'object' || seen.has(vnode)) return;
      seen.add(vnode);
      const component = vnode.component;
      if (component) {
        const props = component.props;
        const card = component.subTree?.el;
        if (card?.matches?.('section.note-card') && notes.contains(card) &&
            typeof props?.noteId === 'string' && /^[a-f\d]{24}$/i.test(props.noteId)) {
          items.push({
            noteId: props.noteId.toLowerCase(),
            title: typeof props.title === 'string' ? props.title : '',
            coverUrl: Array.isArray(props.coverUrls) ? props.coverUrls.find(url =>
              typeof url === 'string' && /^(https?:)?\/\//i.test(url)) : '',
            noteType: {video: 2, note: 1}[props.type] || null,
            url: typeof props.noteLink === 'string' ? props.noteLink : '',
          });
          return;
        }
        walk(component.subTree);
      }
      if (Array.isArray(vnode.children)) vnode.children.forEach(walk);
      walk(vnode.suspense?.activeBranch);
    }

    walk(root._vnode);
    document.dispatchEvent(new CustomEvent('xhs-assistant-square-data', {detail: JSON.stringify(items)}));
  });
})();
