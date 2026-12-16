/* منتقي الوحدات التنظيمية — نقل مطابق لمكوّن Angular (org-picker) فوق SAP directory API.
   الاستخدام:
     <div class="org-picker" data-org-picker data-multiple="1" data-name="unit_codes"></div>
   الخصائص:
     data-multiple: اختيار متعدد (افتراضي: واحد)
     data-name: اسم الحقل المخفي للكتابة (افتراضي org_units)
     data-output="json": يكتب مصفوفة JSON في حقل مخفي واحد بدل حقول متكررة
     data-placeholder: نص العنصر النائب
     data-descendants-mode="expand|flag": توسيع التابعة إلى أكواد صريحة أو إرسال النية فقط (افتراضي expand)
     data-include-descendants="1": تفعيل خيار إضافة الوحدات التابعة مبدئيًا
     data-disabled="1": تعطيل المنتقي
     data-value: قيمة مبدئية JSON (كود أو مصفوفة أكواد)
   السلوك: يجلب الهيكل التنظيمي كاملًا في طلب واحد ثم يبني الشجرة ويبحث ويحسب التابعة
   محليًا (بلا تحميل مستوى بعد مستوى). النقر على اسم الوحدة يوسّعها، مربع الاختيار يحددها،
   والنقر المزدوج يعتمد مباشرة. عند الاعتماد تُستدعى واجهة adopt لكل كود ثم تُكتب القيم
   وتُطلق change و orgpicker:change. */
