
export default function install({setTriggerValue}) {
  const fit=()=>{
    const root=document.querySelector('.st-key-rm-pdf-workspace');
    if(!root) return;
    const frame=root.querySelector('iframe[data-testid=stCustomComponentV1]');
    if(!frame || frame.dataset.rmFit) return;
    frame.dataset.rmFit='1';
    const resize=()=>{
      const doc=frame.contentDocument;
      if(!doc?.body || doc.getElementById('rm-fit')) return;
      const style=doc.createElement('style');
      style.id='rm-fit';
      style.textContent = `
        #pdfContainer,.scrolling-container{height:100vh!important;overscroll-behavior:contain}
        .rm-highlight {
          position:absolute; pointer-events:none; z-index:10;
          background:rgba(255,224,63,.52); mix-blend-mode:multiply;
          border-radius:2px;
        }
        .rm-underline-layer { position:absolute; inset:0; pointer-events:none; z-index:11; }
        .rm-underline {
          position:absolute; pointer-events:auto; height:7px; padding:0; border:0;
          background:transparent; cursor:pointer; transform:translateY(-2px);
        }
        .rm-underline::after {
          content:""; display:block; position:absolute; left:0; right:0; top:0;
          border-bottom:2px solid #335cd1; pointer-events:none;
        }
        .rm-underline:hover::after, .rm-underline:focus-visible::after,
        .rm-underline[aria-pressed=true]::after { border-color:#174091; border-width:3px; }

      `;
      doc.head.append(style);
      // The viewer recentres on the annotation every time its width changes.
      // Preserve the reader's page and fractional offset across those redraws.
      let anchor, restoring=false, timer;
      const remember=()=>{
        const scroller=doc.querySelector('.scrolling-container');
        if(!scroller || restoring) return;
        const pages=Array.from(doc.querySelectorAll('#pdfViewer .page'));
        const index=pages.findIndex(p=>p.offsetTop+p.offsetHeight>scroller.scrollTop);
        const page=pages[index];
        if(page && page.offsetHeight) anchor=[index,(scroller.scrollTop-page.offsetTop)/page.offsetHeight];
      };
      const restore=()=>{
        const scroller=doc.querySelector('.scrolling-container');
        const page=doc.querySelectorAll('#pdfViewer .page')[anchor[0]];
        if(scroller && page) {
          const target=page.offsetTop+anchor[1]*page.offsetHeight;
          if(Math.abs(scroller.scrollTop-target)>1) scroller.scrollTop=target;
        }
      };
      const release=()=>{restoring=false;clearTimeout(timer)};
      doc.addEventListener('scroll',()=>{if(restoring) restore();else remember()},true);
      for(const name of ['wheel','pointerdown','touchstart','keydown']) doc.addEventListener(name,release,true);
      let appliedTarget = "";
      let rawTarget, target;
      let desiredUnderlines = new Map();
      const shownUnderlines = new Map();
      let wantedAnnotation;
      let wantedExcerpt = false;
      let guideTarget;
      const focusAnnotation = () => {
        // One scroll on a guide transition. Do not reposition the user's ordinary reading.
        const guide = root.querySelector('[data-rm-guide-scroll]')?.dataset.rmGuideScroll;
        if (guide !== guideTarget) {
          guideTarget = guide;
          if (guide === 'excerpt') wantedExcerpt = true;
          if (guide === 'writing') {
            const rail = root.querySelector('.st-key-rm-reader-review');
            if (rail) rail.scrollTop = 0;
          }
        }
        const card = root.querySelector('[data-rm-active-annotation]');
        const active = card?.dataset.rmActiveAnnotation;
        for (const button of doc.querySelectorAll('.rm-underline')) {
          const pressed = String(button.dataset.annotation === active);
          if (button.getAttribute('aria-pressed') !== pressed) button.setAttribute('aria-pressed', pressed);
        }
        if (wantedExcerpt && !active) {
          const form = root.querySelector('[data-rm-excerpt-form]');
          if (form) {
            wantedExcerpt = false;
            form.closest('[data-testid=stElementContainer]')?.nextElementSibling
              ?.scrollIntoView({block:'nearest'});
          }
        }
        if (wantedAnnotation && active === wantedAnnotation) {
          wantedAnnotation = undefined;
          card.closest('[data-testid=stVerticalBlockBorderWrapper], [data-testid=stVerticalBlock]')
            ?.scrollIntoView({block:'nearest'});
        }
      };
      const syncUnderlines = () => {
        for (const [number, shown] of shownUnderlines) {
          if (!desiredUnderlines.has(number) || !shown.layer.isConnected) {
            shown.layer.remove();
            shownUnderlines.delete(number);
          }
        }
        for (const [number, {marks, signature}] of desiredUnderlines) {
          const page = doc.getElementById(`canvas_page_${number}`)?.closest('.page');
          const shown = shownUnderlines.get(number);
          if (shown && shown.layer.parentElement === page && shown.signature === signature) continue;
          shown?.layer.remove();
          shownUnderlines.delete(number);
          if (!page) continue;
          const layer = doc.createElement('div');
          layer.className = 'rm-underline-layer';
          for (const {id, rect:[x, y, width, height]} of marks) {
            const line = doc.createElement('button');
            line.className = 'rm-underline';
            line.type = 'button';
            line.title = '查看对应批注';
            line.setAttribute('aria-label', '查看对应批注');
            line.dataset.annotation = id;
            line.addEventListener('click', event => {
              event.preventDefault();
              const selection = doc.getSelection();
              if (event.detail && selection?.rangeCount && !selection.isCollapsed) selection.removeAllRanges();
              wantedExcerpt = false;
              wantedAnnotation = id;
              const toggle = root.querySelector('#rm-hide-review');
              if (toggle?.checked) toggle.click();
              keepPosition();
              focusAnnotation();
              setTriggerValue('annotation', id);
            });
            Object.assign(line.style, {
              left: `${x * 100}%`, top: `${Math.min(1, y + height) * 100}%`,
              width: `${width * 100}%`
            });
            layer.appendChild(line);
          }
          page.appendChild(layer);
          shownUnderlines.set(number, {layer, signature});
        }
      };
      const locate = () => {
        const raw = root.querySelector('[data-rm-pdf-target]')?.dataset.rmPdfTarget;
        if (raw !== rawTarget) {
          rawTarget = raw;
          target = raw && JSON.parse(raw);
          const byPage = new Map();
          for (const {id, page, marks} of target?.underlines ?? []) {
            if (typeof id !== 'string' || !Number.isInteger(page) || page < 1 || !Array.isArray(marks)) continue;
            const valid = marks.filter(rect => Array.isArray(rect) && rect.length === 4 &&
              rect.every(Number.isFinite) && rect[2] > 0 && rect[3] > 0);
            if (!valid.length) continue;
            if (!byPage.has(page)) byPage.set(page, []);
            byPage.get(page).push(...valid.map(rect => ({id, rect})));
          }
          desiredUnderlines = new Map(Array.from(byPage, ([page, marks]) =>
            [page, {marks, signature: JSON.stringify(marks)}]));
        }
        syncUnderlines();
        focusAnnotation();
        if (!target) return;
        const token = JSON.stringify(target.id);
        const page = doc.getElementById(`canvas_page_${target.page}`)?.closest('.page');
        if (!page) return;
        const changed = token !== appliedTarget;
        const existing = page.querySelector('.rm-highlight');
        if (!changed && (existing || !target.marks.length)) return;
        doc.querySelectorAll('.rm-highlight').forEach(mark => mark.remove());
        const fragment = doc.createDocumentFragment();
        for (const [x, y, width, height] of target.marks) {
          const mark = doc.createElement('div');
          mark.className = 'rm-highlight';
          Object.assign(mark.style, {
            left: `${x * 100}%`, top: `${y * 100}%`,
            width: `${width * 100}%`, height: `${height * 100}%`
          });
          fragment.appendChild(mark);
        }
        page.appendChild(fragment);
        if (changed) {
          release();
          appliedTarget = token;
          const scroller = doc.querySelector('.scrolling-container');
          if (scroller) {
            const mark = page.querySelector('.rm-highlight');
            const position = mark
              ? page.offsetTop + mark.offsetTop - scroller.clientHeight * .35
              : page.offsetTop;
            scroller.scrollTop = Math.max(0, position);
            remember();
          }
        }
      };
      const targetObserver = new MutationObserver(locate);
      targetObserver.observe(root, {childList:true, subtree:true, attributes:true,
                                    attributeFilter:['data-rm-pdf-target']});
      locate();
      const isReader = () => Boolean(root.querySelector(".st-key-rm-reader-toolbar"));
      const plainClick = event => {
        if (!isReader() || !target?.id?.[0] || event.target.closest?.('.rm-underline, a, button')) return;
        const selected = doc.getSelection();
        if (selected?.rangeCount && !selected.isCollapsed) return;
        if (!root.querySelector('[data-rm-active-annotation]')) return;
        wantedAnnotation = undefined;
        wantedExcerpt = false;
        keepPosition();
        const rail = root.querySelector('.st-key-rm-reader-review');
        if (rail) rail.scrollTop = 0;
        setTriggerValue('reader_action', {type:'clear', paper:target.id[0]});
      };
      const capture = () => {
        if (!isReader() || !target?.id?.[0]) return;
        const selection = doc.getSelection();
        if (!selection?.rangeCount || selection.isCollapsed) return;
        const range = selection.getRangeAt(0);
        const pageOf = node => (node.nodeType === 1 ? node : node.parentElement)?.closest('.page');
        const page = pageOf(range.startContainer);
        const text = selection.toString().trim();
        if (!page || !text || text.length > 4000) return;
        const index = Array.from(doc.querySelectorAll('#pdfViewer .page')).indexOf(page);
        if (index < 0) return;
        const toggle = root.querySelector('#rm-hide-review');
        if (toggle?.checked) toggle.click();
        if (page !== pageOf(range.endContainer)) {
          const number = root.querySelector('input[aria-label="摘录所在页"]');
          number?.setCustomValidity('跨页内容请分开摘录');
          number?.reportValidity();
          number?.setCustomValidity('');
          return;
        }
        wantedAnnotation = undefined;
        wantedExcerpt = true;
        keepPosition();
        setTriggerValue('reader_action', {type:'selection', paper:target.id[0], page:index+1, text});
      };
      doc.addEventListener('click', plainClick);
      doc.addEventListener('mouseup', event => {
        if (event.button === 0) requestAnimationFrame(capture);
      });
      doc.addEventListener('keyup', event => { if (event.shiftKey) capture(); });
      doc.addEventListener('touchend', () => setTimeout(capture, 100));
      // A panel change can rerender the same component without changing its width.
      // A different source creates a fresh iframe and follows its own citation.
      const keepPosition=()=>{
        if(!anchor) return;
        restoring=true;
        clearTimeout(timer);
        timer=setTimeout(()=>{if(restoring) restore();release()},1600);
      };
      const switchPanel=event=>{
        if(event.target.closest('[data-testid=stButtonGroup], [data-testid=stFormSubmitButton]')) keepPosition();
      };
      root.addEventListener('click',switchPanel,true);
      let width=frame.clientWidth;
      const observer=new ResizeObserver(()=>{
        if(width===frame.clientWidth || !frame.isConnected) return;
        width=frame.clientWidth;
        keepPosition();
      });
      observer.observe(frame);
      const pageObserver = new MutationObserver(() => {
        locate();
        if (restoring) restore();
      });
      pageObserver.observe(doc.body,{childList:true,subtree:true});
      frame.contentWindow.addEventListener('pagehide',()=>{
        observer.disconnect();
        targetObserver.disconnect();
        pageObserver.disconnect();
        root.removeEventListener('click',switchPanel,true);
        release();
      },{once:true});
    };
    frame.addEventListener('load',resize);
    let attempts=0;
    const retry=()=>{
      if(!frame.isConnected || ++attempts>100) return;
      if(frame.contentDocument?.querySelector('#pdfContainer')){
        resize();
        return;
      }
      requestAnimationFrame(retry);
    };
    requestAnimationFrame(retry);
    resize();
  };
  const changes=new MutationObserver(fit);
  changes.observe(document.body,{childList:true,subtree:true});
  fit();
  return () => changes.disconnect();
}
