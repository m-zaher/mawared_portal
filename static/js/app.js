(function () {
  'use strict';

  var doc = document;
  var html = doc.documentElement;
  var mobile = window.matchMedia('(max-width: 980px)');

  function q(selector, root) { return (root || doc).querySelector(selector); }
  function qa(selector, root) { return Array.prototype.slice.call((root || doc).querySelectorAll(selector)); }

  function setCookie(name, value, days) {
    var expires = new Date(Date.now() + days * 864e5).toUTCString();
    doc.cookie = name + '=' + encodeURIComponent(value) + '; expires=' + expires + '; path=/; SameSite=Lax';
  }

  function toggleHidden(element, hidden) {
    if (element) { element.hidden = hidden; }
  }

  /* ---------------- السمة ---------------- */
  var themeToggle = q('#theme-toggle');
  if (themeToggle) {
    themeToggle.addEventListener('click', function () {
      var next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      html.setAttribute('data-theme', next);
      setCookie('mp_theme', next, 365);
    });
  }

  /* ---------------- القائمة الجانبية ---------------- */
  var shell = q('#shell');
  var sidebar = q('#sidebar');
  var drawerScrim = q('#drawer-scrim');
  var navToggle = q('#nav-toggle');

  if (navToggle) {
    navToggle.addEventListener('click', function () {
      if (mobile.matches) {
        if (!sidebar) { return; }
        var open = sidebar.classList.toggle('open');
        toggleHidden(drawerScrim, !open);
      } else if (shell) {
        var collapsed = shell.classList.toggle('collapsed');
        setCookie('mp_collapsed', collapsed ? '1' : '0', 365);
      }
    });
  }

  // في الوضع المطوي (سطح المكتب): أي نقرة داخل الشريط توسّعه وتُثبّت فتحه
  if (shell && sidebar) {
    sidebar.addEventListener('click', function () {
      if (mobile.matches || !shell.classList.contains('collapsed')) { return; }
      shell.classList.remove('collapsed');
      setCookie('mp_collapsed', '0', 365);
    });
  }

  if (drawerScrim) {
    drawerScrim.addEventListener('click', function () {
      if (sidebar) { sidebar.classList.remove('open'); }
      drawerScrim.hidden = true;
    });
  }

  if (sidebar) {
    qa('a[href]', sidebar).forEach(function (link) {
      link.addEventListener('click', function () {
        if (!mobile.matches) { return; }
        sidebar.classList.remove('open');
        toggleHidden(drawerScrim, true);
      });
    });
  }

  /* ---------------- مجموعات التنقل ---------------- */
  var NAV_KEY = 'mp.nav';
  var overrides = {};
  try { overrides = JSON.parse(localStorage.getItem(NAV_KEY) || '{}') || {}; } catch (error) { overrides = {}; }

  qa('[data-nav-group]').forEach(function (group) {
    var label = group.getAttribute('data-nav-group');
    var head = q('[data-nav-toggle]', group);
    if (label in overrides) {
      group.classList.toggle('open', !!overrides[label]);
      if (head) { head.setAttribute('aria-expanded', overrides[label] ? 'true' : 'false'); }
    }
    if (!head) { return; }
    head.addEventListener('click', function () {
      var open = group.classList.toggle('open');
      head.setAttribute('aria-expanded', open ? 'true' : 'false');
      overrides[label] = open;
      try { localStorage.setItem(NAV_KEY, JSON.stringify(overrides)); } catch (error) { /* التخزين غير متاح */ }
    });
  });

  /* إبقاء العنصر النشط ظاهرًا: فتح مجموعته والتمرير إليه داخل القائمة */
  var activeLink = sidebar ? q('.nav a.active', sidebar) : null;
  if (activeLink) {
    var activeGroup = activeLink.closest('[data-nav-group]');
    if (activeGroup && !activeGroup.classList.contains('open')) {
      activeGroup.classList.add('open');
      var activeHead = q('[data-nav-toggle]', activeGroup);
      if (activeHead) { activeHead.setAttribute('aria-expanded', 'true'); }
    }
    activeLink.scrollIntoView({ block: 'nearest' });
  }

  /* ---------------- الألواح المنسدلة ---------------- */
  var panels = [];

  function registerPanel(buttonId, panelId, scrimId) {
    var button = q(buttonId);
    var panel = q(panelId);
    var scrim = q(scrimId);
    if (!button || !panel) { return; }

    function close() {
      panel.hidden = true;
      toggleHidden(scrim, true);
      button.classList.remove('on');
      button.setAttribute('aria-expanded', 'false');
    }

    function open() {
      panels.forEach(function (panelHandler) { panelHandler.close(); });
      panel.hidden = false;
      toggleHidden(scrim, false);
      button.classList.add('on');
      button.setAttribute('aria-expanded', 'true');
    }

    button.addEventListener('click', function () {
      if (panel.hidden) { open(); } else { close(); }
    });

    if (scrim) { scrim.addEventListener('click', close); }
    doc.addEventListener('click', function (event) {
      if (!panel.hidden && !panel.contains(event.target) && !button.contains(event.target)) {
        close();
      }
    }, true);
    panels.push({ close: close });
  }

  registerPanel('#bell-toggle', '#bell-panel', '#bell-scrim');
  registerPanel('#user-toggle', '#user-drop', '#user-scrim');

  doc.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') { return; }
    if (event.target.closest('#bell-panel')) q('#bell-toggle').focus();
    panels.forEach(function (panelHandler) { panelHandler.close(); });
    closeActionMenus();
    if (mobile.matches && sidebar) {
      sidebar.classList.remove('open');
      toggleHidden(drawerScrim, true);
    }
  });

  /* ---------------- تبويبات مركز الإشعارات ---------------- */
  var notificationVersion = 0;
  function notificationCount(count) {
    qa('[data-unread-text]').forEach(function (el) { el.textContent = count; });
    qa('[data-notification-badge]').forEach(function (el) { el.textContent = count; el.hidden = !count; });
    var bell = q('#bell-toggle'), badge = bell && bell.querySelector('.bell-badge');
    if (!bell) return;
    if (!badge && count) { badge = doc.createElement('span'); badge.className = 'bell-badge'; bell.appendChild(badge); }
    if (badge) { badge.textContent = count > 99 ? '99+' : count; badge.hidden = !count; }
    bell.classList.toggle('has', count > 0);
    bell.setAttribute('aria-label', 'الإشعارات: ' + count + ' غير مقروء');
  }
  function notificationTab(tab) {
    var panel = q('#bell-panel');
    if (!panel) return;
    panel.querySelectorAll('[data-nc-tab]').forEach(function (item) {
      var active = item === tab;
      item.classList.toggle('on', active); item.setAttribute('aria-selected', active ? 'true' : 'false'); item.tabIndex = active ? 0 : -1;
    });
    panel.querySelectorAll('[data-nc-panel]').forEach(function (item) { item.hidden = item.dataset.ncPanel !== tab.dataset.ncTab; });
  }
  function notificationError(message) {
    var el = q('#notification-status');
    if (!el) { el = doc.createElement('div'); el.id = 'notification-status'; el.className = 'alert alert-warning'; el.setAttribute('role', 'alert'); (q('#bell-panel:not([hidden])') || q('main') || doc.body).prepend(el); }
    el.textContent = message;
  }
  doc.addEventListener('click', function (event) {
    var tab = event.target.closest('[data-nc-tab]');
    if (tab) notificationTab(tab);
    if (event.target.closest('#bell-toggle')) {
      var panel = q('#bell-panel');
      if (!panel || panel.hidden || !panel.dataset.feedUrl) return;
      var version = ++notificationVersion;
      fetch(panel.dataset.feedUrl, {credentials: 'same-origin', headers: {'X-Requested-With':'XMLHttpRequest'}})
        .then(function (response) { if (!response.ok || response.redirected) throw new Error(); return response.text(); })
        .then(function (html) {
          if (panel.hidden || version !== notificationVersion) return;
          var active = panel.querySelector('[data-nc-tab][aria-selected="true"]');
          var activeName = active ? active.dataset.ncTab : 'info';
          var hadFocus = panel.contains(doc.activeElement);
          panel.innerHTML = html;
          var selected = panel.querySelector('[data-nc-tab="' + activeName + '"]');
          if (selected) { notificationTab(selected); if (hadFocus) selected.focus(); }
          var counter = panel.querySelector('[data-unread-count]');
          if (counter) notificationCount(Number(counter.dataset.unreadCount));
        })
        .catch(function () { notificationError('تعذر تحديث القائمة؛ أعد المحاولة.'); });
    }
  });
  doc.addEventListener('keydown', function (event) {
    var tab = event.target.closest('[data-nc-tab]');
    if (tab && ['ArrowLeft','ArrowRight','Home','End'].indexOf(event.key) !== -1) {
      event.preventDefault(); var tabs = qa('#bell-panel [data-nc-tab]'), i = tabs.indexOf(tab);
      i = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (i + 1) % tabs.length;
      notificationTab(tabs[i]); tabs[i].focus();
    }
  });
  function updateNotification(row, read) {
    row.classList.toggle('unread', !read);
    row.querySelectorAll('.noti').forEach(function (item) { item.classList.toggle('unread', !read); });
    row.querySelectorAll('[data-read-label]').forEach(function (item) { item.textContent = read ? 'مقروء' : 'جديد'; });
    row.querySelectorAll('[data-read-toggle]').forEach(function (button) { button.textContent = read ? 'غير مقروء' : 'تحديد كمقروء'; button.form.elements.action.value = read ? 'unread' : 'read'; });
  }
  doc.addEventListener('submit', function (event) {
    var form = event.target.closest('form[data-notification-action]');
    if (!form) return;
    event.preventDefault(); if (form.dataset.busy) return; form.dataset.busy = '1';
    notificationVersion++;
    var button = form.querySelector('button'); if (button) button.disabled = true;
    fetch(form.getAttribute('action'), {method:'POST', credentials:'same-origin', body:new FormData(form), headers:{'X-Requested-With':'XMLHttpRequest'}})
      .then(function (response) { if (!response.ok || response.redirected) throw new Error(); return response.json(); })
      .then(function (data) {
        notificationCount(data.unread);
        var selector = data.all_read ? '[data-notification-id]' : '[data-notification-id="' + data.id + '"]';
        qa(selector).forEach(function (row) { if (data.removed) row.remove(); else if (!(data.all_read && new URL(location.href).searchParams.get('archived') === '1' && !row.closest('#bell-panel'))) updateNotification(row, data.read); });
        var state = new URL(location.href).searchParams;
        qa('.n-list [data-notification-id]').forEach(function (row) { if ((state.get('state') === 'unread' || state.get('unread') === '1') && !row.classList.contains('unread') || state.get('state') === 'read' && row.classList.contains('unread')) row.remove(); });
        var list = q('.n-list'); if (list && !list.querySelector('[data-notification-id]')) list.innerHTML = '<div class="empty">لا توجد إشعارات أخرى في هذه الصفحة. يمكنك متابعة الصفحات التالية.</div>';
      }).catch(function () { notificationError('تعذر تنفيذ الإجراء. لم يتم تأكيد الحفظ؛ أعد المحاولة.'); })
      .finally(function () { delete form.dataset.busy; if (button) button.disabled = false; });
  });

  /* ---------------- الرسائل ---------------- */
  qa('[data-dismiss]').forEach(function (button) {
    button.addEventListener('click', function () {
      var box = button.closest('.alert');
      if (box) { box.remove(); }
    });
  });

  /* ---------------- إظهار كلمة المرور ---------------- */
  var pwToggle = q('#pw-toggle');
  var pwInput = q('#password');
  if (pwToggle && pwInput) {
    var eye = q('.pw-eye', pwToggle);
    var ban = q('.pw-ban', pwToggle);
    pwToggle.addEventListener('click', function () {
      var visible = pwInput.type === 'password';
      pwInput.type = visible ? 'text' : 'password';
      pwToggle.title = visible ? 'إخفاء كلمة المرور' : 'إظهار كلمة المرور';
      toggleHidden(eye, visible);
      toggleHidden(ban, !visible);
      pwInput.focus();
    });
  }

  /* ---------------- دمج شريط المسار داخل رأس الصفحة ---------------- */
  var crumbs = q('.content > .page-crumbs');
  var pageHead = q('.content > .page-head');
  if (crumbs && pageHead) {
    pageHead.insertBefore(crumbs, pageHead.firstChild);
  }

  /* ---------------- زر العودة للأعلى ---------------- */
  var backToTop = q('#back-to-top');
  if (backToTop) {
    var onScroll = function () { backToTop.classList.toggle('on', window.scrollY >= 140); };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    backToTop.addEventListener('click', function () {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }

  /* ---------------- تأكيد الإجراءات ----------------
     data-confirm على أي فورم (حالي أو يُضاف لاحقًا داخل المودالات) يعرض
     نافذة تأكيد مصممة بدل window.confirm. المعالج مفوَّض على المستند
     فيعمل مع النماذج المحقونة لاحقًا، ويتوقف قبل معالج data-remote-form
     حتى لا يُرسل شيء قبل موافقة المستخدم. */
  var WARN_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><path d="M12 9v4M12 17h.01"/></svg>';

  function confirmDialog(message, title) {
    return new Promise(function (resolve) {
      var backdrop = doc.createElement('div');
      backdrop.className = 'modal-backdrop confirm-backdrop';
      var modal = doc.createElement('div');
      modal.className = 'modal confirm-modal';
      modal.setAttribute('role', 'alertdialog');
      modal.setAttribute('aria-modal', 'true');
      modal.innerHTML =
        '<div class="confirm-ico">' + WARN_SVG + '</div>' +
        '<h3 class="confirm-title"></h3>' +
        '<p class="confirm-msg"></p>' +
        '<div class="confirm-actions">' +
        '<button type="button" class="btn btn-ghost" data-cancel>إلغاء</button>' +
        '<button type="button" class="btn btn-danger" data-ok>نعم، متابعة</button>' +
        '</div>';
      modal.querySelector('.confirm-title').textContent = title || 'تأكيد الإجراء';
      modal.querySelector('.confirm-msg').textContent = message;
      backdrop.appendChild(modal);
      doc.body.appendChild(backdrop);

      function done(ok) {
        doc.removeEventListener('keydown', onKey, true);
        backdrop.remove();
        resolve(ok);
      }
      function onKey(event) {
        if (event.key === 'Escape') { event.preventDefault(); done(false); }
        else if (event.key === 'Enter') { event.preventDefault(); done(true); }
      }
      doc.addEventListener('keydown', onKey, true);
      modal.querySelector('[data-ok]').addEventListener('click', function () { done(true); });
      modal.querySelector('[data-cancel]').addEventListener('click', function () { done(false); });
      backdrop.addEventListener('mousedown', function (event) {
        if (event.target === backdrop) { done(false); }
      });
      modal.querySelector('[data-ok]').focus();
    });
  }

  doc.addEventListener('submit', function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement)) { return; }
    var submitter = event.submitter || null;
    var message = form.getAttribute('data-confirm')
      || (submitter && submitter.getAttribute('data-confirm'));
    if (!message || form.dataset.confirmed === '1') { return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    confirmDialog(message, form.getAttribute('data-confirm-title')).then(function (ok) {
      if (!ok) { return; }
      form.dataset.confirmed = '1';
      try {
        // تمرير نفس زر الإرسال يحفظ name/value الخاصة به (مثل decision=Rejected)
        if (form.requestSubmit) { form.requestSubmit(submitter); }
        else { form.submit(); }
      } finally {
        delete form.dataset.confirmed;
      }
    });
  });

  /* ---------------- حالة التحميل على نماذج POST ----------------
     data-loading-form على الفورم يعطّل أزرار الإرسال ويعرض «جارٍ التنفيذ...».
     مفوَّض على المستند فيعمل مع النماذج المحقونة لاحقًا. */
  doc.addEventListener('submit', function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement) || event.defaultPrevented) { return; }
    if (!form.hasAttribute('data-loading-form')) { return; }
    form.querySelectorAll('button[type="submit"]').forEach(function (btn) {
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
      var label = btn.querySelector('.btn-label') || btn;
      label.textContent = 'جارٍ التنفيذ...';
    });
  });

  /* ---------------- قرار المراجعة inside .js-review-form ----------------
     يقرأ من radio[name=decision]/[name=action] المختار أو من زر الإرسال
     نفسه (أزرار الأفعال في صفحة التفاصيل). */
  function reviewDecisionOf(form, submitter) {
    if (submitter && (submitter.name === 'decision' || submitter.name === 'action')) {
      return submitter.value;
    }
    var radio = form.querySelector(
      'input[name="decision"]:checked, input[name="action"]:checked');
    return radio ? radio.value : '';
  }

  /* ---------------- مفتاح قرار المراجعة (segmented switch) ----------------
     في أي نموذج .review-decision-form:خيارات المعروضة كـ radio[name=decision]
     تتحكم في إظهار حقول الاعتماد وضرورة السبب وشكل زر الإرسال الرئيسي.
     الحقول المعنونة data-reason-field تُخفى مع «اعتماد» فقط. */
  var REVIEW_DECISIONS = {
    approve: {
      label: 'اعتماد', cls: 'btn btn-primary',
      confirm: 'سيتم اعتماد الاحتياج. متابعة؟',
      needsReason: false,
      reasonHint: '',
    },
    return: {
      label: 'إرجاع للاستكمال', cls: 'btn btn-ghost',
      confirm: 'سيتم إرجاع الاحتياج إلى الوحدة لاستكماله وإشعار مسؤوليها. متابعة؟',
      needsReason: true,
      reasonHint: 'مطلوب — يصل لصاحب الاحتياج',
    },
    exclude: {
      label: 'استبعاد', cls: 'btn btn-danger',
      confirm: 'سيتم استبعاد الاحتياج من المراجعة الحالية. متابعة؟',
      needsReason: true,
      reasonHint: 'مطلوب — يُحفَظ في سجل قرار المراجعة',
    },
  };

  qa('.review-decision-form').forEach(function (decisionForm) {
    var submitBtn = decisionForm.querySelector('[data-review-submit]');
    var reason = decisionForm.querySelector('[name="reason"]');
    var reasonField = decisionForm.querySelector('[data-reason-field]');
    var reasonReq = decisionForm.querySelector('[data-reason-req]');
    var reasonHint = decisionForm.querySelector('[data-reason-hint]');
    var edits = decisionForm.querySelector('.review-edit-fields');
    var opts = decisionForm.querySelectorAll('.rd-opt');
    if (!opts.length) { return; }

    function current() {
      var radio = decisionForm.querySelector('input[name="decision"]:checked');
      return radio ? radio.value : 'approve';
    }
    function apply() {
      var key = current();
      var cfg = REVIEW_DECISIONS[key] || REVIEW_DECISIONS.approve;
      opts.forEach(function (opt) {
        opt.classList.toggle('is-on', opt.getAttribute('data-decision') === key);
      });
      if (edits) { edits.hidden = key !== 'approve'; }
      if (reasonField) { reasonField.hidden = key === 'approve'; }
      if (reason && reasonField) { reason.disabled = key === 'approve'; }
      if (submitBtn) {
        submitBtn.className = cfg.cls;
        submitBtn.setAttribute('data-confirm', cfg.confirm);
        var label = submitBtn.querySelector('.btn-label');
        if (label) { label.textContent = cfg.label; }
      }
      if (reasonReq) { reasonReq.hidden = !cfg.needsReason; }
      if (reasonHint) { reasonHint.textContent = cfg.reasonHint; }
    }
    opts.forEach(function (opt) {
      opt.querySelector('input').addEventListener('change', apply);
    });
    apply();

    if (!reason) { return; }
    reason.addEventListener('input', function () { reason.setCustomValidity(''); });
    decisionForm.addEventListener('submit', function (event) {
      var cfg = REVIEW_DECISIONS[current()] || REVIEW_DECISIONS.approve;
      if (!cfg.needsReason || reason.value.trim()) { return; }
      event.preventDefault();
      reason.setCustomValidity('السبب مطلوب لهذا الإجراء.');
      reason.reportValidity();
      reason.focus();
    });
  });

  /* ---------------- إلزام اكتمال حقول المراجعة عند «اعتماد» ----------------
     في نماذج .js-review-form يجب أن تكون حقول .review-edit-fields مختارة
     قبل إرسال قرار الاعتماد — التحقق يتم عند الضغط قبل أي إرسال. */
  doc.addEventListener('click', function (event) {
    var button = event.target.closest
      && event.target.closest('.js-review-form button[type="submit"]');
    if (!button || !button.form) { return; }
    if (reviewDecisionOf(button.form, button) !== 'approve') { return; }
    var edits = button.form.querySelector('.review-edit-fields');
    if (!edits) { return; }
    var fields = edits.querySelectorAll('select, input');
    for (var i = 0; i < fields.length; i++) {
      var field = fields[i];
      if (field.disabled || field.type === 'hidden' || field.value) { continue; }
      event.preventDefault();
      field.setCustomValidity('أكمل جميع حقول المراجعة قبل الاعتماد.');
      field.addEventListener('input', function () {
        this.setCustomValidity('');
      }, { once: true });
      field.reportValidity();
      field.focus();
      return;
    }
  });

  /* ---------------- ربط حقول التعديل بقرار «اعتماد» في نماذج المراجعة ----------------
     في النماذج المعلَّمة .js-review-form: حقول .review-edit-fields تُعطَّل عند أي قرار
     غير «اعتماد»، وحقل السبب [name=reason] يُعطَّل مع «اعتماد» لأنه خاص بالإرجاع
     والاستبعاد والتراجع فقط — فلا تُرسَل قيمها مع غير قرارها. */
  doc.addEventListener('submit', function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.classList.contains('js-review-form')) { return; }
    var decision = reviewDecisionOf(form, event.submitter);
    if (decision === 'approve') {
      var reason = form.querySelector('[name="reason"]');
      if (reason) { reason.disabled = true; }
      return;
    }
    if (!decision) { return; }
    var edits = form.querySelector('.review-edit-fields');
    if (!edits) { return; }
    Array.prototype.forEach.call(
      edits.querySelectorAll('input, select, textarea'),
      function (field) { field.disabled = true; }
    );
  });

  /* ---------------- إرسال تلقائي عند تغيير الاختيار ---------------- */
  qa('[data-auto-submit]').forEach(function (select) {
    select.addEventListener('change', function () {
      if (select.form) { select.form.submit(); }
    });
  });

  /* ---------------- تصفية متتالية للقوائم ----------------
     select يحمل data-filter-source="<id الحقل الأب>" وdata-filter-attr="<سمة الخيار>"
     تُعطَّل خياراته التي لا تطابق قيمة الحقل الأب، وتُصفَّر قيمته غير المتوافقة.
     مثال: المدينة(data-gov) تتبع المحافظة(id_governorate). */
  function applyCascade(source) {
    var targets = qa('select[data-filter-source]');
    targets.forEach(function (target) {
      if (target.getAttribute('data-filter-source') !== source.id) { return; }
      // data-filter-attr إلزامي هنا — القوائم بدونها (مثل فلترة التصنيف
      // في selects.js) يديرها selects.js ولا يجب أن تلمسها هذه الدالة.
      var attr = target.getAttribute('data-filter-attr');
      if (!attr) { return; }
      var wanted = source.value;
      var stillValid = false;
      Array.prototype.forEach.call(target.options, function (option) {
        if (!option.value) { option.hidden = false; option.disabled = false; return; }
        var match = wanted && String(option.getAttribute('data-' + attr) || '') === wanted;
        option.hidden = !match;
        option.disabled = !match;
        if (option.selected && match) { stillValid = true; }
      });
      if (target.value && !stillValid) {
        target.value = '';
        target.dispatchEvent(new Event('change', { bubbles: true }));
      }
      // data-auto-first: اختر أول خيار متاح تلقائيًا عند غياب اختيار صالح
      // (مثل اشتقاق أحدث إصدار معتمد للمادة المحددة).
      if (target.hasAttribute('data-auto-first')) {
        var current = target.selectedOptions && target.selectedOptions[0];
        var valid = current && current.value && !current.disabled && !current.hidden;
        if (!valid) {
          for (var i = 0; i < target.options.length; i++) {
            var option = target.options[i];
            if (option.value && !option.disabled && !option.hidden) {
              target.value = option.value;
              break;
            }
          }
        }
      }
    });
  }
  doc.addEventListener('change', function (event) {
    var target = event.target;
    if (target instanceof HTMLSelectElement && target.id) { applyCascade(target); }
  });
  qa('select[data-filter-source]').forEach(function (target) {
    var source = doc.getElementById(target.getAttribute('data-filter-source'));
    if (source) { applyCascade(source); }
  });

  /* ---------------- إظهار/إخفاء الحقول حسب الاختيار ----------------
     عنصر يتحكم به [data-depends-on="<id الحقل المصدر>"] و[data-depends-value="قيمة|قيمة2"]:
     يُخفى الحقل الحاوي (.field) ويُعطَّل التحكم وتُمسح قيمته عندما لا تطابق القيمة.
     مثال: حقل القاعة في التجهيزات يظهر فقط عند «مكان التجهيز = داخل قاعة».
     يدعم العناصر المحقونة لاحقًا (النماذج داخل النوافذ المنبثقة). */
  function initEventForm(source) {
    if (source.dataset.eventBound) { return; }
    var form = source.closest('form');
    if (!form) { return; }
    source.dataset.eventBound = '1';
    var plans = JSON.parse(source.getAttribute('data-event-plans'));
    var field = function (name) { return form.elements.namedItem(name); };
    var item = field('plan_item'), program = field('program'), name = field('name');
    var target = field('target_count'), start = field('start_date'), end = field('end_date');
    var delivery = field('delivery_type'), mode = field('delivery_mode');
    var online = field('online_link'), reason = field('exceptional_reason');
    var autoName = '';
    var hint = doc.createElement('div');
    hint.className = 'field-hint';
    target.parentNode.appendChild(hint);
    function setValue(control, value) {
      if (control.value === String(value)) { return; }
      control.value = value;
      control.dispatchEvent(new Event('change', { bubbles: true }));
    }
    function show(control, visible, required) {
      control.closest('.field').hidden = !visible;
      control.disabled = !visible;
      control.required = visible && required;
      var label = control.closest('.field').querySelector('label');
      var star = label.querySelector('.req');
      if (required && !star) {
        star = doc.createElement('span'); star.className = 'req'; star.textContent = ' *';
        label.appendChild(star);
      }
      if (star) { star.hidden = !visible || !required; }
    }
    function sync(changed) {
      var fromPlan = source.value === 'Plan';
      var onlineMode = mode.value === 'Online';
      var selected = fromPlan ? plans[item.value] : null;
      show(item, fromPlan, true);
      show(reason, !fromPlan, true);
      show(online, onlineMode, true);
      show(program, true, !fromPlan);
      show(name, true, !fromPlan);
      program.disabled = fromPlan;
      delivery.disabled = false;
      if (selected) {
        setValue(program, selected.program);
        // عند فتح حدث قائم باسم مورَّث من بند الخطة نتبعه تلقائيًا عند تغيير البند.
        if (!autoName && name.value === selected.name) { autoName = selected.name; }
        if (!name.value.trim() || name.value === autoName) {
          setValue(name, selected.name); autoName = selected.name;
        }
        target.max = selected.remaining;
        hint.textContent = 'المتاح لهذا الحدث من بند الخطة: ' + selected.remaining;
        if (changed === 'plan_item') { target.value = selected.remaining || ''; }
        start.min = end.min = selected.start;
        start.max = end.max = selected.end;
        if (changed === 'plan_item' || !start.value) { start.value = selected.start; }
        if (changed === 'plan_item' || !end.value) { end.value = selected.end; }
        if (selected.delivery) {
          setValue(delivery, selected.delivery);
        }
      } else {
        target.removeAttribute('max'); hint.textContent = '';
        [start, end].forEach(function (input) {
          input.removeAttribute('min'); input.removeAttribute('max');
        });
        if (fromPlan) { setValue(program, ''); }
      }
      Array.prototype.forEach.call(delivery.options, function (option) {
        option.disabled = !!(selected && selected.delivery && option.value !== selected.delivery);
      });
      target.setCustomValidity(selected && selected.remaining === 0 ? 'لا يوجد عدد متبقٍ في بند الخطة.' : '');
      end.setCustomValidity(start.value && end.value && end.value < start.value
        ? 'تاريخ النهاية لا يمكن أن يسبق تاريخ البداية.' : '');
      name.setCustomValidity(!fromPlan && !name.value.trim() ? 'اسم الحدث مطلوب.' : '');
      reason.setCustomValidity(!fromPlan && !reason.value.trim() ? 'مبرر الحدث الاستثنائي مطلوب.' : '');
      online.setCustomValidity(onlineMode && !online.value.trim() ? 'رابط التدريب مطلوب عند التنفيذ أونلاين.' : '');
    }
    form.addEventListener('change', function (event) {
      if (['source', 'plan_item', 'delivery_mode', 'start_date', 'end_date'].indexOf(event.target.name) !== -1) {
        sync(event.target.name);
      }
    });
    name.addEventListener('input', function () { autoName = ''; });
    form.addEventListener('submit', function (event) {
      sync();
      var invalid = Array.prototype.find.call(form.elements, function (control) {
        return control.willValidate && !control.validity.valid;
      });
      if (invalid) {
        event.preventDefault(); event.stopImmediatePropagation();
        var box = invalid.classList.contains('ss-native')
          && invalid.closest('.field').querySelector('.ms-box');
        if (box) { box.focus(); box.click(); }
        else { invalid.reportValidity(); }
      }
    }, true);
    sync();
  }
  qa('[data-event-plans]').forEach(initEventForm);

  function initRewardPolicy(select) {
    var form = select.closest('form');
    if (!form || form.dataset.rewardBound) { return; }
    form.dataset.rewardBound = '1';
    var tiers = form.querySelector('[data-reward-tiers]');
    var rows = form.querySelector('[data-reward-tier-rows]');
    function sync() {
      var daily = select.value === 'DayTiers';
      tiers.hidden = !daily;
      qa('input', tiers).forEach(function (input) { input.disabled = !daily; });
      ['hourly_rate', 'max_amount_monthly'].forEach(function (name) {
        var input = form.elements.namedItem(name);
        input.closest('.field').hidden = daily;
        input.disabled = daily;
      });
    }
    form.addEventListener('click', function (event) {
      if (event.target.closest('[data-add-reward-tier]')) {
        var last = rows.lastElementChild;
        if (!last) { return; }
        var row = last.cloneNode(true);
        var from = Number(last.querySelector('[name="tier_to"]').value) + 1;
        row.querySelector('[name="tier_from"]').value = from;
        row.querySelector('[name="tier_to"]').value = '';
        row.querySelector('[name="tier_rate"]').value = '';
        rows.appendChild(row); sync();
      } else if (event.target.closest('[data-remove-reward-tier]')) {
        var targetRow = event.target.closest('tr');
        if (rows.children.length > 1) { targetRow.remove(); }
        else { qa('input', targetRow).forEach(function (input) { input.value = ''; }); }
      }
    });
    select.addEventListener('change', sync); sync();
  }
  qa('[data-reward-policy]').forEach(initRewardPolicy);

  function initGroupForm(host) {
    var form = host.closest('form');
    if (!form || form.dataset.groupBound) { return; }
    form.dataset.groupBound = '1';
    var data = JSON.parse(host.getAttribute('data-group-context'));
    var capacity = form.elements.namedItem('capacity');
    if (capacity) { capacity.readOnly = true; }
    var addUnit = form.querySelector('[data-add-group-unit]');
    if (addUnit) {
      addUnit.addEventListener('change', function () {
        if (!addUnit.value) { return; }
        var name = 'unit_count_' + addUnit.value;
        var existing = form.elements.namedItem(name);
        if (existing) { existing.focus(); return; }
        var wrapper = document.createElement('div'); wrapper.className = 'field';
        var label = document.createElement('label'); label.textContent = addUnit.options[addUnit.selectedIndex].text;
        var input = document.createElement('input'); input.type = 'number'; input.name = name;
        input.className = 'input'; input.min = 0; input.max = data.remaining; input.value = 0;
        input.setAttribute('data-group-unit-count', ''); label.appendChild(input); wrapper.appendChild(label);
        form.querySelector('[data-group-unit-fields]').appendChild(wrapper); input.focus(); sync();
      });
    }
    var control = function (name) { return form.elements.namedItem(name); };
    var hint = capacity
      ? capacity.closest('.field').querySelector('.field-hint')
      : form.querySelector('.group-units-hint');
    function sync() {
      var contract = control('contract'), hall = control('hall'), center = control('center');
      var selected = contract && data.contracts[contract.value];
      var limit = data.remaining;
      if (hall && center) {
        Array.prototype.forEach.call(hall.options, function (option) {
          var row = data.halls[option.value];
          option.hidden = option.disabled = !!row && row.center !== center.value;
          if (option.disabled && option.selected) {
            hall.value = ''; hall.dispatchEvent(new Event('change', {bubbles: true}));
          }
        });
        if (data.halls[hall.value]) { limit = Math.min(limit, data.halls[hall.value].capacity); }
      }
      if (selected) { limit = Math.min(limit, selected.remaining_capacity); }
      var units = qa('[data-group-unit-count]', form);
      var sum = units.reduce(function (total, input) { return total + (Number(input.value) || 0); }, 0);
      if (capacity) { capacity.value = sum; }
      var message = selected && selected.remaining_groups <= 0
        ? 'لا توجد مجموعات متبقية في أمر الإسناد.'
        : units.length && !capacity && sum > limit ? 'مجموع السعة يتجاوز المتاح (' + limit + ').'
        : units.length && !capacity && sum <= 0 ? 'مجموع توزيع الوحدات يجب أن يكون أكبر من صفر.'
        : units.length && capacity && sum !== Number(capacity.value) ? 'مجموع حصص الوحدات يجب أن يساوي سعة المجموعة.' : '';
      if (capacity) {
        capacity.max = limit;
        capacity.setCustomValidity(message);
      } else {
        units.forEach(function (input) { input.setCustomValidity(message); });
      }
      if (hint) {
        hint.textContent = 'المتاح للمجموعة: ' + limit + ' مقعد'
          + (selected ? ' · مجموعات أمر الإسناد المتبقية: ' + selected.remaining_groups : '')
          + (units.length ? ' · السعة: ' + sum : '');
      }
      ['start_date', 'end_date'].forEach(function (name) {
        var input = control(name);
        input.min = selected && selected.start_date > data.start ? selected.start_date : data.start;
        input.max = selected && selected.end_date && selected.end_date < data.end ? selected.end_date : data.end;
      });
    }
    form.addEventListener('input', sync);
    form.addEventListener('change', sync);
    form.addEventListener('submit', function (event) {
      sync();
      var target = capacity || qa('[data-group-unit-count]', form)[0];
      if (target && !target.reportValidity()) { event.preventDefault(); event.stopImmediatePropagation(); }
    }, true);
    sync();
  }
  qa('[data-group-context]').forEach(initGroupForm);

  function initDepends(control) {
    if (control.dataset.dependsBound) { return; }
    var source = doc.getElementById(control.getAttribute('data-depends-on'));
    if (!source) { return; }
    control.dataset.dependsBound = '1';
    var wrapper = control.closest('.field') || control;
    var wanted = (control.getAttribute('data-depends-value') || '').split('|');
    function syncDepends() {
      var match = wanted.indexOf(source.value) !== -1;
      wrapper.hidden = !match;
      control.disabled = !match;
      if (!match && control.value) {
        control.value = '';
        control.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }
    source.addEventListener('change', syncDepends);
    syncDepends();
  }
  function initCascadeTarget(target) {
    var source = doc.getElementById(target.getAttribute('data-filter-source'));
    if (source) { applyCascade(source); }
  }
  qa('[data-depends-on]').forEach(initDepends);
  new MutationObserver(function (mutations) {
    mutations.forEach(function (mutation) {
      Array.prototype.forEach.call(mutation.addedNodes, function (node) {
        if (node.nodeType !== 1) { return; }
        if (node.matches) {
          if (node.matches('[data-reward-policy]')) { initRewardPolicy(node); }
          qa('[data-reward-policy]', node).forEach(initRewardPolicy);
          if (node.matches('[data-group-context]')) { initGroupForm(node); }
          qa('[data-group-context]', node).forEach(initGroupForm);
          if (node.matches('[data-event-plans]')) { initEventForm(node); }
          qa('[data-event-plans]', node).forEach(initEventForm);
          if (node.matches('[data-depends-on]')) { initDepends(node); }
          if (node.matches('select[data-filter-source]')) { initCascadeTarget(node); }
        }
        if (node.querySelectorAll) {
          node.querySelectorAll('[data-depends-on]').forEach(initDepends);
          node.querySelectorAll('select[data-filter-source]').forEach(initCascadeTarget);
        }
      });
    });
  }).observe(doc.documentElement, { childList: true, subtree: true });

  /* ---------------- قوائم الإجراءات ---------------- */
  function closeActionMenus(except) {
    qa('.actions-menu[open]').forEach(function (menu) {
      if (menu !== except) { menu.open = false; }
    });
  }

  function resetActionMenu(menu) {
    var panel = q('.actions-menu-list', menu);
    if (!panel) { return; }
    panel.classList.remove('is-floating');
    panel.removeAttribute('style');
  }

  function positionActionMenu(menu) {
    var summary = q('summary', menu);
    var panel = q('.actions-menu-list', menu);
    if (!summary || !panel) { return; }
    panel.classList.add('is-floating');
    panel.style.right = 'auto';
    var rect = summary.getBoundingClientRect();
    var width = Math.min(panel.offsetWidth, window.innerWidth - 16);
    var height = Math.min(panel.offsetHeight, window.innerHeight - 16);
    var rtl = window.getComputedStyle(html).direction === 'rtl';
    var left = rtl ? rect.left : rect.right - width;
    left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
    var top = rect.bottom + 5;
    if (top + height > window.innerHeight - 8) { top = rect.top - height - 5; }
    top = Math.max(8, Math.min(top, window.innerHeight - height - 8));
    panel.style.left = left + 'px';
    panel.style.top = top + 'px';
  }

  doc.addEventListener('toggle', function (event) {
    var menu = event.target;
    if (!(menu instanceof Element) || !menu.matches('details.actions-menu')) { return; }
    if (menu.open) {
      closeActionMenus(menu);
      window.requestAnimationFrame(function () { positionActionMenu(menu); });
    } else {
      resetActionMenu(menu);
    }
  }, true);

  doc.addEventListener('click', function (event) {
    var target = event.target;
    var menu = target.closest('.actions-menu');
    var keepOpen = menu && target.closest('summary');
    qa('.actions-menu[open]').forEach(function (item) {
      if (item !== menu || !keepOpen) { item.open = false; }
    });
    if (target.closest('[data-modal-open]')) { closeActionMenus(); }
  });

  function repositionActionMenus() {
    qa('.actions-menu[open]').forEach(positionActionMenu);
  }
  window.addEventListener('resize', repositionActionMenus, { passive: true });
  window.addEventListener('scroll', repositionActionMenus, { passive: true, capture: true });

  /* ---------------- فتح صف الجدول ----------------
     الصف الذي يحمل data-row-modal لا ينتقل برابطه بالنقر المفرد — بل يفتح
     نافذته المنبثقة عند النقر المزدوج. لا نستثني <form> هنا لأن جداول كثيرة
     (مثل مراجعة الاحتياجات) تكون داخل نموذج إعادة ترتيب، فيمنع ذلك فتح الصف. */
  doc.addEventListener('click', function (event) {
    var row = event.target.closest('tr[data-row-url], tr[data-row-modal]');
    if (!row) { return; }
    if (event.target.closest('a, button, input, select, textarea, label, summary, details')) { return; }
    if (row.hasAttribute('data-row-modal')) { return; }
    var url = row.getAttribute('data-row-url');
    if (url) { window.location.assign(url); }
  });

  /* ---------------- نماذج التمديد كـ نوافذ منبثقة ----------------
     أي عنصر [data-modal="key"] يُنقل داخل نافذة منبثقة.
     - العنوان يُقرأ من data-modal-title أو من .form-card-head h3/p.
     - الزر يُضاف تلقائيًا إلى أول [data-modal-bar] داخل أقرب [data-modal-scope]،
       أو يربط زر موجود عبر [data-modal-open="key"].
     - [data-modal-autopen] يفتح النافذة عند تحميل الصفحة (حالة التعديل). */
  var CLOSE_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';
  var ADD_RE = /إضافة|ربط|ترشيح|تسجيل|إنشاء|نسخ|تحديث|إرجاع|طلب|جلب/;
  var openBackdrop = null;
  var modalUid = 0;
  var modalOpeners = {};

  function openModalByKey(key) {
    var opener = key && modalOpeners[key];
    if (!opener) { return false; }
    opener();
    return true;
  }

  /* يثبّت حاوية أزرار النموذج كفوتر للمودال: تُنقل خارج <form> وخارج
     .modal-body إلى آخر .modal (مثل .modal-foot) فتبقى ظاهرة خارج منطقة
     السكرول، ويُربط زر الإرسال بالفورم عبر form= فيستمر الإرسال والتحقق
     من أخطاء النموذج دون تغيير. */
  /* أي نافذة منبثقة يجب أن تحمل زر إلغاء/خروج في الفوتر على الجهة المقابلة
     لزر الحفظ. نضيفه مرة واحدة فقط، ونحوّل أي رابط إلغاء موجود مسبقًا إلى
     زر إغلاق بدل مغادرة الصفحة. */
  var CANCEL_LABELS = /^(إلغاء|إغلاق|خروج|رجوع|تراجع)$/;
  function ensureModalCancel(actions) {
    if (!actions || q('[data-modal-cancel]', actions)) { return; }
    var existing = null;
    qa('a, button', actions).forEach(function (el) {
      if (existing) { return; }
      if (el.hasAttribute('data-modal-close')) { existing = el; return; }
      if (CANCEL_LABELS.test((el.textContent || '').trim())) { existing = el; }
    });
    if (existing) {
      if (!existing.hasAttribute('data-modal-close')) {
        existing.setAttribute('data-modal-close', '');
      }
      return;
    }
    var cancel = doc.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn btn-ghost';
    cancel.setAttribute('data-modal-cancel', '');
    cancel.textContent = 'إلغاء';
    actions.appendChild(cancel);
  }

  function pinModalActions(body) {
    var modal = body.parentElement;
    if (modal && modal.classList.contains('modal')) {
      var stale = modal.querySelector('.modal-actions-pin');
      if (stale) { stale.remove(); }
    }
    var form = q('form', body);
    //Some forms have several .form-actions blocks (e.g. «add item» + submit) —
    // pin the one that actually holds the submit button, not just the first.
    var actions = null;
    var scope = form || body;
    qa('.form-actions, .form-card-foot', scope).forEach(function (el) {
      if (!actions && q('button[type="submit"], input[type="submit"]', el)) { actions = el; }
    });
    if (!actions) { actions = q('.form-actions, .form-card-foot', scope); }
    if (!modal || !modal.classList.contains('modal')) { return; }
    if (!actions) {
      actions = doc.createElement('div');
      actions.className = 'form-actions';
    }
    if (form) {
      if (!form.id) { form.id = 'mf-' + (++modalUid); }
      qa('button[type="submit"], input[type="submit"]', actions).forEach(function (submit) {
        submit.setAttribute('form', form.id);
      });
    }
    ensureModalCancel(actions);
    actions.classList.add('modal-actions-pin');
    modal.appendChild(actions);
  }

  qa('[data-modal]').forEach(function (card) {
    var key = card.getAttribute('data-modal');
    var scope = card.closest('[data-modal-scope]');
    var titles = q('.form-card-head .titles', card);
    var headH3 = titles ? q('h3', titles) : null;
    var headP = titles ? q('p', titles) : null;
    var title = card.getAttribute('data-modal-title') || (headH3 ? headH3.textContent.trim() : '') || key;
    var subtitle = headP ? headP.textContent.trim() : '';

    var backdrop = doc.createElement('div');
    backdrop.className = 'modal-backdrop';
    backdrop.hidden = true;
    var modal = doc.createElement('div');
    modal.className = 'modal' + (card.hasAttribute('data-modal-wide') ? ' wide' : '');
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');

    var head = doc.createElement('div');
    head.className = 'modal-head';
    var titleWrap = doc.createElement('div');
    titleWrap.className = 'titles';
    var h3 = doc.createElement('h3');
    h3.textContent = title;
    titleWrap.appendChild(h3);
    if (subtitle) {
      var sub = doc.createElement('p');
      sub.textContent = subtitle;
      titleWrap.appendChild(sub);
    }
    head.appendChild(titleWrap);
    var closeBtn = doc.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'icon-btn';
    closeBtn.title = 'إغلاق';
    closeBtn.setAttribute('aria-label', 'إغلاق');
    closeBtn.innerHTML = CLOSE_SVG;
    head.appendChild(closeBtn);

    var body = doc.createElement('div');
    body.className = 'modal-body';
    modal.appendChild(head);
    modal.appendChild(body);
    backdrop.appendChild(modal);

    function openModal() {
      qa('.modal-backdrop').forEach(function (other) { other.hidden = true; });
      backdrop.hidden = false;
      openBackdrop = backdrop;
      var first = q('input:not([type=hidden]), select, textarea, button[type=submit]', body);
      if (first) { setTimeout(function () { first.focus(); }, 60); }
    }
    function closeModal() {
      backdrop.hidden = true;
      if (openBackdrop === backdrop) { openBackdrop = null; }
    }
    closeBtn.addEventListener('click', closeModal);
    backdrop.addEventListener('click', function (event) {
      if (event.target === backdrop) { closeModal(); }
    });
    modalOpeners[key] = openModal;

    if (card.classList.contains('form-card')) {
      qa('.form-card-head', card).forEach(function (node) { node.remove(); });
      while (card.firstChild) { body.appendChild(card.firstChild); }
      card.remove();
    } else {
      body.appendChild(card);
    }
    pinModalActions(body);
    doc.body.appendChild(backdrop);

    // شريط معلومات الحدث يُثبَّت بين هيدر المودال ومنطقة السكرول — لا يغطّي الحقول
    var facts = q('.event-facts', body);
    if (facts) { modal.insertBefore(facts, body); }

    var hasTrigger = false;
    qa('[data-modal-open="' + key + '"]').forEach(function (trigger) {
      hasTrigger = true;
      trigger.addEventListener('click', function (event) {
        event.preventDefault();
        openModal();
        var preset = trigger.getAttribute('data-modal-preset');
        if (preset) {
          try {
            var values = JSON.parse(preset);
            Object.keys(values).forEach(function (name) {
              var field = body.querySelector('[name="' + name + '"]');
              if (field) { field.value = values[name]; }
            });
          } catch (err) { /* ignore malformed preset */ }
        }
      });
    });
    if (!hasTrigger && scope) {
      var bar = q('[data-modal-bar]', scope);
      if (bar) {
        var actions = q('.toolbar-actions', bar);
        if (!actions) {
          actions = doc.createElement('span');
          actions.className = 'toolbar-actions';
          bar.appendChild(actions);
        }
        var btn = doc.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-sm ' + (ADD_RE.test(title) ? 'btn-primary' : 'btn-ghost');
        btn.textContent = title;
        btn.addEventListener('click', openModal);
        actions.appendChild(btn);
      }
    }
    if (card.hasAttribute('data-modal-autopen')) { openModal(); }
  });

  /* نقر مزدوج مفوَّض على أي صف يحمل data-row-modal — يعمل مع الجداول
     المحقونة لاحقًا، ومع الجداول الموضوعة داخل <form> (إعادة ترتيب الاحتياجات). */
  doc.addEventListener('dblclick', function (event) {
    var row = event.target.closest('tr[data-row-modal]');
    if (!row) { return; }
    if (event.target.closest('a, button, input, select, textarea, label, summary, details')) { return; }
    openModalByKey(row.getAttribute('data-row-modal'));
  });

  qa('[data-modal-bar]').forEach(function (bar) {
    if (!bar.children.length) { bar.hidden = true; }
  });

  doc.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && openBackdrop) { openBackdrop.hidden = true; openBackdrop = null; }
  });

  /* ---------------- نماذج الإضافة/التعديل كـ نوافذ منبثقة ----------------
     [data-form-modal] على رابط أو زر يفتح نموذج المورد في نافذة بدل صفحة كاملة.
     - يُجلب {url}?modal=1 فيُرجع النموذج فقط (جزء HTML بدون تخطيط).
     - الإرسال عبر fetch؛ الرد JSON {ok,redirect} للنجاح أو HTML بأخطاء يُعرض في المكان.
     - مع ?fix_<field>=<value> يُثبَّت الحقل ويُرسل كقيمة مخفية (مثل مركز القاعة). */
  var remoteBackdrop = null;
  var remoteBody = null;
  var remoteTitle = null;
  var remoteSubtitle = null;

  function csrfToken() {
    var meta = doc.querySelector('meta[name="csrf-token"]');
    if (meta) { return meta.content; }
    var match = doc.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  function ensureRemoteModal() {
    if (remoteBackdrop) { return; }
    remoteBackdrop = doc.createElement('div');
    remoteBackdrop.className = 'modal-backdrop';
    remoteBackdrop.hidden = true;
    var modal = doc.createElement('div');
    modal.className = 'modal wide';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    var head = doc.createElement('div');
    head.className = 'modal-head';
    var titles = doc.createElement('div');
    titles.className = 'titles';
    remoteTitle = doc.createElement('h3');
    titles.appendChild(remoteTitle);
    remoteSubtitle = doc.createElement('p');
    remoteSubtitle.hidden = true;
    titles.appendChild(remoteSubtitle);
    head.appendChild(titles);
    var closeBtn = doc.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'icon-btn';
    closeBtn.title = 'إغلاق';
    closeBtn.setAttribute('aria-label', 'إغلاق');
    closeBtn.innerHTML = CLOSE_SVG;
    head.appendChild(closeBtn);
    remoteBody = doc.createElement('div');
    remoteBody.className = 'modal-body';
    modal.appendChild(head);
    modal.appendChild(remoteBody);
    remoteBackdrop.appendChild(modal);
    doc.body.appendChild(remoteBackdrop);
    closeBtn.addEventListener('click', function () { remoteBackdrop.hidden = true; });
    remoteBackdrop.addEventListener('click', function (event) {
      if (event.target === remoteBackdrop) { remoteBackdrop.hidden = true; }
    });
  }

  function remoteReturnUrl(trigger) {
    var embed = trigger.closest('[data-embed]');
    var ret = embed && embed.getAttribute('data-return')
      ? embed.getAttribute('data-return')
      : location.pathname + location.search;
    // زر داخل لوحة تبويبات: الـ data-return يُرسم قبل مزامنة ?tab= بالـ JS —
    // نضبطه على التاب النشط فعليًا حتى يعود الحفظ لنفس التاب.
    var pane = trigger.closest('[data-tab-pane]');
    if (pane) {
      var parts = ret.split('?');
      var params = new URLSearchParams(parts[1] || '');
      params.set('tab', pane.getAttribute('data-tab-pane'));
      ret = parts[0] + '?' + params.toString();
    }
    return ret;
  }

  function openRemoteForm(trigger) {
    ensureRemoteModal();
    var url = trigger.getAttribute('data-url') || trigger.getAttribute('href') || '';
    if (!url || url.charAt(0) === '#') { return; }
    remoteTitle.textContent = trigger.getAttribute('data-modal-title') ||
      (trigger.textContent || '').trim() || 'نموذج';
    remoteBody.innerHTML = '<div class="ta-center muted embed-loading">جارٍ تحميل النموذج…</div>';
    remoteBackdrop.hidden = false;
    var sep = url.indexOf('?') === -1 ? '?' : '&';
    var full = url + sep + 'modal=1';
    var ret = trigger.hasAttribute('data-follow-redirect') ? '' : remoteReturnUrl(trigger);
    if (full.indexOf('next=') === -1 && ret) { full += '&next=' + encodeURIComponent(ret); }
    fetch(full, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.text(); })
      .then(function (html) {
        if (/<html[\s>]/i.test(html)) {
          remoteBody.innerHTML = '<div class="alert alert-error">تعذر فتح النموذج — ربما لا تملك الصلاحية أو أن العنصر لم يعد قابلاً للتعديل.</div>';
          return;
        }
        remoteBody.innerHTML = html;
        var facts = q('.event-facts', remoteBody);
        if (facts && remoteBody.parentNode) { remoteBody.parentNode.insertBefore(facts, remoteBody); }
        runScripts(remoteBody);
        pinModalActions(remoteBody);
        // العنوان/الوصف الدقيق للسجل يُقرأ من بيانات النموذج نفسه (مثل «تعديل قاعة: …»)
        var metaTitle = q('[data-remote-title]', remoteBody);
        if (metaTitle) {
          remoteTitle.textContent = metaTitle.textContent.trim() || remoteTitle.textContent;
          var metaSub = q('[data-remote-subtitle]', remoteBody);
          if (metaSub && metaSub.textContent.trim()) {
            remoteSubtitle.textContent = metaSub.textContent.trim();
            remoteSubtitle.hidden = false;
          } else {
            remoteSubtitle.hidden = true;
          }
        }
      })
      .catch(function () {
        remoteBody.innerHTML = '<div class="alert alert-error">تعذر تحميل النموذج، حاول مرة أخرى.</div>';
      });
  }

  function remoteFormError(message) {
    var note = doc.createElement('div');
    note.className = 'alert alert-error';
    note.textContent = message;
    remoteBody.insertBefore(note, remoteBody.firstChild);
  }

  /* innerHTML لا ينفّذ <script> — يُعاد إنشاؤها لتنفيذها بعد حقن أي جزء HTML.
     الـ nonce داخل الجزءcame من طلب الـ fetch المنفصل فلا يطابق سياسة CSP
     الخاصة بالمستند — نستخدم nonce الصفحة نفسها المقروء من <html>. */
  var pageNonce = doc.documentElement.getAttribute('data-csp-nonce') || '';
  function runScripts(container) {
    qa('script', container).forEach(function (old) {
      var script = doc.createElement('script');
      Array.prototype.forEach.call(old.attributes, function (attr) {
        script.setAttribute(attr.name, attr.value);
      });
      if (pageNonce) { script.setAttribute('nonce', pageNonce); }
      script.textContent = old.textContent;
      old.parentNode.replaceChild(script, old);
    });
  }

  doc.addEventListener('click', function (event) {
    var modalTrigger = event.target.closest('[data-form-modal]');
    if (modalTrigger) {
      event.preventDefault();
      openRemoteForm(modalTrigger);
      return;
    }
    var closer = event.target.closest('[data-modal-close], [data-modal-cancel]');
    if (closer) {
      event.preventDefault();
      var backdrop = closer.closest('.modal-backdrop');
      if (backdrop) {
        backdrop.hidden = true;
        if (openBackdrop === backdrop) { openBackdrop = null; }
      }
      if (remoteBackdrop) { remoteBackdrop.hidden = true; }
    }
  });

  doc.addEventListener('submit', function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-remote-form')) { return; }
    event.preventDefault();
    var submitBtn = event.submitter || form.querySelector('button[type="submit"]');
    if (!submitBtn) {
      // زر الإرسال قد يكون في حاوية الأزرار المثبّتة خارج الفورم (form=)
      var modalRoot = form.closest('.modal-backdrop');
      if (modalRoot) {
        submitBtn = modalRoot.querySelector('.modal-actions-pin button[type="submit"]');
      }
    }
    if (submitBtn) { submitBtn.disabled = true; }
    var formData = new FormData(form);
    // زر الإرسال المضغوط قد يحمل name/value (مثل action=draft|submit) —
    // FormData لا يلتقطه تلقائيًا فنضيفه صراحة
    if (event.submitter && event.submitter.name) {
      formData.append(event.submitter.name, event.submitter.value);
    }
    fetch(form.getAttribute('action') || form.action, {
      method: 'POST',
      body: formData,
      headers: { 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
    }).then(function (response) {
      var type = response.headers.get('content-type') || '';
      if (type.indexOf('application/json') !== -1) {
        return response.json().then(function (data) { return { json: data }; });
      }
      return response.text().then(function (html) { return { html: html }; });
    }).then(function (result) {
      if (result.json) {
        if (result.json.ok && result.json.redirect) {
          location.assign(result.json.redirect);
          return;
        }
        if (result.json.html) {
          remoteBody.innerHTML = result.json.html;
          runScripts(remoteBody);
          pinModalActions(remoteBody);
        } else {
          remoteFormError(result.json.error || 'تعذر حفظ البيانات.');
        }
      } else if (result.html) {
        remoteBody.innerHTML = result.html;
        runScripts(remoteBody);
        pinModalActions(remoteBody);
      }
      if (submitBtn) { submitBtn.disabled = false; }
    }).catch(function () {
      if (submitBtn) { submitBtn.disabled = false; }
      remoteFormError('تعذر حفظ البيانات، تحقق من الاتصال وحاول مرة أخرى.');
    });
  });

  doc.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && remoteBackdrop && !remoteBackdrop.hidden) {
      remoteBackdrop.hidden = true;
    }
  });

  /* ---------------- جداول مضمّنة داخل صفحات التفاصيل ----------------
     [data-embed] يجلب جزء الجدول من data-src ويحقنه في [data-embed-body].
     روابط التصفية/الترتيب/الترقيم النسبيّة (?params) تُعترض وتُجلب بدل مغادرة الصفحة. */
  function loadEmbed(box) {
    var body = q('[data-embed-body]', box);
    var src = box.getAttribute('data-src');
    if (!body || !src || box.getAttribute('data-loaded') === 'true'
        || box.getAttribute('data-loading') === 'true') { return; }
    box.setAttribute('data-loading', 'true');
    fetch(src, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.ok ? r.text() : Promise.reject(); })
      .then(function (html) {
        body.innerHTML = html;
        box.setAttribute('data-loaded', 'true');
        box.removeAttribute('data-loading');
      })
      .catch(function () {
        box.removeAttribute('data-loading');
        body.innerHTML = '<div class="alert alert-error">تعذر تحميل الجدول، حاول تحديث الصفحة.</div>';
      });
  }

  qa('[data-embed]').forEach(function (box) {
    if (!box.hasAttribute('data-lazy')) { loadEmbed(box); }
  });

  doc.addEventListener('click', function (event) {
    var body = event.target.closest('[data-embed-body]');
    if (!body) { return; }
    var embed = body.closest('[data-embed]');
    var src = embed ? embed.getAttribute('data-src') : '';
    if (!src) { return; }
    var link = event.target.closest('a[href]');
    if (!link || !body.contains(link)) { return; }
    if (link.hasAttribute('data-form-modal') || link.target) { return; }
    var href = link.getAttribute('href') || '';
    if (href.indexOf('export=') !== -1) { return; }
    var url = '';
    if (link.hasAttribute('data-dt-reset')) {
      url = src;
    } else if (href.charAt(0) === '?') {
      var target = new URL(src, window.location.href);
      var changes = new URLSearchParams(href.slice(1));
      changes.forEach(function (value, key) { target.searchParams.set(key, value); });
      url = target.toString();
    } else if (href === src || href.indexOf(src + '?') === 0 || href.indexOf(src + '#') === 0) {
      url = href;
    }
    if (!url) { return; }
    event.preventDefault();
    fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.ok ? r.text() : Promise.reject(); })
      .then(function (html) { body.innerHTML = html; })
      .catch(function () { /* نبقي المحتوى الحالي عند الفشل */ });
  });

  /* ---------------- تبويبات عميلية بدون إعادة تحميل ----------------
     حاوية [data-tabs] فيها أزرار [data-tab] وألواح [data-tab-pane].
     يبدّل المحتوى فورًا، يزامن ?tab= في الرابط عبر history.replaceState،
     ويقرأ ?tab= الموجود عند فتح الصفحة. */
  qa('[data-tabs]').forEach(function (root) {
    var buttons = Array.prototype.slice.call(root.querySelectorAll('[data-tab]'));
    var panes = Array.prototype.slice.call(root.querySelectorAll('[data-tab-pane]'));
    if (!buttons.length || !panes.length) { return; }
    function activate(name, syncUrl) {
      closeActionMenus();
      var found = panes.some(function (p) { return p.getAttribute('data-tab-pane') === name; });
      if (!found) { name = panes[0].getAttribute('data-tab-pane'); }
      buttons.forEach(function (b) {
        var on = b.getAttribute('data-tab') === name;
        b.classList.toggle('on', on);
        b.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      panes.forEach(function (p) { p.hidden = p.getAttribute('data-tab-pane') !== name; });
      var activePane = panes.filter(function (p) { return !p.hidden; })[0];
      if (activePane) { qa('[data-embed][data-lazy]', activePane).forEach(loadEmbed); }
      if (syncUrl) {
        var params = new URLSearchParams(window.location.search);
        params.set('tab', name);
        window.history.replaceState(null, '', window.location.pathname + '?' + params.toString());
      }
    }
    buttons.forEach(function (b) {
      b.addEventListener('click', function () { activate(b.getAttribute('data-tab'), true); });
    });
    var wanted = new URLSearchParams(window.location.search).get('tab');
    if (wanted) { activate(wanted, false); }
  });

  /* ---------------- أشرطة التقدم المعلنة بـ data-progress ----------------
     <span data-progress="42%"> — يضبط العرض دون أنماط مضمّنة في القوالب. */
  qa('[data-progress]').forEach(function (bar) {
    var value = bar.getAttribute('data-progress') || '0%';
    bar.style.width = value;
  });
}());