(function () {
  'use strict';

  var ENDPOINTS = {
    tree: '/integration/sap/directory/org-units/tree/',
    children: '/integration/sap/directory/org-units/children/',
    units: '/integration/sap/directory/org-units/',
    unit: function (code) { return '/integration/sap/directory/org-units/' + encodeURIComponent(code) + '/'; },
    adopt: function (code) { return '/integration/sap/directory/org-units/' + encodeURIComponent(code) + '/adopt/'; }
  };

  /* تطبيع كود الوحدة كما في الخادم: SAP يعيد parentCode أحيانًا بصفر بادئ. */
  function normCode(code) {
    var text = String(code == null ? '' : code).trim();
    return text.replace(/^0+/, '') || text;
  }

  function csrf() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) { return meta.content; }
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  function api(url, options) {
    options = options || {};
    var init = { credentials: 'same-origin', headers: {} };
    if (options.method && options.method !== 'GET') {
      init.method = options.method;
      init.headers['Content-Type'] = 'application/json';
      init.headers['X-CSRFToken'] = csrf();
      init.body = '{}';
    }
    return fetch(url, init).then(function (res) {
      return res.json().catch(function () { return { ok: false, error: 'استجابة غير مفهومة' }; })
        .then(function (data) {
          if (!res.ok || data.ok === false) {
            throw new Error(data.error || data.message || 'تعذر الوصول إلى خدمة SAP');
          }
          return data;
        });
    });
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text != null) { node.textContent = text; }
    return node;
  }

  function icon(name) {
    var wrap = document.createElement('app-icon');
    wrap.setAttribute('aria-hidden', 'true');
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    var use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '/static/icons.svg#i-' + name);
    svg.appendChild(use);
    wrap.appendChild(svg);
    return wrap;
  }

  function flag(root, name) {
    var v = root.getAttribute(name);
    return v === '1' || v === 'true';
  }

  function Picker(root) {
    this.root = root;
    this.multiple = flag(root, 'data-multiple');
    this.name = root.getAttribute('data-name') || 'org_units';
    this.output = root.getAttribute('data-output') || 'inputs';
    this.placeholder = root.getAttribute('data-placeholder') || 'اختيار الوحدة التنظيمية...';
    this.descendantsMode = root.getAttribute('data-descendants-mode') === 'flag' ? 'flag' : 'expand';
    this.disabled = flag(root, 'data-disabled');
    this.includeDescendants = flag(root, 'data-include-descendants');
    this.selected = [];
    this.details = {};
    this.draft = [];
    this.query = '';
    this.results = [];
    this.childrenMap = {};
    this.expanded = [];
    this.allUnits = [];
    this.byKey = {};
    this.roots = [];
    this.treeLoaded = false;
    this.loadingTree = false;
    this.error = '';
    this.adopting = false;
    this._searchTimer = null;
    this._searchSeq = 0;
    this._treeSeq = 0;
    this._buildTrigger();
    this._hydrate();
  }

  /* ---------- عنصر الإطلاق ---------- */

  Picker.prototype._buildTrigger = function () {
    var self = this;
    this.trigger = el('div', 'op-trigger');
    this.trigger.setAttribute('role', 'button');
    this.trigger.tabIndex = this.disabled ? -1 : 0;
    this.trigger.setAttribute('aria-disabled', this.disabled ? 'true' : 'false');
    this.lead = el('span', 'op-lead'); this.lead.appendChild(icon('building'));
    this.main = el('span', 'op-main');
    this.trigger.appendChild(this.lead);
    this.trigger.appendChild(this.main);
    this.clearBtn = el('button', 'op-clear');
    this.clearBtn.type = 'button';
    this.clearBtn.setAttribute('aria-label', 'مسح الاختيار');
    this.clearBtn.appendChild(icon('close'));
    this.clearBtn.addEventListener('click', function (e) { e.stopPropagation(); self.clearSelection(); });
    this.clearBtn.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.stopPropagation(); }
    });
    this.trigger.appendChild(this.clearBtn);
    this.chev = el('span', 'op-chev'); this.chev.appendChild(icon('chevrondown'));
    this.trigger.appendChild(this.chev);
    this.trigger.addEventListener('click', function () { self.open(); });
    this.trigger.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); self.open(); }
    });
    this.root.appendChild(this.trigger);
    this.valuesBox = el('div', 'op-values');
    this.valuesBox.hidden = true;
    this.root.appendChild(this.valuesBox);
  };

  Picker.prototype.renderTrigger = function () {
    var self = this;
    this.main.innerHTML = '';
    this.trigger.classList.toggle('op-empty', this.selected.length === 0);
    this.trigger.classList.toggle('op-disabled', this.disabled);
    this.clearBtn.hidden = this.selected.length === 0;
    this.chev.hidden = this.selected.length > 0;
    if (!this.selected.length) {
      this.main.appendChild(el('strong', 'op-placeholder', this.placeholder));
      this.main.appendChild(el('small', 'op-sub', 'ابحث واختر من الهيكل التنظيمي'));
      return;
    }
    if (this.multiple) {
      var chips = el('span', 'op-chips');
      this.selected.slice(0, 2).forEach(function (code) {
        var unit = self.resolve(code);
        var chip = el('span', 'op-chip');
        chip.title = unit.name + ' · ' + unit.code;
        chip.appendChild(el('span', 'op-chip-name', unit.name));
        chip.appendChild(el('span', 'op-chip-code', unit.code));
        chips.appendChild(chip);
      });
      if (this.selected.length > 2) {
        var more = el('span', 'op-chip op-chip-more', '+' + (this.selected.length - 2));
        more.title = this.selected.map(function (c) { var u = self.resolve(c); return u.name + ' (' + u.code + ')'; }).join(' • ');
        chips.appendChild(more);
      }
      this.main.appendChild(chips);
      this.main.appendChild(el('small', 'op-sub', this.selected.length + ' وحدة محددة'));
    } else {
      var unit = this.resolve(this.selected[0]);
      var row = el('span', 'op-name-row');
      row.appendChild(el('strong', '', unit.name));
      if (unit.code) { row.appendChild(el('span', 'op-code', unit.code)); }
      this.main.appendChild(row);
      this.main.appendChild(el('small', 'op-sub', unit.path || unit.code || ''));
    }
  };

  /* ---------- القيم المخفية ---------- */

  Picker.prototype._input = function (code) {
    var input = document.createElement('input');
    input.type = 'hidden';
    input.name = this.name;
    input.value = code;
    input.setAttribute('data-org-code', code);
    return input;
  };

  Picker.prototype._hydrate = function () {
    var self = this;
    var preset = this.root.getAttribute('data-value');
    if (preset) {
      try {
        var parsed = JSON.parse(preset);
        this.selected = Array.isArray(parsed) ? parsed.map(String).filter(Boolean) : [String(parsed)];
      } catch (e) { this.selected = []; }
    } else if (this.output === 'json') {
      var jsonInput = this.root.querySelector('input[type="hidden"][data-org-json]');
      if (jsonInput && jsonInput.value) {
        try {
          var arr = JSON.parse(jsonInput.value);
          this.selected = Array.isArray(arr) ? arr.map(String).filter(Boolean) : [];
        } catch (e) { this.selected = []; }
      }
    } else {
      this.root.querySelectorAll('input[type="hidden"][data-org-code]').forEach(function (input) {
        self.selected.push(input.getAttribute('data-org-code'));
        input.remove();
      });
    }
    if (!this.multiple && this.selected.length > 1) { this.selected = this.selected.slice(0, 1); }
    this.renderTrigger();
    this._writeValues();
    this.hydrateDetails();
  };

  Picker.prototype._writeValues = function () {
    var self = this;
    this.valuesBox.innerHTML = '';
    if (this.output === 'json') {
      var input = document.createElement('input');
      input.type = 'hidden';
      input.name = this.name;
      input.value = JSON.stringify(this.selected);
      input.setAttribute('data-org-json', '1');
      this.valuesBox.appendChild(input);
    } else {
      this.selected.forEach(function (code) { self.valuesBox.appendChild(self._input(code)); });
    }
    this.valuesBox.hidden = this.selected.length === 0;
    this.valuesBox.dispatchEvent(new Event('change', { bubbles: true }));
  };

  Picker.prototype.hydrateDetails = function () {
    var self = this;
    this.selected.forEach(function (code) {
      if (!code || self.details[code]) { return; }
      api(ENDPOINTS.unit(code)).then(function (data) {
        if (data.unit) {
          self.details[code] = data.unit;
          self.renderTrigger();
          if (self.dialog && self.dialog.open) { self.renderSide(); }
        }
      }).catch(function () {});
    });
  };

  Picker.prototype._emit = function () {
    var self = this;
    this.root.dispatchEvent(new CustomEvent('orgpicker:change', {
      bubbles: true,
      detail: {
        codes: this.selected.slice(),
        units: this.selected.map(function (c) { return self.resolve(c); }),
        includeDescendants: this.multiple && this.includeDescendants
      }
    }));
  };

  Picker.prototype.setValue = function (codes) {
    var list = Array.isArray(codes) ? codes.map(String).filter(Boolean) : (codes ? [String(codes)] : []);
    if (!this.multiple && list.length > 1) { list = list.slice(0, 1); }
    this.selected = list;
    this.renderTrigger();
    this._writeValues();
    this.hydrateDetails();
    this._emit();
  };

  Picker.prototype.resolve = function (code) {
    return this.details[code] || this.details[normCode(code)] ||
      { code: code, name: code, path: '', level: 0, employeeCount: 0, childCount: 0, isActive: true };
  };

  /* ---------- فتح/إغلاق الحوار ---------- */

  Picker.prototype.open = function () {
    if (this.disabled) { return; }
    var self = this;
    this.draft = this.selected.slice();
    this.query = '';
    this.results = [];
    this.error = '';
    this._buildDialog();
    this.searchInput.value = '';
    this.searchClear.hidden = true;
    if (this.descendantsCheck) { this.descendantsCheck.checked = this.includeDescendants; }
    if (!this.dialog.open) { this.dialog.showModal(); }
    if (!this.treeLoaded) {
      this.loadTree();
    } else {
      if (!this.expanded.length) {
        this.expanded = this.roots.map(function (u) { return u._key; });
      }
      this.renderAll();
    }
    setTimeout(function () { self.searchInput.focus(); }, 30);
  };

  Picker.prototype.close = function () {
    if (this.dialog && this.dialog.open) { this.dialog.close(); }
  };

  Picker.prototype._finishClose = function () {
    this._treeSeq++;
    this._searchSeq++;
    if (this._searchTimer) { clearTimeout(this._searchTimer); this._searchTimer = null; }
    this.loadingTree = false;
    this.adopting = false;
  };

  Picker.prototype._buildDialog = function () {
    if (this.dialog) { return; }
    var self = this;
    this.dialog = el('dialog', 'odlg');
    this.dialog.addEventListener('close', function () { self._finishClose(); });
    this.dialog.addEventListener('click', function (e) {
      var rect = self.dialog.getBoundingClientRect();
      if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) { self.close(); }
    });

    var head = el('div', 'odlg-head');
    var headIco = el('span', 'odlg-ico'); headIco.appendChild(icon('building'));
    var title = el('div', 'odlg-title');
    title.appendChild(el('h3', '', 'اختيار الوحدة التنظيمية'));
    title.appendChild(el('p', '', 'استعرض الهيكل التنظيمي من SAP، أو ابحث مباشرة بالاسم أو الكود.'));
    var closeBtn = el('button', 'odlg-close');
    closeBtn.type = 'button'; closeBtn.setAttribute('aria-label', 'إغلاق');
    closeBtn.appendChild(icon('close'));
    closeBtn.addEventListener('click', function () { self.close(); });
    head.appendChild(headIco); head.appendChild(title); head.appendChild(closeBtn);

    var tools = el('div', 'odlg-tools');
    var searchWrap = el('label', 'odlg-search');
    searchWrap.appendChild(icon('search'));
    this.searchInput = document.createElement('input');
    this.searchInput.type = 'text';
    this.searchInput.placeholder = 'ابحث بالاسم أو الكود...';
    this.searchInput.autocomplete = 'off';
    this.searchInput.addEventListener('input', function () { self.onQuery(self.searchInput.value); });
    searchWrap.appendChild(this.searchInput);
    this.searchClear = el('button', 'odlg-search-x');
    this.searchClear.type = 'button'; this.searchClear.setAttribute('aria-label', 'مسح البحث');
    this.searchClear.appendChild(icon('close'));
    this.searchClear.hidden = true;
    this.searchClear.addEventListener('click', function () { self.searchInput.value = ''; self.onQuery(''); self.searchInput.focus(); });
    searchWrap.appendChild(this.searchClear);
    tools.appendChild(searchWrap);
    var tip = el('span', 'odlg-tip'); tip.appendChild(icon('layers'));
    tip.appendChild(document.createTextNode(' الهيكل كامل — تنقّل وابحث ثم اختر الوحدة'));
    tools.appendChild(tip);

    var context = el('div', 'odlg-context');
    var ocIco = el('span', 'oc-ico'); ocIco.appendChild(icon('shield'));
    var ocMain = el('span', 'oc-main');
    ocMain.appendChild(el('small', '', 'الجذر التنظيمي'));
    ocMain.appendChild(el('b', '', 'الهيكل التنظيمي من SAP'));
    this.contextPill = el('span', 'pill');
    this.contextPill.hidden = true;
    this.contextNote = el('span', 'oc-note');
    this.contextNote.hidden = true;
    context.appendChild(ocIco); context.appendChild(ocMain);
    context.appendChild(this.contextPill);
    context.appendChild(el('span', 'grow'));
    var actions = el('span', 'odlg-actions');
    this.expandAllBtn = el('button', 'btn btn-ghost btn-sm', 'توسيع الكل');
    this.expandAllBtn.type = 'button';
    this.expandAllBtn.addEventListener('click', function () { self.expandAll(); });
    this.collapseAllBtn = el('button', 'btn btn-ghost btn-sm', 'طي الكل');
    this.collapseAllBtn.type = 'button';
    this.collapseAllBtn.addEventListener('click', function () { self.collapseAll(); });
    actions.appendChild(this.expandAllBtn);
    actions.appendChild(this.collapseAllBtn);
    context.appendChild(actions);
    context.appendChild(this.contextNote);

    var body = el('div', 'odlg-body');
    this.treeBox = el('div', 'odlg-tree');
    this.sideBox = el('aside', 'odlg-side');
    body.appendChild(this.treeBox); body.appendChild(this.sideBox);

    var foot = el('div', 'odlg-foot');
    if (this.multiple) {
      var chk = el('label', 'chk');
      this.descendantsCheck = document.createElement('input');
      this.descendantsCheck.type = 'checkbox';
      this.descendantsCheck.checked = this.includeDescendants;
      this.descendantsCheck.addEventListener('change', function () { self.includeDescendants = self.descendantsCheck.checked; });
      chk.appendChild(this.descendantsCheck);
      chk.appendChild(document.createTextNode(' إضافة الوحدات التابعة الحالية أيضًا'));
      foot.appendChild(chk);
    }
    foot.appendChild(el('span', 'odlg-hint', this.multiple ? 'يمكن اختيار أكثر من وحدة في نفس الوقت' : 'اختر وحدة واحدة فقط'));
    var cancel = el('button', 'btn btn-ghost', 'إلغاء');
    cancel.type = 'button';
    cancel.addEventListener('click', function () { self.close(); });
    foot.appendChild(cancel);
    this.clearBtnFoot = el('button', 'btn btn-ghost danger', 'مسح الاختيار');
    this.clearBtnFoot.type = 'button';
    this.clearBtnFoot.addEventListener('click', function () { self.clearSelection(); });
    foot.appendChild(this.clearBtnFoot);
    this.confirmBtn = el('button', 'btn btn-primary');
    this.confirmBtn.type = 'button';
    this.confirmIco = el('span', 'op-confirm-ico');
    this.confirmIco.appendChild(icon('check'));
    this.confirmBtn.appendChild(this.confirmIco);
    this.confirmBtn.appendChild(document.createTextNode('اعتماد الاختيار'));
    this.confirmBtn.addEventListener('click', function () { self.confirm(); });
    foot.appendChild(this.confirmBtn);

    this.dialog.appendChild(head);
    this.dialog.appendChild(tools);
    this.dialog.appendChild(context);
    this.dialog.appendChild(body);
    this.dialog.appendChild(foot);
    document.body.appendChild(this.dialog);
    this.renderAll();
  };

  /* ---------- تحميل الشجرة ---------- */

  /* طلب واحد يجلب الهيكل كاملًا، ثم تُبنى الشجرة محليًا — لا تحميل مستوى بعد مستوى. */
  Picker.prototype.loadTree = function () {
    var self = this;
    var seq = ++this._treeSeq;
    this.loadingTree = true;
    this.error = '';
    this.renderAll();
    return api(ENDPOINTS.tree).then(function (data) {
      if (seq !== self._treeSeq) { return false; }
      self._ingestTree(data.units || []);
      self.loadingTree = false;
      self.treeLoaded = true;
      if (!self.expanded.length) {
        self.expanded = self.roots.map(function (u) { return u._key; });
      }
      self.renderTrigger();
      if (self.query.trim()) { self.onQuery(self.query); }
      self.renderAll();
      return true;
    }).catch(function () {
      if (seq !== self._treeSeq) { return false; }
      self.loadingTree = false;
      self.error = 'تعذر تحميل الهيكل التنظيمي من SAP. تحقق من الاتصال ثم أعد المحاولة.';
      self.renderAll();
      return false;
    });
  };

  /* يبني الفهارس المحلية من قائمة الوحدات المسطّحة القادمة في استجابة واحدة. */
  Picker.prototype._ingestTree = function (units) {
    var byKey = {};
    var details = {};
    units.forEach(function (unit) {
      var key = normCode(unit.code);
      unit._key = key;
      unit._parentKey = normCode(unit.parentCode);
      byKey[key] = unit;
      details[unit.code] = unit;
      details[key] = unit;
    });
    var childrenMap = {};
    var roots = [];
    units.forEach(function (unit) {
      var parent = unit._parentKey;
      if (parent && byKey[parent] && parent !== unit._key) {
        (childrenMap[parent] = childrenMap[parent] || []).push(unit);
      } else if (!parent) {
        // جذر حقيقي — بلا أب. وحدة أبوها محذوف في SAP لا تصبح جذرًا
        // حتى لا تختلط بالشجرة — تبقى قابلة للاختيار عبر البحث.
        roots.push(unit);
      }
    });
    childrenMap[''] = roots;
    units.forEach(function (unit) {
      var kids = childrenMap[unit._key] || [];
      unit._childCount = kids.length;
      unit._hasChildren = kids.length > 0;
    });
    function byName(a, b) {
      var la = a.level || 0, lb = b.level || 0;
      if (la !== lb) { return la - lb; }
      return String(a.name || '').localeCompare(String(b.name || ''), 'ar');
    }
    Object.keys(childrenMap).forEach(function (key) { childrenMap[key].sort(byName); });
    this.allUnits = units;
    this.byKey = byKey;
    this.childrenMap = childrenMap;
    this.roots = roots;
    Object.keys(details).forEach(function (code) { this.details[code] = details[code]; }, this);
  };

  Picker.prototype.expandAll = function () {
    if (!this.treeLoaded) { this.loadTree(); return; }
    this.expanded = this.allUnits
      .filter(function (u) { return u._hasChildren; })
      .map(function (u) { return u._key; });
    this.renderAll();
  };

  Picker.prototype.collapseAll = function () {
    this.expanded = [];
    this.renderAll();
  };

  Picker.prototype.toggleExpand = function (unit) {
    if (!unit._hasChildren) { return; }
    var idx = this.expanded.indexOf(unit._key);
    if (idx >= 0) { this.expanded.splice(idx, 1); this.renderAll(); return; }
    this.expanded.push(unit._key);
    this.renderAll();
  };

  /* ---------- البحث ---------- */

  Picker.prototype.onQuery = function (value) {
    var self = this;
    this.query = value == null ? '' : value;
    this.searchClear.hidden = !this.query;
    if (this._searchTimer) { clearTimeout(this._searchTimer); this._searchTimer = null; }
    var term = this.query.trim();
    var seq = ++this._searchSeq;
    if (!term) { this.results = []; this.renderAll(); return; }
    /* البحث محلي على الهيكل المحمّل كاملًا — بلا طلبات لكل حرف. */
    if (this.treeLoaded) {
      var lower = term.toLowerCase();
      this.results = this.allUnits.filter(function (unit) {
        return String(unit.name || '').toLowerCase().indexOf(lower) >= 0 ||
          String(unit.code || '').toLowerCase().indexOf(lower) >= 0;
      }).slice(0, 300);
      this.renderAll();
      return;
    }
    /* احتياطي فقط إن لم يكتمل تحميل الشجرة بعد. */
    this._searchTimer = setTimeout(function () {
      api(ENDPOINTS.units + '?search=' + encodeURIComponent(term) + '&take=80').then(function (data) {
        if (seq !== self._searchSeq) { return; }
        self.results = data.units || [];
        self.results.forEach(function (u) {
          u._key = normCode(u.code);
          u._parentKey = normCode(u.parentCode);
          u._childCount = u.childCount || 0;
          u._hasChildren = u._childCount > 0;
          self.details[u.code] = u;
        });
        self.renderAll();
      }).catch(function () {
        if (seq === self._searchSeq) { self.results = []; self.renderAll(); }
      });
    }, 280);
  };

  /* ---------- الاختيار ---------- */

  Picker.prototype.isDraft = function (code) { return this.draft.indexOf(code) >= 0; };

  Picker.prototype.toggle = function (code) {
    var idx = this.draft.indexOf(code);
    if (!this.multiple) {
      this.draft = idx >= 0 ? [] : [code];
    } else if (idx >= 0) {
      this.draft.splice(idx, 1);
    } else {
      this.draft.push(code);
    }
    this.renderAll();
  };

  Picker.prototype.clearSelection = function () {
    this.selected = [];
    this.draft = [];
    this.includeDescendants = false;
    if (this.descendantsCheck) { this.descendantsCheck.checked = false; }
    this._writeValues();
    this.renderTrigger();
    this._emit();
    this.close();
  };

  /* حساب الوحدات التابعة محليًا من الشجرة المحمّلة — بلا طلبات متسلسلة. */
  Picker.prototype._expandDescendants = function (codes) {
    var self = this;
    var seen = {};
    var order = [];
    var codeOf = {};
    codes.forEach(function (code) {
      var key = normCode(code);
      if (seen[key]) { return; }
      seen[key] = true;
      codeOf[key] = code;
      order.push(key);
    });
    for (var i = 0; i < order.length; i++) {
      var kids = self.childrenMap[order[i]] || [];
      kids.forEach(function (child) {
        if (seen[child._key]) { return; }
        seen[child._key] = true;
        codeOf[child._key] = child.code;
        order.push(child._key);
      });
    }
    return order.map(function (key) {
      return codeOf[key] || (self.byKey[key] && self.byKey[key].code) || key;
    });
  };

  Picker.prototype.confirm = function () {
    var self = this;
    var codes = this.draft.slice();
    if (!codes.length || this.adopting) { return; }
    this.adopting = true;
    this.error = '';
    this.renderAll();
    var ready = this.treeLoaded ? Promise.resolve(true) : this.loadTree();
    ready.then(function (loaded) {
      if (!self.dialog.open) { return null; }
      var expand = (loaded && self.multiple && self.includeDescendants &&
        self.descendantsMode === 'expand')
        ? self._expandDescendants(codes) : codes;
      return Promise.all(expand.map(function (code) {
        return api(ENDPOINTS.adopt(code), { method: 'POST' });
      })).then(function () { return expand; });
    }).then(function (expanded) {
      if (!expanded || !self.dialog.open) { return; }
      self.draft = expanded;
      self.selected = expanded.slice();
      self._writeValues();
      self.renderTrigger();
      self.hydrateDetails();
      self._emit();
      self.close();
    }).catch(function (error) {
      self.error = error && error.message ? error.message : 'تعذر اعتماد الاختيار. أعد المحاولة.';
      self.renderAll();
    }).then(function () {
      self.adopting = false;
      self.renderAll();
    });
  };

  /* ---------- العرض ---------- */

  Picker.prototype._visibleRows = function () {
    var self = this;
    var rows = [];
    function walk(units, depth) {
      (units || []).forEach(function (unit) {
        rows.push({ unit: unit, depth: depth });
        if (self.expanded.indexOf(unit._key) >= 0) { walk(self.childrenMap[unit._key], depth + 1); }
      });
    }
    walk(this.roots || [], 0);
    return rows;
  };

  Picker.prototype.renderContext = function () {
    var root = this.roots && this.roots[0];
    this.contextPill.hidden = !root;
    this.contextNote.hidden = !root;
    if (root) {
      this.contextPill.textContent = root.code;
      this.contextNote.textContent = this.treeLoaded
        ? this.allUnits.length + ' وحدة في الهيكل'
        : (root.childCount || 0) + ' وحدة مباشرة تحت هذا الجذر';
    }
    if (this.expandAllBtn) {
      this.expandAllBtn.disabled = !this.treeLoaded || this.loadingTree;
      this.collapseAllBtn.disabled = !this.treeLoaded || this.loadingTree;
    }
  };

  Picker.prototype._nameRow = function (unit) {
    var row = el('span', 'op-name-row');
    row.appendChild(el('strong', '', unit.name));
    row.appendChild(el('span', 'op-code', unit.code));
    row.appendChild(el('span', 'op-type', unit.unitType || 'وحدة تنظيمية'));
    return row;
  };

  Picker.prototype._childCount = function (unit) {
    return unit._childCount != null ? unit._childCount : (unit.childCount || 0);
  };

  Picker.prototype._resultRow = function (unit) {
    var self = this;
    var row = el('button', 'op-result' + (this.isDraft(unit.code) ? ' sel' : ''));
    row.type = 'button';
    var check = el('span', 'op-check'); check.appendChild(icon('check'));
    row.appendChild(check);
    var info = el('span', 'op-info');
    info.appendChild(this._nameRow(unit));
    info.appendChild(el('small', 'op-path', unit.path || ''));
    var meta = el('span', 'op-meta');
    meta.appendChild(el('span', '', (unit.employeeCount || 0) + ' موظف'));
    meta.appendChild(el('span', '', this._childCount(unit) + ' وحدة فرعية'));
    info.appendChild(meta);
    row.appendChild(info);
    row.addEventListener('click', function () { self.toggle(unit.code); });
    return row;
  };

  Picker.prototype._nodeRow = function (unit, depth) {
    var self = this;
    var isOpen = this.expanded.indexOf(unit._key) >= 0;
    var node = el('div', 'op-node' + (this.isDraft(unit.code) ? ' sel' : ''));
    node.addEventListener('dblclick', function () {
      if (self.multiple) { self.toggle(unit.code); return; }
      self.draft = [unit.code];
      self.confirm();
    });

    var rails = el('span', 'op-rails');
    rails.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < depth; i++) { rails.appendChild(el('span', 'op-rail')); }
    node.appendChild(rails);

    var caret = el('button', 'op-caret' + (isOpen ? ' open' : ''));
    caret.type = 'button';
    caret.disabled = !unit._hasChildren;
    caret.setAttribute('aria-label', 'توسيع ' + unit.name);
    if (unit._hasChildren) {
      caret.appendChild(icon(isOpen ? 'chevrondown' : 'chevronleft'));
      caret.addEventListener('click', function (e) { e.stopPropagation(); self.toggleExpand(unit); });
    }
    node.appendChild(caret);

    var pick = el('div', 'op-pick');
    pick.setAttribute('role', 'button');
    pick.tabIndex = 0;
    pick.title = unit.path || unit.name;
    var check = el('button', 'op-check');
    check.type = 'button';
    check.setAttribute('aria-label', 'اختيار ' + unit.name);
    check.appendChild(icon('check'));
    check.addEventListener('click', function (e) { e.stopPropagation(); self.toggle(unit.code); });
    check.addEventListener('dblclick', function (e) { e.stopPropagation(); });
    pick.appendChild(check);
    var info = el('span', 'op-info');
    info.appendChild(this._nameRow(unit));
    var meta = el('span', 'op-meta');
    meta.appendChild(el('span', '', (unit.employeeCount || 0) + ' موظف'));
    if (unit._hasChildren) { meta.appendChild(el('span', '', this._childCount(unit) + ' وحدة فرعية')); }
    if (unit.managerName) { meta.appendChild(el('span', '', 'المدير: ' + unit.managerName)); }
    info.appendChild(meta);
    pick.appendChild(info);
    function navigate() { if (unit._hasChildren) { self.toggleExpand(unit); } }
    pick.addEventListener('click', navigate);
    pick.addEventListener('keydown', function (e) { if (e.key === 'Enter') { navigate(); } });
    node.appendChild(pick);
    return node;
  };

  Picker.prototype.renderTree = function () {
    var self = this;
    this.treeBox.innerHTML = '';
    if (this.loadingTree) {
      var loading = el('div', 'odlg-state');
      loading.appendChild(el('span', 'spinner'));
      loading.appendChild(document.createTextNode(' جارٍ تحميل الهيكل التنظيمي كاملًا...'));
      this.treeBox.appendChild(loading);
      return;
    }
    if (this.error) {
      var state = el('div', 'odlg-state danger');
      state.appendChild(el('span', '', this.error));
      if (!this.treeLoaded) {
        var retry = el('button', 'btn btn-ghost btn-sm', 'إعادة المحاولة');
        retry.type = 'button';
        retry.addEventListener('click', function () { self.loadTree(); });
        state.appendChild(retry);
      }
      this.treeBox.appendChild(state);
      return;
    }
    if (this.query.trim()) {
      var head = el('div', 'odlg-result-head');
      head.appendChild(el('span', '', 'نتائج البحث'));
      head.appendChild(el('span', 'pill', String(this.results.length)));
      this.treeBox.appendChild(head);
      this.results.forEach(function (u) { self.treeBox.appendChild(self._resultRow(u)); });
      if (!this.results.length) { this.treeBox.appendChild(el('div', 'odlg-state', 'لا توجد نتائج مطابقة')); }
      return;
    }
    var rows = this._visibleRows();
    rows.forEach(function (row) { self.treeBox.appendChild(self._nodeRow(row.unit, row.depth)); });
    if (!rows.length) { this.treeBox.appendChild(el('div', 'odlg-state', 'لا توجد وحدات')); }
  };

  Picker.prototype.renderSide = function () {
    var self = this;
    this.sideBox.innerHTML = '';
    var head = el('div', 'odlg-side-head');
    head.appendChild(el('h4', '', 'اختيارك'));
    head.appendChild(el('span', 'pill', String(this.draft.length)));
    this.sideBox.appendChild(head);
    if (!this.draft.length) {
      var empty = el('div', 'odlg-side-empty');
      var ico = el('span', 'ose-ico'); ico.appendChild(icon('grid'));
      empty.appendChild(ico);
      empty.appendChild(el('b', '', 'لم تختر وحدة بعد'));
      empty.appendChild(el('p', '', 'اختر مربع الوحدة لإضافتها، ثم اعتمد الاختيار.'));
      this.sideBox.appendChild(empty);
      return;
    }
    this.draft.forEach(function (code) {
      var unit = self.resolve(code);
      var card = el('div', 'op-sel-card');
      var top = el('div', 'op-sel-top');
      var cardIco = el('span', 'op-sel-ico'); cardIco.appendChild(icon('building'));
      top.appendChild(cardIco);
      top.appendChild(el('strong', '', unit.name));
      var rm = el('button', 'icon-btn');
      rm.type = 'button'; rm.setAttribute('aria-label', 'إزالة');
      rm.appendChild(icon('close'));
      rm.addEventListener('click', function () { self.toggle(code); });
      top.appendChild(rm);
      card.appendChild(top);
      card.appendChild(el('div', 'op-sel-path', unit.path || unit.name));
      var meta = el('div', 'op-sel-meta');
      meta.appendChild(el('span', 'op-code', unit.code));
      meta.appendChild(el('span', '', unit.unitType || 'وحدة تنظيمية'));
      if (unit.employeeCount) { meta.appendChild(el('span', '', unit.employeeCount + ' موظف')); }
      card.appendChild(meta);
      self.sideBox.appendChild(card);
    });
  };

  Picker.prototype.renderAll = function () {
    if (!this.dialog) { return; }
    this.renderContext();
    this.renderTree();
    this.renderSide();
    this.clearBtnFoot.hidden = this.draft.length === 0;
    this.confirmBtn.disabled = this.draft.length === 0 || this.adopting;
    if (this.descendantsCheck) { this.descendantsCheck.disabled = this.adopting; }
    this.confirmIco.innerHTML = '';
    this.confirmIco.appendChild(this.adopting ? el('span', 'spinner') : icon('check'));
  };

  /* ---------- التهيئة ---------- */

  function init(root) {
    if (root._orgPicker) { return root._orgPicker; }
    root._orgPicker = new Picker(root);
    return root._orgPicker;
  }

  function boot() {
    document.querySelectorAll('[data-org-picker]').forEach(init);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.OrgPicker = {
    init: init,
    refresh: function (scope) { (scope || document).querySelectorAll('[data-org-picker]').forEach(init); }
  };
})();