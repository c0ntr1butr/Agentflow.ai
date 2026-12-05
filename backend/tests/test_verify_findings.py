"""Evidence validation, JSON extraction and bounded-retry tests (no network)."""
import asyncio

import pytest

import verify
from verify import check_findings, validate_findings, build_verify_router, ReviewIn
from runtimeos.llm import extract_json, strip_think

LINES = ['diff --git a/app.py b/app.py', '+name = request.args["name"]', '+eval(user_input)']


def test_completed_with_no_findings_is_valid():
    assert check_findings({'completed': True, 'findings': []}, LINES) == ([], None)


def test_exact_evidence_accepted():
    f, d = check_findings({'completed': True, 'findings': [{'line': 3, 'evidence': 'eval(user_input)', 'message': 'RCE'}]}, LINES)
    assert d is None and f == [{'line': 3, 'evidence': 'eval(user_input)', 'message': 'RCE'}]


def test_display_prefix_and_numeric_string_line_normalised():
    f, d = check_findings({'completed': True, 'findings': [{'line': '3', 'evidence': '3: +eval(user_input)', 'message': 'RCE'}]}, LINES)
    assert d is None and f[0]['line'] == 3 and f[0]['evidence'] == '+eval(user_input)'


@pytest.mark.parametrize('finding,code', [
    ({'line': 3, 'evidence': 'os.system(x)', 'message': 'm'}, 'evidence_not_in_line'),
    ({'line': 2, 'evidence': 'eval(user_input)', 'message': 'm'}, 'evidence_not_in_line'),  # wrong line
    ({'line': 2, 'evidence': '3: +eval(user_input)', 'message': 'm'}, 'evidence_not_in_line'),  # prefix must match line
    ({'line': 9, 'evidence': 'eval', 'message': 'm'}, 'line_out_of_range'),
    ({'line': True, 'evidence': 'eval', 'message': 'm'}, 'line_not_integer'),
    ({'line': 3, 'evidence': '  ', 'message': 'm'}, 'evidence_missing'),
    ({'line': 3, 'evidence': 'eval', 'message': ''}, 'message_missing'),
])
def test_invalid_findings_rejected(finding, code):
    f, d = check_findings({'completed': True, 'findings': [finding]}, LINES)
    assert f is None and d['code'] == code
    assert 'eval' not in str(d) and 'request' not in str(d)  # diagnostics carry no diff text


@pytest.mark.parametrize('result,code', [
    ({}, 'not_json_object'), (None, 'not_json_object'),
    ({'completed': 'true', 'findings': []}, 'completed_not_true'),
    ({'completed': True}, 'findings_not_list'),
])
def test_schema_rejected(result, code):
    assert check_findings(result, LINES)[1]['code'] == code
    assert validate_findings(result, LINES) is False


@pytest.mark.parametrize('text', [
    '{"completed": true, "findings": []}',
    '```json\n{"completed": true, "findings": []}\n```',
    'Here is the review:\n{"completed": true, "findings": []}\nDone {really}.',
])
def test_extract_json(text):
    assert extract_json(text) == {'completed': True, 'findings': []}


def test_strip_think():
    assert strip_think('<think>{x}</think>{"a":1}') == '{"a":1}'
    assert strip_think('{"a":1}<think>unterminated {') == '{"a":1}'


class _Resp:
    def __init__(self, status, json_body=None, text=''):
        self.status_code, self._j, self.text = status, json_body, text
    def json(self):
        return self._j


class _GitHub:
    def __init__(self, *a, **k): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def get(self, url, headers=None):
        if headers and headers.get('Accept', '').endswith('diff'):
            return _Resp(200, text='\n'.join(LINES))
        return _Resp(200, {'head': {'sha': 'h' * 40}, 'base': {'sha': 'b' * 40}})


class _LLM:
    enabled = True
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
    async def json(self, system, user, max_tokens=300, feedback=None):
        self.calls.append(feedback)
        return self.replies.pop(0), {'model': 'nemotron-test', 'finish_reason': 'stop'}


class _RT:
    def __init__(self, llm): self.llm = llm
    async def _policies(self, org): return []


def _review(replies, monkeypatch):
    from mongomock_motor import AsyncMongoMockClient
    monkeypatch.setenv('VERIFY_RECEIPT_SECRET', 'x' * 32)
    monkeypatch.setenv('VERIFY_ALLOWED_REPOSITORIES', 'acme/app')
    monkeypatch.delenv('VERIFY_BILLING_ORG_ID', raising=False)
    monkeypatch.setattr(verify.httpx, 'AsyncClient', _GitHub)
    llm = _LLM(replies)
    db = AsyncMongoMockClient()['t']
    router = build_verify_router(db, _RT(llm), lambda role: (lambda: None))
    endpoint = next(r.endpoint for r in router.routes if r.path.endswith('/review'))
    rec = asyncio.run(endpoint(ReviewIn(repository='acme/app', number=1), {'org_id': 'org1'}))
    return rec, llm


def test_review_completed_no_findings_allows(monkeypatch):
    rec, llm = _review([{'completed': True, 'findings': []}], monkeypatch)
    assert rec['decision'] == 'ALLOW' and rec['findings'] == [] and len(llm.calls) == 1


def test_review_retries_once_after_malformed_output(monkeypatch):
    rec, llm = _review([{}, {'completed': True, 'findings': [{'line': 3, 'evidence': 'eval(user_input)', 'message': 'RCE'}]}], monkeypatch)
    assert rec['decision'] == 'ALLOW' and len(rec['findings']) == 1
    assert llm.calls[0] is None and llm.calls[1]


def test_review_blocks_after_bounded_retry(monkeypatch):
    bad = {'completed': True, 'findings': [{'line': 3, 'evidence': 'invented', 'message': 'm'}]}
    rec, llm = _review([bad, bad], monkeypatch)
    assert len(llm.calls) == 2
    assert rec['decision'] == 'BLOCK' and rec['units'] == 0
    assert rec['reason'] == 'Evidence validation failed (evidence_not_in_line)'
