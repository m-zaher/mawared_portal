(function () {
  'use strict';

  /* معالجات مفوَّضة (delegated) — تعمل أيضًا مع الجداول المحقونة لاحقًا
     داخل [data-embed]، وتدعم أكثر من جدول في الصفحة الواحدة. */

  function cardFor(element) {
    if (!element || !element.closest) { return null; }
    var card = element.closest('[data-dt-table]');
    if (card) { return card; }
    var toolbar = element.closest('.dtoolbar');
    if (!toolbar) { return null; }
    var node = toolbar.nextElementSibling;
    while (node && !node.hasAttribute('data-dt-table')) { node = node.nextElementSibling; }
    return node;
  }

  /* شريط أدوات بمدى أوسع من جدول واحد: [data-dt-scope] يخدم كل الجداول
     المحلية внутри حاويته (تبويب مثلًا) بدل جدولًا واحدًا تاليًا له. */
  function scopeToolbarOf(element) {
    return element && element.closest ? element.closest('.dtoolbar[data-dt-scope]') : null;
  }

  function scopeCards(toolbar) {
    /* المدى الأقرب: بطاقة واحدة (.ana-card) إن وُجدت، وإلا التبويب كاملًا —
       فيخدم شريط واحد كل جداول بطاقته فقط دون جداول البطاقات المجاورة. */
    var root = toolbar.closest('.ana-card') || toolbar.closest('.tab-panel') || toolbar.parentElement;
    return scopedQuery(root, '[data-dt-table][data-dt-local]');
  }

  /* الجداول المستهدفة بحدث وقع داخل عنصر ما. */
  function cardsFor(element) {
    var scope = scopeToolbarOf(element);
    if (scope) { return scopeCards(scope); }
    var card = cardFor(element);
    return card ? [card] : [];
  }

  /* تطبيق البحث على جداول العنصر: الجداول المحلية تُفلتر فورًا، وجداول
     الخادم تُحدَّث عند الطلب فقط (Enter/مسح) بنفس سلوكها السابق. */
  function applyFrom(element, includeRemote) {
    var cards = cardsFor(element);
    if (!cards.length) { return; }
    var toolbar = (element.closest && element.closest('.dtoolbar')) || toolbarOf(cards[0]);
    cards.forEach(function (card) {
      if (card.hasAttribute('data-dt-local')) { applyLocal(card, toolbar); }
      else if (includeRemote) { apply(card); }
    });
  }

  function toolbarOf(card) {
    var node = card.previousElementSibling;
    while (node && !node.classList.contains('dtoolbar')) { node = node.previousElementSibling; }
    return node || card;
  }

  function scopedQuery(root, selector) {
    return Array.prototype.slice.call(root.querySelectorAll(selector));
  }

  function headerCells(card) {
    var row = card.querySelector('thead tr');
    return row ? Array.prototype.slice.call(row.children) : [];
  }

  function ensureLocalFilters(card) {
    if (card.querySelector('[data-dt-local-filters]')) { return; }
    var head = card.querySelector('thead');
    var row = head ? head.querySelector('tr') : null;
    if (!head || !row) { return; }
    var filterRow = document.createElement('tr');
    filterRow.className = 'dt-filters';
    filterRow.setAttribute('data-dt-local-filters', '');
    filterRow.setAttribute('data-dt-panel', 'filters');
    filterRow.hidden = true;
    Array.prototype.forEach.call(row.children, function (th, index) {
      var cell = document.createElement('th');
      if (!th.textContent.trim()) {
        var dash = document.createElement('span');
        dash.className = 'dt-nofilter';
        dash.textContent = '—';
        cell.appendChild(dash);
      } else {
        var box = document.createElement('div');
        box.className = 'dt-filter';
        var input = document.createElement('input');
        input.className = 'input';
        input.type = 'text';
        input.placeholder = 'تصفية...';
        input.setAttribute('data-dt-col-filter', String(index));
        input.setAttribute('aria-label', 'تصفية ' + th.textContent.trim());
        box.appendChild(input);
        cell.appendChild(box);
      }
      filterRow.appendChild(cell);
    });
    row.parentNode.insertBefore(filterRow, row.nextElementSibling);
  }

  function ensureLocalSorting(card) {
    headerCells(card).forEach(function (th, index) {
      if (th.hasAttribute('data-dt-sort') || !th.textContent.trim()) { return; }
      th.setAttribute('data-dt-sort', String(index));
      th.setAttribute('role', 'button');
      th.setAttribute('tabindex', '0');
      th.title = 'ترتيب حسب ' + th.textContent.trim();
      var dir = document.createElement('span');
      dir.className = 'dir';
      dir.textContent = '↕';
      th.appendChild(dir);
    });
  }

  function localRows(card) {
    return scopedQuery(card, 'tbody tr').filter(function (row) {
      return !row.hasAttribute('data-dt-empty');
    });
  }

  function sortLocal(card, index) {
    var th = headerCells(card)[index];
    if (!th) { return; }
    var direction = th.getAttribute('data-dir') === 'asc' ? 'desc' : 'asc';
    headerCells(card).forEach(function (cell) {
      cell.removeAttribute('data-dir');
      var marker = cell.querySelector('.dir');
      if (marker) { marker.textContent = '↕'; }
    });
    th.setAttribute('data-dir', direction);
    var marker = th.querySelector('.dir');
    if (marker) { marker.textContent = direction === 'asc' ? '▲' : '▼'; }
    var collator = new Intl.Collator('ar', { numeric: true, sensitivity: 'base' });
    var rows = localRows(card);
    var tbody = card.querySelector('tbody');
    var empty = tbody ? tbody.querySelector('[data-dt-empty]') : null;
    rows.sort(function (a, b) {
      var av = (a.children[index] ? a.children[index].textContent : '').trim();
      var bv = (b.children[index] ? b.children[index].textContent : '').trim();
      var result = collator.compare(av, bv);
      return direction === 'asc' ? result : -result;
    });
    rows.forEach(function (row) { tbody.appendChild(row); });
    if (empty) { tbody.appendChild(empty); }
  }

  function csvEscape(value) {
    return '"' + String(value).replace(/"/g, '""') + '"';
  }

  function cardTitle(card) {
    var title = card.closest('.ana-card');
    title = title ? title.querySelector('.ana-card-head h3') : null;
    return (title ? title.textContent.trim() : '') || 'جدول';
  }

  /* أسطر CSV لجدول واحد: العناوين ثم الصفوف الظاهرة فقط (بعد البحث/الفلترة). */
  function csvLines(card) {
    var headers = headerCells(card);
    var indexes = [];
    headers.forEach(function (th, index) {
      if (th.textContent.trim()) { indexes.push(index); }
    });
    if (!indexes.length) { return []; }
    var lines = [indexes.map(function (i) {
      return csvEscape(headers[i].textContent.replace(/[↕▲▼]/g, '').trim());
    }).join(',')];
    localRows(card).forEach(function (row) {
      if (row.hidden) { return; }
      lines.push(indexes.map(function (i) {
        return csvEscape(row.children[i] ? row.children[i].textContent.trim() : '');
      }).join(','));
    });
    return lines;
  }

  /* تصدير جدول واحد أو مجموعة جداول (شريط بمدى التبويب) إلى CSV واحد. */
  function exportLocalCsv(target) {
    var cards = Array.isArray(target) ? target : [target];
    var lines = [];
    cards.forEach(function (card) {
      var section = csvLines(card);
      if (!section.length) { return; }
      if (lines.length) { lines.push(''); }
      if (cards.length > 1) { lines.push(csvEscape(cardTitle(card))); }
      lines = lines.concat(section);
    });
    if (!lines.length) { return; }
    var name = cards.length > 1 ? 'جداول التبويب' : cardTitle(cards[0]);
    var blob = new Blob(['\ufeff' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    var link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = name + '.csv';
    document.body.appendChild(link);
    link.click();
    URL.revokeObjectURL(link.href);
    link.remove();
  }

  /* فتح/إغلاق لوحة (مثل صف الفلاتر) لكل جداول التبويب في ضغطة واحدة. */
  function toggleScopePanel(toolbar, name, toggle) {
    var cards = scopeCards(toolbar);
    cards.forEach(function (card) { applyLocal(card, toolbar); });
    var panels = cards.map(function (card) {
      return card.querySelector('[data-dt-panel="' + name + '"]');
    }).filter(Boolean);
    /* لو.Panel مش جوه جدول (زي قائمة التصدير في شريط الأدوات نفسه) */
    if (!panels.length) {
      var own = toolbar.querySelector('[data-dt-panel="' + name + '"]');
      if (own) { panels = [own]; }
    }
    if (!panels.length) { return; }
    var open = panels[0].hidden;
    panels.forEach(function (panel) { panel.hidden = !open; });
    toggle.classList.toggle('on', open);
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  function applyLocal(card, toolbar) {
    /* الجداول المجمّعة (صفوف rowspan لأيام تجمع جلساتها) لا تقبل فرزًا أو فلاتر
       أعمدة — إخفاء/نقل صف واحد يكسر الخلية الممتدة، لذلك يعمل البحث على
       مستوى مجموعة اليوم كاملة. */
    var grouped = card.hasAttribute('data-dt-grouped');
    if (!grouped) {
      ensureLocalFilters(card);
      ensureLocalSorting(card);
    }
    var input = toolbar.querySelector('input[name="q"]') || card.querySelector('input[name="q"]');
    var term = input ? input.value.trim().toLowerCase() : '';
    var filters = grouped ? [] : scopedQuery(card, '[data-dt-col-filter]').map(function (box) {
      return { index: parseInt(box.getAttribute('data-dt-col-filter'), 10), value: box.value.trim().toLowerCase() };
    }).filter(function (item) { return item.value; });
    var rows = localRows(card);
    var shown = 0;
    if (grouped) {
      var groups = [], current = null;
      rows.forEach(function (row) {
        if (row.querySelector('.day-cell')) { current = []; groups.push(current); }
        if (current) { current.push(row); }
      });
      groups.forEach(function (groupRows) {
        var match = !term || groupRows.some(function (row) {
          return row.textContent.toLowerCase().indexOf(term) !== -1;
        });
        groupRows.forEach(function (row) {
          row.hidden = !match;
          if (match) { shown += 1; }
        });
      });
    } else {
      rows.forEach(function (row) {
        var match = !term || row.textContent.toLowerCase().indexOf(term) !== -1;
        if (match) {
          filters.forEach(function (item) {
            var cell = row.children[item.index];
            if (!cell || cell.textContent.toLowerCase().indexOf(item.value) === -1) { match = false; }
          });
        }
        row.hidden = !match;
        if (match) { shown += 1; }
      });
    }
    var empty = card.querySelector('[data-dt-empty]');
    if (!empty && (term || filters.length)) {
      var tbody = card.querySelector('tbody');
      if (!tbody) { return; }
      empty = document.createElement('tr');
      empty.setAttribute('data-dt-empty', '');
      var cell = document.createElement('td');
      cell.colSpan = headerCells(card).length || 1;
      cell.className = 'muted ta-center';
      cell.textContent = 'لا توجد نتائج مطابقة.';
      empty.appendChild(cell);
      tbody.appendChild(empty);
    }
    if (empty) { empty.hidden = shown > 0 || (!term && !filters.length); }
  }

  function apply(card) {
    var toolbar = toolbarOf(card);
    if (card.hasAttribute('data-dt-local')) {
      applyLocal(card, toolbar);
      return;
    }
    function q1(selector) { return toolbar.querySelector(selector) || card.querySelector(selector); }
    var params = new URLSearchParams();
    var search = q1('input[name="q"]');
    if (search && search.value.trim()) { params.set('q', search.value.trim()); }
    scopedQuery(toolbar, '[data-dt-filter]').concat(scopedQuery(card, '[data-dt-filter]'))
      .forEach(function (input) {
        if (input.value && input.value.trim()) { params.set(input.name, input.value.trim()); }
      });
    var sort = q1('input[name="sort"]');
    var dir = q1('input[name="dir"]');
    if (sort && sort.value) {
      params.set('sort', sort.value);
      params.set('dir', dir && dir.value ? dir.value : 'asc');
    }
    var size = q1('[data-dt-size]');
    if (size && size.value) { params.set('size', size.value); }
    scopedQuery(toolbar, '[data-dt-param]').concat(scopedQuery(card, '[data-dt-param]'))
      .forEach(function (input) {
        if (input.name && input.value) { params.set(input.name, input.value); }
      });
    var query = params.toString();

    var embed = card.closest('[data-embed]');
    if (embed) {
      var src = embed.getAttribute('data-src');
      var body = embed.querySelector('[data-embed-body]');
      if (!src || !body) { return; }
      var target = new URL(src, window.location.href);
      if (query) { target.search += (target.search ? '&' : '?') + query; }
      fetch(target.toString(), { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
        .then(function (r) { return r.ok ? r.text() : Promise.reject(); })
        .then(function (html) { body.innerHTML = html; })
        .catch(function () { /* نبقي الجدول الحالي عند الفشل */ });
      return;
    }
    window.location.assign(window.location.pathname + (query ? '?' + query : ''));
  }

  document.addEventListener('click', function (event) {
    // إغلاق قائمة التصدير عند الضغط خارجها
    if (!event.target.closest('.dt-export') && !event.target.closest('[data-dt-toggle]')) {
      Array.prototype.forEach.call(
        document.querySelectorAll('[data-dt-panel="export"]:not([hidden])'),
        function (panel) {
          panel.hidden = true;
          var menu = panel.closest('.dt-menu') || panel.parentElement;
          var caret = menu ? menu.querySelector('[data-dt-toggle="export"]') : null;
          if (caret) { caret.classList.remove('on'); caret.setAttribute('aria-expanded', 'false'); }
        }
      );
    }

    var toggle = event.target.closest('[data-dt-toggle]');
    if (toggle) {
      event.stopPropagation();
      var name = toggle.getAttribute('data-dt-toggle');
      var scopeBar = scopeToolbarOf(toggle);
      if (scopeBar) { toggleScopePanel(scopeBar, name, toggle); return; }
      var card = cardFor(toggle);
      if (!card) { return; }
      var toolbar = toolbarOf(card);
      var panel = toolbar.querySelector('[data-dt-panel="' + name + '"]') ||
        card.querySelector('[data-dt-panel="' + name + '"]');
      if (!panel) { return; }
      var open = panel.hidden;
      panel.hidden = !open;
      toggle.classList.toggle('on', open);
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      return;
    }

    var submit = event.target.closest('[data-dt-submit]');
    if (submit) {
      var submitCard = cardFor(submit);
      if (submitCard) { apply(submitCard); }
      return;
    }

    var clear = event.target.closest('[data-dt-clear]');
    if (clear) {
      var box = clear.closest('.search, .dt-filter');
      var input = box ? box.querySelector('input') : null;
      if (input) { input.value = ''; }
      applyFrom(clear, true);
      return;
    }

    var sortable = event.target.closest('th[data-dt-sort]');
    if (sortable) {
      var sortCard = sortable.closest('[data-dt-table]');
      if (sortCard && sortCard.hasAttribute('data-dt-local')) {
        sortLocal(sortCard, parseInt(sortable.getAttribute('data-dt-sort'), 10));
      }
      return;
    }

    var exporter = event.target.closest('[data-dt-export]');
    if (exporter) {
      var exportCards = cardsFor(exporter).filter(function (card) {
        return card.hasAttribute('data-dt-local');
      });
      if (exportCards.length) { exportLocalCsv(exportCards); }
      return;
    }
  });

  document.addEventListener('change', function (event) {
    var element = event.target;
    if (!(element instanceof Element) || !element.hasAttribute) { return; }
    if (element.hasAttribute('data-dt-size') ||
        (element.hasAttribute('data-dt-filter') && element.tagName === 'SELECT')) {
      var card = cardFor(element);
      if (card) { apply(card); }
    }
  });

  document.addEventListener('input', function (event) {
    var element = event.target;
    if (!(element instanceof Element) || !element.hasAttribute) { return; }
    var isColumnFilter = element.hasAttribute('data-dt-col-filter');
    if (element.name !== 'q' && !isColumnFilter) { return; }
    applyFrom(element);
  });

  document.addEventListener('keydown', function (event) {
    var element = event.target;
    if (!(element instanceof Element) || !element.hasAttribute) { return; }
    var sortable = element.closest('th[data-dt-sort]');
    if (sortable && (event.key === 'Enter' || event.key === ' ')) {
      var sortCard = sortable.closest('[data-dt-table]');
      if (sortCard && sortCard.hasAttribute('data-dt-local')) {
        event.preventDefault();
        sortLocal(sortCard, parseInt(sortable.getAttribute('data-dt-sort'), 10));
      }
      return;
    }
    if (event.key !== 'Enter') { return; }
    var isFilter = element.hasAttribute('data-dt-filter') || element.hasAttribute('data-dt-col-filter');
    var isSearch = element.name === 'q' && element.closest('.dtoolbar');
    if (!isFilter && !isSearch) { return; }
    if (!cardsFor(element).length) { return; }
    event.preventDefault();
    applyFrom(element, true);
  });
}());
