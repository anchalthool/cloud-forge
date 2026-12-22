import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from app.chat import Chat
from app.db import Repository
from app.workflow import Conflict
from tests.conftest import HEADERS


def new_conversation(client):
    response = client.post('/conversations', headers=HEADERS, json={"title": "Log storage"})
    assert response.status_code == 201
    return response.json()['conversation_id']


def test_chat_auth(client):
    assert client.get('/conversations').status_code == 401
    assert client.post('/conversations', json={}).status_code == 401
    assert client.get('/conversations/missing', headers=HEADERS).status_code == 404


def test_follow_up_uses_history_and_template(client, workflow, llm):
    cid = new_conversation(client)
    first = client.post(f'/conversations/{cid}/messages', headers=HEADERS,
                        json={"content": "Create a private S3 bucket for logs in us-east-1"})
    assert first.status_code == 200
    first_id = first.json()['messages'][-1]['request_id']
    second = client.post(f'/conversations/{cid}/messages', headers=HEADERS,
                         json={"content": "Keep logs for 90 days in the same region"})
    assert second.status_code == 200
    assert len(second.json()['messages']) == 4
    assert 'Create a private S3 bucket' in llm.prompts[-1]
    assert 'Keep logs for 90 days' in llm.prompts[-1]
    assert 'previous_template' in llm.prompts[-1]
    assert json.dumps(workflow.get(first_id)['template']) in llm.prompts[-1]
    record = workflow.get(second.json()['messages'][-1]['request_id'])
    assert record['status'] == 'PENDING_REVIEW'
    assert record['approved_by'] is None
    assert not workflow.runners[record['template_type']].calls
    # Reopening the database retains messages; this is not browser-only memory.
    repo = Repository(workflow.repo.db_path)
    with repo._connect() as conn:
        assert conn.execute('SELECT count(*) FROM chat_messages').fetchone()[0] == 4


def test_failed_generation_unlocks_and_retains_request(client, workflow, monkeypatch):
    cid = new_conversation(client)

    def fail(*args):
        raise RuntimeError('provider failed')

    monkeypatch.setattr(workflow.generator, 'generate', fail)
    response = client.post(f'/conversations/{cid}/messages', headers=HEADERS,
                           json={"content": "Create a private bucket"})
    assert response.status_code == 502
    saved = client.get(f'/conversations/{cid}', headers=HEADERS).json()
    assert not saved['busy']
    assert saved['messages'][0]['content'] == 'Create a private bucket'
    assert 'failed' in saved['messages'][1]['content']


def test_concurrent_turn_is_rejected(client, workflow, monkeypatch):
    cid = new_conversation(client)
    started, release = Event(), Event()
    generate = workflow.generate

    def slow(*args):
        started.set()
        assert release.wait(10)
        return generate(*args)

    monkeypatch.setattr(workflow, 'generate', slow)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(Chat(workflow).send, cid, 'Create private logs bucket')
        try:
            assert started.wait(10)
            with pytest.raises(Conflict, match='already'):
                Chat(workflow).send(cid, 'Enable versioning too')
        finally:
            release.set()
        assert not pending.result()['busy']


def test_restart_recovers_conversation(client, workflow):
    cid = new_conversation(client)
    with workflow.repo._connect() as conn:
        conn.execute('UPDATE conversations SET busy = 1 WHERE conversation_id = ?', (cid,))
    workflow.recover_interrupted()
    saved = Chat(workflow).get(cid)
    assert not saved['busy']
    assert 'interrupted' in saved['messages'][-1]['content']


def test_conversations_do_not_share_context(client, llm):
    first, second = new_conversation(client), new_conversation(client)
    client.post(f'/conversations/{first}/messages', headers=HEADERS,
                json={"content": "Create a private bucket named secret-project-alpine"})
    client.post(f'/conversations/{second}/messages', headers=HEADERS,
                json={"content": "Create a private bucket named project-ocean"})
    assert 'secret-project-alpine' not in llm.prompts[-1]


def test_chat_context_limit_and_whitespace(client, workflow):
    cid = new_conversation(client)
    assert client.post(f'/conversations/{cid}/messages', headers=HEADERS,
                       json={"content": "     "}).status_code == 409
    with workflow.repo._connect() as conn:
        conn.execute("INSERT INTO chat_messages (conversation_id, role, content, created_at) "
                     "VALUES (?, 'user', ?, 'now')", (cid, 'a' * 24000))
    assert client.post(f'/conversations/{cid}/messages', headers=HEADERS,
                       json={"content": "Create a bucket"}).status_code == 409
    assert not Chat(workflow).get(cid)['busy']
