"""Installed SDK/PDF dependencies preserve the application's native contracts."""
import io
import json

import anthropic
import httpx2
from pypdf import PdfReader
from reportlab import rl_config
from reportlab.pdfgen import canvas

import document_intake
import plato_provider


def test_real_sdk_keeps_tool_schema_and_lossless_assistant_history():
    requests = []

    def respond(request):
        assert request.method == 'POST' and request.url.path == '/v1/messages'
        requests.append(json.loads(request.content))
        return httpx2.Response(200, json={
            'id': 'msg_synthetic', 'type': 'message', 'role': 'assistant',
            'model': 'claude-opus-5', 'stop_reason': 'tool_use', 'stop_sequence': None,
            'content': [{'type': 'text', 'text': 'Synthetic response'},
                        {'type': 'tool_use', 'id': 'toolu_synthetic', 'name': 'inspect_source',
                         'input': {'section': 'schedule'}}],
            'usage': {'input_tokens': 9, 'output_tokens': 8}})

    tools = plato_provider.tools_for_anthropic([{
        'type': 'function', 'name': 'inspect_source', 'description': 'Synthetic tool',
        'strict': True, 'parameters': {'type': 'object',
            'properties': {'section': {'type': 'string'}}, 'required': ['section'],
            'additionalProperties': False}}])
    messages = plato_provider.messages_for_anthropic([
        {'role': 'user', 'content': 'Synthetic source inspection'}])
    with anthropic.Anthropic(api_key='synthetic-dependency-test', max_retries=0,
            http_client=httpx2.Client(transport=httpx2.MockTransport(respond), trust_env=False)) as client:
        response = client.messages.create(model='claude-opus-5', max_tokens=50,
            messages=messages, tools=tools, thinking={'type': 'adaptive'},
            output_config={'effort': 'low'})
    assert len(requests) == 1
    assert requests[0]['tools'][0]['input_schema'] == tools[0]['input_schema']
    assert requests[0]['output_config'] == {'effort': 'low'}
    internal = plato_provider.response_to_internal(response, 'synthetic-turn')
    assert any(item.get('type') == 'function_call' and item['name'] == 'inspect_source'
               for item in internal['output'])
    restored = plato_provider.messages_for_anthropic(internal['output'])
    assert restored[0]['role'] == 'assistant'
    assert restored[0]['content'] == [block.model_dump() for block in response.content]


def test_compressed_multipage_pdf_keeps_text_page_boundaries_and_coverage(monkeypatch):
    monkeypatch.setattr(rl_config, 'useA85', 1)
    target = io.BytesIO()
    draw = canvas.Canvas(target, pageCompression=1)
    pages = [
        'Synthetic native page one keeps its complete text layer and exact number 12345.67.',
        'Synthetic native page two keeps another complete text layer and exact number 89012.34.',
    ]
    for text in pages:
        draw.drawString(40, 750, text)
        draw.showPage()
    draw.save()
    raw = target.getvalue()
    reader = PdfReader(io.BytesIO(raw))
    assert len(reader.pages) == 2
    assert '/ASCII85Decode' in reader.pages[0]['/Contents']['/Filter']
    result = document_intake.extract_text(raw, 'synthetic-dependencies.pdf', recognize=False)
    assert result['pages'] == result['pages_read'] == 2
    assert not result['scanned'] and not result['recognized'] and result['reason'] == ''
    for index, text in enumerate(pages, 1):
        assert f'[стр. {index}]\n{text}' in result['text']
    assert [page['status'] for page in result['page_coverage']] == ['text', 'text']
