import pytest

from app.chat import Chat
from tests.conftest import HEADERS


def test_chat_memory(client, llm):
    response = client.post('/conversations', headers=HEADERS, json={'title': 'Logs'})
    assert response.status_code == 201
    cid = response.json()['conversation_id']
    path = f'/conversations/{cid}/messages'
    for content in ['Create a private logs bucket', 'Retain logs for ninety days']:
        response = client.post(path, headers=HEADERS, json={'content': content})
        assert response.status_code == 200
    assert len(response.json()['messages']) == 4
    assert 'Create a private logs bucket' in llm.prompts[-1]
    assert 'Retain logs for ninety days' in llm.prompts[-1]
    assert 'previous_template' in llm.prompts[-1]
    assert len(client.get(f'/conversations/{cid}', headers=HEADERS).json()['messages']) == 4


def test_chat_failure_unlocks(client, workflow, monkeypatch):
    cid = client.post('/conversations', headers=HEADERS, json={}).json()['conversation_id']
    def fail(*args):
        raise RuntimeError('offline')
    monkeypatch.setattr(workflow, 'generate', fail)
    with pytest.raises(RuntimeError):
        Chat(workflow).send(cid, 'Create a private bucket')
    saved = Chat(workflow).get(cid)
    assert not saved['busy']
    assert 'failed' in saved['messages'][-1]['content']


def test_busy_chat(client, workflow):
    cid = client.post('/conversations', headers=HEADERS, json={}).json()['conversation_id']
    with workflow.repo._connect() as conn:
        conn.execute('UPDATE conversations SET busy=1 WHERE conversation_id=?', (cid,))
    response = client.post(f'/conversations/{cid}/messages', headers=HEADERS,
                           json={'content': 'Create a private bucket'})
    assert response.status_code == 409
    assert client.get('/conversations').status_code in (401, 403)
