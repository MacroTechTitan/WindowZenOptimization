// Harness stub: render a real app page with live read-only data; every
// non-GET request is answered in the page and never reaches the backend.
// Reports the page's visible button/card inventory to /result after load.
(function () {
    const nativeFetch = window.fetch.bind(window);
    window.fetch = (url, opts) => {
        const method = ((opts && opts.method) || 'GET').toUpperCase();
        if (method !== 'GET') return Promise.resolve(new Response('{"status":"ok"}',
            { headers: { 'content-type': 'application/json' } }));
        return nativeFetch(url, opts);
    };
    window.confirm = () => false;
    document.addEventListener('DOMContentLoaded', () => setTimeout(() => {
        const page = document.querySelector('.page.active');
        const btns = page ? [...page.querySelectorAll('button')].filter(b => b.offsetParent) : [];
        const styled = btns.filter(b => b.classList.contains('btn'));
        nativeFetch('/result', { method: 'POST', body: JSON.stringify({
            page: page && page.id, buttons: btns.length, btnClass: styled.length,
            unstyled: btns.filter(b => !b.classList.contains('btn')).map(b => b.className + ':' + b.textContent.trim().slice(0, 30)),
            inlineStyledBtns: styled.filter(b => b.getAttribute('style')).length,
            viewport: innerWidth, scrollWidth: document.documentElement.scrollWidth,
            // Outermost elements wider than the viewport (horizontal scroll culprits).
            overflow: [...document.querySelectorAll('body *')].filter(e => e.offsetParent
                && e.getBoundingClientRect().right > innerWidth + 1
                && !(e.parentElement && e.parentElement.getBoundingClientRect().right > innerWidth + 1))
                .slice(0, 8).map(e => `${e.tagName.toLowerCase()}#${e.id}.${[...e.classList].join('.')} w=${Math.round(e.getBoundingClientRect().width)}`) }) });
    }, 3000));
})();
