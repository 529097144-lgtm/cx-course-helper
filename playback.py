"""通过课程视频播放器公开的控件选择播放速度。"""
import json
import math
import os
import time

from workspace_data import read_object


PLAYBACK_UI = r"""
((idx, wanted, action) => {
  const outer = document.getElementById('iframe');
  const inner = outer && outer.contentDocument &&
    outer.contentDocument.querySelectorAll('iframe.ans-insertvideo-online')[idx];
  const doc = inner && inner.contentDocument;
  const video = doc && doc.querySelector('video');
  if (!video) return {state: 'pending'};
  const rate = video.playbackRate;
  if (Math.abs(rate - wanted) < 0.01) return {state: 'matched', rate};
  if (action === 'check') return {state: 'different', rate};
  const player = video.closest('.video-js, [data-video-player]') || doc;
  const control = player.querySelector('.vjs-playback-rate, [data-control="playback-rate"]');
  const win = doc.defaultView;
  const disabled = '[disabled], [aria-disabled="true"], .vjs-disabled, [inert]';
  if (!control) return {state: 'pending', rate};
  if (control.closest(disabled)) return {state: 'unavailable', rate};

  function through(frame, point) {
    const rect = frame.getBoundingClientRect();
    const x = rect.left + (point.x + frame.clientLeft) * rect.width / frame.offsetWidth;
    const y = rect.top + (point.y + frame.clientTop) * rect.height / frame.offsetHeight;
    return frame.ownerDocument.elementFromPoint(x, y) === frame ? {x, y} : null;
  }

  function pointerAt(node) {
    const rect = node.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
    if (!node.contains(doc.elementFromPoint(x, y))) return null;
    const middle = through(inner, {x, y});
    return middle && through(outer, middle);
  }

  function visible(node) {
    for (let el = node; el; el = el.parentElement) {
      const style = win.getComputedStyle(el);
      if (style.display === 'none' || style.visibility !== 'visible' || Number(style.opacity) === 0)
        return false;
    }
    return true;
  }

  const options = [...control.querySelectorAll('.vjs-menu-item, [role="menuitemradio"], [role="option"]')];
  const matches = options.filter(option => {
    const label = option.querySelector('.vjs-menu-item-text');
    const text = (label?.textContent || option.getAttribute('aria-label') || option.textContent || '').trim();
    const matched = text.match(/^(\d+(?:\.\d+)?)\s*(?:×|x|倍(?:速)?)?$/i);
    return matched && Number(matched[1]) === wanted;
  }).map(option => option.querySelector('button') || option).filter(option => !option.closest(disabled));
  if (options.length && !matches.length) return {state: 'unavailable', rate};
  const option = matches.find(node => visible(node) && pointerAt(node));
  if (option) {
    option.click();
    return {state: 'clicked', rate};
  }

  // 旧版播放器点击倍速按钮会切换到下一档；移动指针打开菜单。
  const trigger = control.querySelector('button[aria-haspopup], [role="button"][aria-haspopup], .vjs-playback-rate-value');
  const hover = (trigger && pointerAt(trigger)) || pointerAt(control);
  if (hover) return {state: 'hover-control', rate, ...hover};
  const wake = pointerAt(player === doc ? video : player);
  return wake ? {state: 'hover-player', rate, ...wake} : {state: 'pending', rate};
})(__INDEX__, __RATE__, __ACTION__)
"""


def select_visible_speed(page, index, desired):
    if not isinstance(desired, (float, int)) or not math.isfinite(desired) or not 0.25 <= desired <= 4:
        return "unavailable", None

    def action(kind):
        script = (PLAYBACK_UI.replace("__INDEX__", str(int(index))).replace("__RATE__", json.dumps(desired))
                  .replace("__ACTION__", json.dumps(kind)))
        return page.eval(script, timeout=5) or {}

    result = {}
    try:
        last_point = None
        for delay in (0, 0.15, 0.25, 0.4):
            if delay:
                time.sleep(delay)
            result = action("select")
            state = result.get("state")
            if state in ("matched", "unavailable"):
                return state, result.get("rate")
            if state == "clicked":
                time.sleep(0.65)
                result = action("check")
                state = "matched" if result.get("state") == "matched" else "different"
                return state, result.get("rate")
            if state in ("hover-control", "hover-player"):
                point = result["x"], result["y"]
                if point != last_point:
                    page.send("Input.dispatchMouseEvent",
                              {"type": "mouseMoved", "x": point[0], "y": point[1]}, timeout=5)
                    last_point = point
        return "pending", result.get("rate")
    except (OSError, RuntimeError, ValueError):
        # A received click must not be repeated if the follow-up read failed.
        return ("different" if result.get("state") == "clicked" else "pending"), None


class PlaybackPreference:
    def __init__(self, index):
        self.index = index
        self.path = os.environ.get("CXHELPER_PLAYBACK_CONTROL")
        self.source = None
        self.last_preference = None
        self.previous_rate = None
        self.retry_pending = False

    def apply(self, page, state, log):
        if not self.path or not state.get("rs"):
            return
        source = state.get("source")
        if self.source != source:
            self.source = source
            self.last_preference = None
            self.previous_rate = None
            self.retry_pending = False
        wanted = read_object(self.path).get("preferDoubleSpeed") is True
        changed = self.last_preference is not wanted
        self.last_preference = wanted
        speed = state.get("rate")
        if wanted:
            if self.previous_rate is not None and isinstance(speed, (int, float)) and speed != 2:
                self.previous_rate = None
                log(f"播放器已改为 {speed:g}×")
            if not changed and not self.retry_pending:
                return
            self.retry_pending = False
            if speed == 2:
                return
            result, actual = select_visible_speed(page, self.index, 2)
            if result == "matched":
                self.previous_rate = speed
                log("已切换播放器到 2×")
            elif result == "pending" and changed:
                self.retry_pending = True
            else:
                detail = {
                    "unavailable": "播放器菜单没有可用的 2×",
                    "pending": "播放器的 2× 选项暂不可操作",
                    "different": "未能确认 2× 已生效",
                }[result]
                log(f"{detail}，当前为 {actual:g}×" if actual is not None else detail)
            return
        if changed:
            self.retry_pending = False
            previous, self.previous_rate = self.previous_rate, None
            if previous is not None and speed == 2:
                result, _ = select_visible_speed(page, self.index, previous)
                if result == "matched":
                    log(f"已恢复到 {previous:g}×")
                else:
                    log("播放器当前无法恢复先前速度")
