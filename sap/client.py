"""عميل SAP: يتحدث OData V2 مع خدمة خارجية (المحاكاة أو نظام SAP الحقيقي) عبر HTTP فقط.

كل تفاصيل بروتوكول SAP (المسار، المصادقة، sap-client، CSRF، أسماء الحقول) محصورة هنا،
وتُعاد البيانات للمنظومة بأسماء موحدة حتى لا يتأثر أي جزء من الواجهة عند تغيير النظام.
"""
from __future__ import annotations

import base64
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from django.conf import settings

ERROR_DISABLED = 'تكامل SAP معطل في إعدادات النظام'
ERROR_TIMEOUT = 'انتهت مهلة الاتصال بخدمة SAP'
ERROR_BAD_RESPONSE = 'استجابة غير مفهومة من خدمة SAP'
ERROR_EMPTY = 'لا توجد بيانات للإرسال'
ERROR_CREDENTIALS = 'بيانات اعتماد SAP غير مضبوطة في إعدادات النظام'
ERROR_CSRF = 'تعذر الحصول على رمز CSRF من خدمة SAP'
DATE_PREFIX = '/Date('


@dataclass(frozen=True)
class SapResult:
    ok: bool
    data: Any = None
    error: str = ''
    status: int = 0
    elapsed_ms: int = 0


