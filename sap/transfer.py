from __future__ import annotations

from django.utils import timezone

from core.services import audit
from training.models import SapTransferAttempt, SapTransferLog


def _record_id(data):
    """استخراج معرّف السجل الذي أنشأه SAP من استجابة الإرسال."""
    if not isinstance(data, dict):
        return ''
    for key in ('Id', 'RecordId', 'SAPRecordId', 'id', 'recordId'):
        value = data.get(key)
        if value:
            return str(value)[:60]
    inner = data.get('d')
    if isinstance(inner, dict):
        return _record_id(inner)
    return ''


def transfer_pending(client, *, actor=None, request=None, limit: int = 100,
                     failed_only: bool = False):
    status_filter = 'Failed' if failed_only else 'Pending'
    queryset = SapTransferLog.objects.filter(status=status_filter).order_by('created_at')[:limit]
    sent = failed = 0
    for log in queryset:
        payload = log.payload or {
            'employee': log.employee_file_number,
            'program': log.program_name,
            'source': log.source,
        }
        result = client.send_results(payload)
        attempts = log.attempts + 1
        status = 'Sent' if result.ok else 'Failed'
        log.attempts = attempts
        log.status = status
        log.error = '' if result.ok else result.error[:1000]
        log.sap_record_id = _record_id(result.data) if result.ok else log.sap_record_id
        log.processed_at = timezone.now()
        log.save(update_fields=['attempts', 'status', 'error', 'sap_record_id', 'processed_at'])
        SapTransferAttempt.objects.create(
            log=log, attempt_no=attempts, status=status, error=log.error,
            http_status=result.status, duration_ms=result.elapsed_ms,
            performed_by=getattr(actor, 'username', ''),
        )
        if result.ok:
            sent += 1
        else:
            failed += 1
    audit(actor=actor, action='SapResultsTransferred', module='system-admin',
          entity='SapTransferLog', details=f'{sent} sent, {failed} failed', request=request,
          severity='warning' if failed else 'info')
    return sent, failed
