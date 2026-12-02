(() => {
  if (window !== window.top) return;
  if (window.__xhsAssistantPeerNotesInstalled) return;
  window.__xhsAssistantPeerNotesInstalled = true;

  const CMD_EVENT = 'xhs-assistant-peer-cmd';
  const REPLY_EVENT = 'xhs-assistant-peer-reply';
  let seq = 0;

  function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
  }

  function mainCmd(action) {
    return new Promise((resolve, reject) => {
      const reqId = `peer-${Date.now()}-${++seq}`;
      const timer = setTimeout(() => {
        document.removeEventListener(REPLY_EVENT, onReply);
        reject(new Error('页面主脚本未响应，请刷新「笔记经营」页面后重试。'));
      }, 5000);
      function onReply(event) {
        let parsed;
        try {
          parsed = typeof event.detail === 'string' ? JSON.parse(event.detail) : event.detail;
        } catch {
          return;
        }
        if (!parsed || parsed.reqId !== reqId) return;
        clearTimeout(timer);
        document.removeEventListener(REPLY_EVENT, onReply);
        resolve(parsed.data);
      }
      document.addEventListener(REPLY_EVENT, onReply);
      document.dispatchEvent(new CustomEvent(CMD_EVENT, {
        detail: JSON.stringify({reqId, action}),
      }));
    });
  }

  async function waitForInspect(predicate, timeoutMs, timeoutMessage) {
    const deadline = Date.now() + timeoutMs;
    let lastError = '';
    while (Date.now() < deadline) {
      const data = await mainCmd('inspect');
      if (data?.error) throw new Error(data.error);
      if (data?.ready && predicate(data)) return data;
      if (data?.busy) lastError = '页面仍在加载中';
      await sleep(250);
    }
    throw new Error(timeoutMessage + (lastError ? `（${lastError}）` : ''));
  }

  function filtersEqual(a, b) {
    return (
      (a?.bizType || '') === (b?.bizType || '') &&
      (a?.contentType || '') === (b?.contentType || '') &&
      (a?.rankType || '') === (b?.rankType || '')
    );
  }

  async function reportProgress(jobId, progress) {
    try {
      const reply = await chrome.runtime.sendMessage({
        method: 'peer_progress',
        id: jobId,
        progress,
      });
      return Boolean(reply?.cancelled);
    } catch {
      return false;
    }
  }

  async function runCollect(job) {
    const initial = await waitForInspect(
      data => data.empty || (data.cardCount > 0 && data.pageCount >= 1),
      12000,
      '未在当前页面检测到「同行商笔 / 同行普笔」列表，请确认页面停留在「笔记经营 → 笔记创作」并已加载完成。'
    );

    const filters = initial.filters || {};
    if (initial.empty) {
      return {
        state: 'complete',
        filters,
        pageCount: 0,
        total: 0,
        items: [],
        message: '当前筛选条件下暂无同行笔记。',
      };
    }

    let current = initial;
    if (current.currentPage !== 1) {
      const prevSig = current.cardSignature;
      const clickRes = await mainCmd('go_first');
      if (clickRes?.error) throw new Error(clickRes.error);
      current = await waitForInspect(
        data => !data.empty && data.currentPage === 1 && data.cardSignature !== prevSig,
        15000,
        '切换到第 1 页超时，请检查页面状态后重试。'
      );
    }

    const totalPages = Math.max(1, current.pageCount || 1);
    const seen = new Set();
    const collected = [];
    let pagesDone = 0;
    let missingTokenCount = 0;

    function finish(reason = '', cancelled = false) {
      if (missingTokenCount) {
        const missing = `有 ${missingTokenCount} 条笔记缺少有效跳转链接，已跳过。`;
        reason = reason ? `${reason} ${missing}` : missing;
      }
      return {
        state: reason ? (pagesDone ? 'partial' : 'failed') : 'complete',
        filters,
        pageCount: pagesDone,
        total: initial.total,
        items: collected,
        missingTokenCount,
        ...(reason ? {reason} : {}),
        ...(cancelled ? {cancelled: true} : {}),
      };
    }

    for (let page = 1; page <= totalPages; page++) {
      if (page > 1) {
        const prevSig = current.cardSignature;
        try {
          await sleep(320 + Math.floor(Math.random() * 220));
          const nextRes = await mainCmd('go_next');
          if (nextRes?.error) throw new Error(nextRes.error);
          current = await waitForInspect(
            data => !data.empty && data.currentPage === page && data.cardSignature !== prevSig,
            15000,
            '数据加载超时。'
          );
        } catch (error) {
          return finish(`第 ${page} 页采集失败：${error?.message || error}`);
        }
      }

      if (!filtersEqual(filters, current.filters)) {
        return finish(`采集至第 ${page} 页时检测到网页筛选条件发生变化，已中止采集。`);
      }

      missingTokenCount += current.missingTokenCount || 0;
      for (const item of current.items || []) {
        if (seen.has(item.noteId)) continue;
        seen.add(item.noteId);
        collected.push(item);
      }
      pagesDone = page;

      const cancelled = await reportProgress(job.id, {
        checkpoint: finish('已保留完成页面的采集结果。'),
        page,
        pageCount: totalPages,
        collected: collected.length,
        filters,
        message: `正在采集第 ${page} / ${totalPages} 页（已扫描 ${collected.length} 条）…`,
      });
      if (cancelled) {
        return finish(`已手动停止（已完成 ${pagesDone} / ${totalPages} 页）。`, true);
      }
    }

    return finish();
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message?.kind === 'peer_ping') {
      sendResponse({ready: true, url: location.href});
      return false;
    }
    if (message?.kind === 'peer_collect') {
      runCollect(message)
        .then(result => sendResponse(result))
        .catch(error => sendResponse({state: 'failed', reason: String(error?.message || error)}));
      return true;
    }
    return false;
  });
})();
