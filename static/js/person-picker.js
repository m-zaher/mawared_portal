/* منتقي الموظف من دليل SAP — يعزز حقول الإدخال النصية التي تنتهي بـ _file_number.
   يبحث لحظيًا في /integration/sap/directory/employees/ ويملأ حقل رقم الملف
   وحقل الاسم المقترن (<prefix>_name أو name) بنفس نمط منتقي Angular.
   - عند وجود قيمة محفوظة: يعرض بطاقة الموظف مع زر مسح.
   - بدونه: يعرض حقل بحث فوري (debounce) مع نتائج وقائمة حالات.
   يُتخطّى الحقول داخل .dt-filters والجداول وحقول data-native. */
(function () {
  'use strict';

  var doc = document;
  var ENDPOINT = '/integration/sap/directory/employees/';
  var DEBOUNCE = 250;
  /* حقول رقم الملف: '<prefix>_file_number' (مثل manager_file_number) أو 'file_number' المباشر (مدربون/منسقون). */
  var FILE_INPUT_SELECTOR = 'input[name$="_file_number"], input[name="file_number"]';

  function el(tag, className, text) {
    var node = doc.createElement(tag);
    if (className) { node.className = className; }
    if (text != null) { node.textContent = text; }
    return node;
  }

  function svgIcon(path, cls) {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = doc.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    if (cls) { svg.setAttribute('class', cls); }
    var p = doc.createElementNS(ns, 'path');
    p.setAttribute('d', path);
    svg.appendChild(p);
    return svg;
  }

  var ICON_SEARCH = 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm10 2-4.35-4.35';
  var ICON_USER = 'M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2m8-10a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z';
  var ICON_X = 'M18 6 6 18M6 6l12 12';

  var openPickers = [];

  function closeAll(except) {
    openPickers.forEach(function (picker) {
      if (picker !== except && picker.hideResults) { picker.hideResults(); }
    });
  }

  /* ربط بحث فوري بمدخل ومنطقة نتائج — يعيد {hideResults, doSearch}.
     مشترك بين المنتقي المفرد (ملف واحد) والمنتقي المتعدد (رقائق). */
  function wireSearch(searchInput, results, onPick) {
    var timer = null;
    var seq = 0;

    function hideResults() { results.hidden = true; }

    function renderState(kind, text) {
      results.innerHTML = '';
      if (kind === 'loading') {
        results.appendChild(el('div', 'pp-note', text || 'جارٍ البحث في SAP...'));
      } else if (kind === 'empty') {
        results.appendChild(el('div', 'pp-note empty', text || 'لا توجد نتائج مطابقة'));
      } else if (kind === 'error') {
        results.appendChild(el('div', 'pp-note empty', text || 'تعذر الوصول إلى خدمة SAP'));
      }
      results.hidden = false;
    }

    function search(term) {
      var mySeq = ++seq;
      if (!term) { hideResults(); return; }
      renderState('loading');
      fetch(ENDPOINT + '?search=' + encodeURIComponent(term) + '&take=20', {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin',
      }).then(function (res) {
        return res.json();
      }).then(function (data) {
        if (mySeq !== seq) { return; }
        if (!data || !data.ok) {
          renderState('error', data && data.error ? data.error : '');
          return;
        }
        var people = data.people || [];
        results.innerHTML = '';
        if (!people.length) { renderState('empty'); return; }
        people.forEach(function (person) {
          var btn = el('button', 'pp-result');
          btn.type = 'button';
          var avatar = el('span', 'pp-avatar');
          avatar.appendChild(svgIcon(ICON_USER));
          var copy = el('span', 'pp-copy');
          copy.appendChild(el('b', '', person.fullName || '—'));
          var sub = [];
          if (person.fileNumber) { sub.push('ملف ' + person.fileNumber); }
          if (person.jobTitle) { sub.push(person.jobTitle); }
          if (person.orgUnitName) { sub.push(person.orgUnitName); }
          copy.appendChild(el('small', '', sub.join(' · ')));
          btn.appendChild(avatar);
          btn.appendChild(copy);
          btn.addEventListener('click', function () {
            onPick(person);
            hideResults();
          });
          results.appendChild(btn);
        });
        results.hidden = false;
      }).catch(function () {
        if (mySeq !== seq) { return; }
        renderState('error');
      });
    }

    searchInput.addEventListener('input', function () {
      clearTimeout(timer);
      var term = searchInput.value.trim();
      timer = setTimeout(function () { search(term); }, DEBOUNCE);
    });
    searchInput.addEventListener('focus', function () {
      if (searchInput.value.trim()) { search(searchInput.value.trim()); }
    });
    searchInput.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') { hideResults(); }
    });

    return { hideResults: hideResults, doSearch: search };
  }

  function findNameInput(fileInput) {
    var name = fileInput.name || '';
    if (!name) { return null; }
    var prefix = name.replace(/_file_number$/, '');
    if (prefix === name) { prefix = ''; }  // 'file_number' المباشر — الاسم في full_name
    var candidates = prefix ? [prefix + '_name', 'full_name'] : ['full_name', 'name'];
    if (prefix === 'coordinator') { candidates.push('name'); }
    var form = fileInput.form || doc;
    for (var i = 0; i < candidates.length; i++) {
      var found = form.querySelector('[name="' + candidates[i] + '"]');
      if (found) { return found; }
    }
    return null;
  }

  function enhance(fileInput) {
    if (!fileInput || fileInput.dataset.ppDone) { return; }
    if (fileInput.type !== 'text' && fileInput.type !== 'search') { return; }
    if (fileInput.hasAttribute('data-native') || fileInput.hasAttribute('data-no-picker')) { return; }
    if (fileInput.closest('.dt-filters') || fileInput.closest('table')) { return; }
    var nameInput = findNameInput(fileInput);
    if (!nameInput) {
      // لا يوجد حقل اسم في النموذج — نُنشئ حقلًا مخفيًا بالاسم المتعارف عليه
      var prefix = (fileInput.name || '').replace(/_file_number$/, '');
      if (!prefix) { return; }
      nameInput = el('input');
      nameInput.type = 'hidden';
      nameInput.name = prefix + '_name';
    }
    fileInput.dataset.ppDone = '1';

    var root = el('div', 'person-picker');
    fileInput.parentNode.insertBefore(root, fileInput);
    root.appendChild(fileInput);
    if (!nameInput.parentNode) { root.appendChild(nameInput); }
    fileInput.classList.add('pp-file');
    fileInput.removeAttribute('required');
    fileInput.tabIndex = -1;
    fileInput.setAttribute('aria-hidden', 'true');

    var searchBox = el('div', 'pp-search');
    searchBox.appendChild(svgIcon(ICON_SEARCH));
    var searchInput = el('input', 'input');
    searchInput.type = 'search';
    searchInput.placeholder = 'ابحث بالاسم أو الرقم الوظيفي في SAP...';
    searchInput.setAttribute('aria-label', 'بحث عن موظف في SAP');
    searchInput.autocomplete = 'off';
    searchBox.appendChild(searchInput);
    var results = el('div', 'pp-results');
    results.hidden = true;

    var selectedCard = null;

    function personLabel(person) {
      return (person.fullName || '') + (person.fileNumber ? ' — ' + person.fileNumber : '');
    }

    function showSelected(person) {
      if (selectedCard) { selectedCard.remove(); }
      selectedCard = el('div', 'pp-selected');
      var avatar = el('span', 'pp-avatar');
      avatar.appendChild(svgIcon(ICON_USER));
      var copy = el('span', 'pp-copy');
      copy.appendChild(el('b', '', person.fullName || person.fileNumber || 'موظف'));
      var sub = [];
      if (person.fileNumber) { sub.push('ملف: ' + person.fileNumber); }
      if (person.jobTitle) { sub.push(person.jobTitle); }
      if (person.orgUnitName) { sub.push(person.orgUnitName); }
      copy.appendChild(el('small', '', sub.join(' · ')));
      var clear = el('button', 'pp-clear');
      clear.type = 'button';
      clear.title = 'مسح الاختيار';
      clear.setAttribute('aria-label', 'مسح الموظف المختار');
      clear.appendChild(svgIcon(ICON_X));
      clear.addEventListener('click', function (event) {
        event.stopPropagation();
        reset();
      });
      selectedCard.appendChild(avatar);
      selectedCard.appendChild(copy);
      selectedCard.appendChild(clear);
      root.insertBefore(selectedCard, searchBox);
      searchBox.hidden = true;
      results.hidden = true;
      nameInput.value = person.fullName || '';
      nameInput.dispatchEvent(new Event('change', { bubbles: true }));
      fileInput.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function reset() {
      fileInput.value = '';
      nameInput.value = '';
      nameInput.dispatchEvent(new Event('change', { bubbles: true }));
      fileInput.dispatchEvent(new Event('change', { bubbles: true }));
      if (selectedCard) { selectedCard.remove(); selectedCard = null; }
      searchBox.hidden = false;
      searchInput.value = '';
      searchInput.focus();
    }

    function hideResults() { results.hidden = true; }

    wireSearch(searchInput, results, function (person) {
      fileInput.value = person.fileNumber || '';
      showSelected(person);
    });

    root.hideResults = hideResults;

    searchBox.style.position = 'relative';
    root.appendChild(searchBox);
    root.appendChild(results);

    // حالة أولية: قيمة محفوظة → بطاقة باسم الحقل المقترن
    if (fileInput.value) {
      showSelected({
        fileNumber: fileInput.value,
        fullName: nameInput.value || '',
        jobTitle: '', orgUnitName: '',
      });
      // إظهار الوظيفة/الوحدة عند التعديل عبر جلب ملف واحد
      fetch(ENDPOINT + '?search=' + encodeURIComponent(fileInput.value) + '&take=5', {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin',
      }).then(function (res) { return res.json(); }).then(function (data) {
        var people = (data && data.people) || [];
        var match = people.filter(function (p) {
          return String(p.fileNumber) === String(fileInput.value);
        })[0] || people[0];
        if (match && match.fullName && !nameInput.value) {
          nameInput.value = match.fullName;
          showSelected(match);
        } else if (match && selectedCard) {
          var sub = [];
          if (match.jobTitle) { sub.push(match.jobTitle); }
          if (match.orgUnitName) { sub.push(match.orgUnitName); }
          var small = selectedCard.querySelector('.pp-copy small');
          if (small && sub.length) { small.textContent = sub.join(' · '); }
        }
      }).catch(function () { /* بطاقة أولية كافية */ });
    }

    nameInput.readOnly = true;
    nameInput.classList.add('pp-locked');
    nameInput.title = 'يُملأ تلقائيًا من بيانات SAP';
    // الاسم ورقم الملف يظهران داخل بطاقة المنتقي — نُخفي حقل الاسم المرئي المكرر
    // مع إبقائه في DOM ليُرسل قيمته مع النموذج.
    if (nameInput.type !== 'hidden') {
      nameInput.removeAttribute('required');
      var nameField = nameInput.closest('.field');
      (nameField || nameInput).classList.add('pp-hide');
    }

    openPickers.push(root);
  }

  /* ---------------- منتقي متعدد (مالكو المحتوى وغيرها) ----------------
     يعزز الحقول المخفية [data-person-multi]: بحث SAP فوري + رقائق مختارين،
     والقيمة المرسلة أرقام ملفات مفصولة بفواصل. */
  var MULTI_SELECTOR = 'input[data-person-multi]';

  function enhanceMulti(input) {
    if (!input || input.dataset.ppMultiDone) { return; }
    input.dataset.ppMultiDone = '1';

    var root = el('div', 'person-picker person-picker-multi');
    input.parentNode.insertBefore(root, input);
    root.appendChild(input);
    input.classList.add('pp-file');
    input.tabIndex = -1;
    input.setAttribute('aria-hidden', 'true');

    var chips = el('div', 'pp-chips');
    var searchBox = el('div', 'pp-search');
    searchBox.appendChild(svgIcon(ICON_SEARCH));
    var searchInput = el('input', 'input');
    searchInput.type = 'search';
    searchInput.placeholder = 'ابحث بالاسم أو الرقم الوظيفي في SAP...';
    searchInput.setAttribute('aria-label', 'بحث عن موظف في SAP');
    searchInput.autocomplete = 'off';
    searchBox.appendChild(searchInput);
    var results = el('div', 'pp-results');
    results.hidden = true;

    var picked = {};

    function sync() {
      input.value = Object.keys(picked).join(',');
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function renderChips() {
      chips.innerHTML = '';
      Object.keys(picked).forEach(function (num) {
        var person = picked[num];
        var chip = el('span', 'pp-chip');
        chip.appendChild(el('b', '', person.fullName || num));
        var sub = [];
        if (person.jobTitle) { sub.push(person.jobTitle); }
        if (person.orgUnitName) { sub.push(person.orgUnitName); }
        if (sub.length) { chip.appendChild(el('small', '', sub.join(' · '))); }
        var clear = el('button', 'pp-clear');
        clear.type = 'button';
        clear.title = 'إزالة';
        clear.setAttribute('aria-label', 'إزالة ' + (person.fullName || num));
        clear.appendChild(svgIcon(ICON_X));
        clear.addEventListener('click', function () {
          delete picked[num];
          renderChips();
          sync();
        });
        chip.appendChild(clear);
        chips.appendChild(chip);
      });
    }

    function add(person) {
      var num = String(person.fileNumber || '');
      if (!num || picked[num]) { return; }
      picked[num] = person;
      renderChips();
      sync();
      searchInput.value = '';
      searchInput.focus();
    }

    var searchCtl = wireSearch(searchInput, results, add);
    root.hideResults = searchCtl.hideResults;
    openPickers.push(root);

    root.appendChild(chips);
    root.appendChild(searchBox);
    root.appendChild(results);

    // القيمة الأولية: أرقام محفوظة → رقاقة فورية لكل رقم ثم إثراؤها ببيانات SAP
    (input.value || '').split(',').forEach(function (num) {
      num = num.trim();
      if (!num) { return; }
      picked[num] = { fileNumber: num, fullName: num, jobTitle: '', orgUnitName: '' };
      fetch(ENDPOINT + '?search=' + encodeURIComponent(num) + '&take=5', {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin',
      }).then(function (res) { return res.json(); }).then(function (data) {
        var people = (data && data.people) || [];
        var match = people.filter(function (p) {
          return String(p.fileNumber) === num;
        })[0] || people[0];
        if (match && picked[num]) {
          picked[num] = match;
          renderChips();
        }
      }).catch(function () { /* تبقى الرقاقة بالرقم كما هي */ });
    });
    renderChips();
  }

  doc.addEventListener('click', function (event) {
    if (event.target.closest && event.target.closest('.person-picker')) { return; }
    openPickers.forEach(function (picker) {
      if (picker.hideResults) { picker.hideResults(); }
    });
  });
  doc.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') {
      openPickers.forEach(function (picker) {
        if (picker.hideResults) { picker.hideResults(); }
      });
    }
  });

  function init() {
    Array.prototype.forEach.call(
      doc.querySelectorAll(FILE_INPUT_SELECTOR),
      enhance
    );
    Array.prototype.forEach.call(
      doc.querySelectorAll(MULTI_SELECTOR),
      enhanceMulti
    );
  }

  if (doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  new MutationObserver(function (mutations) {
    mutations.forEach(function (mutation) {
      Array.prototype.forEach.call(mutation.addedNodes, function (node) {
        if (node.nodeType !== 1) { return; }
        if (node.matches && node.matches(FILE_INPUT_SELECTOR)) { enhance(node); }
        if (node.matches && node.matches(MULTI_SELECTOR)) { enhanceMulti(node); }
        if (node.querySelectorAll) {
          Array.prototype.forEach.call(
            node.querySelectorAll(FILE_INPUT_SELECTOR), enhance);
          Array.prototype.forEach.call(
            node.querySelectorAll(MULTI_SELECTOR), enhanceMulti);
        }
      });
    });
  }).observe(doc.documentElement, { childList: true, subtree: true });
}());