class SapClient:
    def __init__(
        self,
        base_url: str | None = None,
        service_path: str | None = None,
        client: str | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout: int | None = None,
        enabled: bool | None = None,
        verify_tls: bool | None = None,
        ca_bundle: str | None = None,
        results_entity: str | None = None,
    ) -> None:
        self.base_url = (base_url if base_url is not None else settings.SAP_BASE_URL).rstrip('/')
        self.service_path = '/' + (service_path if service_path is not None else settings.SAP_SERVICE_PATH).strip('/')
        self.client = client if client is not None else settings.SAP_CLIENT
        self.username = username if username is not None else settings.SAP_USERNAME
        self.password = password if password is not None else settings.SAP_PASSWORD
        self.timeout = timeout if timeout is not None else settings.SAP_TIMEOUT_SECONDS
        self.enabled = enabled if enabled is not None else settings.SAP_ENABLED
        self.verify_tls = verify_tls if verify_tls is not None else settings.SAP_VERIFY_TLS
        self.ca_bundle = ca_bundle if ca_bundle is not None else settings.SAP_CA_BUNDLE
        self.results_entity = (results_entity if results_entity is not None
                               else settings.SAP_RESULTS_ENTITY).strip('/')
        self._csrf_token = ''
        self._session_cookie = ''

    @property
    def display_name(self) -> str:
        return settings.SAP_DISPLAY_NAME

    # ------------------------------------------------------------------ reads

    def health(self) -> SapResult:
        return self._request('GET', '/health', absolute=True, authenticated=False)

    def metadata(self) -> SapResult:
        return self._request('GET', '/$metadata',
                             headers={'Accept': 'application/xml'})

    def org_units(self, root: str = '', search: str = '', level: int | None = None,
                  active: bool | None = None, page: int = 1, page_size: int = 200) -> SapResult:
        filters = []
        if root:
            escaped = _quote_literal(root)
            filters.append(f"(startswith(Code,'{escaped}') or Code eq '{escaped}')")
        if search:
            escaped = _quote_literal(search)
            filters.append(f"(substringof('{escaped}',Name) or substringof('{escaped}',Code))")
        if level is not None:
            filters.append(f'Level eq {int(level)}')
        if active is not None:
            filters.append(f'IsActive eq {"true" if active else "false"}')
        return self._collection('OrgUnits', filters, page, page_size, order_by='Level,Name')

    def org_tree(self, root: str = '') -> SapResult:
        params = {'root': f"'{_quote_literal(root)}'"} if root else {}
        result = self._request('GET', '/OrgUnitTree', params=params)
        if not result.ok:
            return result
        return SapResult(ok=True, data=_normalise(_results(result.data)), status=result.status,
                         elapsed_ms=result.elapsed_ms)

    def org_unit(self, code: str) -> SapResult:
        return self._normalised(self._request('GET', self._entity_path('OrgUnits', code)))

    def org_unit_children(self, code: str) -> SapResult:
        result = self._request('GET', f"{self._entity_path('OrgUnits', code)}/Children")
        return self._normalised_collection(result)

    def org_unit_employees(self, code: str, include_sub_units: bool = True,
                           page: int = 1, page_size: int = 100) -> SapResult:
        params = self._paging(page, page_size)
        params['$inlinecount'] = 'allpages'
        if not include_sub_units:
            params['$filter'] = f"OrgUnitCode eq '{_quote_literal(code)}'"
        result = self._request('GET', f"{self._entity_path('OrgUnits', code)}/Employees", params=params)
        return self._normalised_collection(result, page, page_size)

    def employees(self, search: str = '', org_unit_code: str = '', status: str = '',
                  page: int = 1, page_size: int = 100) -> SapResult:
        filters = []
        if search:
            escaped = _quote_literal(search)
            filters.append(
                f"(substringof('{escaped}',FileNumber) or substringof('{escaped}',FullName) "
                f"or substringof('{escaped}',JobTitle))"
            )
        if org_unit_code:
            filters.append(f"OrgUnitCode eq '{_quote_literal(org_unit_code)}'")
        if status:
            filters.append(f"ServiceStatus eq '{_quote_literal(status)}'")
        return self._collection('Employees', filters, page, page_size, order_by='FileNumber')

    def employee(self, file_number: str) -> SapResult:
        return self._normalised(self._request('GET', self._entity_path('Employees', file_number)))

    def profile(self, file_number: str) -> SapResult:
        result = self._request('GET', '/EmployeeProfile',
                               params={'fileNumber': f"'{_quote_literal(file_number)}'"})
        return self._normalised(result)

    def manager(self, file_number: str, level: int = 1) -> SapResult:
        result = self._request('GET', '/EmployeeManager', params={
            'fileNumber': f"'{_quote_literal(file_number)}'",
            'level': int(level),
        })
        return self._normalised(result)

    def qualifications(self, file_number: str) -> SapResult:
        result = self._request('GET', f"{self._entity_path('Employees', file_number)}/Qualifications")
        return self._normalised_collection(result)

    def leave_balances(self, file_number: str) -> SapResult:
        result = self._request('GET', f"{self._entity_path('Employees', file_number)}/LeaveBalances")
        return self._normalised_collection(result)

    def jobs(self, search: str = '', page: int = 1, page_size: int = 200) -> SapResult:
        filters = []
        if search:
            escaped = _quote_literal(search)
            filters.append(
                f"(substringof('{escaped}',Code) or substringof('{escaped}',Title) "
                f"or substringof('{escaped}',Name))"
            )
        return self._collection('Jobs', filters, page, page_size, order_by='Title')

    def trainers(self, search: str = '', status: str = '', page: int = 1,
                 page_size: int = 200) -> SapResult:
        filters = []
        if search:
            escaped = _quote_literal(search)
            filters.append(
                f"(substringof('{escaped}',FileNumber) or substringof('{escaped}',FullName) "
                f"or substringof('{escaped}',JobTitle))"
            )
        if status:
            filters.append(f"Status eq '{_quote_literal(status)}'")
        return self._collection('Trainers', filters, page, page_size, order_by='FullName')

    def coordinators(self, search: str = '', coordination_type: str = '', active: bool | None = None,
                     page: int = 1, page_size: int = 200) -> SapResult:
        filters = []
        if search:
            escaped = _quote_literal(search)
            filters.append(
                f"(substringof('{escaped}',FileNumber) or substringof('{escaped}',FullName) "
                f"or substringof('{escaped}',JobTitle))"
            )
        if coordination_type:
            filters.append(f"CoordinationType eq '{_quote_literal(coordination_type)}'")
        if active is not None:
            filters.append(f'IsActive eq {"true" if active else "false"}')
        return self._collection('Coordinators', filters, page, page_size, order_by='FullName')

    # ------------------------------------------------------------------ writes

    def send_results(self, payload: Any) -> SapResult:
        if not payload:
            return SapResult(ok=False, error=ERROR_EMPTY)
        body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode('utf-8')
        if not body.strip():
            return SapResult(ok=False, error=ERROR_EMPTY)

        if not (self._csrf_token and self._session_cookie):
            token = self._fetch_csrf()
            if not token.ok:
                return token

        result = self._post_results(body)
        if result.status == 403:
            self._csrf_token = ''
            self._session_cookie = ''
            token = self._fetch_csrf()
            if not token.ok:
                return token
            result = self._post_results(body)
        return result

    def _post_results(self, body: bytes) -> SapResult:
        return self._request(
            'POST', f'/{self.results_entity}', body=body,
            headers={
                'Content-Type': 'application/json',
                'x-csrf-token': self._csrf_token,
                'Cookie': self._session_cookie,
            },
        )

    def _fetch_csrf(self) -> SapResult:
        result = self._request('GET', '/$metadata',
                               headers={'x-csrf-token': 'Fetch'}, capture_session=True)
        if not result.ok or not self._csrf_token or not self._session_cookie:
            return SapResult(ok=False, error=ERROR_CSRF, status=result.status,
                             elapsed_ms=result.elapsed_ms)
        return result

    # ------------------------------------------------------------------ plumbing

    @staticmethod
    def _paging(page: int, page_size: int) -> dict[str, Any]:
        page = max(int(page), 1)
        page_size = max(min(int(page_size), 1000), 1)
        return {'$top': page_size, '$skip': (page - 1) * page_size}

    def _collection(self, entity: str, filters: list[str], page: int, page_size: int,
                    order_by: str = '') -> SapResult:
        params = self._paging(page, page_size)
        params['$inlinecount'] = 'allpages'
        if filters:
            params['$filter'] = ' and '.join(filters)
        if order_by:
            params['$orderby'] = order_by
        result = self._request('GET', f'/{entity}', params=params)
        return self._normalised_collection(result, page, page_size)

    def _normalised_collection(self, result: SapResult, page: int = 1,
                               page_size: int = 100) -> SapResult:
        if not result.ok:
            return result
        payload = result.data if isinstance(result.data, dict) else {}
        envelope = payload.get('d') or {}
        items = envelope.get('results') if isinstance(envelope, dict) else envelope
        if not isinstance(items, list):
            items = []
        total = envelope.get('__count') if isinstance(envelope, dict) else None
        try:
            total = int(total)
        except (TypeError, ValueError):
            total = len(items)
        return SapResult(ok=True, data={
            'items': _normalise(items),
            'total': total,
            'page': page,
            'pageSize': page_size,
        }, status=result.status, elapsed_ms=result.elapsed_ms)

    @staticmethod
    def _normalised(result: SapResult) -> SapResult:
        if not result.ok:
            return result
        payload = result.data.get('d') if isinstance(result.data, dict) else None
        return SapResult(ok=True, data=_normalise(payload), status=result.status,
                         elapsed_ms=result.elapsed_ms)

    @staticmethod
    def _entity_path(entity: str, key: Any) -> str:
        value = urllib.parse.quote(str(key), safe='')
        return f"/{entity}('{value}')"

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None,
                 body: bytes | None = None, headers: dict[str, str] | None = None,
                 absolute: bool = False, authenticated: bool = True,
                 capture_session: bool = False) -> SapResult:
        if not self.enabled:
            return SapResult(ok=False, error=ERROR_DISABLED)

        base = self.base_url if absolute else f'{self.base_url}{self.service_path}'
        url = f'{base}{path}'
        query = dict(params or {})
        if self.client:
            query.setdefault('sap-client', self.client)
        if query:
            url = f'{url}?{urllib.parse.urlencode(query)}'

        request_headers = {
            'Accept': 'application/json',
            'User-Agent': 'MawaredPortal/1.0',
            'X-Request-ID': uuid.uuid4().hex,
        }
        if authenticated:
            if not (self.username and self.password):
                return SapResult(ok=False, error=ERROR_CREDENTIALS)
            token = base64.b64encode(f'{self.username}:{self.password}'.encode('utf-8')).decode('ascii')
            request_headers['Authorization'] = f'Basic {token}'
        request_headers.update(headers or {})
        request = urllib.request.Request(url, data=body, headers=request_headers, method=method)

        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout,
                                        context=self._ssl_context(url)) as response:
                raw = response.read()
                status = response.status
                if capture_session:
                    self._csrf_token = response.headers.get('x-csrf-token', '')
                    cookie = response.headers.get('Set-Cookie', '')
                    self._session_cookie = cookie.split(';', 1)[0] if cookie else ''
        except urllib.error.HTTPError as error:
            elapsed = int((time.monotonic() - started) * 1000)
            raw = error.read()
            error.close()
            detail = self._detail(raw)
            message = f'رفض SAP العملية ({error.code})'
            return SapResult(ok=False, error=f'{message}: {detail}' if detail else message,
                             status=error.code, elapsed_ms=elapsed)
        except TimeoutError:
            return SapResult(ok=False, error=ERROR_TIMEOUT,
                             elapsed_ms=int((time.monotonic() - started) * 1000))
        except urllib.error.URLError as error:
            reason = getattr(error, 'reason', error)
            message = ERROR_TIMEOUT if isinstance(reason, TimeoutError) else f'تعذر الاتصال بخدمة SAP: {reason}'
            return SapResult(ok=False, error=message,
                             elapsed_ms=int((time.monotonic() - started) * 1000))

        elapsed = int((time.monotonic() - started) * 1000)
        if raw and raw.lstrip().startswith(b'<'):
            return SapResult(ok=True, data=raw.decode('utf-8', errors='replace'),
                             status=status, elapsed_ms=elapsed)
        try:
            data = json.loads(raw.decode('utf-8')) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            return SapResult(ok=False, error=ERROR_BAD_RESPONSE, status=status, elapsed_ms=elapsed)
        return SapResult(ok=True, data=data, status=status, elapsed_ms=elapsed)

    def _ssl_context(self, url: str) -> ssl.SSLContext | None:
        if not url.startswith('https://'):
            return None
        if self.verify_tls:
            return ssl.create_default_context(cafile=self.ca_bundle or None)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    @staticmethod
    def _detail(raw: bytes) -> str:
        text = raw.decode('utf-8', errors='replace').strip()
        if not text:
            return ''
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            error = parsed.get('error')
            if isinstance(error, dict):
                message = error.get('message')
                if isinstance(message, dict):
                    text = str(message.get('value') or error.get('code') or text)
                else:
                    text = str(message or error.get('code') or text)
            else:
                text = str(parsed.get('message') or text)
        return text[:400]


def _quote_literal(value: Any) -> str:
    return str(value).replace("'", "''")


def _normalise(value: Any) -> Any:
    if isinstance(value, list):
        return [_normalise(item) for item in value]
    if isinstance(value, dict):
        return {_camel(key): _normalise(item) for key, item in value.items()}
    if isinstance(value, str) and value.startswith(DATE_PREFIX) and value.endswith(')/'):
        try:
            millis = int(value[len(DATE_PREFIX):-2])
        except ValueError:
            return value
        return datetime.fromtimestamp(millis / 1000, UTC).isoformat().replace('+00:00', 'Z')
    return value


def _camel(name: str) -> str:
    return name[:1].lower() + name[1:] if name else name


def _results(data: Any) -> list:
    envelope = data.get('d') if isinstance(data, dict) else None
    items = envelope.get('results') if isinstance(envelope, dict) else envelope
    return items if isinstance(items, list) else []
