// Chat mounts inside the review console and uses its authenticated API client.
export function mountChat(root, request) {
let disposed = false;
root.innerHTML = "  <div class=\"chat-layout\">\n    <aside class=\"chat-sidebar\">\n      <label class=\"field\">Template format\n        <select id=\"format\"><option value=\"terraform\">Terraform</option><option value=\"cloudformation\">CloudFormation</option></select>\n      </label>\n      <button class=\"btn primary\" id=\"new\">New conversation</button>\n      <nav id=\"sessions\" aria-label=\"Saved conversations\"></nav>\n    </aside>\n    <section class=\"chat-main\">\n      <div class=\"eyebrow\">DESCRIBE \u00b7 REFINE \u00b7 REVIEW</div>\n      <h1>Build infrastructure, one conversation at a time.</h1>\n      <p>Start with what you need, then refine it. CloudForge remembers earlier requests and checks every revision.</p>\n      <p id=\"demo\" hidden>Demo mode uses scripted examples. Follow-up changes are saved, but example templates do not implement arbitrary requests. AWS actions are simulated.</p>\n      <div id=\"messages\" aria-live=\"polite\"></div>\n      <form id=\"composer\">\n        <label class=\"field\" for=\"message\">What should we build or change?</label>\n        <textarea id=\"message\" rows=\"4\" minlength=\"5\" maxlength=\"4000\" required placeholder=\"Create a private S3 bucket for application logs\u2026\"></textarea>\n        <div class=\"actions\"><button class=\"btn primary\" id=\"send\">Generate revision</button></div>\n      </form>\n      <p id=\"status\" role=\"status\"></p>\n      <p class=\"chat-note\">Templates require plan review and explicit approval before deployment. This shared workspace uses one API key.</p>\n    </section>\n  </div>\n";
const panel = root.firstElementChild;
const $ = (id) => panel.querySelector(`[id="${id}"]`);
const api = (path, body) => request(path, body === undefined ? {} : { method: 'POST', body });
let current = null;
let sending = false;
let polling = null;
function status(text) { $('status').textContent = text; }
function lock(busy) {
  for (const id of ['send', 'new']) $(id).disabled = busy;
  $('format').disabled = busy || Boolean(current);
  for (const button of $('sessions').querySelectorAll('button')) button.disabled = busy;
}
function render(conversation) {
  if (disposed) return;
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
      link.href = `#/r/${encodeURIComponent(message.request_id)}`;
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
  if (disposed) return;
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
async function connect() {
  try {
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

connect();
return () => { disposed = true; clearTimeout(polling); };
}
