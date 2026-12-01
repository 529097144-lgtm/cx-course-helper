"""读取浏览器已呈现的课程目录和章节点状态。"""
import time

from chapter_catalog import chapter_rows, course_key_from_url, load_catalog, save_catalog


CATALOG_JS = r"""
(() => {
  const tree = document.getElementById('coursetree') || document.querySelector('#chapterList, .chapter-list');
  const scope = tree || document;
  const rows = '[id^="cur"], .chapter_item, .menulist-menu-title';
  const markerSelector = '.prevTips, .catalog_task, .icon_Completed, .icon_yiwanc, ' +
    '.jobUnfinishCount, .catalog_points_yi, [data-status], [aria-label], [title]';
  const doneWords = new Set(['已完成', '已学完', '任务点已完成', '章节已完成',
                             'completed', 'done', 'finished']);
  const pendingWords = new Set(['未完成', '待完成', '待学习', '学习中', '未开始',
                                'pending', 'incomplete', 'unfinished']);
  const lockedWords = new Set(['未开放', '章节未开放', '未开启', 'locked']);
  const clean = value => String(value || '').replace(/\s+/g, ' ').trim();

  function chapterId(row) {
    const explicit = (row.id || '').match(/^cur(\d+)$/);
    if (explicit) return explicit[1];
    const attr = row.getAttribute('data-chapterid') || row.getAttribute('data-chapter-id');
    if (/^\d+$/.test(attr || '')) return attr;
    const link = row.querySelector('a[href*="chapterId="]');
    if (link && link.closest(rows) === row) {
      try {
        const url = new URL(link.href, location.href);
        const id = url.searchParams.get('chapterId');
        if (url.origin === location.origin && /^\d+$/.test(id || '')) return id;
      } catch (_) {}
    }
    return '';
  }

  function status(row) {
    const item = row.closest('li');
    const root = item || row;
    let done = false, pending = false, locked = false;
    for (const mark of [row, ...root.querySelectorAll(markerSelector)]) {
      const owner = mark.closest(rows);
      if ((owner && owner !== row) || (item && mark.closest('li') !== item)) continue;
      if (mark.matches('a, .posCatalog_name, .chapter_name, .catalog_name')) continue;
      if (mark.matches('.icon_Completed, .icon_yiwanc')) done = true;
      if (mark.matches('.jobUnfinishCount, .catalog_points_yi')) {
        const count = clean(mark.innerText || mark.textContent);
        if (/^[1-9]\d*$/.test(count)) pending = true;
      }
      const values = ['data-status', 'title', 'aria-label'].map(name => clean(mark.getAttribute(name)).toLowerCase());
      if (mark.matches('.prevTips, .catalog_task')) values.push(clean(mark.innerText || mark.textContent));
      if (values.some(value => doneWords.has(value))) done = true;
      if (values.some(value => pendingWords.has(value))) pending = true;
      if (values.some(value => lockedWords.has(value))) locked = true;
    }
    return locked ? 'locked' : pending ? 'pending' : done ? 'done' : '';
  }

  const data = [];
  for (const row of scope.querySelectorAll(rows)) {
    const id = chapterId(row);
    if (!id) continue;
    const element = row.querySelector('.chapter_name, .catalog_name, .posCatalog_name') || row;
    const label = element.cloneNode(true);
    for (const mark of label.querySelectorAll('.prevTips, .catalog_task, .jobUnfinishCount, .catalog_points_yi')) {
      mark.remove();
    }
    const title = clean(label.textContent).replace(/[✓✔]$/, '').trim();
    data.push({chapterId: id, text: title, tag: row.tagName, platformStatus: status(row)});
  }
  return {url: location.href, data, h4: scope.querySelectorAll('h4[id^="cur"]').length,
          h5: scope.querySelectorAll('h5[id^="cur"]').length};
})()
"""


def save_scanned_catalog(workdir, key, rows, *, progress_only=False):
    previous = {row["chapterId"]: row for row in load_catalog(workdir, key)}
    scanned = chapter_rows(rows)
    now = time.time()
    found = 0
    updated = dict(previous) if progress_only else {}
    for row in scanned:
        cid = row["chapterId"]
        old = previous.get(cid, {})
        status = row.pop("platformStatus", "")
        if status in ("done", "pending", "locked"):
            found += 1
            row["platformStatus"] = status
            row["platformSeen"] = now
        elif old.get("platformStatus"):
            row["platformStatus"] = old["platformStatus"]
            row["platformSeen"] = old.get("platformSeen", 0)
        row["text"] = row.get("text") or old.get("text") or f"章节 {cid}"
        updated[cid] = row
    if not progress_only or found:
        save_catalog(workdir, key, list(updated.values()))
    return found


def sync_catalog(page, workdir, key):
    """状态与课程身份从同一次页面快照取得。"""
    try:
        result = page.eval(CATALOG_JS, timeout=8)
    except (OSError, RuntimeError):
        return 0
    if not isinstance(result, dict) or course_key_from_url(result.get("url")) != key:
        return 0
    return save_scanned_catalog(workdir, key, result.get("data"), progress_only=True)
