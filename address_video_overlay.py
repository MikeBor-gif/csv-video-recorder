"""Task 5 presentation cursor/clicks. Owns only its overlay, never the shop form."""

import asyncio
import logging

LOG = logging.getLogger(__name__)

INSTALL_OVERLAY = r"""debug => {
  const key = '__task5Presentation';
  if (window[key]) return;
  const host = document.createElement('div');
  host.id = '__task5_presentation';
  host.style.cssText = 'all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none;overflow:hidden';
  host.setAttribute('aria-hidden', 'true');
  const shadow = host.attachShadow({mode:'open'});
  shadow.innerHTML = `<style>
    * { box-sizing:border-box; pointer-events:none !important; }
    .pointer { position:absolute;left:0;top:0;display:none;width:30px;height:36px; }
    .halo { position:absolute;left:-19px;top:-19px;width:40px;height:40px;
      border-radius:50%;background:rgba(255,215,0,.35); }
    svg { position:relative;width:30px;height:36px; }
    .click { position:absolute;width:64px;height:64px;border-radius:50%;
      border:4px solid #ff6e00;background:rgba(255,200,0,.25);
      animation:click .65s ease-out forwards; }
    @keyframes click { from {transform:translate(-50%,-50%) scale(.3);opacity:1}
      to {transform:translate(-50%,-50%) scale(1);opacity:0} }
  </style><div class="pointer"><div class="halo"></div>
    <svg viewBox="0 0 30 36"><path d="M2 2 L2 27 L8.5 20.5 L13 30 L17.5 28 L13 18.5 L22.5 18.5 Z"
      fill="white" stroke="black" stroke-width="2" stroke-linejoin="round"/></svg></div>`;
  document.documentElement.appendChild(host);
  const pointer = shadow.querySelector('.pointer');
  const place = e => {
    pointer.style.display = 'block';
    pointer.style.transform = `translate(${e.clientX}px,${e.clientY}px)`;
  };
  const click = e => {
    place(e);
    const ring = document.createElement('div');
    ring.className = 'click';
    ring.style.left = e.clientX + 'px';ring.style.top = e.clientY + 'px';
    ring.addEventListener('animationend', () => ring.remove(), {once:true});
    shadow.appendChild(ring);
    if(debug) console.debug('[task5.overlay] click',e.clientX,e.clientY);
  };
  const leave = e => { if(!e.relatedTarget) pointer.style.display='none'; };
  window.addEventListener('mousemove',place,true);
  window.addEventListener('mousedown',click,true);
  window.addEventListener('mouseout',leave,true);
  window[key] = {dispose() {
    window.removeEventListener('mousemove',place,true);
    window.removeEventListener('mousedown',click,true);
    window.removeEventListener('mouseout',leave,true);
    host.remove();delete window[key];
  }};
}"""

REMOVE_OVERLAY = "() => window.__task5Presentation?.dispose()"


async def install_overlay(page):
    LOG.debug('[task5.overlay] installing presentation effects frames=%d',len(page.frames))
    for frame in page.frames:
        await frame.evaluate(INSTALL_OVERLAY, LOG.isEnabledFor(logging.DEBUG))
    LOG.info('[task5.overlay] cursor and click highlighting enabled; no technical callouts')


async def remove_overlay(page):
    LOG.debug('[task5.overlay] disposing presentation effects frames=%d',len(page.frames))
    results = await asyncio.gather(*(frame.evaluate(REMOVE_OVERLAY) for frame in page.frames),
                                   return_exceptions=True)
    failures = sum(isinstance(result,Exception) for result in results)
    if failures:
        raise RuntimeError('could not dispose presentation overlay in %d frame(s)' % failures)
    LOG.debug('[task5.overlay] presentation effects removed')
