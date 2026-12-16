(function () {
  'use strict';
  var workspace = document.querySelector('[data-plan-workspace]');
  if (!workspace) { return; }
  var editable = workspace.getAttribute('data-plan-editable') === '1';
  var board = document.querySelector('[data-items-board]');
  var pool = document.querySelector('[data-pool-list]');
  var addForm = document.querySelector('form[data-add-form]');
  var editForm = document.querySelector('form[data-edit-form]');
  var toast = document.querySelector('[data-plan-toast]');
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  var planStart = workspace.getAttribute('data-plan-start') || '';
  var planEnd = workspace.getAttribute('data-plan-end') || '';
  var poolUrl = pool && pool.getAttribute('data-pool-url');
  var dragPayload = null;
  var toastTimer = null;

  function iconNode(name) {
    var template = document.querySelector('template[data-icon-template="' + name + '"]');
    return template && template.content.firstElementChild
      ? template.content.firstElementChild.cloneNode(true)
      : document.createTextNode('');
  }

  function textElement(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    node.textContent = text == null ? '' : String(text);
    return node;
  }

  function setMeter(bar, value) {
    var number = parseFloat(value);
    if (isNaN(number)) { number = 0; }
    bar.style.width = Math.max(0, Math.min(100, number)) + '%';
  }

  function initMeters(root) {
    (root || document).querySelectorAll('[data-meter]').forEach(function (bar) {
      setMeter(bar, bar.getAttribute('data-meter'));
    });
  }

  initMeters(document);

  function showToast(message, kind) {
    if (!toast) { return; }
    toast.textContent = message;
    toast.className = 'pl-toast' + (kind ? ' ' + kind : '');
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toast.hidden = true; }, 4600);
  }

  function openModal(key) {
    var trigger = document.querySelector('[data-modal-open="' + key + '"]');
    if (trigger) { trigger.click(); }
  }

  function setVal(form, name, value) {
    var el = form.querySelector('[name="' + name + '"]');
    if (!el) { return; }
    el.value = value == null ? '' : value;
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function list(value) {
    return String(value || '').split(',').filter(Boolean);
  }

  function unique(values) {
    return values.filter(function (value, index) {
      return value && values.indexOf(value) === index;
    });
  }

  function formNeed(cb) {
    return {
      id: cb.value,
      code: cb.getAttribute('data-need-code') || '',
      title: cb.getAttribute('data-need-title') || '',
      category: cb.getAttribute('data-need-category') || '',
      program: cb.getAttribute('data-need-program') || '',
      missing: cb.getAttribute('data-need-missing') === '1',
      remaining: parseInt(cb.getAttribute('data-need-remaining'), 10) || 0,
      cap: parseInt(cb.getAttribute('data-need-cap'), 10) || 0,
      jobs: list(cb.getAttribute('data-need-jobs'))
    };
  }

  var metaCache = null;
  function needMeta() {
    if (metaCache) { return metaCache; }
    var map = {};
    document.querySelectorAll('[data-need-card]').forEach(function (card) {
      map[card.getAttribute('data-need-id')] = {
        id: card.getAttribute('data-need-id'),
        code: card.getAttribute('data-need-code') || '',
        title: card.getAttribute('data-need-title') || '',
        category: card.getAttribute('data-need-category') || '',
        program: card.getAttribute('data-need-program') || '',
        missing: card.getAttribute('data-need-missing') === '1',
        remaining: parseInt(card.getAttribute('data-need-remaining'), 10) || 0,
        cap: parseInt(card.getAttribute('data-need-cap'), 10) || 0,
        jobs: list(card.getAttribute('data-need-jobs'))
      };
    });
    metaCache = map;
    return map;
  }

  function checkedNeeds(form) {
    var needs = [];
    form.querySelectorAll('input[name="need"]:checked').forEach(function (cb) {
      needs.push(formNeed(cb));
    });
    return needs;
  }

  function allocationInput(form, needId) {
    return form.querySelector('input[name="alloc_' + needId + '"]');
  }

  function sumAllocations(form) {
    var sum = 0;
    form.querySelectorAll('input[name="need"]:checked').forEach(function (cb) {
      var input = allocationInput(form, cb.value);
      sum += parseInt(input && input.value, 10) || 0;
    });
    return sum;
  }

  function updateAllocSummary(form) {
    var summary = form.querySelector('[data-alloc-summary]');
    var sum = sumAllocations(form);
    if (summary) {
      summary.textContent = 'المستهدف من الاحتياجات: ' + sum;
      summary.className = 'pl-alloc-summary' + (sum > 0 ? ' ok' : '');
    }
  }

  function syncSourceFields(form) {
    var initiative = (form.querySelector('[name="source_type"]') || {}).value === 'CentralInitiative';
    form.querySelectorAll('[data-initiative-field]').forEach(function (field) {
      field.hidden = !initiative;
      field.querySelectorAll('input, select, textarea').forEach(function (input) {
        input.disabled = !initiative;
      });
    });
    var title = form.querySelector('[name="title"]');
    if (title) { title.required = initiative; }
    var titleReq = form.querySelector('[data-title-req]');
    if (titleReq) { titleReq.hidden = !initiative; }
    var program = form.querySelector('[name="program"]');
    if (program) { program.required = initiative; }
    var needFields = form.querySelector('[data-needs-field]');
    if (needFields) {
      needFields.hidden = initiative;
      if (initiative) {
        needFields.querySelectorAll('input').forEach(function (input) {
          input.disabled = true;
        });
      }
    }
  }

  function rememberBaseDisabled(form) {
    form.querySelectorAll('input[name="need"]').forEach(function (cb) {
      if (!cb.hasAttribute('data-base-disabled')) {
        cb.setAttribute('data-base-disabled', cb.disabled ? '1' : '0');
      }
    });
  }

  function syncNeedTitle(form, chosen) {
    var title = form.querySelector('[name="title"]');
    if (!title) { return; }
    var initiative = (form.querySelector('[name="source_type"]') || {}).value === 'CentralInitiative';
    var auto = form.getAttribute('data-title-auto');
    if (chosen.length) {
      var first = chosen.slice().sort(function (a, b) {
        return a.code < b.code ? -1 : (a.code > b.code ? 1 : 0);
      })[0];
      var desired = first.title || '';
      var current = title.value.trim();
      if (desired && (!current || current === auto)) {
        title.value = desired;
        form.setAttribute('data-title-auto', desired);
      }
    } else if (!initiative && !title.value.trim()) {
      form.removeAttribute('data-title-auto');
    }
  }

  function setJobsLocked(form, locked, ids) {
    var select = form.querySelector('select[name="jobs"]');
    if (!select) { return; }
    var holder = form.querySelector('[data-jobs-lock]');
    if (locked) {
      if (!holder) {
        holder = document.createElement('div');
        holder.setAttribute('data-jobs-lock', '');
        holder.hidden = true;
        select.parentNode.appendChild(holder);
      }
      holder.textContent = '';
      (ids || []).forEach(function (id) {
        var input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'jobs';
        input.value = id;
        holder.appendChild(input);
      });
      select.disabled = true;
      select.classList.add('is-locked');
    } else {
      if (holder) { holder.remove(); }
      select.disabled = false;
      select.classList.remove('is-locked');
    }
    var hint = form.querySelector('[data-jobs-lock-hint]');
    if (hint) { hint.hidden = !locked; }
  }

  function syncNeedJobs(form, chosen) {
    var ids = unique(chosen.reduce(function (all, need) {
      return all.concat(need.jobs);
    }, []));
    var emptyHint = form.querySelector('[data-jobs-empty-hint]');
    if (emptyHint) { emptyHint.hidden = !chosen.length || !!ids.length; }
    if (chosen.length && ids.length) {
      fillJobs(form, ids);
      setJobsLocked(form, true, ids);
    } else {
      if (form.querySelector('[data-jobs-lock]')) { fillJobs(form, []); }
      setJobsLocked(form, false, []);
    }
  }

  function syncNeeds(form) {
    var initiative = (form.querySelector('[name="source_type"]') || {}).value === 'CentralInitiative';
    if (initiative) {
      form.querySelectorAll('input[name="need"]').forEach(function (cb) {
        cb.checked = false;
        var input = allocationInput(form, cb.value);
        if (input) { input.value = ''; }
      });
    }
    var chosen = checkedNeeds(form);
    var group = chosen.length ? chosen[0] : null;
    form.querySelectorAll('input[name="need"]').forEach(function (cb) {
      var baseDisabled = cb.getAttribute('data-base-disabled') === '1';
      var conflict = false;
      if (group && !cb.checked) {
        var category = cb.getAttribute('data-need-category') || '';
        var program = cb.getAttribute('data-need-program') || '';
        conflict = !!((group.category && category && group.category !== category)
          || (group.program && program && group.program !== program));
      }
      cb.disabled = initiative || baseDisabled || conflict;
      cb.required = false;
      var row = cb.closest('[data-need-row]');
      if (row) { row.classList.toggle('is-conflict', conflict); }
      var input = allocationInput(form, cb.value);
      if (input) {
        input.disabled = initiative || !cb.checked;
        input.required = cb.checked;
        input.max = (parseInt(cb.getAttribute('data-need-remaining'), 10) || 0)
          + (parseInt((form._originalNeeds || {})[cb.value], 10) || 0);
      }
    });

    var programSelect = form.querySelector('[name="program"]');
    if (programSelect) {
      if (group && group.program) {
        if (String(programSelect.value) !== String(group.program)) {
          setVal(form, 'program', group.program);
        }
      }
    }

    syncNeedTitle(form, chosen);
    syncNeedJobs(form, chosen);
    syncSourceFields(form);
    updateAllocSummary(form);
  }

  function fillProgram(form, programId) {
    setVal(form, 'program', programId || '');
  }

  function fillJobs(form, ids) {
    var select = form.querySelector('select[name="jobs"]');
    if (!select) { return; }
    var wanted = (ids || []).map(String);
    Array.prototype.forEach.call(select.options, function (opt) {
      opt.selected = wanted.indexOf(String(opt.value)) !== -1;
    });
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function fillUnits(form, codes) {
    var picker = form.querySelector('[data-org-picker]');
    if (!picker) { return; }
    if (!picker._orgPicker && window.OrgPicker) { window.OrgPicker.init(picker); }
    if (picker._orgPicker) { picker._orgPicker.setValue(codes || []); }
  }

  function itemMatchesNeed(item, need) {
    if (!item || !need) { return true; }
    var category = item.getAttribute('data-item-category') || '';
    var program = item.getAttribute('data-item-program') || '';
    if (category && need.category && String(category) !== String(need.category)) { return false; }
    if (program && need.program && String(program) !== String(need.program)) { return false; }
    return true;
  }

  function appendCompatible(form, need) {
    var chosen = checkedNeeds(form);
    if (chosen.length) {
      return chosen.every(function (current) {
        if (!current.category || !need.category) { return false; }
        return String(current.category) === String(need.category)
          && String(current.program) === String(need.program);
      });
    }
    var programSelect = form.querySelector('[name="program"]');
    if (programSelect && programSelect.value && need.program) {
      return String(programSelect.value) === String(need.program);
    }
    return true;
  }

  function resetForm(form) {
    if (!form) { return; }
    form.reset();
    form._originalNeeds = {};
    form.removeAttribute('data-title-auto');
    form.querySelectorAll('input, select, textarea').forEach(function (el) {
      el.disabled = false;
    });
    var itemId = form.querySelector('[data-edit-item-id]');
    if (itemId) { itemId.value = ''; }
    setVal(form, 'source_type', 'Need');
    setVal(form, 'delivery_type', 'Internal');
    setVal(form, 'priority', 'Medium');
    setVal(form, 'target_count', '1');
    setVal(form, 'groups_count', '1');
    setVal(form, 'estimated_cost', '0');
    setVal(form, 'period_from', planStart);
    setVal(form, 'period_to', planEnd);
    form.querySelectorAll('input[name="need"]').forEach(function (cb) {
      cb.checked = false;
      var input = allocationInput(form, cb.value);
      if (input) { input.value = ''; }
    });
    fillUnits(form, []);
    fillJobs(form, []);
    var lock = form.parentElement && form.parentElement.querySelector('[data-event-lock-note]');
    if (lock) { lock.hidden = true; }
    form.removeAttribute('data-event-locked');
    syncNeeds(form);
  }

  function applyNeedToForm(form, need, append) {
    if (!form || !need) { return false; }
    if (need.missing) {
      showToast('هذا الاحتياج بلا تصنيف أو برنامج؛ استكمل بياناته أولًا.', 'danger');
      return false;
    }
    var cb = form.querySelector('input[name="need"][value="' + need.id + '"]');
    if (!cb) {
      showToast('هذا الاحتياج غير متاح للتوزيع في الخطة الحالية.', 'danger');
      return false;
    }
    if (append && !appendCompatible(form, need)) {
      showToast('لا يمكن جمع احتياجات من تصنيف أو برنامج مختلف في بند واحد.', 'danger');
      return false;
    }
    if (append) {
      if (cb.checked) {
        showToast('الاحتياج مضاف بالفعل إلى هذا البند.');
        return false;
      }
      cb.checked = true;
      cb.disabled = false;
      var existing = allocationInput(form, need.id);
      if (existing) {
        existing.value = need.remaining > 0 ? need.remaining : (need.cap || 1);
        existing.disabled = false;
      }
    } else {
      form.querySelectorAll('input[name="need"]').forEach(function (input) {
        input.checked = false;
        var num = allocationInput(form, input.value);
        if (num) { num.value = ''; }
      });
      cb.checked = true;
      cb.disabled = false;
      var value = need.remaining > 0 ? need.remaining : (need.cap || 1);
      var field = allocationInput(form, need.id);
      if (field) { field.value = value; field.disabled = false; }
      setVal(form, 'period_from', planStart);
      setVal(form, 'period_to', planEnd);
      fillProgram(form, need.program);
    }
    setVal(form, 'source_type', 'Need');
    syncNeeds(form);
    updateAllocSummary(form);
    return true;
  }

  function applyEditData(form, button) {
    var data;
    try { data = JSON.parse(button.getAttribute('data-item')); } catch (e) { return; }
    if (!form) { return; }
    resetForm(form);
    rememberBaseDisabled(form);
    form._originalNeeds = data.needs || {};
    var itemId = form.querySelector('[data-edit-item-id]');
    if (itemId) { itemId.value = button.getAttribute('data-item-id') || ''; }
    setVal(form, 'program', data.program || '');
    setVal(form, 'title', data.title || '');
    form.removeAttribute('data-title-auto');
    setVal(form, 'delivery_type', data.delivery_type || 'Internal');
    setVal(form, 'target_count', data.target_count || 1);
    setVal(form, 'groups_count', data.groups_count || 1);
    setVal(form, 'priority', data.priority || 'Medium');
    setVal(form, 'period_from', data.period_from || '');
    setVal(form, 'period_to', data.period_to || '');
    setVal(form, 'estimated_cost', data.estimated_cost || '');
    setVal(form, 'notes', data.notes || '');
    setVal(form, 'source_type', data.source_type || 'Need');
    setVal(form, 'initiative_reason', data.initiative_reason || '');
    fillUnits(form, data.units || []);
    fillJobs(form, data.jobs || []);
    form.querySelectorAll('input[name="need"]').forEach(function (cb) {
      var alloc = data.needs ? data.needs[cb.value] : undefined;
      cb.checked = alloc !== undefined && alloc !== null;
      var input = allocationInput(form, cb.value);
      if (input) { input.value = cb.checked ? alloc : ''; }
    });
    var locked = !!data.has_events;
    form.setAttribute('data-event-locked', locked ? '1' : '0');
    var lockNote = form.parentElement && form.parentElement.querySelector('[data-event-lock-note]');
    if (lockNote) { lockNote.hidden = !locked; }
    syncNeeds(form);
    if (locked) {
      form.querySelector('[name="source_type"]').disabled = true;
      form.querySelectorAll('[name="period_from"], [name="period_to"]').forEach(function (field) {
        field.disabled = true;
      });
      form.querySelectorAll('input[name="need"]:checked').forEach(function (cb) {
        cb.disabled = true;
        var input = allocationInput(form, cb.value);
        if (input) { input.disabled = true; }
      });
      if (data.source_type === 'CentralInitiative') {
        form.querySelectorAll('[data-initiative-field] input, [data-initiative-field] select, [data-initiative-field] textarea')
          .forEach(function (field) { field.disabled = true; });
      }
    }
  }

  /* ---------- الاحتياجات: بحث وتصفية سيرفر-side ----------
     البحث والتصفية بالأولوية يتمان على كامل القائمة عبر /need-pool/
     وليس على البطاقات المحمّلة فقط — حتى لا تختفي نتائج "تحميل المزيد". */
  var poolSearch = document.querySelector('[data-pool-search]');
  var poolEmpty = document.querySelector('[data-pool-empty]');
  var poolQuery = '';
  var poolPriority = 'all';
  var poolDebounce = null;
  var poolReqSeq = 0;

  /* ---------- Load-more للاحتياجات ---------- */
  var loadMoreWrap = document.querySelector('[data-pool-load-more]');
  var loadMoreBtn = document.querySelector('[data-load-more-btn]');

  function buildNeedCard(card) {
    var article = document.createElement('article');
    article.className = 'pl-need' + (card.remaining ? '' : ' done');
    article.setAttribute('data-need-card', '');
    article.setAttribute('data-need-id', card.id);
    article.setAttribute('data-need-code', card.code);
    article.setAttribute('data-need-title', card.title);
    article.setAttribute('data-need-category', card.category_id || '');
    article.setAttribute('data-need-program', card.program_id || '');
    article.setAttribute('data-need-missing', card.missing_data ? '1' : '0');
    article.setAttribute('data-need-remaining', card.remaining);
    article.setAttribute('data-need-cap', card.cap);
    article.setAttribute('data-need-priority', card.priority);
    article.setAttribute('data-need-jobs', card.job_ids || '');
    article.setAttribute('data-search', card.search_text || '');
    article.setAttribute('data-priority', card.priority);
    if (editable && card.remaining && !card.missing_data) {
      article.setAttribute('draggable', 'true');
    }

    var top = document.createElement('div');
    top.className = 'pl-need-top';
    var grip = document.createElement('span');
    grip.className = 'pl-grip';
    grip.setAttribute('aria-hidden', 'true');
    grip.appendChild(iconNode('grip'));
    top.appendChild(grip);
    top.appendChild(textElement('span', 'pl-need-code', card.code));
    top.appendChild(textElement('span', 'pl-prio ' + String(card.priority || '').toLowerCase(),
      card.priority_label || card.priority));
    if (card.linked) { top.appendChild(textElement('span', 'badge ok', 'مضاف')); }
    if (!card.remaining) { top.appendChild(textElement('span', 'badge muted', 'مكتمل')); }
    if (editable) {
      var add = document.createElement('button');
      add.type = 'button';
      add.className = 'pl-add-need';
      add.setAttribute('data-compose-need', card.id);
      add.title = 'تكوين بند من هذا الاحتياج';
      add.disabled = !card.remaining || !!card.missing_data;
      add.appendChild(iconNode('plus'));
      top.appendChild(add);
    }
    article.appendChild(top);
    article.appendChild(textElement('b', 'pl-need-title', card.title));

    var unit = textElement('span', 'pl-need-unit', '');
    unit.appendChild(iconNode('building'));
    unit.appendChild(document.createTextNode(' ' + (card.org_unit_name || '')));
    article.appendChild(unit);

    var program = textElement('span', 'pl-need-prog', '');
    program.appendChild(iconNode('book'));
    program.appendChild(document.createTextNode(' ' + (card.program_name || 'بدون برنامج')
      + ' · ' + (card.category_name || 'بدون تصنيف')));
    article.appendChild(program);

    var foot = document.createElement('div');
    foot.className = 'pl-need-foot';
    foot.appendChild(textElement('span', '', card.allocated + ' من ' + card.cap));
    var meter = document.createElement('span');
    meter.className = 'pl-meter';
    var fill = document.createElement('span');
    meter.appendChild(fill);
    setMeter(fill, card.percent);
    foot.appendChild(meter);
    foot.appendChild(textElement('b', '', card.remaining + ' متبقٍ'));
    article.appendChild(foot);
    return article;
  }

  /* جلب بطاقات الاحتياجات من الـ endpoint مع الفلاتر الحالية.
     reset=true يعيد بناء القائمة كاملة (بحث/تصفية جديدة)،
     reset=false يُلحق الصفحة التالية (تحميل المزيد). */
  function poolQueryString(offset) {
    var params = new URLSearchParams({offset: String(offset), limit: '100'});
    if (poolQuery) { params.set('q', poolQuery); }
    if (poolPriority !== 'all') { params.set('priority', poolPriority); }
    return params.toString();
  }

  function fetchPool(offset, reset) {
    if (!poolUrl) { return; }
    var reqId = ++poolReqSeq;
    if (loadMoreBtn) { loadMoreBtn.disabled = true; }
    fetch(poolUrl + '?' + poolQueryString(offset), {credentials: 'same-origin'})
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (reqId !== poolReqSeq) { return; }
        var cards = data.cards || [];
        if (reset && pool) {
          pool.querySelectorAll('[data-need-card]').forEach(function (card) { card.remove(); });
          var ssrEmpty = pool.querySelector('.pl-empty');
          if (ssrEmpty) { ssrEmpty.hidden = true; }
          if (loadMoreWrap) { pool.appendChild(loadMoreWrap); }
        }
        cards.forEach(function (card) {
          pool.insertBefore(buildNeedCard(card), loadMoreWrap);
        });
        metaCache = null;
        var total = data.total || 0;
        var loaded = offset + cards.length;
        if (poolEmpty) { poolEmpty.hidden = total !== 0; }
        if (loadMoreWrap && loadMoreBtn) {
          if (data.has_more) {
            loadMoreWrap.hidden = false;
            loadMoreWrap.setAttribute('data-offset', String(loaded));
            loadMoreBtn.disabled = false;
            loadMoreBtn.textContent = 'تحميل المزيد (' + Math.max(0, total - loaded) + ' متبقٍ)';
          } else {
            loadMoreWrap.hidden = true;
          }
        }
      })
      .catch(function () {
        if (reqId !== poolReqSeq) { return; }
        showToast('تعذر تحميل قائمة الاحتياجات، حاول مرة أخرى.', 'danger');
        if (loadMoreBtn) {
          loadMoreBtn.disabled = false;
          loadMoreBtn.textContent = 'إعادة المحاولة';
        }
      });
  }

  if (loadMoreBtn && poolUrl && loadMoreWrap) {
    loadMoreBtn.addEventListener('click', function () {
      var offset = parseInt(loadMoreWrap.getAttribute('data-offset'), 10) || 0;
      fetchPool(offset, false);
    });
  }

  if (poolSearch) {
    poolSearch.addEventListener('input', function () {
      poolQuery = poolSearch.value.trim().toLowerCase();
      clearTimeout(poolDebounce);
      poolDebounce = setTimeout(function () { fetchPool(0, true); }, 300);
    });
  }

  document.querySelectorAll('.pl-filter[data-priority]').forEach(function (button) {
    button.addEventListener('click', function () {
      document.querySelectorAll('.pl-filter[data-priority]').forEach(function (other) {
        other.classList.remove('on');
      });
      button.classList.add('on');
      poolPriority = button.getAttribute('data-priority');
      fetchPool(0, true);
    });
  });

  /* ---------- السحب والإفلات ---------- */
  function clearDropStates() {
    document.querySelectorAll('.is-over, .is-drop-ready, .is-over-invalid').forEach(function (el) {
      el.classList.remove('is-over', 'is-drop-ready', 'is-over-invalid');
    });
  }

  function draggedCard() {
    return board && dragPayload && dragPayload.type === 'item'
      ? board.querySelector('[data-item-card][data-item-id="' + dragPayload.id + '"]') : null;
  }

  function dropNeed(need, item) {
    if (!need || need.missing || need.remaining <= 0) {
      showToast('لا يوجد عدد متبقٍ صالح من هذا الاحتياج.', 'danger');
      return;
    }
    if (item) {
      if (item.getAttribute('data-has-events') === '1') {
        showToast('لا يمكن إضافة احتياج لبند مرتبط بأحداث تدريبية.', 'danger');
        return;
      }
      if (item.getAttribute('data-item-source') === 'CentralInitiative') {
        showToast('بند المبادرة المركزية لا يقبل احتياجات؛ غيّر مصدره إلى «من احتياجات» أولًا.', 'danger');
        return;
      }
      if (!itemMatchesNeed(item, need)) {
        showToast('البند يضم احتياجات بتصنيف أو برنامج مختلف؛ أنشئ بندًا جديدًا.', 'danger');
        return;
      }
      var editButton = item.querySelector('[data-edit-item]');
      if (!editButton || !editForm) { return; }
      editButton.click();
      if (applyNeedToForm(editForm, need, true)) {
        showToast('أُضيف الاحتياج إلى نموذج تعديل البند — راجع التوزيع ثم اضغط «حفظ البند».');
      }
      return;
    }
    if (!editable || !addForm) { return; }
    resetForm(addForm);
    openModal('plan-item');
    if (applyNeedToForm(addForm, need, false)) {
      showToast('فُتح نموذج بند جديد مع الاحتياج — أكمل البيانات ثم اضغط «حفظ البند».');
    }
  }

  if (pool) {
    pool.addEventListener('dragstart', function (event) {
      var card = event.target.closest('[data-need-card]');
      if (!card || !editable) { event.preventDefault(); return; }
      var need = needMeta()[card.getAttribute('data-need-id')];
      if (!need || need.missing || need.remaining <= 0) { event.preventDefault(); return; }
      dragPayload = {type: 'need', id: need.id};
      card.classList.add('is-dragging');
      if (event.dataTransfer) {
        event.dataTransfer.effectAllowed = 'copy';
        event.dataTransfer.setData('text/plain', 'need:' + need.id);
      }
    });
    pool.addEventListener('dragend', function (event) {
      var card = event.target.closest('[data-need-card]');
      if (card) { card.classList.remove('is-dragging'); }
      dragPayload = null;
      clearDropStates();
    });
    pool.addEventListener('dblclick', function (event) {
      if (!editable || event.target.closest('button, a')) { return; }
      var card = event.target.closest('[data-need-card]');
      if (!card) { return; }
      var need = needMeta()[card.getAttribute('data-need-id')];
      if (!need || need.missing || need.remaining <= 0) { return; }
      resetForm(addForm);
      openModal('plan-item');
      applyNeedToForm(addForm, need, false);
    });
    pool.addEventListener('click', function (event) {
      var button = event.target.closest('[data-compose-need]');
      if (!button || !editable || !addForm) { return; }
      event.preventDefault();
      event.stopPropagation();
      var need = needMeta()[button.getAttribute('data-compose-need')];
      if (!need || need.missing || need.remaining <= 0) {
        showToast('لا يوجد عدد متبقٍ صالح من هذا الاحتياج.', 'danger');
        return;
      }
      resetForm(addForm);
      openModal('plan-item');
      applyNeedToForm(addForm, need, false);
    });
  }

  if (board) {
    board.querySelectorAll('[data-item-drag]').forEach(function (grip) {
      grip.addEventListener('dragstart', function (event) {
        var card = grip.closest('[data-item-card]');
        if (!card || !editable) { event.preventDefault(); return; }
        dragPayload = {type: 'item', id: card.getAttribute('data-item-id')};
        card.classList.add('is-dragging');
        if (event.dataTransfer) {
          event.dataTransfer.effectAllowed = 'move';
          event.dataTransfer.setData('text/plain', 'item:' + dragPayload.id);
          if (event.dataTransfer.setDragImage) { event.dataTransfer.setDragImage(card, 24, 24); }
        }
      });
      grip.addEventListener('dragend', function () {
        var card = grip.closest('[data-item-card]');
        if (card) { card.classList.remove('is-dragging'); }
        dragPayload = null;
        clearDropStates();
      });
      grip.addEventListener('keydown', function (event) {
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') { return; }
        var card = grip.closest('[data-item-card]');
        if (!card || !editable) { return; }
        event.preventDefault();
        moveItem(card, event.key === 'ArrowUp' ? 'up' : 'down');
        grip.focus();
      });
    });

    board.addEventListener('click', function (event) {
      var moveButton = event.target.closest('[data-item-move]');
      if (moveButton && !moveButton.disabled && editable) {
        moveItem(moveButton.closest('[data-item-card]'),
          moveButton.getAttribute('data-item-move'));
        return;
      }
      var button = event.target.closest('[data-edit-item]');
      if (!button || !editForm) { return; }
      applyEditData(editForm, button);
    });

    board.addEventListener('dragover', function (event) {
      if (!dragPayload) { return; }
      var dropNew = event.target.closest('[data-drop-new]');
      var item = event.target.closest('[data-item-card]');
      if (!dropNew && !item) { return; }
      event.preventDefault();
      clearDropStates();
      if (dragPayload.type === 'need') {
        var need = needMeta()[dragPayload.id];
        if (!need || need.missing || need.remaining <= 0) { return; }
        if (item) {
          if (item.getAttribute('data-has-events') === '1'
              || item.getAttribute('data-item-source') === 'CentralInitiative'
              || !itemMatchesNeed(item, need)) {
            item.classList.add('is-over-invalid');
            if (event.dataTransfer) { event.dataTransfer.dropEffect = 'none'; }
            return;
          }
          item.classList.add('is-drop-ready');
        } else {
          dropNew.classList.add('is-drop-ready');
        }
      } else if (dragPayload.type === 'item' && item && item !== draggedCard()) {
        item.classList.add('is-over');
      }
    });

    board.addEventListener('dragleave', function (event) {
      if (!board.contains(event.relatedTarget)) { clearDropStates(); }
    });

    board.addEventListener('drop', function (event) {
      if (!dragPayload) { return; }
      var dropNew = event.target.closest('[data-drop-new]');
      var item = event.target.closest('[data-item-card]');
      if (!dropNew && !item) { return; }
      event.preventDefault();
      var payload = dragPayload;
      dragPayload = null;
      clearDropStates();
      if (payload.type === 'need') {
        dropNeed(needMeta()[payload.id], item);
        return;
      }
      if (payload.type === 'item' && item) {
        var dragged = board.querySelector('[data-item-card][data-item-id="' + payload.id + '"]');
        if (!dragged || dragged === item) { return; }
        var rect = item.getBoundingClientRect();
        var after = event.clientY > rect.top + rect.height / 2;
        if (after) { item.parentNode.insertBefore(dragged, item.nextSibling); }
        else { item.parentNode.insertBefore(dragged, item); }
        saveOrder();
      }
    });
  }

  function refreshOrderControls() {
    if (!board) { return; }
    var cards = board.querySelectorAll('[data-item-card]');
    Array.prototype.forEach.call(cards, function (card, index) {
      var label = card.querySelector('[data-item-index]');
      if (label) { label.textContent = index + 1; }
      var up = card.querySelector('[data-item-move="up"]');
      var down = card.querySelector('[data-item-move="down"]');
      if (up) { up.disabled = index === 0; }
      if (down) { down.disabled = index === cards.length - 1; }
    });
  }

  function moveItem(card, direction) {
    if (!board || !card || !editable) { return; }
    var cards = board.querySelectorAll('[data-item-card]');
    var index = Array.prototype.indexOf.call(cards, card);
    var targetIndex = direction === 'up' ? index - 1 : index + 1;
    if (index < 0 || targetIndex < 0 || targetIndex >= cards.length) { return; }
    var target = cards[targetIndex];
    if (direction === 'up') { board.insertBefore(card, target); }
    else { board.insertBefore(target, card); }
    saveOrder();
  }

  function saveOrder() {
    if (!board) { return; }
    var ids = Array.prototype.map.call(board.querySelectorAll('[data-item-card]'), function (card) {
      return card.getAttribute('data-item-id');
    });
    refreshOrderControls();
    fetch(window.location.pathname, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
        'X-CSRFToken': csrf,
        'X-Requested-With': 'XMLHttpRequest'
      },
      body: new URLSearchParams({action: 'reorder-items', order: ids.join(',')})
    }).then(function (response) {
      return response.json().catch(function () { return {ok: false}; });
    }).then(function (data) {
      if (!data.ok) { throw new Error(data.error || 'تعذر حفظ الترتيب.'); }
      showToast('تم حفظ ترتيب البنود.');
    }).catch(function (error) {
      showToast(error.message || 'تعذر حفظ الترتيب.', 'danger');
    });
  }

  /* ---------- أزرار الإضافة والتعديل ---------- */
  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-new-item]');
    if (button && addForm) { resetForm(addForm); }
  });

  function bindForm(form) {
    if (!form) { return; }
    rememberBaseDisabled(form);
    form.addEventListener('change', function (event) {
      var name = event.target.getAttribute('name');
      if (name === 'source_type') {
        if (event.target.value === 'CentralInitiative') {
          setVal(form, 'program', '');
          fillJobs(form, []);
          if (form.getAttribute('data-title-auto') !== null) {
            setVal(form, 'title', '');
            form.removeAttribute('data-title-auto');
          }
        }
        syncNeeds(form);
      }
      if (name === 'need') {
        var cb = event.target;
        if (cb.checked) {
          var need = needMeta()[cb.value] || formNeed(cb);
          if (need.missing) {
            cb.checked = false;
            showToast('هذا الاحتياج بلا تصنيف أو برنامج؛ استكمل بياناته أولًا.', 'danger');
            syncNeeds(form);
            return;
          }
          var input = allocationInput(form, cb.value);
          if (input && (!input.value || input.value === '0')) {
            input.value = need.remaining > 0 ? need.remaining : (need.cap || 1);
          }
        }
        syncNeeds(form);
      }
    });
    form.addEventListener('input', function (event) {
      var name = event.target.getAttribute('name');
      if (name && name.indexOf('alloc_') === 0) {
        updateAllocSummary(form);
      }
      if (name === 'title' && form.getAttribute('data-title-auto') !== null) {
        form.removeAttribute('data-title-auto');
      }
    });
    var search = form.querySelector('[data-need-search]');
    if (search) {
      search.addEventListener('input', function () {
        var term = search.value.trim().toLowerCase();
        form.querySelectorAll('[data-need-row]').forEach(function (row) {
          row.hidden = !!term && (row.getAttribute('data-search') || '').indexOf(term) === -1;
        });
      });
    }
    form.addEventListener('submit', function (event) {
      var initiativeSource = form.querySelector('[name="source_type"]').value === 'CentralInitiative';
      var title = form.querySelector('[name="title"]');
      var reason = form.querySelector('[name="initiative_reason"]');
      var start = form.querySelector('[name="period_from"]');
      var end = form.querySelector('[name="period_to"]');
      var error = '';
      if (!initiativeSource && !checkedNeeds(form).length) {
        error = 'اختر احتياجًا واحدًا على الأقل لتكوين البند.';
      } else if (initiativeSource && (!title.value.trim() || !reason.value.trim())) {
        error = 'عنوان البند ومبرر المبادرة المركزية مطلوبان.';
      } else if (start.value && end.value && end.value < start.value) {
        error = 'تاريخ نهاية البند لا يمكن أن يسبق تاريخ البداية.';
      }
      if (error) {
        event.preventDefault();
        showToast(error, 'danger');
        return;
      }
      if (form.getAttribute('data-event-locked') !== '1') { return; }
      var source = form.querySelector('[name="source_type"]');
      var initiative = source && source.value === 'CentralInitiative';
      if (source) { source.disabled = false; }
      form.querySelectorAll('[name="period_from"], [name="period_to"]').forEach(function (field) {
        field.disabled = false;
      });
      if (initiative) {
        form.querySelectorAll('[data-initiative-field] input, [data-initiative-field] select, [data-initiative-field] textarea')
          .forEach(function (field) { field.disabled = false; });
      } else {
        form.querySelectorAll('input[name="need"]:checked').forEach(function (cb) {
          cb.disabled = false;
          var input = allocationInput(form, cb.value);
          if (input) { input.disabled = false; }
        });
      }
    });
    var source = form.querySelector('[name="source_type"]');
    if (source) { syncNeeds(form); }
  }

  bindForm(addForm);
  bindForm(editForm);

  /* إضافة ملخص التوزيع إلى قسم الاحتياجات في كل نموذج. */
  [addForm, editForm].forEach(function (form) {
    if (!form) { return; }
    var field = form.querySelector('[data-need-picker]');
    if (field && !form.querySelector('[data-alloc-summary]')) {
      var summary = document.createElement('div');
      summary.className = 'pl-alloc-summary';
      summary.setAttribute('data-alloc-summary', '1');
      field.parentNode.insertBefore(summary, field.nextSibling);
    }
    updateAllocSummary(form);
  });
})();
