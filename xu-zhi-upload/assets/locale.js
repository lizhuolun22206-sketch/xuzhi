(() => {
  'use strict';

  const storageKey = 'xuzhi.language';
  const pageUrl = new URL(location.href);
  const requested = pageUrl.searchParams.get('lang');
  const languages = new Set(['en', 'zh']);
  let language = languages.has(requested) ? requested : 'zh';
  try {
    if (languages.has(requested)) localStorage.setItem(storageKey, requested);
    else if (localStorage.getItem(storageKey) === 'en') language = 'en';
  } catch { /* The language parameter still works when storage is disabled. */ }

  document.documentElement.lang = language === 'en' ? 'en' : 'zh-CN';
  const { exact = {}, templates = {} } = window.uiEnglish ?? {};
  const han = /\p{Script=Han}/u;
  const attrs = ['aria-label', 'aria-description', 'alt', 'title', 'placeholder', 'label'];
  // Preserve user-entered values and content rendered from records or documents.
  const sourceContent = 'script, style, template, code, pre, [translate="no"], .qa-rich, .parsed-table, .qa-source-media, .filename strong, #signedInUser, .document-library-folder strong, #librarySelect option:not([value="*"]):not([value="default"]), [data-user-content]';
  const normalize = value => value.replace(/\s+/gu, ' ').trim();
  const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = /\{(\d+)\}/g;

  const patterns = language === 'en' ? Object.entries(templates).map(([original, result]) => {
    const pieces = original.split(parts);
    const indexes = pieces.filter((_, index) => index % 2);
    const expression = pieces.map((piece, index) => index % 2 ? '(.+?)' : escape(piece)).join('');
    return { match: new RegExp(`^${expression}$`, 'u'), indexes, result };
  }) : [];

  function translate(value) {
    if (language !== 'en' || typeof value !== 'string' || !han.test(value) || value.length > 500) return value;
    const key = normalize(value);
    if (Object.hasOwn(exact, key)) return exact[key];
    for (const { match, indexes, result } of patterns) {
      const captures = key.match(match);
      if (!captures) continue;
      return result.replace(parts, (_, number) => {
        const term = captures[indexes.indexOf(number) + 1];
        return Object.hasOwn(exact, term) ? exact[term] : term ?? '';
      });
    }
    return value;
  }

  window.uiLocale = { language, text: translate };

  function localizeAttribute(element, attribute) {
    if (element.closest(sourceContent)) return;
    const original = element.getAttribute(attribute);
    const localized = translate(original);
    if (localized !== original) element.setAttribute(attribute, localized);
  }

  function localizeText(node) {
    const parent = node.parentElement;
    if (!parent || parent.closest(sourceContent) || parent.tagName === 'TEXTAREA') return;
    const original = node.nodeValue;
    const localized = translate(original);
    if (localized === original) return;
    // An option without a value uses its text as the submitted value.
    if (parent.tagName === 'OPTION' && !parent.hasAttribute('value')) parent.value = parent.value;
    node.nodeValue = original.match(/^\s*/u)[0] + localized + original.match(/\s*$/u)[0];
  }

  function localizeTree(root) {
    if (root.nodeType === Node.TEXT_NODE) { localizeText(root); return; }
    if (root.nodeType !== Node.ELEMENT_NODE || root.closest(sourceContent)) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        return node.nodeType === Node.ELEMENT_NODE && node.matches(sourceContent)
          ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      },
    });
    let node = root;
    do {
      if (node.nodeType === Node.TEXT_NODE) localizeText(node);
      else for (const attribute of attrs) if (node.hasAttribute(attribute)) localizeAttribute(node, attribute);
    } while ((node = walker.nextNode()));
  }

  document.addEventListener('DOMContentLoaded', () => {
    for (const link of document.querySelectorAll('[data-language-link]')) {
      const other = language === 'en' ? 'zh' : 'en';
      const updateHref = () => {
        const url = new URL(location.href);
        url.searchParams.set('lang', other);
        link.href = url;
      };
      link.textContent = other === 'en' ? 'English' : '中文';
      link.lang = other === 'en' ? 'en' : 'zh-CN';
      link.hreflang = link.lang;
      link.addEventListener('focus', updateHref);
      link.addEventListener('pointerdown', updateHref);
      link.addEventListener('click', updateHref);
      updateHref();
    }
    if (language !== 'en') return;

    localizeTree(document.body);
    const title = document.querySelector('title');
    if (title) localizeTree(title);
    const observer = new MutationObserver(records => {
      for (const record of records) {
        if (record.type === 'attributes') localizeAttribute(record.target, record.attributeName);
        if (record.type === 'characterData' && record.target.isConnected) localizeText(record.target);
        if (record.type === 'childList') for (const node of record.addedNodes) if (node.isConnected) localizeTree(node);
      }
    });
    observer.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: attrs });
    if (title) observer.observe(title, { subtree: true, childList: true, characterData: true });
  }, { once: true });
})();
