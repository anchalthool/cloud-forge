const $ = (id) => document.getElementById(id);
let current = null;
let sending = false;
let polling = null;
try { $('key').value = localStorage.getItem('cloudforge.apiKey') || ''; } catch { /* private browser */ }

async function api(path, body) {
  const response = await fetch(path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'X-API-Key': $('key').value.trim(), 'Content-Type': 'application/json' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed. Check your input.');
  return data;
}
function status(text) { $('status').textContent = text; }
function lock(busy) {
  for (const id of ['send', 'new', 'connect']) $(id).disabled = busy;
  $('format').disabled = busy || Boolean(current);
  for (const button of $('sessions').querySelectorAll('button')) button.disabled = busy;
}
function render(conversation) {
  current = conversation.conversation_id;
  $('format').value = conversation.template_type;
  try { localStorage.setItem('cloudforge.conversation', current); } catch { /* private browser */ }
  $('messages').replaceChildren();
  for (const message of conversation.messages) {
    const card = document.createElement('article');
    card.className = `chat-message ${message.role}`;
    const label = document.createElement('strong');
    label.textContent = message.role === 'user' ? 'You' : 'CloudForge';
    const text = document.createElement('div');
    text.textContent = message.content;
    card.append(label, text);
    if (message.request_id) {
      const link = document.createElement('a');
      link.href = `./#/r/${encodeURIComponent(message.request_id)}`;
      link.textContent = 'Open template, checks, and plan review →';
      card.append(link);
    }
    $('messages').append(card);
  }
  lock(conversation.busy || sending);
  clearTimeout(polling);
  if (conversation.busy) {
    status('Generating and validating your revision…');
    polling = setTimeout(async () => {
      try { render(await api(`/conversations/${current}`)); }
      catch (error) { status(error.message); lock(false); }
    }, 2000);
  } else if (!sending) status('Conversation saved.');
}
async function refresh() {
  const conversations = await api('/conversations');
  $('sessions').replaceChildren();
  for (const conversation of conversations) {
    const button = document.createElement('button');
    button.className = 'btn ghost small';
    button.textContent = conversation.title;
    button.onclick = async () => {
      if (sending) return;
      try { render(await api(`/conversations/${conversation.conversation_id}`)); }
      catch (error) { status(error.message); }
    };
    $('sessions').append(button);
  }
}
$('connect').onclick = async () => {
  try {
    try { localStorage.setItem('cloudforge.apiKey', $('key').value.trim()); } catch { /* storage unavailable */ }
    await refresh();
    let saved;
    try { saved = localStorage.getItem('cloudforge.conversation'); } catch { /* storage unavailable */ }
    if (saved) render(await api(`/conversations/${saved}`));
    else status('Connected. Start a conversation.');
  } catch (error) { status(error.message); }
};
async function create(title) {
  render(await api('/conversations', { title, template_type: $('format').value }));
  await refresh();
}
$('new').onclick = () => {
  if (sending) return;
  clearTimeout(polling);
  current = null;
  try { localStorage.removeItem('cloudforge.conversation'); } catch { /* private browser */ }
  $('messages').replaceChildren();
  $('message').value = '';
  lock(false);
  status('Choose a format and describe your first request.');
};
$('composer').onsubmit = async (event) => {
  event.preventDefault();
  if (sending) return;
  const content = $('message').value.trim();
  if (content.length < 5) return status('Please enter at least five characters.');
  sending = true;
  lock(true);
  status('Generating and validating your revision…');
  try {
    if (!current) await create(content.slice(0, 80));
    lock(true);
    const result = await api(`/conversations/${current}/messages`, { content });
    $('message').value = '';
    render(result);
    status('Revision saved. Open its review to inspect the validation results.');
  } catch (error) {
    status(error.message);
    if (current) {
      try { render(await api(`/conversations/${current}`)); status(error.message); } catch { /* preserve error */ }
    }
  } finally { sending = false; lock(false); }
};
try {
  const health = await api('/health');
  if (health.demo_mode) {
    $('demo').hidden = false;
    if (!$('key').value) $('key').value = health.demo_api_key;
  }
  if ($('key').value) await $('connect').onclick();
} catch (error) { status(error.message); }
