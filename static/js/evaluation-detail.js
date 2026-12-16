(() => {
  // ===== محرر أسئلة الاختيار =====
  const kind = document.querySelector('[name="answer_type"]');
  if (kind) {
    const editor = document.querySelector('[data-question-editor]');
    const optionsBox = document.querySelector('[data-question-field="options"]');
    const optionList = document.querySelector('[data-option-list]');
    const hidden = document.querySelector('input[name="options"][type="hidden"]');
    function addOption(value) {
      if (!optionList) return;
      const row = document.createElement('div');
      row.className = 'option-row';
      const input = document.createElement('input');
      input.className = 'input'; input.type = 'text'; input.maxLength = 200;
      input.placeholder = 'نص الاختيار'; input.dataset.optionInput = ''; input.value = value || '';
      const remove = document.createElement('button');
      remove.type = 'button'; remove.className = 'btn btn-ghost btn-sm';
      remove.dataset.optionRemove = ''; remove.title = 'حذف الاختيار'; remove.textContent = '×';
      row.append(input, remove); optionList.append(row); input.focus();
    }
    function refresh() {
      for (const name of ['min_value', 'max_value']) {
        const box = document.querySelector('[data-question-field="' + name + '"]');
        if (box) box.hidden = kind.value !== 'Number';
      }
      if (optionsBox) optionsBox.hidden = kind.value !== 'Choice';
      if (kind.value === 'Choice' && optionList && !optionList.children.length) addOption('');
    }
    if (editor) {
      editor.addEventListener('click', (event) => {
        const remove = event.target.closest('[data-option-remove]');
        if (remove) remove.closest('.option-row').remove();
        if (event.target.closest('[data-option-add]')) addOption('');
      });
      editor.addEventListener('submit', () => {
        if (!hidden || !optionList) return;
        hidden.value = [...optionList.querySelectorAll('[data-option-input]')]
          .map((input) => input.value.trim()).filter(Boolean).join('\n');
      });
    }
    kind.addEventListener('change', refresh);
    refresh();
  }

  // ===== طي/فتح المجموعات (مستقل لكل مجموعة) + بحث + فتح/طي الكل =====
  const groupsBox = document.getElementById('qgroups');
  if (!groupsBox) return;
  const cards = [...groupsBox.querySelectorAll('.qgroup-card')];
  const toggleAllBtn = document.querySelector('[data-qgroups-toggle]');
  const visibleCards = () => cards.filter((card) => !card.hidden);
  function syncToggleLabel() {
    if (!toggleAllBtn) return;
    const visible = visibleCards();
    const allOpen = visible.length > 0 && visible.every((card) => card.classList.contains('open'));
    toggleAllBtn.textContent = allOpen ? 'طي الكل' : 'فتح الكل';
  }
  function setOpen(card, open) {
    card.classList.toggle('open', open);
    const head = card.querySelector('.qgroup-head');
    if (head) head.setAttribute('aria-expanded', open ? 'true' : 'false');
    syncToggleLabel();
  }
  cards.forEach((card) => {
    const head = card.querySelector('.qgroup-head');
    if (!head) return;
    head.setAttribute('aria-expanded', card.classList.contains('open') ? 'true' : 'false');
    const toggle = () => setOpen(card, !card.classList.contains('open'));
    head.addEventListener('click', (e) => {
      if (e.target.closest('button, a, input, select, textarea, form, label')) return;
      toggle();
    });
    head.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      if (e.target.closest('button, a, input, select, textarea, form, label')) return;
      e.preventDefault();
      toggle();
    });
  });
  // افتح الأولى افتراضيًا إن لم تُفتح أي مجموعة (مثل مجموعة السؤال المعدَّل)
  if (cards.length && !cards.some((card) => card.classList.contains('open'))) setOpen(cards[0], true);
  syncToggleLabel();
  if (toggleAllBtn) {
    toggleAllBtn.addEventListener('click', () => {
      const visible = visibleCards();
      const allOpen = visible.length > 0 && visible.every((card) => card.classList.contains('open'));
      visible.forEach((card) => setOpen(card, !allOpen));
    });
  }
  const qsearch = document.querySelector('[data-qsearch]');
  if (qsearch) {
    qsearch.addEventListener('input', () => {
      const term = qsearch.value.trim().toLowerCase();
      cards.forEach((card) => {
        let hits = 0;
        card.querySelectorAll('.qrow').forEach((row) => {
          const show = !term || row.textContent.toLowerCase().includes(term);
          row.hidden = !show;
          if (show) hits++;
        });
        const empty = card.querySelector('.qempty');
        if (empty) empty.hidden = !!term;
        card.hidden = !!term && hits === 0;
        if (term && hits) setOpen(card, true);
      });
    });
  }

  // ===== سحب وإفلات للترتيب =====
  const csrf = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  function postOrder(action, order) {
    return fetch(location.pathname, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest',
                 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({ action, order, tab: 'structure' }),
    }).then((r) => r.ok).catch(() => false);
  }
  function renumber() {
    document.querySelectorAll('#qgroups .qnum').forEach((el, i) => { el.textContent = i + 1; });
  }
  function saveQuestions() {
    // نرسل «qid:gid» لكل سؤال — الترتيب + المجموعة الحالية (يدعم النقل بين المجموعات)
    const order = [...document.querySelectorAll('#qgroups .qrow[data-qid]')]
      .map((row) => {
        const card = row.closest('.qgroup-card');
        const gid = card && card.dataset.gid ? card.dataset.gid : 'loose';
        return row.dataset.qid + ':' + gid;
      }).join(',');
    return postOrder('reorder-questions', order)
      .then((ok) => { if (!ok) location.reload(); else renumber(); });
  }
  function saveGroups() {
    const order = [...document.querySelectorAll('#qgroups .qgroup-card[data-gid]')]
      .map((card) => card.dataset.gid).filter((id) => id !== 'loose').join(',');
    return postOrder('reorder-groups', order).then((ok) => { if (!ok) location.reload(); });
  }

  let dragEl = null, dragType = null, pressZone = null;
  const clearMarks = () => document.querySelectorAll('.drop-before, .drop-after, .dragging')
    .forEach((el) => el.classList.remove('drop-before', 'drop-after', 'dragging'));

  // نتتبع مكان بدء الضغط: الهيدر (للمجموعات) أو الـ grip (للأسئلة) فقط —
  // مع استثناء مناطق الأزرار والنماذج حتى لا يبدأ سحب أثناء النقر عليها
  groupsBox.addEventListener('mousedown', (e) => {
    const zone = e.target.closest('[data-gdrag], .qgrip');
    pressZone = (zone && !e.target.closest('button, a, input, select, textarea, label, form, .qgroup-tools'))
      ? zone : null;
  });

  groupsBox.addEventListener('dragstart', (e) => {
    const grip = e.target.closest('.qgrip');
    if (grip && grip.draggable) {
      const row = grip.closest('.qrow');
      if (!row) { e.preventDefault(); return; }
      dragEl = row; dragType = 'q';
      row.classList.add('dragging');
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', row.dataset.qid);
      const r = row.getBoundingClientRect();
      e.dataTransfer.setDragImage(row, Math.max(0, e.clientX - r.left), Math.max(0, e.clientY - r.top));
      return;
    }
    const head = e.target.closest('[data-gdrag]');
    if (head && head.draggable && pressZone === head) {
      const card = head.closest('.qgroup-card[data-gcard]');
      if (!card) { e.preventDefault(); return; }
      dragEl = card; dragType = 'g';
      card.classList.add('dragging');
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', card.dataset.gid);
      return;
    }
    e.preventDefault();
  });

  groupsBox.addEventListener('dragover', (e) => {
    if (!dragEl) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    clearMarks();
    const mark = (el) => {
      const r = el.getBoundingClientRect();
      el.classList.add(e.clientY < r.top + r.height / 2 ? 'drop-before' : 'drop-after');
    };
    if (dragType === 'q') {
      // أثناء سحب سؤال: افتح أي مجموعة مطوية تحت المؤشر مؤقتًا لاستقبال الإفلات
      const overCard = e.target.closest('.qgroup-card');
      if (overCard && !overCard.classList.contains('open')) {
        overCard.classList.add('open');
        const h = overCard.querySelector('.qgroup-head');
        if (h) h.setAttribute('aria-expanded', 'true');
      }
      const row = e.target.closest('.qrow');
      const list = e.target.closest('[data-qlist]');
      if (row && row !== dragEl) mark(row);
      else if (list) list.classList.add('drop-inside');
    } else {
      const card = e.target.closest('.qgroup-card[data-gcard]');
      if (card && card !== dragEl) mark(card);
    }
  });

  groupsBox.addEventListener('drop', (e) => {
    if (!dragEl) return;
    e.preventDefault();
    clearMarks();
    if (dragType === 'q') {
      const under = e.target.closest('.qrow') || e.target.closest('[data-qlist]');
      if (!under || under === dragEl) { dragEl = null; dragType = null; pressZone = null; return; }
      let targetList, ref = null;
      if (under.hasAttribute('data-qlist')) {
        targetList = under;
      } else {
        targetList = under.closest('[data-qlist]');
        if (!targetList || under === dragEl) { dragEl = null; dragType = null; pressZone = null; return; }
        const r = under.getBoundingClientRect();
        ref = e.clientY < r.top + r.height / 2 ? under : under.nextSibling;
      }
      // النقل يعمل داخل نفس القائمة أو عبر المجموعات — insertBefore ينقل العقدة تلقائيًا
      targetList.insertBefore(dragEl, ref);
      saveQuestions();
    } else {
      const card = e.target.closest('.qgroup-card[data-gcard]');
      if (card && card !== dragEl) {
        const r = card.getBoundingClientRect();
        groupsBox.insertBefore(dragEl, e.clientY < r.top + r.height / 2 ? card : card.nextSibling);
        saveGroups();
      }
    }
    dragEl = null; dragType = null; pressZone = null;
  });

  groupsBox.addEventListener('dragend', () => {
    clearMarks();
    dragEl = null; dragType = null; pressZone = null;
  });
})();
