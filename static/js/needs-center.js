(function () {
  'use strict';

  /* ===== Ctrl+Enter لتأكيد نماذج المراجعة ===== */
  document.querySelectorAll('.js-review-form').forEach(function (form) {
    form.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        var btn = form.querySelector('[data-review-submit]');
        if (btn) { btn.click(); }
      }
    });
  });

  /* ===== Loading state على أزرار POST ===== */
  document.querySelectorAll('form[method="post"]').forEach(function (postForm) {
    if (postForm.classList.contains('review-decision-form') || postForm.id === 'need-review-form') { return; }
    postForm.addEventListener('submit', function () {
      postForm.querySelectorAll('button[type="submit"]:not([data-review-submit])').forEach(function (btn) {
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
      });
    });
  });



  var form = document.getElementById('need-review-form');
  if (!form) { return; }
  var orderRows = Array.prototype.slice.call(form.querySelectorAll('tr[data-review-row]'));
  var initialOrder = orderRows.slice();
  var lastSavedOrder = orderRows.slice();
  var orderSaveQueue = Promise.resolve();
  var orderIds = document.getElementById('review-order-ids');
  var orderLive = document.getElementById('review-order-live');
  var draggedRow = null;
  var grabbedRow = null;
  var grabbedSnapshot = null;
  var dragSnapshot = null;
  var dragCompleted = false;

  function announce(message) {
    if (orderLive) { orderLive.textContent = message; }
  }
  function updateOrder() {
    orderRows = Array.prototype.slice.call(form.querySelectorAll('tr[data-review-row]'));
    if (orderIds) {
      orderIds.value = orderRows.map(function (row) { return row.getAttribute('data-record-id'); }).join(',');
    }
  }
  function moveRow(row, targetIndex) {
    var currentIndex = orderRows.indexOf(row);
    if (currentIndex < 0 || targetIndex < 0 || targetIndex >= orderRows.length || currentIndex === targetIndex) { return false; }
    var parent = row.parentNode;
    var focused = row.contains(document.activeElement) ? document.activeElement : null;
    if (targetIndex > currentIndex) {
      parent.insertBefore(row, orderRows[targetIndex].nextSibling);
    } else {
      parent.insertBefore(row, orderRows[targetIndex]);
    }
    if (focused) { focused.focus({ preventScroll: true }); }
    updateOrder();
    announce('تم نقل الاحتياج إلى الترتيب ' + (targetIndex + 1) + ' من ' + orderRows.length + '.');
    return true;
  }
  function hasUnsavedChanges() {
    return orderRows.length !== lastSavedOrder.length || orderRows.some(function (row, index) {
      return row !== lastSavedOrder[index];
    });
  }
  function saveOrder() {
    if (!orderIds || !hasUnsavedChanges()) { return; }
    var ids = orderIds.value;
    var snapshot = orderRows.slice();
    var token = form.querySelector('[name="csrfmiddlewaretoken"]');
    announce('جارٍ حفظ ترتيب المراجعة تلقائيًا...');
    orderSaveQueue = orderSaveQueue.then(function () {
      return fetch(form.getAttribute('action') || window.location.href, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
          'X-CSRFToken': token ? token.value : '',
          'X-Requested-With': 'XMLHttpRequest'
        },
        body: new URLSearchParams({action: 'reorder', review_order_ids: ids})
      }).then(function (response) {
        return response.json().catch(function () { return {ok: false}; }).then(function (data) {
          if (!response.ok || !data.ok) { throw new Error(data.error || 'استجابة الخادم غير صحيحة.'); }
        });
      }).then(function () {
        lastSavedOrder = snapshot;
        if (orderIds.value === ids) { announce('تم حفظ ترتيب المراجعة تلقائيًا.'); }
      });
    }).catch(function (error) {
      announce('تعذر حفظ الترتيب تلقائيًا: ' + error.message);
    });
  }
  function restoreRows(snapshot) {
    var parent = snapshot[0] ? snapshot[0].parentNode : null;
    if (!parent) { return; }
    var focused = snapshot.some(function (row) { return row.contains(document.activeElement); })
      ? document.activeElement : null;
    snapshot.forEach(function (row) { parent.appendChild(row); });
    if (focused) { focused.focus({ preventScroll: true }); }
    updateOrder();
  }
  function clearGrabState() {
    grabbedRow = null;
    grabbedSnapshot = null;
    form.querySelectorAll('.is-grabbed').forEach(function (row) { row.classList.remove('is-grabbed'); });
    form.querySelectorAll('[data-order-handle]').forEach(function (handle) {
      handle.setAttribute('aria-pressed', 'false');
    });
  }

  orderRows.forEach(function (row) {
    var handle = row.querySelector('[data-order-handle]');
    if (!handle) { return; }
    handle.addEventListener('keydown', function (event) {
      if (event.key === ' ' || event.key === 'Enter') {
        event.preventDefault();
        if (grabbedRow === row) {
          clearGrabState();
          saveOrder();
          announce('تم إفلات الاحتياج في الترتيب ' + (orderRows.indexOf(row) + 1) + '.');
        } else {
          clearGrabState();
          grabbedRow = row;
          grabbedSnapshot = orderRows.slice();
          row.classList.add('is-grabbed');
          handle.setAttribute('aria-pressed', 'true');
          announce('تم التقاط الاحتياج. استخدم السهم لأعلى أو لأسفل، ثم اضغط مسافة للإفلات.');
        }
      } else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
        event.preventDefault();
        var offset = event.key === 'ArrowUp' ? -1 : 1;
        moveRow(grabbedRow || row, orderRows.indexOf(grabbedRow || row) + offset);
      } else if (event.key === 'Escape' && grabbedRow) {
        event.preventDefault();
        var snapshot = grabbedSnapshot;
        clearGrabState();
        restoreRows(snapshot || initialOrder);
        announce('تم إلغاء نقل الاحتياج.');
      }
    });
    handle.addEventListener('dragstart', function (event) {
      draggedRow = row;
      dragSnapshot = orderRows.slice();
      dragCompleted = false;
      row.classList.add('is-dragging');
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', row.getAttribute('data-record-id'));
    });
    handle.addEventListener('dragend', function () {
      row.classList.remove('is-dragging');
      if (!dragCompleted && dragSnapshot) { restoreRows(dragSnapshot); }
      draggedRow = null;
      dragSnapshot = null;
      form.querySelectorAll('.is-over').forEach(function (item) { item.classList.remove('is-over'); });
    });
    row.addEventListener('dragover', function (event) {
      if (!draggedRow || draggedRow === row) { return; }
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      row.classList.add('is-over');
    });
    row.addEventListener('dragleave', function (event) {
      if (!row.contains(event.relatedTarget)) { row.classList.remove('is-over'); }
    });
    row.addEventListener('drop', function (event) {
      if (!draggedRow || draggedRow === row) { return; }
      event.preventDefault();
      var rect = row.getBoundingClientRect();
      var targetIndex = orderRows.indexOf(row);
      var draggedIndex = orderRows.indexOf(draggedRow);
      var after = event.clientY > rect.top + rect.height / 2;
      if (after && draggedIndex < targetIndex) { targetIndex = Math.min(targetIndex + 1, orderRows.length - 1); }
      if (!after && draggedIndex > targetIndex) { targetIndex = Math.max(targetIndex - 1, 0); }
      if (moveRow(draggedRow, targetIndex)) { saveOrder(); }
      dragCompleted = true;
      row.classList.remove('is-over');
    });
  });
  updateOrder();
})();
