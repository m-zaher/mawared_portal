/* مكوّن القوائم المنسدلة الموحّد: تحويل select.select إلى قائمة قابلة للفلتر.
   - select عادي: زر يعرض القيمة المختارة + لوحة بخانة بحث وخيارات.
   - select[multiple]: نفس اللوحة مع checkboxes، والقيم المختارة تظهر chips داخل الزر.
   يبقى الـ select الأصلي في DOM ويُزامَن تلقائيًا (hidden) ليعمل الإرسال العادي.
   يدعم لوحة المفاتيح كاملًا: أسهم للتنقل، Enter للاختيار، Escape للإغلاق،
   وكتابة أحرف على الزر لفتح القائمة والفلترة فورًا.
   يُتخطّى selects داخل .dt-filters وجداول البيانات وأي select عليه data-native. */
(function () {
  'use strict';

  var doc = document;
  var uidSeq = 0;

  function el(tag, className, text) {
    var node = doc.createElement(tag);
    if (className) { node.className = className; }
    if (text != null) { node.textContent = text; }
    return node;
  }

  function svgIcon(path) {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = doc.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    var p = doc.createElementNS(ns, 'path');
    p.setAttribute('d', path);
    svg.appendChild(p);
    return svg;
  }

  var ICON_SEARCH = 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm10 2-4.35-4.35';
  var ICON_CHEVRON = 'm6 9 6 6 6-6';
  var ICON_CHECK = 'M20 6 9 17l-5-5';
  var ICON_X = 'M18 6 6 18M6 6l12 12';

  var openWidget = null;
  var openedAt = 0;

  function closeAll(except) {
    if (openWidget && openWidget !== except) { openWidget.close(); }
  }

  function enhance(select) {
    if (!select || select.dataset.ssDone) { return; }
    if (select.hasAttribute('data-native')) { return; }
    if (select.closest('.dt-filters')) { return; }
    if (select.closest('table')) { return; }
    if (!select.classList.contains('select')) { return; }
    select.dataset.ssDone = '1';

    var uid = 'ss' + (++uidSeq);
    var multiple = !!select.multiple;
    var required = select.required;
    if (required) { select.required = false; }
    select.classList.add('ss-native');
    select.setAttribute('aria-hidden', 'true');
    select.tabIndex = -1;

    /* ---------- بناء الواجهة ---------- */
    var wrap = el('div', 'ms' + (multiple ? ' ms-multi' : ' ms-single'));
    var box = el('button', 'ms-box');
    box.type = 'button';
    box.setAttribute('aria-haspopup', 'listbox');
    box.setAttribute('aria-expanded', 'false');

    var tickets = el('span', 'ms-tickets');
    var chev = el('span', 'ms-chev');
    chev.appendChild(svgIcon(ICON_CHEVRON));
    box.appendChild(tickets);
    box.appendChild(chev);

    var pop = el('div', 'ms-pop');
    pop.hidden = true;
    pop.setAttribute('role', 'listbox');

    var searchWrap = el('div', 'ms-search');
    searchWrap.appendChild(svgIcon(ICON_SEARCH));
    var searchInput = el('input');
    searchInput.type = 'text';
    searchInput.placeholder = 'بحث أو اكتب للانتقال...';
    searchInput.setAttribute('aria-label', 'بحث في الخيارات');
    searchInput.setAttribute('role', 'combobox');
    searchInput.setAttribute('aria-expanded', 'false');
    searchInput.autocomplete = 'off';
    searchWrap.appendChild(searchInput);
    var searchClear = el('button', 'ms-search-x');
    searchClear.type = 'button';
    searchClear.title = 'مسح البحث';
    searchClear.setAttribute('aria-label', 'مسح البحث');
    searchClear.appendChild(svgIcon(ICON_X));
    searchClear.hidden = true;
    searchWrap.appendChild(searchClear);

    var list = el('div', 'ms-list');

    pop.appendChild(searchWrap);
    var countLabel = null;
    var clearBtn = null;
    if (multiple) {
      var bar = el('div', 'ms-bar');
      countLabel = el('span', 'ms-count');
      clearBtn = el('button', 'ms-clear', 'مسح الكل');
      clearBtn.type = 'button';
      bar.appendChild(countLabel);
      bar.appendChild(clearBtn);
      pop.appendChild(bar);
    }
    pop.appendChild(list);

    wrap.appendChild(box);
    wrap.appendChild(pop);
    select.parentNode.insertBefore(wrap, select.nextSibling);

    var options = [];   // {value,label,selected,disabled}
    var rows = [];      // الصفوف الظاهرة حاليًا [{option,row}]
    var cur = -1;       // مؤشر السطر النشط (keyboard/hover)

    function readOptions() {
      options = [];
      Array.prototype.forEach.call(select.options, function (option) {
        if (option.hidden) { return; }
        options.push({
          value: option.value,
          label: option.textContent.trim(),
          hint: option.dataset.hint || '',
          selected: option.selected,
          disabled: option.disabled,
        });
      });
    }

    function placeholderText() {
      var first = select.options[0];
      if (first && first.value === '' && !multiple) { return first.textContent.trim(); }
      return '— اختر —';
    }

    function renderTickets() {
      tickets.innerHTML = '';
      var selected = options.filter(function (o) { return o.selected; });
      if (!selected.length) {
        tickets.appendChild(el('span', 'ms-ph', placeholderText()));
        return;
      }
      if (!multiple) {
        tickets.appendChild(el('span', 'ms-sel', selected[0].label));
        return;
      }
      selected.forEach(function (o) {
        var ticket = el('span', 'ms-ticket');
        var txt = el('span', 'ms-ticket-txt', o.label);
        var x = el('button', 'ms-ticket-x');
        x.type = 'button';
        x.disabled = select.disabled;
        x.title = 'إزالة';
        x.setAttribute('aria-label', 'إزالة ' + o.label);
        x.appendChild(svgIcon(ICON_X));
        x.addEventListener('click', function (event) {
          event.stopPropagation();
          setOption(o.value, false);
        });
        ticket.appendChild(txt);
        ticket.appendChild(x);
        tickets.appendChild(ticket);
      });
      tickets.appendChild(el('span', 'h-chip-count', String(selected.length)));
    }

    function renderBar() {
      if (!multiple) { return; }
      var count = options.filter(function (o) { return o.selected; }).length;
      countLabel.textContent = count ? count + ' محدد' : 'لا تحديد';
    }

    function setCur(index) {
      if (!rows.length) { cur = -1; return; }
      cur = (index + rows.length) % rows.length;
      rows.forEach(function (item, i) {
        item.row.classList.toggle('cur', i === cur);
      });
      var active = rows[cur].row;
      searchInput.setAttribute('aria-activedescendant', active.id);
      active.scrollIntoView({ block: 'nearest' });
    }

    function activateRow(item) {
      var o = item.option;
      if (o.disabled) { return; }
      if (multiple) {
        setOption(o.value, !o.selected);
      } else {
        setValue(o.value);
        close();
        box.focus();
      }
    }

    function renderList() {
      list.innerHTML = '';
      rows = [];
      var query = (searchInput.value || '').trim().toLowerCase();
      searchClear.hidden = !query;
      options.forEach(function (o) {
        if (query && o.label.toLowerCase().indexOf(query) === -1) { return; }
        var row = el('button', 'ms-opt' + (o.selected ? ' on' : ''));
        row.type = 'button';
        row.id = uid + '-o' + rows.length;
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', o.selected ? 'true' : 'false');
        if (o.disabled) { row.disabled = true; }
        var check = el('span', 'ms-check');
        check.appendChild(svgIcon(ICON_CHECK));
        row.appendChild(check);
        var lbl = el('span', 'ms-lbl', o.label);
        if (o.hint) { lbl.appendChild(el('small', '', o.hint)); }
        row.appendChild(lbl);
        var item = { option: o, row: row };
        row.addEventListener('click', function () { activateRow(item); });
        row.addEventListener('mouseenter', function () {
          var index = rows.indexOf(item);
          if (index !== -1 && index !== cur) { setCur(index); }
        });
        list.appendChild(row);
        rows.push(item);
      });
      if (!rows.length) {
        list.appendChild(el('div', 'ms-empty', 'لا توجد نتائج مطابقة'));
        cur = -1;
        searchInput.removeAttribute('aria-activedescendant');
      } else {
        setCur(cur >= 0 && cur < rows.length ? cur : 0);
      }
      renderBar();
    }

    function setOption(value, selected) {
      if (select.disabled) { return; }
      var option = null;
      Array.prototype.forEach.call(select.options, function (opt) {
        if (opt.value === value) { option = opt; }
      });
      if (!option) { return; }
      option.selected = selected;
      readOptions();
      renderTickets();
      renderList();
      syncNative();
    }

    function setValue(value) {
      select.value = value;
      readOptions();
      renderTickets();
      syncNative();
    }

    function syncNative() {
      var byValue = {};
      options.forEach(function (o) { byValue[o.value] = o.selected; });
      Array.prototype.forEach.call(select.options, function (opt) {
        if (opt.value in byValue) { opt.selected = byValue[opt.value]; }
      });
      select.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function syncFromNative() {
      readOptions();
      renderTickets();
      if (!pop.hidden) { renderList(); }
    }

    /* ---------- الفتح/الإغلاق والتموضع ---------- */
    function place() {
      var rect = box.getBoundingClientRect();
      var width = Math.max(rect.width, 220);
      var maxHeight = Math.min(320, window.innerHeight - 16);
      pop.style.width = width + 'px';
      pop.style.maxHeight = maxHeight + 'px';
      var below = window.innerHeight - rect.bottom - 8;
      var up = below < 240 && rect.top > below;
      pop.classList.toggle('up', up);
      pop.style.left = Math.min(rect.left, window.innerWidth - width - 8) + 'px';
      if (up) {
        pop.style.top = 'auto';
        pop.style.bottom = (window.innerHeight - rect.top + 6) + 'px';
      } else {
        pop.style.bottom = 'auto';
        pop.style.top = (rect.bottom + 6) + 'px';
      }
    }

    function open() {
      if (select.disabled || !pop.hidden) { return; }
      closeAll(wrap);
      readOptions();
      renderTickets();
      searchInput.value = '';
      pop.hidden = false;
      wrap.classList.add('open');
      box.setAttribute('aria-expanded', 'true');
      searchInput.setAttribute('aria-expanded', 'true');
      place();
      renderList();
      var selectedRow = list.querySelector('.ms-opt.on');
      if (selectedRow && !searchInput.value) {
        var idx = rows.findIndex(function (item) { return item.row === selectedRow; });
        if (idx !== -1) { setCur(idx); }
      }
      searchInput.focus();
      openWidget = wrap;
      openedAt = Date.now();
    }

    function close() {
      if (pop.hidden) { return; }
      pop.hidden = true;
      wrap.classList.remove('open');
      box.setAttribute('aria-expanded', 'false');
      searchInput.setAttribute('aria-expanded', 'false');
      if (openWidget === wrap) { openWidget = null; }
    }

    wrap.close = close;
    wrap.open = open;

    box.addEventListener('click', function () {
      if (pop.hidden) { open(); } else { close(); }
    });

    searchInput.addEventListener('input', function () {
      cur = -1;
      renderList();
    });
    searchClear.addEventListener('click', function () {
      searchInput.value = '';
      cur = -1;
      renderList();
      searchInput.focus();
    });
    if (clearBtn) {
      clearBtn.addEventListener('click', function () {
        options.forEach(function (o) { o.selected = false; });
        Array.prototype.forEach.call(select.options, function (opt) { opt.selected = false; });
        readOptions();
        renderTickets();
        renderList();
        syncNative();
      });
    }

    /* ---------- لوحة المفاتيح ---------- */
    function onSearchKeydown(event) {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        if (rows.length) { setCur(cur + 1); }
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        if (rows.length) { setCur(cur - 1); }
      } else if (event.key === 'Enter') {
        event.preventDefault();
        if (cur >= 0 && rows[cur]) { activateRow(rows[cur]); }
      } else if (event.key === 'Escape') {
        event.preventDefault();
        close();
        box.focus();
      } else if (event.key === 'Tab') {
        close();
      }
    }
    searchInput.addEventListener('keydown', onSearchKeydown);

    box.addEventListener('keydown', function (event) {
      if (event.key === 'ArrowDown' || event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        open();
      } else if (event.key === 'Escape' && !pop.hidden) {
        event.preventDefault();
        close();
      } else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        // كتابة سريعة: فتح القائمة والبدء بالفلترة بالحرف المكتوب
        open();
        searchInput.value = event.key;
        renderList();
      }
    });

    /* ---------- مزامنة مع الـ select الأصلي ---------- */
    var rebuildTimer = null;
    var observer = new MutationObserver(function () {
      clearTimeout(rebuildTimer);
      rebuildTimer = setTimeout(function () {
        if (!pop.hidden) { readOptions(); renderList(); }
        else { syncFromNative(); }
      }, 30);
    });
    observer.observe(select, {
      childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ['selected', 'disabled'],
    });
    select.addEventListener('change', syncFromNative);

    /* ---------- تعطيل/تفعيل ---------- */
    function syncDisabled() {
      box.disabled = select.disabled;
      if (select.disabled) { close(); }
      tickets.querySelectorAll('button').forEach(function (button) {
        button.disabled = select.disabled;
      });
    }
    syncDisabled();
    new MutationObserver(syncDisabled).observe(select, { attributes: true, attributeFilter: ['disabled'] });

    /* ---------- تحقق required ---------- */
    if (required && select.form) {
      select.form.addEventListener('submit', function (event) {
        if (select.disabled) { return; }
        var hasValue = multiple
          ? options.some(function (o) { return o.selected; })
          : select.value !== '';
        if (!hasValue) {
          event.preventDefault();
          box.classList.add('err');
          open();
          setTimeout(function () { box.classList.remove('err'); }, 2200);
        }
      }, true);
    }

    readOptions();
    renderTickets();
    if (multiple) { renderBar(); }
  }

  doc.addEventListener('click', function (event) {
    if (!openWidget) { return; }
    // elementFromPoint قد يكون عنصرًا أُعيد إنشاؤه داخل open() (renderTickets)
    // فيصبح disconnected — نستخدم composedPath الذي يحتفظ بالمسار الأصلي.
    var path = event.composedPath ? event.composedPath() : [];
    var inside = openWidget.contains(event.target) || path.indexOf(openWidget) !== -1;
    if (!inside) { openWidget.close(); }
  });
  doc.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && openWidget) { openWidget.close(); }
  });
  window.addEventListener('scroll', function (event) {
    if (!openWidget) { return; }
    var target = event.target;
    if (target instanceof Element && openWidget.contains(target)) { return; }
    // scrollIntoView داخل open() قد يُطلق scroll على الصفحة — نتجاهله لحظيًا بعد الفتح
    var isPageScroll = !(target instanceof Element) ||
      target === doc.documentElement || target === doc.body;
    if (isPageScroll && Date.now() - openedAt < 300) { return; }
    openWidget.close();
  }, { passive: true, capture: true });
  window.addEventListener('resize', function () {
    if (openWidget) { openWidget.close(); }
  });

  /* ربط قوائم متتابعة: select[data-filter-source] يُفلتر حسب قيمة الحقل المشار
     إليه. كل option يحمل data-category؛ يظهر فقط المطابق للتصنيف أو غير
     المصنّف، وتُلغى تحديد الخيارات المختفية. (مثل: برامج المادة حسب تصنيفها) */
  function bindCategoryFilter(select) {
    if (!select || select.dataset.catFilterDone) { return; }
    select.dataset.catFilterDone = '1';
    var source = doc.getElementById(select.dataset.filterSource);
    if (!source) { return; }
    var strict = select.hasAttribute('data-category-strict');
    function apply() {
      var cid = source.value;
      Array.prototype.forEach.call(select.options, function (opt) {
        var cat = opt.getAttribute('data-category');
        // strict: بلا تصنيف تُخفى كل البرامج المصنّفة؛ غير strict: الفراغ = عرض الكل
        var shouldHide = strict ? !!(cat && cat !== cid)
                                : !!(cid && cat && cat !== cid);
        if (opt.hidden !== shouldHide) { opt.hidden = shouldHide; }
        if (shouldHide && opt.selected) { opt.selected = false; }
      });
      select.dispatchEvent(new Event('change', { bubbles: true }));
    }
    source.addEventListener('change', apply);
    apply();
  }

  function bindFiltersIn(root) {
    if (root.nodeType !== 1 && root.nodeType !== 9) { return; }
    if (root.matches && root.matches('select[data-filter-source]')) {
      bindCategoryFilter(root);
    }
    if (root.querySelectorAll) {
      Array.prototype.forEach.call(
        root.querySelectorAll('select[data-filter-source]'), bindCategoryFilter);
    }
  }

  function init() {
    Array.prototype.forEach.call(
      doc.querySelectorAll('select.select'),
      enhance
    );
    bindFiltersIn(doc);
  }

  if (doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // يدعم selects المضافة لاحقًا (صفوف ديناميكية داخل المودالات)
  new MutationObserver(function (mutations) {
    mutations.forEach(function (mutation) {
      Array.prototype.forEach.call(mutation.addedNodes, function (node) {
        if (node.nodeType !== 1) { return; }
        if (node.matches && node.matches('select.select')) { enhance(node); }
        if (node.querySelectorAll) {
          Array.prototype.forEach.call(node.querySelectorAll('select.select'), enhance);
        }
        bindFiltersIn(node);
      });
    });
  }).observe(doc.documentElement, { childList: true, subtree: true });
}());
