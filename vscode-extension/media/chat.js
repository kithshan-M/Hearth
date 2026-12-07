// @ts-check
// Runs inside the webview. It only displays messages and forwards clicks to the extension.
(function () {
  // @ts-ignore
  const vscode = acquireVsCodeApi();
  const messages = /** @type {HTMLElement} */ (document.getElementById('messages'));
  const form = /** @type {HTMLFormElement} */ (document.getElementById('form'));
  const input = /** @type {HTMLTextAreaElement} */ (document.getElementById('input'));
  const send = /** @type {HTMLButtonElement} */ (document.getElementById('send'));
  const status = /** @type {HTMLElement} */ (document.getElementById('status'));
  const working = /** @type {HTMLElement} */ (document.getElementById('working'));
  const elapsed = /** @type {HTMLElement} */ (document.getElementById('elapsed'));
  let timer = 0;

  function escapeHtml(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /** Tiny, safe markdown: fenced code, inline code, bold. Everything is escaped first. */
  function render(text) {
    const parts = text.split(/```/);
    return parts.map((part, i) => {
      if (i % 2 === 1) {
        const body = part.replace(/^[\w+-]*\n/, '');
        return `<pre><code>${escapeHtml(body)}</code></pre>`;
      }
      return escapeHtml(part)
        .replace(/`([^`\n]+)`/g, '<code>$1</code>')
        .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\n/g, '<br>');
    }).join('');
  }

  function add(cls, html) {
    const hint = messages.querySelector('.hint');
    if (hint) { hint.remove(); }
    const el = document.createElement('div');
    el.className = 'msg ' + cls;
    el.innerHTML = html;
    messages.appendChild(el);
    el.scrollIntoView({ block: 'end', behavior: 'smooth' });
    return el;
  }

  function editCard(edit) {
    const card = document.createElement('div');
    card.className = 'edit';
    card.dataset.id = edit.id;
    card.innerHTML =
      `<div class="edit-path">${edit.isNew ? '<span class="badge">new</span> ' : ''}${escapeHtml(edit.path)}</div>
       <div class="edit-actions">
         <button class="secondary" data-action="diff">View diff</button>
         <button data-action="apply">Apply</button>
         <button class="secondary" data-action="reject">Reject</button>
       </div>
       <div class="edit-note"></div>`;
    return card;
  }

  function setBusy(on) {
    send.disabled = on;
    working.hidden = !on;
    clearInterval(timer);
    if (on) {
      const start = Date.now();
      elapsed.textContent = '0s';
      timer = setInterval(() => {
        const s = Math.round((Date.now() - start) / 1000);
        elapsed.textContent = s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
      }, 1000);
    }
  }

  window.addEventListener('message', event => {
    const msg = event.data;
    switch (msg.type) {
      case 'user':
        add('user', render(msg.text));
        break;
      case 'busy':
        setBusy(msg.on);
        break;
      case 'answer': {
        const el = add('agent', render(msg.text || '(no answer)'));
        if (msg.edits.length) {
          const list = document.createElement('div');
          list.className = 'edits';
          const title = document.createElement('div');
          title.className = 'edits-title';
          title.textContent = `${msg.edits.length} proposed change${msg.edits.length > 1 ? 's' : ''} (nothing applied yet)`;
          list.appendChild(title);
          msg.edits.forEach(e => list.appendChild(editCard(e)));
          el.appendChild(list);
        }
        if (msg.log.length) {
          const details = document.createElement('details');
          details.innerHTML = `<summary>${msg.log.length} tool call${msg.log.length > 1 ? 's' : ''}</summary>`
            + `<ol>${msg.log.map(l => `<li>${escapeHtml(l)}</li>`).join('')}</ol>`;
          el.appendChild(details);
        }
        el.scrollIntoView({ block: 'end' });
        break;
      }
      case 'error':
        add('error', render(msg.text));
        break;
      case 'editStatus': {
        const card = messages.querySelector(`.edit[data-id="${msg.id}"]`);
        if (!card) { break; }
        const note = /** @type {HTMLElement} */ (card.querySelector('.edit-note'));
        note.textContent = msg.note || '';
        if (msg.status !== 'pending') {
          card.classList.add(msg.status);
          const actions = card.querySelector('.edit-actions');
          if (actions) {
            actions.innerHTML = msg.status === 'applied'
              ? '<span class="done">✓ Applied (Ctrl+Z in the file to undo)</span>'
              : '<span class="done">✗ Rejected</span>';
          }
        }
        break;
      }
      case 'status':
        status.textContent = msg.text;
        status.className = 'status ' + (msg.ok ? 'ok' : 'bad');
        break;
      case 'cleared':
        messages.innerHTML = '<div class="hint">New conversation. The agent has forgotten the previous messages.</div>';
        break;
    }
  });

  messages.addEventListener('click', event => {
    const button = /** @type {HTMLElement} */ (event.target).closest('button[data-action]');
    if (!button) { return; }
    const card = /** @type {HTMLElement} */ (button.closest('.edit'));
    vscode.postMessage({ type: button.getAttribute('data-action'), id: card.dataset.id });
  });

  form.addEventListener('submit', event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text || send.disabled) { return; }
    vscode.postMessage({ type: 'send', text });
    input.value = '';
  });

  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  vscode.postMessage({ type: 'ready' });
})();
