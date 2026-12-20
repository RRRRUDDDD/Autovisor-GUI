(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const keywords = ['共享课', '学分课', '翻转', '校内', '融合', 'AI', '智慧', '慕课', '在学', '进行中'];
  const avoid = ['已完结', '已结束', '历史', '退出', '设置', '消息', '帮助', '认证', '选课', '下载', '客户端', '协议', '隐私'];
  const isVisible = (el) => {
    if (!el || typeof el.getBoundingClientRect !== 'function') return false;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 12 && r.height > 12;
  };
  const seenText = new Set();
  const candidates = [];
  for (const el of document.querySelectorAll('.el-tabs__item, .tab-item, .nav-item, [role="tab"], li, a, button, span, div')) {
    if (el.childElementCount > 2) continue;
    const rawTxt = (el.textContent || '').trim().replace(/\s+/g, ' ');
    if (!rawTxt || rawTxt.length > 20) continue;
    if (avoid.some((a) => rawTxt.includes(a))) continue;
    if (!keywords.some((k) => rawTxt.includes(k))) continue;
    if (!isVisible(el)) continue;
    const txt = (el.innerText || rawTxt).trim().replace(/\s+/g, ' ');
    if (!txt || txt.length > 16 || seenText.has(txt)) continue;
    if (avoid.some((a) => txt.includes(a))) continue;
    if (!keywords.some((k) => txt.includes(k))) continue;
    seenText.add(txt);
    candidates.push(el);
  }

  const isClickableNext = (el) =>
    !el.disabled &&
    !el.classList.contains('disabled') &&
    el.getAttribute('aria-disabled') !== 'true' &&
    isVisible(el);

  const findNextPageButton = () => {
    for (const el of document.querySelectorAll('button.btn-next, .el-pagination .btn-next, [aria-label*="下一页"]')) {
      if (isClickableNext(el)) return el;
    }
    const nextTexts = new Set(['下一页', '加载更多', '查看更多']);
    for (const el of document.querySelectorAll('a, button, li')) {
      if (el.childElementCount > 2) continue;
      const cheap = (el.textContent || '').trim();
      if (!nextTexts.has(cheap)) continue;
      if (!isClickableNext(el)) continue;
      const t = (el.innerText || cheap).trim();
      if (nextTexts.has(t)) return el;
    }
    return null;
  };

  const clickNextPages = async () => {
    for (let p = 0; p < 4; p++) {
      const nextBtn = findNextPageButton();
      if (!nextBtn) break;
      try {
        nextBtn.click();
        await sleep(800);
      } catch (e) {
        break;
      }
    }
  };

  await clickNextPages();
  for (const tab of candidates.slice(0, 8)) {
    try {
      tab.click();
      await sleep(950);
      await clickNextPages();
    } catch (e) {}
  }
  if (candidates.length > 0) {
    try {
      candidates[0].click();
    } catch (e) {}
  }
  return candidates.length;
})()
